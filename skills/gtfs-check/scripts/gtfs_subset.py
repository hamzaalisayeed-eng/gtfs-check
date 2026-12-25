"""Cut a smaller, still consistent feed out of a larger one."""
import csv
import io
import itertools
import os
import tempfile
import time
import zipfile
from collections import Counter

from gtfs_feed import Calendar, FeedError, parse_date
from gtfs_query import need, pick_routes, routes_of
from gtfs_rules import ORDER
from gtfs_schema import FIELDS, references

EDITED = ("start_date", "end_date", "feed_start_date", "feed_end_date")

# files whose rows are chosen by the rules below rather than by following references
CHOSEN = {"routes.txt", "trips.txt", "stop_times.txt", "stops.txt", "calendar.txt", "calendar_dates.txt", "shapes.txt",
          "agency.txt", "feed_info.txt", "fare_rules.txt", "fare_attributes.txt", "translations.txt",
          "location_groups.txt", "notices.txt"}


def subset(feed, out_path, wanted=None, agencies=None, start=None, end=None, force=False, despite_damage=False):
    """Write the subset (or, with out_path None, only plan it). Returns a report."""
    need(feed, "routes.txt", "trips.txt", "stop_times.txt", "stops.txt")
    if not wanted and not agencies and not start and not end:
        raise FeedError("Nothing to cut: give --route, --agency, --from or --to")
    if start and end and end < start:
        raise FeedError("--to is before --from")
    if out_path:
        folder = os.path.dirname(os.path.abspath(out_path))
        if not os.path.isdir(folder):
            raise FeedError("The folder %s does not exist" % folder)
        if _on_input(out_path, feed.path):
            raise FeedError("--out must not be the input or lie inside the input folder, not even with --force")
        if os.path.isdir(out_path):
            raise FeedError("--out must be a file, not a folder")
        if os.path.exists(out_path) and not force:
            raise FeedError("%s exists; choose another name or add --force" % out_path)
    notes, dropped = [], Counter()
    routes = routes_of(feed)
    keep_routes = pick_routes(routes, wanted) if wanted else set(routes)
    agency_rows = [r for _, r in feed.records("agency.txt")]
    if agencies:
        ids = {a.get("agency_id", "") for a in agency_rows if a.get("agency_id") in agencies or a.get("agency_name") in agencies}
        if len(ids) < len(set(agencies)):
            raise FeedError("Not every --agency was found. The feed has: %s" % "; ".join(
                "%s (%s)" % (a.get("agency_id", ""), a.get("agency_name", "")) for a in agency_rows[:20]))
        keep_routes = {i for i in keep_routes if routes[i].get("agency_id", "") in ids or len(agency_rows) == 1}
    cal = Calendar(feed)
    lo = start.toordinal() - cal.base if start else None
    hi = end.toordinal() - cal.base if end else None
    window = -1
    if lo is not None:
        window &= -1 << max(0, lo)
    if hi is not None:
        window &= (1 << hi + 1) - 1 if hi >= 0 else 0
    services = {s for s, m in cal.masks.items() if m & window} if start or end else None

    trips, shapes, groups_used = {}, set(), set()
    for _, r in feed.unique("trips.txt", "trip_id"):
        if r.get("route_id") in keep_routes and (services is None or r.get("service_id") in services):
            trips[r.get("trip_id", "")] = r.get("service_id", "")
            shapes.add(r.get("shape_id", ""))
    if not trips:
        span = cal.span() if start or end else None
        raise FeedError("No trip is left with these limits, so nothing was written%s" % (
            ". The feed has service from %s to %s" % span if span else ""))
    if start or end:
        used_routes = {r.get("route_id") for _, r in feed.records("trips.txt") if r.get("trip_id") in trips}
        idle = len(keep_routes - used_routes)
        if idle:
            notes.append("%d routes have no trips in this period and were left out." % idle)
        keep_routes &= used_routes
    t = feed.table("stop_times.txt")
    c_trip, c_stop, c_group = t.cols("trip_id", "stop_id", "location_group_id")
    stops = set()
    for _, row in t:
        if row[c_trip] in trips:
            stops.add(row[c_stop])
            groups_used.add(row[c_group])
    groups_used.discard("")
    for _, r in feed.records("location_group_stops.txt"):
        if r.get("location_group_id") in groups_used:
            stops.add(r.get("stop_id", ""))
    stops = _family(feed, stops)
    keep_services = set(trips.values())
    for name, field in (("timeframes.txt", "service_id"), ("booking_rules.txt", "prior_notice_service_id")):
        for _, r in feed.records(name):
            if r.get(field) and (services is None or r[field] in services):
                keep_services.add(r[field])
    keep_agencies = {routes[i].get("agency_id", "") for i in keep_routes}

    kept = {}                   # (file, field) -> ids left, filled as files are written
    counts = {}
    fares = _fares(feed, keep_routes, stops)

    segments = {r.get("trip_segment_id", "") for _, r in feed.records("trip_segments.txt") if r.get("trip_id") in trips}
    notices = {r.get("notice_id", "") for _, r in feed.records("notice_assignments.txt")
               if r.get("record_id") in {"routes": keep_routes, "trips": trips, "trip_segments": segments}.get(
                   r.get("table_name"), ())}

    def choose(name, r):
        if name == "routes.txt":
            return r.get("route_id") in keep_routes
        if name in ("trips.txt", "stop_times.txt"):
            return r.get("trip_id") in trips
        if name == "stops.txt":
            return r.get("stop_id") in stops
        if name == "shapes.txt":
            return r.get("shape_id") in shapes
        if name == "agency.txt":
            return len(agency_rows) == 1 or r.get("agency_id", "") in keep_agencies or "" in keep_agencies
        if name == "location_groups.txt":
            return r.get("location_group_id") in groups_used
        if name == "notices.txt":
            return r.get("notice_id") in notices
        if name == "fare_attributes.txt":
            return r.get("fare_id") in fares[0]
        if name == "fare_rules.txt":
            return tuple(r.get(f, "") for f in _FARE_KEY) in fares[1]
        if name in ("calendar.txt", "calendar_dates.txt"):
            return r.get("service_id") in keep_services
        return True

    def edit(name, r):
        """Clip dates to the period. Returns None to drop the row."""
        if name == "calendar.txt" and (start or end):
            a, b = parse_date(r.get("start_date", "")), parse_date(r.get("end_date", ""))
            if not a or not b:
                return None     # such a service has no dates of its own; the reader has reported it
            a, b = max(a, start or a), min(b, end or b)
            if b < a:
                return None     # the service lives on through its added dates
            r["start_date"], r["end_date"] = a.strftime("%Y%m%d"), b.strftime("%Y%m%d")
        elif name == "calendar_dates.txt" and (start or end):
            d = parse_date(r.get("date", ""))
            if d and (start and d < start or end and d > end):
                return None
        elif name == "feed_info.txt" and (start or end):
            a, b = parse_date(r.get("feed_start_date", "")), parse_date(r.get("feed_end_date", ""))
            if a and end and end < a or b and start and start > b:
                notes.append("The period asked for lies outside the one that feed_info.txt gives (%s to %s), so the publisher does not "
                             "vouch for this schedule. The new feed_info.txt has no dates." % (a or "open", b or "open"))
                r.update({f: "" for f in ("feed_start_date", "feed_end_date") if f in r})
                return r
            if a and start:
                r["feed_start_date"] = max(a, start).strftime("%Y%m%d")
            if b and end:
                r["feed_end_date"] = min(b, end).strftime("%Y%m%d")
            if a and start and start < a or b and end and end > b:
                notes.append("feed_info.txt only covers %s to %s, which is less than the period asked for." % (a or "open", b or "open"))
        return r

    def rows_for(name):
        """(header, iterator of value lists) for one file."""
        t = feed.table(name)
        refs = references(name) if name not in CHOSEN else []
        header = t.header
        idx = t.index
        fast = name in ("stop_times.txt", "shapes.txt")
        pick = trips if name == "stop_times.txt" else shapes
        key = t.col("trip_id" if name == "stop_times.txt" else "shape_id")
        remember = [(f, idx[f], kept.setdefault((name, f), set())) for f, _, _ in FIELDS.get(name, ())
                    if f in idx and (f.endswith("_id")) and not fast]

        def gen():
            for _, row in t:
                if fast:
                    if row[key] in pick:
                        yield row[:-1]
                    else:
                        dropped[name] += 1
                    continue
                r = t.named(row)
                ok = choose(name, r)
                if ok:
                    for f, targets in refs:
                        v = r.get(f, "")
                        if v and not any(v in kept.get(x, ()) for x in targets) and targets[0][0] != "locations.geojson":
                            ok = False
                            break
                if ok and name in ("translations.txt", "notice_assignments.txt"):
                    ok = _record_kept(r, kept, trips, shapes)
                r = edit(name, r) if ok else None
                if r is None:
                    dropped[name] += 1
                    continue
                for _, i, box in remember:
                    box.add(row[i])
                values = row[:-1]
                for f in EDITED:
                    if f in idx:
                        values[idx[f]] = r[f]
                yield values
        return header, gen()

    order = [n for n in ORDER if feed.has(n)]
    other = [n for n in feed.files if n not in FIELDS and not n.startswith(".")]
    required = {"agency.txt", "routes.txt", "trips.txt", "stop_times.txt", "stops.txt"}
    tmp = zf = written = None
    damage = []
    gone = []
    try:
        if out_path:
            fd, tmp = tempfile.mkstemp(prefix=".gtfs-check-", suffix=".tmp", dir=folder)
            os.close(fd)
            zf = zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED)
        for name in order:
            header, rows = rows_for(name)
            first = next(rows, None)
            if first is None and name not in required:
                counts[name] = 0
                if dropped[name]:
                    gone.append(name)
                continue
            rows = itertools.chain([first] if first is not None else [], rows)
            if zf:
                with zf.open(_entry(name), "w", force_zip64=True) as fh:
                    text = io.TextIOWrapper(fh, encoding="utf-8", newline="")
                    w = csv.writer(text, lineterminator="\r\n")
                    w.writerow(header)
                    counts[name] = _write(w, rows)
                    text.flush()
                    text.detach()
            else:
                counts[name] = sum(1 for _ in rows)
        if zf:
            for name in other:
                with feed.open_binary(name) as src, zf.open(_entry(name), "w", force_zip64=True) as dst:
                    for block in iter(lambda: src.read(1 << 20), b""):
                        dst.write(block)
            zf.close()
        # everything has been read by now, so nothing damaged can go unnoticed
        damage = [x for x in feed.trouble() if x["affects_answer"]]
        if zf and damage and not despite_damage:
            raise FeedError("Nothing was written, because rows of the input may be lost or misread. Repair it, or add "
                            "--despite-damage to cut it anyway")
        if zf:
            _replace(tmp, out_path)
            tmp, written = None, out_path
    except OSError as e:
        if not out_path:
            raise
        raise FeedError("Cannot write %s (%s). %s" % (out_path, e.strerror or e, "Is it open in another program?"
                                                      if isinstance(e, PermissionError) else "Nothing was changed there"))
    finally:
        if tmp:
            if zf:
                try:
                    zf.close()
                except (OSError, ValueError):
                    pass
            try:
                os.unlink(tmp)
            except OSError:
                pass
    if damage and not out_path:
        notes.append("With --out this would be refused because of the damage in the input, unless you add --despite-damage.")
    if start or end:
        span = cal.span(keep_services)
        short = [t for t in ("starts on %s" % span[0] if start and span[0] > start else "",
                             "ends on %s" % span[1] if end and span[1] < end else "") if t] if span else []
        if short:
            notes.append("The service of the trips kept %s, so it does not fill the period asked for." % " and ".join(short))
    if gone:
        notes.append("No rows left, so left out: " + ", ".join(gone))
    unknown = [n for n in other if n != "locations.geojson"]
    if unknown:
        notes.append("Not in the spec, so copied unchanged; they may name removed ids: " + ", ".join(unknown))
    return {"written": written, "routes": sorted(keep_routes), "trips": len(trips), "kept": counts,
            "dropped": {k: v for k, v in sorted(dropped.items()) if v}, "copied_unchanged": other, "notes": notes}


def _on_input(out_path, source):
    """True for the input itself and for any place inside an input folder, through links and other spellings too."""
    p = os.path.realpath(out_path)
    while True:
        try:
            if os.path.samefile(p, source):
                return True
        except OSError:             # does not exist yet
            pass
        up = os.path.dirname(p)
        if up == p:
            return False
        p = up


def _replace(tmp, target):
    for wait in (0.1, 0.3, 0.6):    # a virus scanner may hold a new file for a moment
        try:
            return os.replace(tmp, target)
        except PermissionError:
            time.sleep(wait)
    os.replace(tmp, target)


def _entry(name):
    info = zipfile.ZipInfo(name, (2020, 1, 1, 0, 0, 0))     # fixed date: the same input gives the same bytes
    info.compress_type = zipfile.ZIP_DEFLATED
    info.external_attr = 0o644 << 16
    return info


def _write(writer, rows):
    n = 0
    for row in rows:
        writer.writerow(row)
        n += 1
    return n


def _family(feed, used):
    """The used stops plus their stations, the stations' entrances and nodes, and boarding areas.

    A station that has pathways keeps all of its locations, so that the pathway graph stays whole.
    """
    parent, kind = {}, {}
    for _, r in feed.records("stops.txt"):
        parent[r.get("stop_id", "")] = r.get("parent_station", "")
        kind[r.get("stop_id", "")] = r.get("location_type") or "0"

    def top(s):
        for _ in range(3):
            if not parent.get(s) or parent[s] not in parent:
                break
            s = parent[s]
        return s
    keep = set()
    for s in used:
        for _ in range(4):
            if s in parent and s not in keep:
                keep.add(s)
                s = parent[s]
    mapped = {top(r.get(f, "")) for _, r in feed.records("pathways.txt") for f in ("from_stop_id", "to_stop_id")}
    for s in parent:
        station = top(s)
        if station in keep and s not in keep:
            if station in mapped or kind[s] in ("2", "3") or kind[s] == "4" and parent[s] in keep:
                keep.add(s)
    return keep


_FARE_KEY = ("fare_id", "route_id", "origin_id", "destination_id", "contains_id")


def _fares(feed, routes, stops):
    """(fare_ids to keep, fare rules to keep).

    A fare without rules applies everywhere, so a fare whose rules all go must go too. contains_id rows act as
    a set: if one zone is gone, no remaining trip can match the set, so the whole set goes.
    """
    if not feed.has("fare_attributes.txt"):
        return set(), set()
    zones = {r.get("zone_id", "") for _, r in feed.records("stops.txt") if r.get("stop_id") in stops}
    agencies = {r.get("agency_id", "") for _, r in feed.records("routes.txt") if r.get("route_id") in routes}
    fares = {r.get("fare_id", "") for _, r in feed.records("fare_attributes.txt")
             if not r.get("agency_id") or r["agency_id"] in agencies or "" in agencies}
    sets, had = {}, set()
    for _, r in feed.records("fare_rules.txt"):
        k = tuple(r.get(f, "") for f in _FARE_KEY)
        had.add(k[0])
        sets.setdefault(k[:4], []).append(k)
    rules = set()
    for (fare, route, a, b), rows in sets.items():
        if fare in fares and (not route or route in routes) and all(not z or z in zones for z in [a, b] + [k[4] for k in rows]):
            rules.update(rows)
    left = {k[0] for k in rules}
    return {f for f in fares if f in left or f not in had}, rules


_RECORDS = {"agency": "agency_id", "stops": "stop_id", "routes": "route_id", "trips": "trip_id", "levels": "level_id",
            "pathways": "pathway_id", "attributions": "attribution_id", "notices": "notice_id",
            "trip_segments": "trip_segment_id", "calendar": "service_id", "calendar_dates": "service_id",
            "fare_attributes": "fare_id", "fare_rules": "fare_id"}


def _record_kept(r, kept, trips, shapes):
    table, rid = r.get("table_name", ""), r.get("record_id", "")
    if not rid:
        return True
    if table in ("stop_times", "frequencies"):
        return rid in trips
    if table == "shapes":
        return rid in shapes
    if table in _RECORDS:
        return rid in kept.get((table + ".txt", _RECORDS[table]), ())
    return True
