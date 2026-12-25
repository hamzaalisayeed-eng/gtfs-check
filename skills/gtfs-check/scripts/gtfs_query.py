"""summary, service and departures."""
from collections import Counter
from datetime import timedelta, timezone
from statistics import median

from gtfs_feed import (INTS, TIMES, Calendar, FeedError, feed_today, fmt_time, get_zone, load_frequencies, parse_date,
                       service_day_start, trips_by_day)

ROUTE_TYPES = {0: "tram", 1: "metro", 2: "rail", 3: "bus", 4: "ferry", 5: "cable tram", 6: "aerial lift",
               7: "funicular", 11: "trolleybus", 12: "monorail"}
STOP_TYPES = {"0": "stops", "1": "stations", "2": "entrances", "3": "generic nodes", "4": "boarding areas"}
MAX_DEPARTURES = 200000


def need(feed, *names):
    for n in names:
        if not feed.has(n):
            raise FeedError("%s is missing, so this cannot be worked out" % n)


def route_label(r):
    return r.get("route_short_name") or r.get("route_long_name") or r.get("route_id", "")


def routes_of(feed):
    return {r.get("route_id", ""): r for _, r in feed.unique("routes.txt", "route_id")}


def pick_routes(routes, wanted):
    """route_ids for each wanted id or short name. Raises when one matches nothing."""
    out = set()
    for w in wanted or ():
        hit = {w} if w in routes else {i for i, r in routes.items() if r.get("route_short_name", "").lower() == w.lower()}
        if not hit:
            raise FeedError("No route has the id or short name '%s'" % w)
        out |= hit
    return out


def trip_counts(feed):
    """service_id -> number of trips."""
    t = feed.table("trips.txt")
    i = t.col("service_id")
    return Counter(row[i] for _, row in t)


def usual_for_weekday(by_day, day):
    """Median trips on the same weekday, up to 26 weeks either way, counting days without service; and how many."""
    if not by_day:
        return None, 0
    first = max(min(by_day), day - timedelta(days=182))
    last = min(max(by_day), day + timedelta(days=182))
    d = first + timedelta(days=(day.weekday() - first.weekday()) % 7)
    seen = []
    while d <= last:
        if d != day:
            seen.append(by_day.get(d, 0))
        d += timedelta(days=7)
    return (median(seen), len(seen)) if seen else (None, 0)


def around(by_day, day):
    """The part of the feed near `day`: 60 days before to 300 after. Some feeds hold stray dates decades away, which
    would make an average over the whole span meaningless. A feed that lies elsewhere gives its first 360 days."""
    if not by_day:
        return {}
    lo, hi = day - timedelta(days=60), day + timedelta(days=300)
    if max(by_day) < lo or min(by_day) > hi:
        lo = min(by_day)
        hi = lo + timedelta(days=360)
    return {d: n for d, n in by_day.items() if lo <= d <= hi}


def odd_days(by_day):
    """Dates with less than half or more than twice the usual trips for that weekday. Needs 4 or more such weekdays."""
    if not by_day:
        return []
    first, last = min(by_day), max(by_day)
    groups = {}
    for i in range((last - first).days + 1):
        d = first + timedelta(days=i)
        groups.setdefault(d.weekday(), []).append(d)
    out = []
    for days in groups.values():
        if len(days) < 4:
            continue
        mid = median(by_day.get(d, 0) for d in days)
        for d in days:
            n = by_day.get(d, 0)
            if n != mid and (n < mid / 2 or n > mid * 2):
                out.append({"date": d.isoformat(), "weekday": d.strftime("%a"), "trips": n, "usual": mid})
    return sorted(out, key=lambda x: x["date"])


def summary(feed, today=None):
    need(feed, "trips.txt", "routes.txt")
    day, note = feed_today(feed, today)
    notes = [note] if note else []
    routes = routes_of(feed)
    by_agency = Counter(r.get("agency_id", "") for r in routes.values())
    agencies = [{"agency_id": a.get("agency_id", ""), "name": a.get("agency_name", ""),
                 "timezone": a.get("agency_timezone", ""), "routes": by_agency.get(a.get("agency_id", ""), 0)}
                for _, a in feed.records("agency.txt")]
    if len(agencies) == 1:
        agencies[0]["routes"] = len(routes)
    modes = Counter()
    for r in routes.values():
        n = INTS[r.get("route_type", "")]
        modes[ROUTE_TYPES.get(n, "type %s" % (r.get("route_type") or "?"))] += 1
    stops = Counter(STOP_TYPES.get(r.get("location_type") or "0", "other") for _, r in feed.records("stops.txt"))
    per = trip_counts(feed)
    cal = Calendar(feed)
    by_day = trips_by_day(cal, per)
    rows = 0
    if feed.has("stop_times.txt"):
        for _, batch in feed.table("stop_times.txt").batches():
            rows += len(batch)
    freq = load_frequencies(feed)
    if freq:
        notes.append("%d trips repeat by frequencies.txt; each counts once in the trip numbers here." % len(freq))
    info = next((r for _, r in feed.records("feed_info.txt")), {})
    span = (min(by_day), max(by_day)) if by_day else None
    near = around(by_day, day)
    week = {}
    for d, n in near.items():
        week.setdefault(d.weekday(), []).append(n)
    if by_day:
        half = median(near.values()) / 2
        full = max(d for d, n in by_day.items() if n >= half)
        if (span[1] - full).days > 30:
            notes.append("Service gets thin long before the last date: after %s no date has even half of the usual "
                         "trips." % full)
    nxt = [{"date": (day + timedelta(days=i)).isoformat(), "weekday": (day + timedelta(days=i)).strftime("%a"),
            "trips": by_day.get(day + timedelta(days=i), 0)} for i in range(14)]
    return {
        "today": day.isoformat(), "agencies": agencies,
        "counts": {"routes": len(routes), "stops.txt": dict(stops), "trips": sum(per.values()),
                   "stop_times": rows, "services": len(cal.masks), "frequency_trips": len(freq)},
        "route_types": dict(modes.most_common()),
        "service": {"first": span[0].isoformat(), "last": span[1].isoformat(),
                    "days_left": (span[1] - day).days, "days_with_service": len(by_day),
                    "calendar_files": [n for n in ("calendar.txt", "calendar_dates.txt") if feed.has(n)]} if span else None,
        "feed_info": {k: info.get(k, "") for k in ("feed_publisher_name", "feed_version", "feed_start_date",
                                                   "feed_end_date", "feed_lang")} if info else None,
        "typical_trips": {["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"][w]: median(v) for w, v in sorted(week.items())},
        "next_14_days": nxt, "unusual_days": odd_days(near),
        "typical_period": [min(near).isoformat(), max(near).isoformat()] if near else None,
        "trips_by_date": {d.isoformat(): n for d, n in by_day.items()}, "notes": notes}


def service(feed, day, wanted=None, list_trips=False):
    need(feed, "trips.txt")
    if not (feed.has("calendar.txt") or feed.has("calendar_dates.txt")):
        raise FeedError("The feed has no calendar.txt and no calendar_dates.txt, so service dates are unknown")
    cal = Calendar(feed)
    routes = routes_of(feed)
    only = pick_routes(routes, wanted)
    active = cal.active(day)
    per_route, per_service, trips, all_per = Counter(), Counter(), [], Counter()
    for _, r in feed.unique("trips.txt", "trip_id"):
        rid, sid = r.get("route_id", ""), r.get("service_id", "")
        if only and rid not in only:
            continue
        all_per[sid] += 1
        if sid in active:
            per_route[rid] += 1
            per_service[sid] += 1
            if list_trips:
                trips.append({"trip_id": r.get("trip_id", ""), "route_id": rid, "service_id": sid,
                              "headsign": r.get("trip_headsign", "")})
    bit = cal.bit(day)
    notes = []
    by_day = trips_by_day(cal, all_per)
    span = cal.span(all_per)
    if span and not span[0] <= day <= span[1]:
        notes.append("%s is outside the feed's service span (%s to %s), so this feed says nothing about it."
                     % (day, span[0], span[1]))
    info = next((r for _, r in feed.records("feed_info.txt")), {})
    a, b = parse_date(info.get("feed_start_date", "")), parse_date(info.get("feed_end_date", ""))
    if a and day < a or b and day > b:
        notes.append("%s is outside the feed_info.txt period, so its schedule is not authoritative." % day)
    usual, seen = usual_for_weekday(by_day, day)
    return {
        "date": day.isoformat(), "weekday": day.strftime("%A"), "trips": sum(per_route.values()),
        "usual_for_weekday": usual, "weekdays_compared": seen,
        "services": [{"service_id": s, "why": cal.why(s, day), "trips": per_service.get(s, 0)}
                     for s in sorted(active) if not only or per_service.get(s)],
        "removed": [{"service_id": s, "trips": all_per.get(s, 0)} for s, m in sorted(cal.removed.items())
                    if m & bit and (not only or all_per.get(s)) and _weekly(cal, s, day)],
        "routes": [{"route_id": r, "route": route_label(routes.get(r, {"route_id": r})), "trips": n}
                   for r, n in per_route.most_common()],
        "trip_list": trips if list_trips else None, "notes": notes}


def _weekly(cal, sid, day):
    w = cal.weekly.get(sid)
    return bool(w and w[1] <= day <= w[2] and w[0] >> day.weekday() & 1)


# ---------------------------------------------------------------- departures

def find_stops(feed, text):
    """(stops and platforms, other locations that were meant, how they were matched, {stop_id: record}).

    The second set holds stations and the like. No trip may call there, but some feeds have trips that do.
    """
    stops = {r.get("stop_id", ""): r for _, r in feed.unique("stops.txt", "stop_id")}
    low = text.lower()
    how, hit = "stop_id", [text] if text in stops else []
    if not hit:
        how, hit = "stop_code", [i for i, r in stops.items() if r.get("stop_code", "").lower() == low and low]
    if not hit:
        how, hit = "stop_name", [i for i, r in stops.items() if r.get("stop_name", "").lower() == low]
    if not hit:
        near = sorted((r.get("stop_name", ""), i) for i, r in stops.items() if low in r.get("stop_name", "").lower())
        if not near:
            raise FeedError("No stop has the id, code or name '%s'" % text)
        raise FeedError("No stop is called exactly '%s'. Similar: %s%s" % (
            text, "; ".join("%s (%s)" % x for x in near[:12]), " and %d more" % (len(near) - 12) if len(near) > 12 else ""))
    kids = {}
    for i, r in stops.items():
        if r.get("parent_station"):
            kids.setdefault(r["parent_station"], []).append(i)
    out, others = set(), set()
    for i in hit:
        kind = stops[i].get("location_type") or "0"
        if kind == "0":
            out.add(i)
            continue
        others.add(i)
        if kind == "1":
            out.update(k for k in kids.get(i, ()) if (stops[k].get("location_type") or "0") == "0")
        elif kind == "4" and stops[i].get("parent_station"):
            out.add(stops[i]["parent_station"])
    return out, others, how, stops


class Zones:
    """Which clock applies where. stop_times are in the zone of the agency; a stop may show another one."""

    def __init__(self, feed, stops, notes):
        self.stops, self.notes = stops, notes
        self.missing = False
        self.cache = {}
        self.agencies = {}
        self.first = ""
        for n, (_, r) in enumerate(feed.records("agency.txt")):
            name = r.get("agency_timezone", "")
            self.first = self.first if n else name
            self.agencies.setdefault(r.get("agency_id", ""), name)
        if len(set(self.agencies.values())) > 1:
            notes.append("The agencies have different time zones, which the spec forbids. The times of each route were read in the "
                         "zone of its own agency.")

    def zone(self, name, field="agency_timezone"):
        """The zone, or None with a note why not."""
        if name not in self.cache:
            zone, problem = get_zone(name)
            self.cache[name] = zone
            if problem == "no-tzdata" and not self.missing:
                self.missing = True
                self.notes.append("Python has no time zone database here, so clock changes and time zones were NOT applied. "
                                  "pip install tzdata fixes it.")
            elif problem == "invalid":
                self.notes.append("%s '%s' is not valid, so %s." % (
                    field, name, "clock changes were NOT applied" if field == "agency_timezone" else "the agency's zone was used"))
        return self.cache[name]

    def of_agency(self, route):
        """(name, zone or None) in which the times of a route are written."""
        name = self.agencies.get(route.get("agency_id", ""), self.first)
        return name, self.zone(name)

    def of_stop(self, stop_id, agency):
        """The zone to show at a stop: that of its station if it has one, else its own, else the agency's."""
        r = self.stops.get(stop_id, {})
        for _ in range(3):
            if r.get("parent_station") not in self.stops:
                break
            r = self.stops[r["parent_station"]]
        name = r.get("stop_timezone", "")
        zone = self.zone(name, "stop_timezone") if name else None
        return (name, zone) if zone else agency


def departures(feed, stop, day, wanted=None, start=None, end=None, service_day=False, everything=False):
    need(feed, "stops.txt", "trips.txt", "stop_times.txt")
    targets, others, how, stops = find_stops(feed, stop)
    here = targets | others
    routes = routes_of(feed)
    only = pick_routes(routes, wanted)
    notes = []
    zones = Zones(feed, stops, notes)
    cal = Calendar(feed)
    days = [day] if service_day else [day + timedelta(days=i) for i in range(-7, 2)]
    active = {d: cal.active(d) for d in days}
    wanted_services = set().union(*active.values())
    trips = {}
    for _, r in feed.unique("trips.txt", "trip_id"):
        if r.get("service_id", "") in wanted_services and (not only or r.get("route_id", "") in only):
            trips[r.get("trip_id", "")] = r
    freq = load_frequencies(feed)
    groups_here = {r.get("location_group_id", "") for _, r in feed.records("location_group_stops.txt") if r.get("stop_id") in here}
    groups_here.discard("")
    t, groups = feed.groups("stop_times.txt", "trip_id")
    c_stop, c_arr, c_dep, c_seq, c_pick, c_head, c_ws, c_group, c_area = t.cols(
        "stop_id", "arrival_time", "departure_time", "stop_sequence", "pickup_type", "stop_headsign",
        "start_pickup_drop_off_window", "location_group_id", "location_id")
    out, skipped = [], Counter()
    starts, called, demand, areas = {}, set(), Counter(), set()

    def running(name, zone):
        """[(date, services, UTC time of 0:00:00)] for trips whose times are in this zone."""
        if name not in starts:      # without a zone there are no clock changes: feed times are shown as they are
            starts[name] = [(d, active[d], service_day_start(d, zone or timezone.utc)) for d in days]
        return starts[name]

    for tid, lines, rows in groups:
        trip = trips.get(tid)
        if trip is None:
            continue
        if c_group >= 0 or c_area >= 0:
            today = trip.get("service_id", "") in active[day]
            for r in rows:
                if today and r[c_group] in groups_here:
                    demand["drop-off only" if r[c_pick] == "1" else ""] += 1
                elif today and r[c_area]:
                    areas.add(tid)
        if not any(r[c_stop] in here for r in rows):
            continue
        for line, r in zip(lines, rows):
            for i, f in ((c_arr, "arrival_time"), (c_dep, "departure_time")):
                if TIMES[r[i]] == -2:
                    feed.unusable("BAD_TIME", "stop_times.txt", line, "%s '%s' of trip %s" % (f, r[i], tid))
            if INTS[r[c_seq]] < 0:
                feed.unusable("BAD_NUMBER", "stop_times.txt", line, "stop_sequence '%s' of trip %s" % (r[c_seq], tid))
        rows = sorted(rows, key=lambda r: INTS[r[c_seq]])
        times = []
        for r in rows:
            a, d = TIMES[r[c_arr]], TIMES[r[c_dep]]
            times.append(d if d >= 0 else a if a >= 0 else None)
        rid, sid = trip.get("route_id", ""), trip.get("service_id", "")
        agency = zones.of_agency(routes.get(rid, {}))
        for i, r in enumerate(rows):
            if r[c_stop] not in here:
                continue
            called.add(r[c_stop])
            why = None
            if not everything and i == len(rows) - 1:
                why = "arrivals at the end of a trip"
            elif not everything and r[c_pick] == "1":
                why = "stops without boarding (pickup_type 1)"
            sec, guess = times[i], False
            if sec is None:
                if c_ws >= 0 and r[c_ws]:
                    if sid in active[day]:
                        demand["drop-off only" if r[c_pick] == "1" else ""] += 1
                    continue
                sec, guess = _between(times, i), True
                if sec is None:
                    if sid in active[day]:
                        skipped["stop times without a usable time"] += 1
                    continue
            runs = [(sec, False, None)]
            if tid in freq:
                base = times[0] if times[0] is not None else 0
                runs = []
                for a, b, h, exact in freq[tid]:
                    if (b - a) // h > MAX_DEPARTURES:
                        raise FeedError("frequencies.txt gives trip %s over %d departures" % (tid, MAX_DEPARTURES))
                    runs.extend((x + sec - base, not exact, h) for x in range(a, b, h))
            shown = zones.of_stop(r[c_stop], agency)
            written_in, shown_in = agency[1] or timezone.utc, shown[1] or timezone.utc
            for when, approx, headway in runs:
                for sday, services, zero in running(*agency):
                    if sid not in services:
                        continue
                    moment = zero + timedelta(seconds=when)
                    own = local = moment.astimezone(written_in)
                    if shown_in is not written_in:
                        local = moment.astimezone(shown_in)
                    if service_day:
                        clock = when
                    else:
                        if local.date() != day:
                            continue
                        clock = local.hour * 3600 + local.minute * 60 + local.second
                    if start is not None and clock < start or end is not None and clock >= end:
                        continue
                    if why:
                        skipped[why] += 1
                        continue
                    if len(out) >= MAX_DEPARTURES:
                        raise FeedError("More than %d departures; narrow it with --route, --from and --to" % MAX_DEPARTURES)
                    plain = when % 86400 == own.hour * 3600 + own.minute * 60 + own.second
                    out.append({
                        "local": local.replace(tzinfo=None).isoformat(sep=" "),
                        "utc_offset": local.strftime("%z") if shown[1] else None, "timezone": shown[0],
                        "feed_time": fmt_time(when) if when >= 0 else str(when), "service_date": sday.isoformat(),
                        "route_id": rid, "route": route_label(routes.get(rid, {"route_id": rid})),
                        "headsign": r[c_head] or trip.get("trip_headsign", ""), "trip_id": tid, "stop_id": r[c_stop],
                        "approximate": approx, "headway_secs": headway, "estimated": guess, "clock_shifted": not plain,
                        "by_request": r[c_pick] in ("2", "3"), "_utc": zero.timestamp() + when,
                        "_other": shown[0] != agency[0]})
    if not targets and not called and not demand:
        raise FeedError("'%s' is an entrance, node or empty station, and no trip calls there" % stop)
    out.sort(key=lambda x: (x["_utc"], x["route"], x["trip_id"]))
    other_zone = False
    for x in out:
        del x["_utc"]
        other_zone |= x.pop("_other")
    for what, n in skipped.items():
        notes.append("Left out: %d %s%s" % (n, what, "" if "usable" in what else " (--all includes them)"))
    for what, n in sorted(demand.items()):
        notes.append("On-demand service here on this date, not in the list because it has a time window and no fixed time: "
                     "%d stop times%s." % (n, " for " + what if what else ""))
    if areas:
        notes.append("%d on-demand trips on this date serve areas in locations.geojson. Whether this stop lies in one of them was "
                     "not worked out." % len(areas))
    if called & others:
        notes.append("Trips call at %s itself, which is not a stop or platform. The spec forbids that and trip planners may ignore "
                     "them." % ", ".join(sorted(called & others)))
    if other_zone:
        notes.append("'local' is the clock at the stop (stop_timezone). The feed's own times are in the time zone of the agency.")
    if any(x["estimated"] for x in out):
        notes.append("Times marked 'est' are missing in the feed and were spread evenly between the timed stops around them.")
    if any(x["clock_shifted"] for x in out):
        notes.append("The clocks change on this service day. GTFS counts from noon minus 12 hours, so 'local' is what a "
                     "clock on the wall shows and differs from the time printed in the feed.")
    span = cal.span()
    if span and not span[0] <= day <= span[1]:
        notes.append("%s is outside the feed's service span (%s to %s)." % (day, span[0], span[1]))
    home = (zones.first, zones.zone(zones.first))
    return {"date": day.isoformat(), "mode": "service day" if service_day else "calendar day",
            "timezone": zones.first, "matched_by": how,
            "stops": [{"stop_id": i, "name": stops.get(i, {}).get("stop_name", ""),
                       "platform": stops.get(i, {}).get("platform_code", ""), "timezone": zones.of_stop(i, home)[0]}
                      for i in sorted(targets | called)],
            "departures": out, "notes": notes}


def _between(times, i):
    a = next((j for j in range(i - 1, -1, -1) if times[j] is not None), None)
    b = next((j for j in range(i + 1, len(times)) if times[j] is not None), None)
    if a is None or b is None:
        return None
    return round(times[a] + (times[b] - times[a]) * (i - a) / (b - a))
