"""Compare two versions of a feed.

Trips are compared by what a rider sees (route, stops in order, times, dates), not by trip_id, because many exports
renumber trips every time. Routes and stops are matched by id first, then by name and place where the ids changed.
Every match that is not by id is counted and labelled.
"""
import bisect
from collections import Counter
from datetime import timedelta
from statistics import median

from gtfs_feed import INTS, TIMES, Calendar, FeedError, bits, fmt_time, load_frequencies
from gtfs_query import need, route_label, routes_of
from gtfs_rules import _coord, km_between

ROUTE_FIELDS = ("route_short_name", "route_long_name", "route_type", "route_color", "route_text_color", "route_desc",
                "route_url", "agency_id")
MOVED_KM = 0.025
SAME_PLACE_KM = 0.05
SAME_SPOT_KM = 0.002
RETIME_LIMIT = 1800


def _point(r):
    if _coord(90)(r.get("stop_lat", "")) and _coord(180)(r.get("stop_lon", "")):
        return float(r["stop_lat"]), float(r["stop_lon"])
    return None


def _unique_pairs(old, new, key):
    """Pairs whose key is non-empty and occurs exactly once on each side; also the ids of repeated keys."""
    a, b = {}, {}
    for box, side in ((a, old), (b, new)):
        for i, r in side.items():
            k = key(r)
            if k:
                box.setdefault(k, []).append(i)
    pairs, vague = {}, 0
    for k, ids in a.items():
        if k in b:
            if len(ids) == 1 and len(b[k]) == 1:
                pairs[ids[0]] = b[k][0]
            else:
                vague += min(len(ids), len(b[k]))
    return pairs, vague


def match_routes(old, new):
    """({old id: new id}, info)."""
    names = lambda r: (r.get("route_short_name", "").lower(), r.get("route_long_name", "").lower())
    was, now = {}, {}
    for box, side in ((was, old), (now, new)):
        for i, r in side.items():
            box.setdefault(names(r), []).append(i)

    def stays(i, n):
        """The id has this name in both versions."""
        return i in old and i in new and names(old[i]) == names(new[i]) == n
    pairs, reused = {}, []
    for i, r in old.items():
        if i in new:
            a, b = names(r), names(new[i])
            # refused when the names differ and one of them belongs to another route in the other version
            if a != b and (any(a) and any(not stays(j, a) for j in now.get(a, ()))
                           or any(b) and any(not stays(j, b) for j in was.get(b, ()))):
                reused.append(i)
            else:
                pairs[i] = i
    by_id = len(pairs)
    left_old = {i: r for i, r in old.items() if i not in pairs}
    taken = set(pairs.values())
    left_new = {i: r for i, r in new.items() if i not in taken}
    more, vague = _unique_pairs(left_old, left_new, lambda r: any(names(r)) and names(r) + (r.get("route_type", ""),))
    pairs.update(more)
    return pairs, {"by_id": by_id, "by_name": len(more), "ambiguous": vague, "ids_reused": reused[:50],
                   "ids_reused_count": len(reused)}


def match_stops(old, new):
    """({old id: new id}, info). An id is believed unless names and places say that it was given to another stop."""
    pt_old = {i: _point(r) for i, r in old.items()}
    pt_new = {i: _point(r) for i, r in new.items()}

    def look(r):
        return (" ".join(r.get("stop_name", "").lower().split()), r.get("location_type") or "0", r.get("platform_code", ""))
    was, now = {}, {}
    for box, side in ((was, old), (now, new)):
        for i, r in side.items():
            box.setdefault(look(r), []).append(i)

    def km(i, j):
        p, q = pt_old[i], pt_new[j]
        return km_between(p, q) if p and q else None

    def itself(i):
        """The id means the same stop in both versions, beyond doubt."""
        if i not in old or i not in new or look(old[i])[0] != look(new[i])[0]:
            return False
        d = km(i, i)
        return d is not None and d <= SAME_SPOT_KM

    def given_away(i):
        a, b, d = look(old[i]), look(new[i]), km(i, i)
        if d is None or d <= SAME_SPOT_KM:
            return False
        if a[0] != b[0] and d > 0.2:
            return True
        # the old stop is found under another new id, or the new one under another old id
        limit = SAME_PLACE_KM if a[0] != b[0] else SAME_SPOT_KM
        return any(j != i and pt_new[j] and not itself(j) and km(i, j) <= limit for j in now.get(a, ())) \
            or any(j != i and pt_old[j] and not itself(j) and km(j, i) <= limit for j in was.get(b, ()))
    pairs, reused = {}, []
    for i in old:
        if i in new:
            if given_away(i):
                reused.append(i)
            else:
                pairs[i] = i
    by_id, vague, found = len(pairs), 0, 0
    # by name and place: first the same spot, so that two sides of a street are told apart, then the vicinity
    for limit in (SAME_SPOT_KM, SAME_PLACE_KM):
        taken = set(pairs.values())
        claims, vague = {}, 0
        for i, r in old.items():
            if i in pairs or not pt_old[i]:
                continue
            near = [j for j in now.get(look(r), ()) if j not in taken and pt_new[j] and km(i, j) <= limit]
            if len(near) == 1:
                claims.setdefault(near[0], []).append(i)
            elif near:
                vague += 1
        for j, ids in claims.items():
            if len(ids) == 1:
                pairs[ids[0]] = j
                found += 1
            else:
                vague += len(ids)
    left_old = {i: r for i, r in old.items() if i not in pairs}
    taken = set(pairs.values())
    left_new = {i: r for i, r in new.items() if i not in taken}
    codes, _ = _unique_pairs(left_old, left_new, lambda r: r.get("stop_code"))
    codes = {i: j for i, j in codes.items() if pt_old[i] and pt_new[j] and km(i, j) <= 0.2}
    pairs.update(codes)
    doubtful = sum(1 for i in old if pairs.get(i) == i and look(old[i])[0] != look(new[i])[0] and (km(i, i) or 0) > MOVED_KM)
    return pairs, {"by_id": by_id, "by_name_and_place": found, "by_code": len(codes), "ambiguous": vague,
                   "ids_reused": reused[:50], "ids_reused_count": len(reused), "same_id_other_name_and_place": doubtful}


class Side:
    """Everything needed from one feed, with trips folded into (route, stops, relative times) shapes."""

    def __init__(self, feed, shared, route_key, stop_key):
        self.cal = Calendar(feed)
        freq = load_frequencies(feed)
        info = {}
        for _, r in feed.unique("trips.txt", "trip_id"):
            info[r.get("trip_id", "")] = (route_key(r.get("route_id", "")), r.get("service_id", ""))
        self.trips = {}         # trip_id -> (key, service_id); key = (route, pattern, profile, start, frequency)
        self.no_times = len(info)
        t, groups = feed.groups("stop_times.txt", "trip_id")
        c_stop, c_arr, c_dep, c_seq = t.cols("stop_id", "arrival_time", "departure_time", "stop_sequence")
        for tid, lines, rows in groups:
            got = info.get(tid)
            if not got:
                continue
            self.no_times -= 1
            seq = [INTS[r[c_seq]] for r in rows]
            if min(seq) < 0:
                for line, n in zip(lines, seq):
                    if n < 0:
                        feed.unusable("BAD_NUMBER", "stop_times.txt", line, "stop_sequence of trip %s" % tid)
            if any(a > b for a, b in zip(seq, seq[1:])):
                rows = [rows[i] for _, i in sorted(zip(seq, range(len(rows))))]
            arr = [TIMES[r[c_arr]] for r in rows]
            dep = [TIMES[r[c_dep]] for r in rows]
            if -2 in arr or -2 in dep:
                for line, x, y in zip(lines, arr, dep):
                    if x == -2 or y == -2:
                        feed.unusable("BAD_TIME", "stop_times.txt", line, "trip %s, read as no time" % tid)
            start = next((d if d >= 0 else a for a, d in zip(arr, dep) if a >= 0 or d >= 0), 0)
            pattern = shared.setdefault(tuple([stop_key(r[c_stop]) for r in rows]), len(shared))
            rel = tuple([x - start if x >= 0 else None for x in arr] + [x - start if x >= 0 else None for x in dep])
            profile = shared.setdefault(rel, len(shared))
            f = tuple(freq[tid]) if tid in freq else None
            self.trips[tid] = ((got[0], pattern, profile, f[0][0] if f else start, f), got[1])

    def dates(self, sid):
        return self.cal.masks.get(sid, 0)


def _layers(masks):
    """Runs per date as a list of masks: bit d of layer n is set when more than n trips run on date d."""
    out = []
    for m in masks:
        for i in range(len(out)):
            out[i], m = out[i] | m, out[i] & m
            if not m:
                break
        if m:
            out.append(m)
    return out


def _popcount(m):
    return bin(m).count("1")


def _departures(key):
    """How often one run leaves: once, or as often as its headways say."""
    return sum(-(-(b - a) // h) for a, b, h, _ in key[4]) if key[4] else 1


def _headway(key):
    if not key[4]:
        return "one departure at " + fmt_time(key[3])
    return "; ".join("%s to %s every %d s%s" % (fmt_time(a), fmt_time(b), h, " exactly" if exact else "") for a, b, h, exact in key[4])


def _named(lost, mine, theirs):
    """Which trips the dates in the lost layers belong to: for each layer [(dates, trip_id, candidates)].

    Trips of one key are the same to a rider, so the layers alone do not say which one went. Ids that are absent from the
    other side on those dates come first. candidates is over 1 when several trips fit equally well.
    """
    there = {}
    for m, tid in theirs:
        there[tid] = there.get(tid, 0) | m
    used, out = {}, []
    for layer in lost:
        rest, parts = layer, []
        for sure in (True, False):
            free = [(m & ~there.get(tid, 0) if sure else m, tid) for m, tid in mine]
            for m, tid in free:
                part = rest & m & ~used.get(tid, 0)
                if part:
                    used[tid] = used.get(tid, 0) | part
                    rest &= ~part
                    fits = sum(1 for n, _ in free if n & part)
                    parts.append((part, tid, fits if fits > sum(1 for x in lost if x & part) else 1))
            if not rest:
                break
        out.append(parts)
    return out


def _who(item, dates):
    """(trip_id, candidates) for the trip of this item that covers most of the dates."""
    part = max(item[2], key=lambda p: _popcount(p[0] & dates))
    return part[1], part[2]


def _typical_week(side):
    """Monday of the Mon-Sun week whose daily trip counts are the most common in the feed."""
    per = Counter(s for _, s in side.trips.values())
    days = Counter()
    for sid, n in per.items():
        for i in bits(side.dates(sid)):
            days[i] += n
    if not days:
        return None
    first, last = side.cal.day(min(days)), side.cal.day(max(days))
    monday = first - timedelta(days=first.weekday())
    weeks, order = Counter(), {}
    while monday <= last:
        i = monday.toordinal() - side.cal.base
        sig = tuple(days.get(i + k, 0) for k in range(7))
        full = monday >= first and monday + timedelta(days=6) <= last
        weeks[sig] += 1 if full else 0
        order.setdefault(sig, monday)
        monday += timedelta(days=7)
    best = max(weeks, key=lambda s: (weeks[s], sum(s)))
    return order[best]


def diff(old, new, align="auto"):
    for f, which in ((old, "old"), (new, "new")):
        try:
            need(f, "routes.txt", "stops.txt", "trips.txt", "stop_times.txt")
        except FeedError as e:
            raise FeedError("The %s feed: %s" % (which, e))
    ro, rn = routes_of(old), routes_of(new)
    so = {r.get("stop_id", ""): r for _, r in old.unique("stops.txt", "stop_id")}
    sn = {r.get("stop_id", ""): r for _, r in new.unique("stops.txt", "stop_id")}
    rpair, rinfo = match_routes(ro, rn)
    spair, sinfo = match_stops(so, sn)
    rback, sback = {b: a for a, b in rpair.items()}, {b: a for a, b in spair.items()}
    shared = {}
    # new ids are translated to the old id where matched; tuples keep unmatched ones apart
    a = Side(old, shared, lambda i: i, lambda i: i)
    b = Side(new, shared, lambda i: rback.get(i, ("new", i)), lambda i: sback.get(i, ("new", i)))
    unpack = {n: k for k, n in shared.items()}
    notes = []

    sa = a.cal.span({s for _, s in a.trips.values()})
    sb = b.cal.span({s for _, s in b.trips.values()})
    out = {"old_service": [d.isoformat() for d in sa] if sa else None,
           "new_service": [d.isoformat() for d in sb] if sb else None,
           "matching": {"routes": rinfo, "stops": sinfo}, "notes": notes}
    out["routes"] = _routes(ro, rn, rpair)
    out["stops"] = _stops(so, sn, spair)

    # which dates to compare
    window = None
    if sa and sb:
        lo, hi = max(sa[0], sb[0]), min(sa[1], sb[1])
        if align in ("auto", "dates") and lo <= hi:
            window = ("dates", lo, hi, lo, (hi - lo).days + 1)
        elif align == "dates":
            notes.append("The two feeds share no service date, so trips could not be compared by date. Use --align week.")
        else:
            wa, wb = _typical_week(a), _typical_week(b)
            window = ("week", wa, wb, None, 7)
            notes.append("Trips are compared for one typical week of each feed (old: week of %s, new: week of %s)%s. "
                         "Holidays and seasonal changes outside those weeks are not covered." % (
                             wa, wb, "" if lo <= hi else ", because the feeds share no service date"))
    else:
        notes.append("At least one feed has no active trips, so trips were not compared.")
    if window is None:
        out["trips"] = None
        return out
    if window[0] == "dates":
        off_a = window[3].toordinal() - a.cal.base
        off_b = window[3].toordinal() - b.cal.base
        out["compared"] = {"mode": "shared dates", "from": window[1].isoformat(), "to": window[2].isoformat(), "days": window[4]}
        if sa[1] > window[2] or sa[0] < window[1] or sb[1] > window[2] or sb[0] < window[1]:
            notes.append("Only the dates both feeds cover (%s to %s) are compared. Service outside them is not a change."
                         % (window[1], window[2]))
    else:
        off_a, off_b = window[1].toordinal() - a.cal.base, window[2].toordinal() - b.cal.base
        out["compared"] = {"mode": "typical week", "old_week": window[1].isoformat(), "new_week": window[2].isoformat(), "days": 7}
    full = (1 << window[4]) - 1

    def clip(mask, off):
        return (mask >> off if off >= 0 else mask << -off) & full

    def fold(side, off):
        cache, box = {}, {}
        for tid, (key, sid) in side.trips.items():
            m = cache.get(sid)
            if m is None:
                m = cache[sid] = clip(side.dates(sid), off)
            if m:
                box.setdefault(key, []).append((m, tid))
        return box
    fa, fb = fold(a, off_a), fold(b, off_b)
    same_runs = 0
    lost, gained = {}, {}
    per_route = {}

    def tally(route, field, n):
        per_route.setdefault(route, Counter())[field] += n
    for key in fa.keys() | fb.keys():
        x, y = fa.get(key, []), fb.get(key, [])
        lx, ly = _layers([m for m, _ in x]), _layers([m for m, _ in y])
        times = _departures(key)
        only_x, only_y = [], []
        for i in range(max(len(lx), len(ly))):
            p, q = lx[i] if i < len(lx) else 0, ly[i] if i < len(ly) else 0
            same = _popcount(p & q)
            same_runs += same
            for side, n in (("old", _popcount(p)), ("new", _popcount(q))):
                tally(key[0], side + "_runs", n)
                tally(key[0], side + "_departures", n * times)
            if p & ~q:
                only_x.append(p & ~q)
            if q & ~p:
                only_y.append(q & ~p)
        for box, mine, theirs, layers in ((lost, x, y, only_x), (gained, y, x, only_y)):
            if layers:
                box.setdefault(key[:2], []).extend(
                    [key, m, parts] for m, parts in zip(layers, _named(layers, mine, theirs)))

    # retimed: same route and same stops, different times; headway changed: the same, but how often it leaves differs
    shifts, retimed, by_trip_id, examples = [], 0, 0, []
    headway, headway_examples = 0, []

    def shift(k1, k2):
        """Largest change at any stop, signed."""
        r1, r2 = unpack[k1[2]], unpack[k2[2]]
        best = k2[3] - k1[3]
        for u, v in zip(r1, r2):
            if u is not None and v is not None:
                d = (k2[3] + v) - (k1[3] + u)
                if abs(d) > abs(best):
                    best = d
        return best

    def pair(p, q, by_id, dates=-1):
        nonlocal retimed, by_trip_id, headway
        both = p[1] & q[1] & dates
        if not both:
            return
        n = _popcount(both)
        p[1] &= ~both
        q[1] &= ~both
        s = shift(p[0], q[0])
        (t1, n1), (t2, n2) = _who(p, both), _who(q, both)
        what = {"route": p[0][0], "old_trip": t1, "new_trip": t2, "old_start": fmt_time(p[0][3]),
                "new_start": fmt_time(q[0][3]), "largest_shift_secs": s, "days": n,
                "matched_by": "trip_id" if by_id else "nearest time", "one_of": max(n1, n2)}
        if p[0][4] != q[0][4]:
            headway += n
            tally(p[0][0], "headway_changed", n)
            headway_examples.append(dict(what, old_headway=_headway(p[0]), new_headway=_headway(q[0]),
                                         old_departures=_departures(p[0]), new_departures=_departures(q[0])))
            return
        retimed += n
        by_trip_id += n if by_id else 0
        shifts.append((abs(s), n))
        tally(p[0][0], "retimed", n)
        examples.append((abs(s), what))
    for group, ps in lost.items():
        qs = gained.get(group)
        if not qs:
            continue
        ids = {}
        for q in qs:
            for dates, tid, _ in q[2]:
                ids.setdefault(tid, []).append((q, dates))
        for p in ps:
            for dates, tid, _ in p[2]:
                for q, others in ids.get(tid, ()):
                    if abs(shift(p[0], q[0])) <= 4 * RETIME_LIMIT:
                        pair(p, q, True, dates & others)
        cand = []
        qs_sorted = sorted((q for q in qs if q[1]), key=lambda q: q[0][3])
        starts = [q[0][3] for q in qs_sorted]
        for i, p in enumerate(ps):
            if not p[1]:
                continue
            lo = bisect.bisect_left(starts, p[0][3] - RETIME_LIMIT)
            hi = bisect.bisect_right(starts, p[0][3] + RETIME_LIMIT)
            for j in range(lo, hi):
                if p[1] & qs_sorted[j][1]:
                    cand.append((abs(starts[j] - p[0][3]), i, j))
        for _, i, j in sorted(cand):
            pair(ps[i], qs_sorted[j], False)

    # restopped: same route, same trip_id or same start, at least half of the stops in common
    restopped, stop_examples = 0, []
    waiting = {}
    for (route, _), qs in gained.items():
        for q in qs:
            if q[1]:
                waiting.setdefault(route, []).append(q)
    for (route, _), ps in lost.items():
        left = waiting.get(route)
        for p in ps if left else ():
            mine = {tid for _, tid, _ in p[2]}
            same_id = lambda q: any(tid in mine for _, tid, _ in q[2])
            for q in sorted(left, key=lambda q: not same_id(q)):
                if not p[1]:
                    break
                if q[0][1] == p[0][1] or not p[1] & q[1] or q[0][3] != p[0][3] and not same_id(q):
                    continue
                s1, s2 = set(unpack[p[0][1]]), set(unpack[q[0][1]])
                if len(s1 & s2) * 2 < len(s1 | s2):
                    continue
                both = p[1] & q[1]
                n = _popcount(both)
                p[1] &= ~both
                q[1] &= ~both
                restopped += n
                tally(route, "restopped", n)
                (t1, n1), (t2, n2) = _who(p, both), _who(q, both)
                stop_examples.append({"route": route, "old_trip": t1, "new_trip": t2, "start": fmt_time(p[0][3]),
                                      "stops_dropped": len(s1 - s2), "stops_new": len(s2 - s1), "days": n,
                                      "matched_by": "trip_id" if t1 == t2 else "same start", "one_of": max(n1, n2)})

    def rest(box, field):
        n, sample = 0, []
        for items in box.values():
            for key, mask, parts in items:
                for dates, tid, fits in parts if mask else ():
                    c = _popcount(mask & dates)
                    if c:
                        n += c
                        tally(key[0], field, c)
                        sample.append({"route": key[0], "trip_id": tid, "start": fmt_time(key[3]), "days": c, "one_of": fits})
        return n, sample
    removed, rs = rest(lost, "removed")
    added, gs = rest(gained, "added")
    old_ids, new_ids = set(a.trips), set(b.trips)
    common = old_ids & new_ids
    same_id_same_trip = sum(1 for i in common if a.trips[i][0][:2] == b.trips[i][0][:2])
    rerouted = sum(1 for i in common if a.trips[i][0][0] == b.trips[i][0][0] and a.trips[i][0][1] != b.trips[i][0][1])

    def name(route):
        if isinstance(route, tuple):
            r, rid = rn.get(route[1], {}), route[1]
        else:
            r, rid = ro.get(route, {}), route
        return {"route_id": rid, "route": route_label(r) or rid}
    for rows in (rs, gs, stop_examples, headway_examples, [e[1] for e in examples]):
        for e in rows:
            e["route"] = name(e["route"])["route"]
    kinds = ("retimed", "headway_changed", "restopped", "added", "removed")
    table = []
    for route, c in per_route.items():
        if any(c[k] for k in kinds):
            table.append(dict(name(route), **{k: c[k] for k in ("old_runs", "new_runs", "old_departures", "new_departures") + kinds}))
    table.sort(key=lambda r: -sum(r[k] for k in kinds))
    weights = sorted(shifts)
    out["trips"] = {
        "unit": "one trip on one date",
        "old_runs": sum(c["old_runs"] for c in per_route.values()),
        "new_runs": sum(c["new_runs"] for c in per_route.values()),
        "old_departures": sum(c["old_departures"] for c in per_route.values()),
        "new_departures": sum(c["new_departures"] for c in per_route.values()),
        "unchanged": same_runs, "retimed": retimed, "headway_changed": headway, "restopped": restopped, "added": added, "removed": removed,
        "retimed_by_trip_id": by_trip_id, "retimed_inferred": retimed - by_trip_id,
        "median_shift_secs": median([s for s, n in weights for _ in range(min(n, 50))]) if weights else None,
        "largest_shift_secs": weights[-1][0] if weights else None,
        "by_route": table,
        "retimed_examples": [e for _, e in sorted(examples, key=lambda x: -x[0])],
        "headway_examples": sorted(headway_examples, key=lambda e: (-e["days"] * abs(e["old_departures"] - e["new_departures"]),
                                                                    e["old_trip"])),
        "restopped_examples": sorted(stop_examples, key=lambda e: (-e["days"], e["old_trip"])),
        "added_examples": sorted(gs, key=lambda e: (-e["days"], e["trip_id"])),
        "removed_examples": sorted(rs, key=lambda e: (-e["days"], e["trip_id"]))}
    share = len(common) / max(1, min(len(old_ids), len(new_ids)))
    good = same_id_same_trip / max(1, len(common))
    out["matching"]["trip_ids"] = {
        "old": len(old_ids), "new": len(new_ids), "in_both": len(common),
        "same_id_same_route_and_stops": same_id_same_trip, "same_id_same_route_other_stops": rerouted,
        "verdict": "mostly new ids" if share < 0.5 else "ids reused for other trips" if good < 0.5 else "stable"}
    if a.no_times or b.no_times:
        notes.append("Trips without stop times were left out: %d old, %d new." % (a.no_times, b.no_times))
    if any(k[4] for k in fa) or any(k[4] for k in fb):
        notes.append("Trips in frequencies.txt count as one run per date, however many departures the headway gives. The "
                     "departure numbers count every one.")
    if any(e["one_of"] > 1 for e in rs + gs):
        notes.append("Where an example says 'one of N', N trips with the same route, stops and times ran on those dates, and the "
                     "feeds do not show which of them it was.")
    if sinfo["ids_reused_count"] or rinfo["ids_reused_count"]:
        notes.append("%d stop ids and %d route ids now stand for something else, judging by name and place, as happens when a "
                     "list is numbered again. Those were matched by name and place where possible, which is an inference." % (
                         sinfo["ids_reused_count"], rinfo["ids_reused_count"]))
    if sinfo["same_id_other_name_and_place"]:
        notes.append("%d stops kept their id but have another name and lie more than 25 m away. They were taken for the same "
                     "stops; if the ids were given to other stops, trips there may be unchanged or changed without showing it."
                     % sinfo["same_id_other_name_and_place"])
    if rinfo["ambiguous"] or sinfo["ambiguous"]:
        notes.append("Some ids changed and could not be matched one to one (%d routes, %d stops). They appear as removed "
                     "plus added, and so do their trips." % (rinfo["ambiguous"], sinfo["ambiguous"]))
    return out


def _routes(old, new, pairs):
    back = set(pairs.values())
    changed = []
    for a, b in pairs.items():
        ch = {f: [old[a].get(f, ""), new[b].get(f, "")] for f in ROUTE_FIELDS
              if old[a].get(f, "") != new[b].get(f, "")}
        if ch:
            changed.append({"route_id": b, "route": route_label(new[b]), "changes": ch})
    lab = lambda side, i: {"route_id": i, "route": route_label(side[i])}
    return {"old": len(old), "new": len(new), "added": [lab(new, i) for i in new if i not in back],
            "removed": [lab(old, i) for i in old if i not in pairs], "changed": changed,
            "new_ids": [{"old_id": a, "new_id": b, "route": route_label(new[b])} for a, b in pairs.items() if a != b]}


def _stops(old, new, pairs):
    back = set(pairs.values())
    moved, renamed, other = [], [], 0
    for a, b in pairs.items():
        x, y = old[a], new[b]
        p, q = _point(x), _point(y)
        if p and q:
            km = km_between(p, q)
            if km > MOVED_KM:
                moved.append({"stop_id": b, "name": y.get("stop_name", ""), "metres": round(km * 1000)})
        if x.get("stop_name", "") != y.get("stop_name", ""):
            renamed.append({"stop_id": b, "from": x.get("stop_name", ""), "to": y.get("stop_name", "")})
        if any(x.get(f, "") != y.get(f, "") for f in ("stop_code", "wheelchair_boarding", "platform_code", "zone_id")):
            other += 1
    lab = lambda side, i: {"stop_id": i, "name": side[i].get("stop_name", "")}
    return {"old": len(old), "new": len(new), "added": [lab(new, i) for i in new if i not in back],
            "removed": [lab(old, i) for i in old if i not in pairs],
            "moved": sorted(moved, key=lambda m: -m["metres"]), "renamed": renamed, "other_field_changes": other,
            "new_ids": sum(1 for a, b in pairs.items() if a != b)}
