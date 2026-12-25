"""The checks behind `gtfs_check.py check`."""
import json
import math
import re
from collections import Counter
from datetime import timedelta

from gtfs_feed import (CORE, INTS, TIMES, Calendar, FeedError, bits, feed_today, fmt_time, get_zone, number,
                       parse_date, trips_by_day)
from gtfs_schema import CURRENCIES, FIELDS, PRIMARY_KEY, REFERENCED, references

E, W, I = "error", "warning", "info"
SEVERITIES = (E, W, I)

# code: (severity, what it is and why it matters, fix)
CODES = {
    # container and text
    "SUBFOLDER": (E, "The files sit in a folder inside the zip. The spec wants them at the root, and many importers find nothing.", "Zip the files themselves, not the folder that holds them."),
    "DUPLICATE_ENTRY": (E, "The zip holds two entries with the same name, and readers differ on which one they use.", "Rebuild the zip."),
    "UNREADABLE_FILE": (E, "The file could not be read to the end, so checks that need it did not run or saw only part of it.", "Fix the named line or re-export the file, then check again."),
    "MISSING_FILE": (E, "A required file is absent.", "Add the file. Names are case-sensitive."),
    "MISSING_RECOMMENDED_FILE": (I, "The spec recommends this file.", "Add it if you can."),
    "EMPTY_FILE": (E, "A required file has no data rows.", "Export it again."),
    "UNKNOWN_FILE": (I, "Not a file in the GTFS Schedule reference. Consumers ignore it.", "Fine if it is a known extension. Otherwise check the spelling."),
    "NOT_UTF8": (E, "The file has bytes that are not valid UTF-8, so names show as garbage or the import fails.", "Export as UTF-8. This run read those lines as Windows-1252."),
    "BOM": (I, "The file starts with a byte-order mark. That is allowed, but simple parsers then miss the first column.", "Export as UTF-8 without BOM if a consumer reports a missing first column."),
    "MOJIBAKE": (W, "Text looks as if UTF-8 was decoded with the wrong encoding and saved again (for example 'Ã©' for 'é').", "Fix the encoding step in the export. The damage is in the data, not the display."),
    "WHITESPACE": (W, "Values or headers have leading or trailing spaces. Many consumers keep them, so ids stop matching.", "Trim the values. This run compared trimmed values."),
    "LINE_ENDING": (E, "Lines must end in LF or CRLF, without stray carriage returns.", "Export with normal line endings."),
    "NUL_BYTE": (E, "The file contains NUL bytes.", "Export it again; the data may be damaged."),
    "NEWLINE_IN_VALUE": (E, "A quoted value runs over several lines. Often an unclosed quote has swallowed the rows after it.", "Close the quote, or remove the line break from the value."),
    "ROW_LENGTH": (E, "The row has more or fewer values than the header, often from an unquoted comma, so values may be in the wrong column.", "Quote values that contain commas."),
    "EMPTY_ROW": (I, "Blank lines in the file.", "Remove them."),
    # columns and values
    "MISSING_COLUMN": (E, "A required column is absent.", "Add the column. Names are case-sensitive."),
    "DUPLICATE_COLUMN": (E, "Two columns have the same name; only the first was used here.", "Remove or rename one."),
    "UNKNOWN_COLUMN": (I, "Not a field in the GTFS Schedule reference. Consumers ignore it.", "Fine if it is a known extension. Otherwise check the spelling."),
    "MISSING_VALUE": (E, "A required value is empty.", "Fill it in."),
    "MISSING_CONDITIONAL": (E, "A value is required here because of another field or file.", "Fill it in; the detail says which condition applies."),
    "FORBIDDEN_VALUE": (E, "This field must be empty here because of another field or file.", "Clear it, or fix the field that forbids it."),
    "BAD_ENUM": (E, "The value is not one of the options the spec lists.", "Use a listed option."),
    "EXTENDED_ROUTE_TYPE": (I, "A code from the extended route types (100 to 1702). It is widely used but is not in the core spec.", "Keep it if your consumers support it. Otherwise use 0-7, 11 or 12."),
    "BAD_DATE": (E, "Not a real date in YYYYMMDD form.", "Correct it. Rows with bad dates were left out of the service calculations."),
    "BAD_TIME": (E, "Not a time in H:MM:SS or HH:MM:SS form. After midnight, use hours of 24 and above.", "Correct it."),
    "BAD_NUMBER": (E, "Not a valid number for this field, or out of range.", "Correct it."),
    "BAD_COORDINATE": (E, "Latitude or longitude is not a number in range.", "Correct it. A decimal comma is a common cause."),
    "NEAR_ZERO_COORDINATE": (E, "The location is within about 100 m of latitude 0, longitude 0, which almost always means missing data.", "Enter the real coordinates."),
    "BAD_COLOR": (E, "Not a six-digit hex colour. The leading # must be left out.", "Write it like FFD700."),
    "BAD_URL": (E, "Not a full http:// or https:// address.", "Write the full address."),
    "BAD_EMAIL": (E, "Not an email address.", "Correct it."),
    "BAD_LANGUAGE": (E, "Not a BCP 47 language code such as en or fr-CA.", "Correct it."),
    "BAD_TIMEZONE": (E, "Not an IANA time zone name.", "Use a name like America/Toronto."),
    "BAD_CURRENCY": (E, "Not an active ISO 4217 currency code (list of December 2026).", "Use a code like EUR."),
    # keys and references
    "DUPLICATE_KEY": (E, "Two rows have the same primary key. Consumers keep one of them or reject the file.", "Remove or renumber one."),
    "DUPLICATE_ROW": (W, "The same row appears twice.", "Remove the copy."),
    "BROKEN_REFERENCE": (E, "The id does not exist in the file it refers to.", "Add the missing record or correct the id."),
    # agencies, stops, routes
    "AGENCY_TIMEZONE_DIFFERS": (E, "All agencies in a feed must share one time zone, because it defines every stop time.", "Use one zone, or publish separate feeds."),
    "STOP_NO_NAME": (E, "stop_name is required for stops, stations and entrances.", "Add the name."),
    "STOP_NO_LOCATION": (E, "Coordinates are required for stops, stations and entrances.", "Add stop_lat and stop_lon."),
    "PARENT_TYPE": (E, "parent_station points at the wrong kind of location. Platforms, entrances and nodes need a station (1), boarding areas need a platform (0).", "Correct location_type or parent_station."),
    "PARENT_REQUIRED": (E, "Entrances, generic nodes and boarding areas must have a parent_station.", "Add it."),
    "STATION_HAS_PARENT": (E, "A station (location_type 1) must not have a parent_station.", "Clear it, or correct location_type."),
    "PARENT_FAR": (W, "The location is more than 1 km from its parent.", "Check the coordinates of both and the parent id."),
    "STOP_UNUSED": (W, "No trip serves this stop. Riders can find it but nothing leaves from it.", "Remove it, or find out why its trips are missing."),
    "STATION_EMPTY": (I, "The station has no platforms in stops.txt.", "Remove it or link its platforms."),
    "STOP_NOT_BOARDABLE": (E, "stop_times.txt refers to a station, entrance, node or boarding area. Trips may only call at stops or platforms (location_type 0).", "Point to the platform."),
    "ROUTE_NO_NAME": (E, "Both route_short_name and route_long_name are empty.", "Fill in at least one."),
    "ROUTE_UNUSED": (W, "The route has no trips.", "Remove it, or find out why its trips are missing."),
    "SHAPE_REQUIRED": (E, "The trip allows continuous pickup or drop-off, so it needs a shape.", "Add shape_id, or remove the continuous pickup values."),
    "SHAPE_UNUSED": (I, "No trip uses this shape.", "Remove it, or add the shape_id to its trips."),
    # service dates
    "NO_CALENDAR": (E, "Neither calendar.txt nor calendar_dates.txt is present, so no trip runs on any date.", "Add one of them."),
    "DATE_RANGE_REVERSED": (E, "The end date is before the start date.", "Swap or correct them."),
    "SERVICE_NEVER_RUNS": (W, "The service is not active on any date once calendar.txt and calendar_dates.txt are combined, so its trips never run.", "Check the weekday flags, the date range and the exceptions."),
    "SERVICE_UNUSED": (I, "No trip uses this service_id.", "Remove it, or find out why its trips are missing."),
    "SERVICE_PAST": (I, "The last date of this service is in the past.", "The spec recommends removing old services."),
    "NO_SERVICE": (E, "No trip runs on any date.", "Check calendars and service_id values."),
    "FEED_EXPIRED": (E, "The last service date has passed, so trip planners show nothing. (A feed kept as a record is fine.)", "Publish a current feed. For a past feed, pass --today with a date it covers."),
    "FEED_END_DATE_PAST": (W, "feed_end_date in feed_info.txt has passed although trips still run after it. Consumers may treat the whole feed as expired.", "Update feed_end_date with every export."),
    "FEED_EXPIRES_SOON": (W, "The feed runs out within the --expiry-days limit (7 by default; the spec says at least 7 days, ideally 30).", "Publish the next feed before then."),
    "FEED_NOT_STARTED": (W, "The first service date is in the future. If this feed replaces the current one now, riders see no service until then.", "Publish a feed that also covers current service."),
    "SERVICE_GAP": (W, "No trip runs for 7 or more days in a row, between dates that do have service.", "Confirm that this is a real closure and not a missing calendar period."),
    "SERVICE_FAR_FUTURE": (I, "Service runs more than two years ahead, which is often a typing error in a year.", "Check the end dates."),
    "FEED_DATES_MISMATCH": (I, "Some service lies outside the feed_info.txt period, which marks it as not authoritative.", "Correct feed_start_date and feed_end_date if that is not intended."),
    # trips and stop times
    "TRIP_NO_STOPS": (W, "The trip has no rows in stop_times.txt.", "Remove it, or export its stop times."),
    "TRIP_ONE_STOP": (W, "The trip has only one stop, so nobody can travel on it.", "Complete it or remove it."),
    "TRIP_END_NO_TIME": (E, "The first and last stops of a trip need an arrival_time.", "Fill it in."),
    "TIMEPOINT_NO_TIME": (E, "timepoint=1 says the time is exact, but arrival_time or departure_time is empty.", "Add the time or set timepoint=0."),
    "ONE_TIME_ONLY": (W, "Only one of arrival_time and departure_time is given.", "Use the same value for both if the vehicle does not wait."),
    "TIME_BACKWARDS": (E, "Times go back along the trip. Often a trip past midnight restarts at 00:00 instead of 24:00.", "Continue past midnight with hours of 24 and above, or correct stop_sequence."),
    "DEPARTS_BEFORE_ARRIVAL": (E, "departure_time is earlier than arrival_time at the same stop.", "Correct one of them."),
    "DISTANCE_BACKWARDS": (E, "shape_dist_traveled goes down along the trip or shape.", "Correct the distances or the sequence."),
    "FAST_TRAVEL": (W, "The straight-line speed between stops is not plausible for this route type.", "Look at the stops named most often first: usually one has wrong coordinates. Otherwise check the times."),
    "FLEX_CONFLICT": (E, "On-demand fields are combined in a way that the spec forbids.", "See the detail."),
    "BLOCK_OVERLAP": (W, "Two trips in the same block, active on the same date, overlap in time. One vehicle cannot run both.", "Correct block_id or the times."),
    "DUPLICATE_TRIP": (I, "Another trip has the same route, service, stops and times, so riders may see the departure twice.", "Remove one unless two vehicles really run."),
    "FREQUENCY_WINDOW": (E, "end_time is not after start_time, so the headway never applies.", "Correct the window."),
    "FREQUENCY_OVERLAP": (E, "Headway windows of one trip overlap.", "Let each window start when the previous one ends."),
    # other files
    "TRANSFER_STOP_TYPE": (E, "Transfers must be between stops or stations. In-seat types 4 and 5 need stops.", "Use another stop_id."),
    "TRANSFER_TRIP_ROUTE": (E, "The trip in the transfer does not belong to the route given beside it.", "Correct one of them."),
    "PATHWAY_ENDPOINT": (E, "A pathway cannot start or end at a station, or at a stop with stop_access=1.", "Use a platform, entrance, node or boarding area."),
    "PATHWAY_EXIT_GATE": (E, "Exit gates (pathway_mode 7) must not be bidirectional.", "Set is_bidirectional=0."),
    "ATTRIBUTION_ROLE": (W, "The organisation has no role: is_producer, is_operator and is_authority are all empty or 0.", "Set at least one to 1."),
}

NOT_COVERED = [
    "distance of stops from their shape, and stop order along it",
    "whether pathways connect every platform to an entrance",
    "on-demand (flex) window overlaps and GeoJSON geometry",
    "fare amounts, currency decimals and whether fare rules make sense together",
    "whether web addresses respond",
    "style advice such as capitals, abbreviations and colour contrast",
]

REQUIRED_NOW = ("agency.txt", "routes.txt", "trips.txt", "stop_times.txt")
ORDER = ["agency.txt", "levels.txt", "networks.txt", "areas.txt", "routes.txt", "stops.txt", "route_networks.txt",
         "stop_areas.txt", "calendar.txt", "calendar_dates.txt", "rider_categories.txt", "fare_media.txt",
         "fare_products.txt", "timeframes.txt", "fare_leg_rules.txt", "fare_leg_join_rules.txt",
         "fare_transfer_rules.txt", "fare_attributes.txt", "fare_rules.txt", "booking_rules.txt",
         "location_groups.txt", "location_group_stops.txt", "shapes.txt", "trips.txt", "stop_times.txt",
         "frequencies.txt", "transfers.txt", "pathways.txt", "notices.txt", "trip_segments.txt",
         "notice_assignments.txt", "feed_info.txt", "attributions.txt", "translations.txt", "licenses.txt"]

# km/h. The same limits as the MobilityData validator, extended types mapped to the nearest basic one.
SPEED = {0: 100, 1: 150, 2: 500, 3: 150, 4: 80, 5: 30, 6: 50, 7: 50, 11: 150, 12: 150}
SPEED_EXTENDED = {1: 500, 2: 150, 4: 150, 7: 150, 8: 150, 9: 100, 10: 80, 12: 80, 13: 50, 14: 50, 15: 150}


def speed_limit(route_type):
    if route_type in SPEED:
        return SPEED[route_type]
    if route_type // 100 == 11:         # air
        return 1300
    return SPEED_EXTENDED.get(route_type // 100, 200)


def km_between(a, b):
    """Great-circle distance of two (lat, lon) in degrees."""
    la1, lo1, la2, lo2 = map(math.radians, (a[0], a[1], b[0], b[1]))
    h = math.sin((la2 - la1) / 2) ** 2 + math.cos(la1) * math.cos(la2) * math.sin((lo2 - lo1) / 2) ** 2
    return 12742.0 * math.asin(math.sqrt(min(1.0, h)))


def looks_double_encoded(text):
    """True for UTF-8 that was read as Windows-1252 and saved again."""
    if text.isascii():
        return False
    if "\ufffd" in text:
        return True
    try:
        return text.encode("cp1252").decode("utf-8") != text
    except UnicodeError:
        return False


class Findings:
    def __init__(self, samples=5):
        self.samples = samples
        self.items = {}

    def add(self, code, file, line=None, field=None, value=None, detail=None, count=1, severity=None):
        key = (code, file, field)
        f = self.items.get(key)
        if f is None:
            sev, why, fix = CODES[code]
            f = self.items[key] = {"code": code, "severity": severity or sev, "file": file, "field": field,
                                   "count": 0, "why": why, "fix": fix, "samples": []}
        f["count"] += count
        if len(f["samples"]) < self.samples:
            s = {"line": line, "value": value, "detail": detail}
            f["samples"].append({k: v for k, v in s.items() if v is not None})

    def sorted(self):
        rank = {s: i for i, s in enumerate(SEVERITIES)}
        return sorted(self.items.values(), key=lambda f: (rank[f["severity"]], f["code"], f["file"], f["field"] or ""))


def _uint(v):
    return INTS[v] >= 0


def _num(lo=None):
    def ok(v):
        n = number(v)
        return n is not None and (lo is None or n >= lo)
    return ok


def _tz_ok(v):
    return get_zone(v)[1] != "invalid"


SIMPLE = {
    "date": ("BAD_DATE", lambda v: parse_date(v) is not None),
    "time": ("BAD_TIME", lambda v: TIMES[v] >= 0),
    "uint": ("BAD_NUMBER", _uint),
    "pint": ("BAD_NUMBER", lambda v: INTS[v] > 0),
    "int": ("BAD_NUMBER", lambda v: re.match(r"-?\d{1,18}\Z", v, re.ASCII) is not None),
    "float": ("BAD_NUMBER", _num()),
    "pfloat": ("BAD_NUMBER", lambda v: (number(v) or 0) > 0),
    "ufloat": ("BAD_NUMBER", _num(0)),
    "color": ("BAD_COLOR", lambda v: re.match(r"[0-9A-Fa-f]{6}\Z", v) is not None),
    "url": ("BAD_URL", lambda v: re.match(r"https?://[^\s/?#]+\S*\Z", v, re.I) is not None),
    "email": ("BAD_EMAIL", lambda v: re.match(r"[^@\s]+@[^@\s]+\.[^@\s]+\Z", v) is not None),
    "lang": ("BAD_LANGUAGE", lambda v: re.match(r"([A-Za-z]{2,8}|[xXiI])(-[A-Za-z0-9]{1,8})*\Z", v) is not None),
    "cur": ("BAD_CURRENCY", lambda v: v in CURRENCIES),
    "tz": ("BAD_TIMEZONE", _tz_ok),
}


def _coord(limit):
    def ok(v):
        try:
            return -limit <= float(v) <= limit and "_" not in v
        except ValueError:
            return False
    return ok


def _all_within(values, limit):
    """The usual case, tested in one go: every value is a number between -limit and limit."""
    try:
        return all([-limit <= x <= limit for x in map(float, values)]) and "_" not in "".join(values)
    except ValueError:
        return False


class Checker:
    def __init__(self, feed, today=None, expiry_days=7, samples=5):
        self.feed = feed
        self.f = Findings(samples)
        self.expiry_days = expiry_days
        self.skipped = []           # what could not be checked, in words
        self.notes = []
        self.ids = {}               # (file, field) -> set of values
        self.bad = set()            # unreadable files
        self.rows = {}
        self.today_text = today
        self.agencies = {}
        self.stops = {}             # stop_id -> (type, parent, point or None, line, stop_access)
        self.routes = {}            # route_id -> (route_type or None, continuous, line)
        self.trips = {}             # trip_id -> (route_id, service_id, block_id, has shape)
        self.used_stops = set()
        self.used_shapes = set()
        self.cal = None
        self.freq = {}
        self.sequences = {}         # trip_id -> set of stop_sequence, for the trips that other files name with one
        self.window_routes = set()  # routes with a trip that has a pickup/drop-off window
        self.period = (None, None)

    def add(self, *a, **k):
        self.f.add(*a, **k)

    def skip(self, text):
        if text not in self.skipped:
            self.skipped.append(text)

    # -- driver --------------------------------------------------------

    def run(self):
        self.container()
        self.geojson()
        for name in ORDER:
            if not self.feed.has(name):
                continue
            try:
                if name == "stop_times.txt":
                    self.stop_times()
                elif name == "shapes.txt":
                    self.shapes()
                else:
                    self.table(name)
            except FeedError as e:
                self.bad.add(name)
                self.add("UNREADABLE_FILE", name, detail=str(e))
                self.skip("%s after the point where it became unreadable, and references to it" % name)
            self.text_issues(name)
            after = getattr(self, "after_" + name.split(".")[0], None)
            if after:
                after()
        self.service()
        self.unused()
        return self.result()

    def result(self):
        items = self.f.sorted()
        counts = {s: sum(1 for x in items if x["severity"] == s) for s in SEVERITIES}
        return {"today": self.today.isoformat(), "findings": items, "counts": counts,
                "complete": not self.skipped, "not_checked": self.skipped,
                "outside_scope": NOT_COVERED, "notes": self.notes, "rows": self.rows}

    def container(self):
        feed = self.feed
        try:
            self.today, note = feed_today(feed, self.today_text)
        except FeedError:
            if self.today_text:
                raise
            from datetime import date
            self.today, note = date.today(), "Today was taken from this computer's clock."
        if note:
            self.notes.append(note)
        for code, detail in feed.problems:
            self.add(code, detail)
        lower = {n.lower(): n for n in feed.files}

        def missing(name, why=None):
            hint = lower.get(name)
            self.add("MISSING_FILE", name, detail="found '%s', which differs in case" % hint if hint else why)
        for name in REQUIRED_NOW:
            if not feed.has(name):
                missing(name)
        if not feed.has("stops.txt") and not feed.has("locations.geojson"):
            missing("stops.txt")
        if not feed.has("calendar.txt") and not feed.has("calendar_dates.txt"):
            self.add("NO_CALENDAR", "calendar.txt")
        if feed.has("translations.txt") and not feed.has("feed_info.txt"):
            missing("feed_info.txt", "required because translations.txt is present")
        elif not feed.has("feed_info.txt"):
            self.add("MISSING_RECOMMENDED_FILE", "feed_info.txt")
        if feed.has("notices.txt") and not feed.has("notice_assignments.txt"):
            missing("notice_assignments.txt", "required because notices.txt is present")
        for name in feed.files:
            if name not in FIELDS and name != "locations.geojson" and not name.startswith("."):
                if name.lower() not in FIELDS or name.lower() in feed.files:
                    self.add("UNKNOWN_FILE", name)
                elif name.lower() not in REQUIRED_NOW + ("stops.txt",):
                    self.add("UNKNOWN_FILE", name, detail="the name must be lower case to be read")

    def geojson(self):
        name = "locations.geojson"
        if not self.feed.has(name):
            return
        ids = self.ids[(name, "geojson")] = set()
        try:
            if self.feed.sizes[name] > 200 * 1024 ** 2:
                raise ValueError("over 200 MB")
            with self.feed.open_binary(name) as fh:
                data = json.loads(fh.read().decode("utf-8-sig"))
            for feat in data["features"]:
                fid = feat.get("id")
                if fid is None or fid == "":
                    self.add("MISSING_VALUE", name, field="id")
                    continue
                if str(fid) in ids:
                    self.add("DUPLICATE_KEY", name, field="id", value=str(fid))
                ids.add(str(fid))
        except (ValueError, KeyError, TypeError, AttributeError, RecursionError, FeedError, OSError) as e:
            self.bad.add(name)
            self.add("UNREADABLE_FILE", name, detail="not a usable GeoJSON FeatureCollection (%s)" % str(e)[:120])
            self.skip("references to locations.geojson")

    # -- generic table -------------------------------------------------

    def header(self, name, t):
        known = {n for n, _, _ in FIELDS[name]}
        lower = {h.lower(): h for h in t.header}
        seen = set()
        for raw, h in zip(t.raw_header, t.header):
            if raw != h:
                self.add("WHITESPACE", name, 1, value=raw[:60], detail="column name")
            if h not in seen and h not in known:       # a repeated one is among the reader's own findings
                self.add("UNKNOWN_COLUMN", name, 1, value=h or "(empty name)")
            seen.add(h)
        for n, mark, _ in FIELDS[name]:
            if mark and n not in t.index:
                hint = lower.get(n)
                self.add("MISSING_COLUMN", name, 1, field=n,
                         detail="found '%s', which differs in case" % hint if hint else None)
        if t.bom:
            self.add("BOM", name, 1)

    def text_issues(self, name):
        for code, (count, samples) in self.feed.issues.get(name, {}).items():
            for i, (line, detail) in enumerate(samples):
                self.add(code, name, line, detail=detail, count=count - len(samples) + 1 if i == 0 else 1)

    def targets(self, name, field, targets):
        """Union of the ids a reference may point to, or None if they cannot be known."""
        found = []
        for file, tf in targets:
            if file in self.bad:
                self.skip("%s references from %s (%s is not fully readable)" % (field, name, file))
                return None
            if (file, tf) in self.ids:
                found.append(self.ids[(file, tf)])
        if not found:
            files = [t[0] for t in targets]
            if any(x in CORE or x.startswith("calendar") for x in files):
                self.skip("%s references from %s (%s is missing)" % (field, name, " and ".join(files)))
                return None
            return frozenset()
        return found[0] if len(found) == 1 else found[0] | found[1]

    def table(self, name):
        t = self.feed.table(name)
        self.header(name, t)
        idx = t.index
        keep = []                   # (index, set) of ids that other files refer to
        for field in idx:
            if (name, field) in REFERENCED:
                keep.append((idx[field], self.ids.setdefault((name, field), set())))
        refs = dict(references(name))
        plan = []
        for field, mark, kind in FIELDS[name]:
            i = idx.get(field, -1)
            if i < 0:
                continue
            if kind[0] == ">":
                known = self.ids[(name, refs[field][0][1])] if refs[field][0][0] == name \
                    else self.targets(name, field, refs[field])
                if (refs[field][0][0] == name or known is None) and mark != "!":
                    continue        # parent_station is checked once all stops are known
                plan.append((i, field, mark == "!", "ref", known, None))
            elif kind.startswith("enum="):
                plan.append((i, field, mark == "!", "enum", set(kind[5:].split(",")), None))
            elif kind in SIMPLE:
                plan.append((i, field, mark == "!", SIMPLE[kind][0], set(), SIMPLE[kind][1]))
            elif kind in ("lat", "lon"):
                plan.append((i, field, mark == "!", "BAD_COORDINATE", set(), _coord(90 if kind == "lat" else 180)))
            elif kind == "text" and name in ("agency.txt", "stops.txt", "routes.txt", "trips.txt"):
                plan.append((i, field, mark == "!", "MOJIBAKE", set(), lambda v: not looks_double_encoded(v)))
            elif mark == "!":
                plan.append((i, field, True, "any", None, None))
        pk = PRIMARY_KEY[name]
        pk_idx = [idx.get(p, -1) for p in pk]
        keys = set()
        hook = getattr(self, "row_" + name.split(".")[0], None)
        add = self.add
        count = 0
        for line, row in t:
            count += 1
            if t.shifted and line in t.shifted:       # ROW_LENGTH says so; judging misplaced values would only add noise
                for i, box in keep:
                    if row[i]:
                        box.add(row[i])
                self.shifted_row(name, line, t.named(row))
                continue
            for i, field, req, kind, good, test in plan:
                v = row[i]
                if not v:
                    if req:
                        add("MISSING_VALUE", name, line, field)
                elif good is not None and v in good:
                    pass
                elif kind == "ref":
                    if good is not None:
                        add("BROKEN_REFERENCE", name, line, field, v)
                elif kind == "enum":
                    if field == "route_type" and INTS[v] in range(100, 1703):
                        add("EXTENDED_ROUTE_TYPE", name, line, field, v)
                    else:
                        add("BAD_ENUM", name, line, field, v)
                elif test is not None:
                    if test(v):
                        if len(good) < 50000:
                            good.add(v)
                    else:
                        add(kind, name, line, field, v)
            if name != "feed_info.txt":
                k = tuple(row) if not pk else row[pk_idx[0]] if len(pk) == 1 else tuple([row[i] for i in pk_idx])
                if k in keys:
                    if not pk:
                        add("DUPLICATE_ROW", name, line)
                    elif k != "":       # an empty key is reported as a missing value, where one is needed
                        add("DUPLICATE_KEY", name, line, "+".join(pk),
                            " + ".join(k) if len(pk) > 1 else k)
                else:
                    keys.add(k)
            for i, box in keep:
                if row[i]:
                    box.add(row[i])
            if hook:
                hook(line, t.named(row))
        self.rows[name] = count
        if not count and name in CORE:
            self.add("EMPTY_FILE", name)
        if name == "feed_info.txt" and count > 1:
            self.add("DUPLICATE_ROW", name, detail="feed_info.txt must have one row, found %d" % count)

    def shifted_row(self, name, line, r):
        if name == "stops.txt":
            self.stops.setdefault(r.get("stop_id", ""), ("0", "", None, line, ""))
        elif name == "routes.txt":
            self.routes.setdefault(r.get("route_id", ""), (None, False, line))
        elif name == "trips.txt":
            self.trips.setdefault(r.get("trip_id", ""), (r.get("route_id", ""), r.get("service_id", ""), None, True))

    # -- per file rules ------------------------------------------------

    def need(self, name, line, field, value, why):
        if not value:
            self.add("MISSING_CONDITIONAL", name, line, field, detail=why)

    def forbid(self, name, line, field, value, why):
        if value:
            self.add("FORBIDDEN_VALUE", name, line, field, value, why)

    def row_agency(self, line, r):
        self.agencies[line] = r

    def after_agency(self):
        rows = self.agencies
        if len(rows) > 1:
            zones = {r.get("agency_timezone", "") for r in rows.values() if r.get("agency_timezone")}
            if len(zones) > 1:
                self.add("AGENCY_TIMEZONE_DIFFERS", "agency.txt", detail=", ".join(sorted(zones)[:5]))
            for line, r in rows.items():
                self.need("agency.txt", line, "agency_id", r.get("agency_id"), "the feed has several agencies")
        for r in rows.values():
            if r.get("agency_timezone") and get_zone(r["agency_timezone"])[1] == "no-tzdata":
                self.skip("time zone names (Python has no time zone database here; pip install tzdata)")
                break

    def row_stops(self, line, r):
        kind = r.get("location_type") or "0"
        kind = kind if kind in ("0", "1", "2", "3", "4") else "0"
        name = "stops.txt"
        if kind in "012":
            if not r.get("stop_name"):
                self.add("STOP_NO_NAME", name, line, "stop_name", detail="stop_id " + r.get("stop_id", ""))
            if not r.get("stop_lat") or not r.get("stop_lon"):
                self.add("STOP_NO_LOCATION", name, line, detail="stop_id " + r.get("stop_id", ""))
        point = None
        if _coord(90)(r.get("stop_lat", "")) and _coord(180)(r.get("stop_lon", "")):
            point = (float(r["stop_lat"]), float(r["stop_lon"]))
            if abs(point[0]) < 0.001 and abs(point[1]) < 0.001:
                self.add("NEAR_ZERO_COORDINATE", name, line, detail="stop_id " + r.get("stop_id", ""))
                point = None
        parent = r.get("parent_station", "")
        access = r.get("stop_access", "")
        if access and (kind != "0" or not parent):
            self.add("FORBIDDEN_VALUE", name, line, "stop_access", access,
                     "only allowed for a platform with a parent_station")
        self.stops.setdefault(r.get("stop_id", ""), (kind, parent, point, line, access))

    def after_stops(self):
        children = set()
        for sid, (kind, parent, point, line, _) in self.stops.items():
            if not parent:
                if kind in ("2", "3", "4"):
                    self.add("PARENT_REQUIRED", "stops.txt", line, "parent_station",
                             detail="stop_id %s, location_type %s" % (sid, kind))
                continue
            if kind == "1":
                self.add("STATION_HAS_PARENT", "stops.txt", line, "parent_station", parent)
                continue
            p = self.stops.get(parent)
            if p is None:
                if "stops.txt" not in self.bad:
                    self.add("BROKEN_REFERENCE", "stops.txt", line, "parent_station", parent)
                continue
            children.add(parent)
            want = "0" if kind == "4" else "1"
            if kind in "0234" and p[0] != want:
                self.add("PARENT_TYPE", "stops.txt", line, "parent_station", parent,
                         "stop_id %s has type %s, so its parent must have type %s, not %s" % (sid, kind, want, p[0]))
            if point and p[2]:
                km = km_between(point, p[2])
                if km > 1:
                    self.add("PARENT_FAR", "stops.txt", line, detail="stop_id %s is %.1f km from %s" % (sid, km, parent))
        for sid, s in self.stops.items():
            if s[0] == "1" and sid not in children:
                self.add("STATION_EMPTY", "stops.txt", s[3], value=sid)

    def row_routes(self, line, r):
        if len(self.agencies) > 1:
            self.need("routes.txt", line, "agency_id", r.get("agency_id"), "the feed has several agencies")
        if not r.get("route_short_name") and not r.get("route_long_name"):
            self.add("ROUTE_NO_NAME", "routes.txt", line, detail="route_id " + r.get("route_id", ""))
        if r.get("network_id") and (self.feed.has("networks.txt") or self.feed.has("route_networks.txt")):
            self.add("FORBIDDEN_VALUE", "routes.txt", line, "network_id", r["network_id"],
                     "networks.txt or route_networks.txt is present")
        n = INTS[r.get("route_type", "")]
        cont = [f for f in ("continuous_pickup", "continuous_drop_off") if r.get(f, "") in ("0", "2", "3")]
        self.routes.setdefault(r.get("route_id", ""), (n if n >= 0 else None, cont, line))

    def row_calendar(self, line, r):
        a, b = parse_date(r.get("start_date", "")), parse_date(r.get("end_date", ""))
        if a and b and b < a:
            self.add("DATE_RANGE_REVERSED", "calendar.txt", line, detail="service_id " + r.get("service_id", ""))

    def row_feed_info(self, line, r):
        a, b = parse_date(r.get("feed_start_date", "")), parse_date(r.get("feed_end_date", ""))
        if a and b and b < a:
            self.add("DATE_RANGE_REVERSED", "feed_info.txt", line)
        self.period = (a, b)

    def row_trips(self, line, r):
        route = self.routes.get(r.get("route_id", ""))
        shape = r.get("shape_id", "")
        if shape:
            self.used_shapes.add(shape)
        elif route and route[1]:
            self.add("SHAPE_REQUIRED", "trips.txt", line, "shape_id", detail="trip_id " + r.get("trip_id", ""))
        tid = r.get("trip_id", "")
        if tid and tid not in self.trips:
            self.trips[tid] = (r.get("route_id", ""), r.get("service_id", ""), r.get("block_id") or None, bool(shape))

    def after_trips(self):
        """Trips that later files name are needed before stop_times is read."""
        try:
            for _, r in self.feed.records("frequencies.txt"):
                self.freq.setdefault(r.get("trip_id", ""), [])
        except FeedError:
            pass
        try:
            for _, r in self.feed.records("trip_segments.txt"):
                self.sequences[r.get("trip_id", "")] = None
        except FeedError:
            pass
        try:
            for _, r in self.feed.records("translations.txt"):
                if r.get("table_name") == "stop_times" and r.get("record_id"):
                    self.sequences[r["record_id"]] = None
        except FeedError:
            pass

    def after_stop_times(self):
        for rid in self.window_routes:
            for f in self.routes[rid][1]:
                self.add("FORBIDDEN_VALUE", "routes.txt", self.routes[rid][2], f,
                         detail="route %s has a trip with a pickup/drop-off window in stop_times.txt" % rid)

    def sequence(self, name, line, field, tid, value):
        """The value must be a stop_sequence of the trip."""
        n, known = INTS[value], self.sequences.get(tid)
        if n >= 0 and known and n not in known and "stop_times.txt" not in self.bad:
            self.add("BROKEN_REFERENCE", name, line, field, value, "trip %s has no such stop_sequence" % tid)

    def row_frequencies(self, line, r):
        a, b = TIMES[r.get("start_time", "")], TIMES[r.get("end_time", "")]
        if a >= 0 and b >= 0:
            if b <= a:
                self.add("FREQUENCY_WINDOW", "frequencies.txt", line, detail="trip_id " + r.get("trip_id", ""))
            else:
                self.freq.setdefault(r.get("trip_id", ""), []).append((a, b, line))

    def after_frequencies(self):
        for tid, w in self.freq.items():
            w.sort()
            for x, y in zip(w, w[1:]):
                if y[0] < x[1]:
                    self.add("FREQUENCY_OVERLAP", "frequencies.txt", y[2], detail="trip_id %s: %s-%s and %s-%s" % (
                        tid, fmt_time(x[0]), fmt_time(x[1]), fmt_time(y[0]), fmt_time(y[1])))

    def row_transfers(self, line, r):
        name, kind = "transfers.txt", r.get("transfer_type") or "0"
        ends = (("from_stop_id", r.get("from_stop_id")), ("to_stop_id", r.get("to_stop_id")))
        if kind in "0123":
            for f, v in ends:
                self.need(name, line, f, v, "required for transfer_type " + kind)
        elif kind in "45":
            for f in ("from_trip_id", "to_trip_id"):
                self.need(name, line, f, r.get(f), "required for transfer_type " + kind)
        if kind == "2":
            self.need(name, line, "min_transfer_time", r.get("min_transfer_time"), "required for transfer_type 2")
        for f, v in ends:
            s = self.stops.get(v)
            if s and s[0] not in (("0",) if kind in "45" else ("0", "1")):
                self.add("TRANSFER_STOP_TYPE", name, line, f, v, "location_type %s, transfer_type %s" % (s[0], kind))
        for side in ("from", "to"):
            trip, route = r.get(side + "_trip_id"), r.get(side + "_route_id")
            if trip and route and trip in self.trips and self.trips[trip][0] != route:
                self.add("TRANSFER_TRIP_ROUTE", name, line, side + "_route_id", route,
                         "trip %s is on route %s" % (trip, self.trips[trip][0]))

    def row_pathways(self, line, r):
        for f in ("from_stop_id", "to_stop_id"):
            s = self.stops.get(r.get(f, ""))
            if s and (s[0] == "1" or (s[0] == "0" and s[4] == "1")):
                self.add("PATHWAY_ENDPOINT", "pathways.txt", line, f, r[f])
        if r.get("pathway_mode") == "7" and r.get("is_bidirectional") == "1":
            self.add("PATHWAY_EXIT_GATE", "pathways.txt", line)
        if r.get("pathway_mode") == "5" and not self.feed.has("levels.txt"):
            self.add("MISSING_FILE", "levels.txt", detail="required because pathways.txt has elevators")

    def row_fare_attributes(self, line, r):
        if len(self.agencies) > 1:
            self.need("fare_attributes.txt", line, "agency_id", r.get("agency_id"), "the feed has several agencies")

    def row_timeframes(self, line, r):
        a, b, name = r.get("start_time", ""), r.get("end_time", ""), "timeframes.txt"
        if a or b:
            self.need(name, line, "start_time", a, "end_time is given")
            self.need(name, line, "end_time", b, "start_time is given")
        for f, v in (("start_time", a), ("end_time", b)):
            if TIMES[v] > 86400:
                self.add("BAD_TIME", name, line, f, v, "times above 24:00:00 are not allowed here")

    def row_fare_leg_join_rules(self, line, r):
        a, b = r.get("from_stop_id", ""), r.get("to_stop_id", "")
        if a or b:
            self.need("fare_leg_join_rules.txt", line, "from_stop_id", a, "to_stop_id is given")
            self.need("fare_leg_join_rules.txt", line, "to_stop_id", b, "from_stop_id is given")

    def row_fare_transfer_rules(self, line, r):
        name = "fare_transfer_rules.txt"
        same = r.get("from_leg_group_id", "") == r.get("to_leg_group_id", "")
        count = r.get("transfer_count", "")
        if same:
            self.need(name, line, "transfer_count", count, "both leg groups are the same")
        else:
            self.forbid(name, line, "transfer_count", count, "the leg groups differ")
        if count and (count.startswith("-") and count != "-1" or count == "0"):
            self.add("BAD_NUMBER", name, line, "transfer_count", count, "use -1, or 1 and above")
        limit, kind = r.get("duration_limit", ""), r.get("duration_limit_type", "")
        if limit:
            self.need(name, line, "duration_limit_type", kind, "duration_limit is given")
        else:
            self.forbid(name, line, "duration_limit_type", kind, "duration_limit is empty")

    def row_booking_rules(self, line, r):
        name, kind = "booking_rules.txt", r.get("booking_type", "")
        g = r.get

        def rule(field, need, forbid, why):
            v = g("prior_notice_" + field, "")
            if need:
                self.need(name, line, "prior_notice_" + field, v, why)
            elif forbid:
                self.forbid(name, line, "prior_notice_" + field, v, why)
        if kind not in ("0", "1", "2"):
            return
        why = "booking_type " + kind
        rule("duration_min", kind == "1", kind != "1", why)
        rule("duration_max", False, kind != "1", why)
        rule("last_day", kind == "2", kind != "2", why)
        last, start = g("prior_notice_last_day", ""), g("prior_notice_start_day", "")
        rule("last_time", bool(last), not last, "goes together with prior_notice_last_day")
        rule("start_day", False, kind == "0" or (kind == "1" and bool(g("prior_notice_duration_max"))), why)
        rule("start_time", bool(start), not start, "goes together with prior_notice_start_day")
        rule("service_id", False, kind != "2", why)

    def row_trip_segments(self, line, r):
        a, b = INTS[r.get("from_stop_sequence", "")], INTS[r.get("to_stop_sequence", "")]
        if a >= 0 and 0 <= b < a:
            self.add("BAD_NUMBER", "trip_segments.txt", line, "to_stop_sequence", str(b), "lower than from_stop_sequence")
        for f in ("from_stop_sequence", "to_stop_sequence"):
            self.sequence("trip_segments.txt", line, f, r.get("trip_id", ""), r.get(f, ""))

    def _record(self, name, line, table, rid):
        field = {"agency": "agency_id", "stops": "stop_id", "routes": "route_id", "trips": "trip_id",
                 "stop_times": "trip_id", "levels": "level_id", "notices": "notice_id",
                 "pathways": "pathway_id", "attributions": "attribution_id", "trip_segments": "trip_segment_id"}.get(table)
        file = ("trips" if table == "stop_times" else table) + ".txt"
        if field is None or file in self.bad:
            return
        ids = self.ids.get((file, field), set())
        if rid and rid not in ids:
            self.add("BROKEN_REFERENCE", name, line, "record_id", rid, "not in " + file)

    def row_notice_assignments(self, line, r):
        if r.get("table_name") in ("routes", "trips", "trip_segments"):
            self._record("notice_assignments.txt", line, r["table_name"], r.get("record_id"))

    def row_translations(self, line, r):
        name, rid, val = "translations.txt", r.get("record_id", ""), r.get("field_value", "")
        table = r.get("table_name", "")
        if table and table + ".txt" not in FIELDS:
            self.add("BAD_ENUM", name, line, "table_name", table)
        if table == "feed_info":
            for f in ("record_id", "record_sub_id", "field_value"):
                self.forbid(name, line, f, r.get(f), "not allowed for feed_info")
            return
        if rid and val:
            self.add("FORBIDDEN_VALUE", name, line, "field_value", val, "record_id is given")
        elif not rid and not val:
            self.add("MISSING_CONDITIONAL", name, line, "record_id", detail="give record_id or field_value")
        if table == "stop_times" and rid:
            self.need(name, line, "record_sub_id", r.get("record_sub_id"), "stop_times needs the stop_sequence")
            self.sequence(name, line, "record_sub_id", rid, r.get("record_sub_id", ""))
        self._record(name, line, table, rid)

    def row_attributions(self, line, r):
        if not any(r.get(f) == "1" for f in ("is_producer", "is_operator", "is_authority")):
            self.add("ATTRIBUTION_ROLE", "attributions.txt", line)
        if sum(1 for f in ("agency_id", "route_id", "trip_id") if r.get(f)) > 1:
            self.add("FORBIDDEN_VALUE", "attributions.txt", line, detail="give only one of agency_id, route_id, trip_id")

    def row_licenses(self, line, r):
        a, b = r.get("license_spdx_id"), r.get("custom_license_url")
        if bool(a) == bool(b):
            self.add("FORBIDDEN_VALUE" if a else "MISSING_CONDITIONAL", "licenses.txt", line,
                     detail="give either license_spdx_id or custom_license_url")

    def row_location_groups(self, line, r):
        gid = r.get("location_group_id")
        if gid and (gid in self.stops or gid in self.ids.get(("locations.geojson", "geojson"), ())):
            self.add("DUPLICATE_KEY", "location_groups.txt", line, "location_group_id", gid,
                     "also used as a stop_id or GeoJSON id")

    def row_location_group_stops(self, line, r):
        self.used_stops.add(r.get("stop_id", ""))

    # -- shapes --------------------------------------------------------

    def shapes(self):
        name = "shapes.txt"
        ids = self.ids.setdefault((name, "shape_id"), set())
        t, groups = self.feed.groups(name, "shape_id")
        self.header(name, t)
        lat, lon, seq, dist = t.cols("shape_pt_lat", "shape_pt_lon", "shape_pt_sequence", "shape_dist_traveled")
        add, count = self.add, 0
        lat_ok, lon_ok = _coord(90), _coord(180)
        for sid, lines, rows in groups:
            count += len(rows)
            if not sid:
                add("MISSING_VALUE", name, lines[0], "shape_id", count=len(rows))
                continue
            ids.add(sid)
            order = []
            wrong = [(f, i, ok) for f, i, ok, limit in (("shape_pt_lat", lat, lat_ok, 90), ("shape_pt_lon", lon, lon_ok, 180))
                     if not _all_within([r[i] for r in rows], limit)]
            for line, r in zip(lines, rows):
                for f, i, ok in wrong:
                    if i >= 0 and not ok(r[i]):
                        add("BAD_COORDINATE" if r[i] else "MISSING_VALUE", name, line, f, r[i] or None)
                n = INTS[r[seq]]
                if n < 0:
                    if seq >= 0:
                        add("BAD_NUMBER" if r[seq] else "MISSING_VALUE", name, line, "shape_pt_sequence", r[seq] or None)
                else:
                    order.append((n, line, r[dist]))
            if not all(order[i][0] < order[i + 1][0] for i in range(len(order) - 1)):
                order.sort()
                for a, b in zip(order, order[1:]):
                    if a[0] == b[0]:
                        add("DUPLICATE_KEY", name, b[1], "shape_id+shape_pt_sequence", "%s + %d" % (sid, b[0]))
            if dist >= 0:
                self._distances(name, sid, [(x[1], x[2]) for x in order])
        self.rows[name] = count

    def _distances(self, name, key, items):
        last = -1.0
        for line, v in items:
            if v:
                try:
                    d = float(v)
                    if not 0 <= d < float("inf") or "_" in v:
                        raise ValueError
                except ValueError:
                    self.add("BAD_NUMBER", name, line, "shape_dist_traveled", v)
                    continue
                if d < last:
                    self.add("DISTANCE_BACKWARDS", name, line, "shape_dist_traveled", v,
                             "%s: %g before it" % (key, last))
                last = d

    # -- stop_times ----------------------------------------------------

    def stop_times(self):
        name = "stop_times.txt"
        add = self.add
        t, groups = self.feed.groups(name, "trip_id")
        self.header(name, t)
        (arr, dep, stop, seq, dist, tp, pick, drop, cp, cd, lg, loc, ws, we) = t.cols(
            "arrival_time", "departure_time", "stop_id", "stop_sequence", "shape_dist_traveled", "timepoint",
            "pickup_type", "drop_off_type", "continuous_pickup", "continuous_drop_off", "location_group_id",
            "location_id", "start_pickup_drop_off_window", "end_pickup_drop_off_window")
        if arr < 0 and ws < 0:
            add("MISSING_COLUMN", name, 1, "arrival_time")
        if stop < 0 and lg < 0 and loc < 0:
            add("MISSING_COLUMN", name, 1, "stop_id")
        flex = max(lg, loc, ws, we) >= 0
        enums = [(i, f, set(k[5:].split(",")) | {""}) for f, _, k in FIELDS[name]
                 for i in [t.col(f)] if i >= 0 and k.startswith("enum=")]
        refs = []
        for f, targets in references(name):
            if t.col(f) >= 0 and f not in ("trip_id", "stop_id"):
                refs.append((t.col(f), f, self.targets(name, f, targets)))
        trips_known = "trips.txt" not in self.bad and self.feed.has("trips.txt")
        stops_known = "stops.txt" not in self.bad and self.feed.has("stops.txt")
        if not trips_known:
            self.skip("trip_id references from stop_times.txt (trips.txt is missing or unreadable)")
        if not stops_known:
            self.skip("stop_id references from stop_times.txt (stops.txt is missing or unreadable)")
        points = {}
        for sid, s in self.stops.items():
            p = s[2] or (self.stops[s[1]][2] if s[1] in self.stops else None)
            if p:
                points[sid] = p
        boardable = {sid for sid, s in self.stops.items() if s[0] == "0"}
        speeds = Speeds(points)
        used, seen = self.used_stops, set()
        blocks, copies = {}, {}
        times, ints = TIMES, INTS
        total = 0
        self.ends = {}
        for tid, lines, rows in groups:
            total += len(rows)
            if not tid:
                add("MISSING_VALUE", name, lines[0], "trip_id", count=len(rows))
                continue
            seen.add(tid)
            trip = self.trips.get(tid)
            if trip is None and trips_known:
                add("BROKEN_REFERENCE", name, lines[0], "trip_id", tid, count=len(rows))
            if len(rows) == 1:
                add("TRIP_ONE_STOP", name, lines[0], detail="trip_id " + tid)
            order = [ints[r[seq]] for r in rows]
            if min(order) < 0:
                for line, r, n in zip(lines, rows, order):
                    if n < 0 and seq >= 0:
                        add("BAD_NUMBER" if r[seq] else "MISSING_VALUE", name, line, "stop_sequence", r[seq] or None)
            if tid in self.sequences:
                self.sequences[tid] = set(order)
            if any(a >= b for a, b in zip(order, order[1:])):
                pairs = sorted(zip(order, range(len(rows))))
                for (a, _), (b, i) in zip(pairs, pairs[1:]):
                    if a == b and a >= 0:
                        add("DUPLICATE_KEY", name, lines[i], "trip_id+stop_sequence", "%s + %d" % (tid, b))
                rows = [rows[i] for _, i in pairs]
                lines = [lines[i] for _, i in pairs]
            for i, f, good in enums:
                if not good.issuperset([r[i] for r in rows]):
                    for line, r in zip(lines, rows):
                        if r[i] not in good:
                            add("BAD_ENUM", name, line, f, r[i])
            for i, f, known in refs:
                if known is not None:
                    for line, r in zip(lines, rows):
                        if r[i] and r[i] not in known:
                            add("BROKEN_REFERENCE", name, line, f, r[i])
            stops = [r[stop] for r in rows]
            a_t = [times[r[arr]] for r in rows]
            d_t = [times[r[dep]] for r in rows]
            plain = True
            if flex and any(r[lg] or r[loc] or r[ws] or r[we] for r in rows):
                plain = False
                self._flex(name, lines, rows, t)
                if trip and trip[0] in self.routes and any(r[ws] or r[we] for r in rows):
                    self.window_routes.add(trip[0])
            used.update(stops)
            if stops_known and not boardable.issuperset(stops):
                for line, r, s in zip(lines, rows, stops):
                    if s in boardable:
                        continue
                    if not s:
                        if not (r[lg] or r[loc]):
                            add("MISSING_VALUE", name, line, "stop_id")
                    elif s in self.stops:
                        add("STOP_NOT_BOARDABLE", name, line, "stop_id", s, "location_type " + self.stops[s][0])
                    else:
                        add("BROKEN_REFERENCE", name, line, "stop_id", s)
            if -2 in a_t or -2 in d_t:
                for line, r in zip(lines, rows):
                    for i, f in ((arr, "arrival_time"), (dep, "departure_time")):
                        if times[r[i]] == -2:
                            add("BAD_TIME", name, line, f, r[i])
            if tp >= 0:
                for k, (line, r) in enumerate(zip(lines, rows)):
                    if r[tp] == "1" and (a_t[k] == -1 or d_t[k] == -1):
                        add("TIMEPOINT_NO_TIME", name, line, detail="trip_id " + tid)
            if plain and arr >= 0:
                for k in {0, len(rows) - 1}:
                    if a_t[k] == -1:
                        add("TRIP_END_NO_TIME", name, lines[k], "arrival_time", detail="trip_id " + tid)
            # order of times
            prev, ok = -1, True
            for k in range(len(rows)):
                a, d = a_t[k], d_t[k]
                if a < 0 or d < 0:
                    if plain and (a == -1 and d >= 0 and k or d == -1 and a >= 0 and k < len(rows) - 1):
                        add("ONE_TIME_ONLY", name, lines[k], detail="trip_id " + tid)
                    if a < 0 and d < 0:
                        continue
                    a = a if a >= 0 else d
                    d = d if d >= 0 else a
                if a < prev:
                    ok = False
                    add("TIME_BACKWARDS", name, lines[k], detail="trip_id %s: %s after %s" % (
                        tid, fmt_time(a), fmt_time(prev)))
                if d < a:
                    ok = False
                    add("DEPARTS_BEFORE_ARRIVAL", name, lines[k], detail="trip_id " + tid)
                prev = max(a, d)        # each stop is judged against the one before it, so one slip is one finding
            if dist >= 0:
                self._distances(name, "trip_id " + tid, [(line, r[dist]) for line, r in zip(lines, rows)])
            if (cp >= 0 or cd >= 0) and trip and not trip[3]:
                for line, r in zip(lines, rows):
                    if r[cp] in ("0", "2", "3") or r[cd] in ("0", "2", "3"):
                        add("SHAPE_REQUIRED", name, line, detail="trip_id " + tid)
                        break
            if not trip:
                continue
            if ok:
                route = self.routes.get(trip[0])
                if route and route[0] is not None:
                    speeds.trip(tid, route[0], lines, stops, a_t, d_t)
            if prev >= 0 and ok and tid not in self.freq:
                first = next((d if d >= 0 else a for a, d in zip(a_t, d_t) if a >= 0 or d >= 0), 0)
                if trip[2]:
                    blocks.setdefault(trip[2], []).append((first, prev, trip[1], tid))
                if plain:
                    key = hash((trip[0], trip[1], tuple(stops), tuple(a_t), tuple(d_t)))
                    if key in copies:
                        add("DUPLICATE_TRIP", "trips.txt", detail="%s repeats %s" % (tid, copies[key]))
                    else:
                        copies[key] = tid
        self.rows[name] = total
        if not total:
            add("EMPTY_FILE", name)
        speeds.report(add, name)
        self.blocks = blocks
        if trips_known:
            none = [x for x in self.trips if x not in seen]
            for x in none[:self.f.samples]:
                add("TRIP_NO_STOPS", "trips.txt", detail="trip_id " + x)
            if len(none) > self.f.samples:
                add("TRIP_NO_STOPS", "trips.txt", count=len(none) - self.f.samples)

    def _flex(self, name, lines, rows, t):
        arr, dep, stop, lg, loc, ws, we, pick, drop, cp, cd = t.cols(
            "arrival_time", "departure_time", "stop_id", "location_group_id", "location_id",
            "start_pickup_drop_off_window", "end_pickup_drop_off_window", "pickup_type", "drop_off_type",
            "continuous_pickup", "continuous_drop_off")

        def bad(line, text):
            self.add("FLEX_CONFLICT", name, line, detail=text)
        for line, r in zip(lines, rows):
            for i, f in ((ws, "start_pickup_drop_off_window"), (we, "end_pickup_drop_off_window")):
                if TIMES[r[i]] == -2:
                    self.add("BAD_TIME", name, line, f, r[i])
            window = r[ws] or r[we]
            if sum(1 for i in (stop, lg, loc) if r[i]) > 1:
                bad(line, "give only one of stop_id, location_group_id and location_id")
            if (r[lg] or r[loc] or window) and not (r[ws] and r[we]):
                bad(line, "both the start and the end of the pickup/drop-off window are required")
            if window:
                if r[arr] or r[dep]:
                    bad(line, "arrival_time and departure_time are not allowed with a window")
                if r[pick] in ("", "0", "3"):
                    bad(line, "pickup_type must be 1 or 2 with a window")
                if r[drop] in ("", "0"):
                    bad(line, "drop_off_type must be 1, 2 or 3 with a window")
                if r[cp] in ("0", "2", "3") or r[cd] in ("0", "2", "3"):
                    bad(line, "continuous pickup or drop-off is not allowed with a window")

    # -- service dates -------------------------------------------------

    def service(self):
        feed = self.feed
        files = [n for n in ("calendar.txt", "calendar_dates.txt") if feed.has(n)]
        if not files or any(n in self.bad for n in files):
            if files:
                self.skip("service dates, gaps and expiry (a calendar file is unreadable)")
            return
        saved = {n: feed.issues.get(n) for n in files}
        self.cal = cal = Calendar(feed)
        feed.issues.update(saved)
        per = Counter(t[1] for t in self.trips.values())
        trips_ok = feed.has("trips.txt") and "trips.txt" not in self.bad
        for sid, mask in cal.masks.items():
            where = "calendar.txt" if sid in cal.weekly else "calendar_dates.txt"
            if not mask:
                self.add("SERVICE_NEVER_RUNS", where, value=sid, detail="%d trips" % per.get(sid, 0))
            elif cal.day(mask.bit_length() - 1) < self.today and per.get(sid):
                self.add("SERVICE_PAST", where, value=sid, detail="ended " + cal.day(mask.bit_length() - 1).isoformat())
            if trips_ok and sid not in per:
                self.add("SERVICE_UNUSED", where, value=sid)
        if not trips_ok or not self.trips:
            self.skip("service gaps and expiry (no readable trips)")
            return
        total = 0
        for sid in per:
            total |= cal.masks.get(sid, 0)
        if not total:
            self.add("NO_SERVICE", "trips.txt")
            return
        first, last = cal.span(per)
        days = list(bits(total))
        for a, b in zip(days, days[1:]):
            if b - a > 7:
                self.add("SERVICE_GAP", files[0], detail="%s to %s (%d days)" % (
                    cal.day(a + 1), cal.day(b - 1), b - a - 1))
        start, end = self.period
        if start and first < start or end and last > end:
            self.add("FEED_DATES_MISMATCH", "feed_info.txt", detail="feed_info %s to %s, service %s to %s" % (
                start or "-", end or "-", first, last))
        limit, which = last, "last service date"
        if end and end < last and last >= self.today:
            limit, which = end, "feed_end_date"
        if limit < self.today:
            code = "FEED_EXPIRED" if last < self.today else "FEED_END_DATE_PAST"
            self.add(code, files[0] if code == "FEED_EXPIRED" else "feed_info.txt", detail="%s %s, %d days ago" % (
                which, limit, (self.today - limit).days))
        elif limit < self.today + timedelta(days=self.expiry_days):
            self.add("FEED_EXPIRES_SOON", "feed_info.txt" if which == "feed_end_date" else files[0],
                     detail="%s %s, in %d days" % (which, limit, (limit - self.today).days))
        if first > self.today:
            self.add("FEED_NOT_STARTED", files[0], detail="first service date %s" % first)
        if last > self.today + timedelta(days=731):
            self.add("SERVICE_FAR_FUTURE", files[0], detail="last service date %s" % last)
        self.block_overlaps()

    def block_overlaps(self):
        masks, budget = self.cal.masks, 3000000
        for block, items in getattr(self, "blocks", {}).items():
            items.sort()
            for i, (a, end, sid, tid) in enumerate(items):
                for j in range(i + 1, len(items)):
                    if items[j][0] >= end:
                        break
                    budget -= 1
                    if masks.get(sid, 0) & masks.get(items[j][2], 0):
                        self.add("BLOCK_OVERLAP", "trips.txt", detail="block %s: %s ends %s, %s starts %s" % (
                            block, tid, fmt_time(end), items[j][3], fmt_time(items[j][0])))
                if budget < 0:
                    self.skip("block overlaps beyond the first 3 million pairs")
                    return

    def unused(self):
        feed, bad = self.feed, self.bad
        if feed.has("stop_times.txt") and not bad & {"stop_times.txt", "stops.txt", "location_group_stops.txt"}:
            for sid, s in self.stops.items():
                if s[0] == "0" and sid not in self.used_stops:
                    self.add("STOP_UNUSED", "stops.txt", s[3], value=sid)
        elif self.stops:
            self.skip("unused stops")
        if feed.has("trips.txt") and "trips.txt" not in bad:
            have = {t[0] for t in self.trips.values()}
            for rid, r in self.routes.items():
                if rid and rid not in have:
                    self.add("ROUTE_UNUSED", "routes.txt", r[2], value=rid)
            for shape in sorted(self.ids.get(("shapes.txt", "shape_id"), set()) - self.used_shapes):
                self.add("SHAPE_UNUSED", "shapes.txt", value=shape)


class Speeds:
    """Implausible speeds. Trips with the same stops and relative times are worked out once."""

    def __init__(self, points):
        self.points = points
        self.km = {}
        self.known = {}
        self.hits = {}              # (stop, stop) -> [trips, kmh, km, first line, trip_id, limit]

    def dist(self, a, b):
        k = (a, b)
        d = self.km.get(k)
        if d is None:
            d = self.km[k] = km_between(self.points[a], self.points[b])
        return d

    def trip(self, tid, route_type, lines, stops, a_t, d_t):
        base = min((x for x in a_t + d_t if x >= 0), default=-1)
        if base < 0:
            return
        base -= base % 60
        key = hash((route_type, tuple(stops), tuple([x - base if x >= 0 else -1 for x in a_t]),
                    tuple([x - base if x >= 0 else -1 for x in d_t])))
        found = self.known.get(key)
        if found is None:
            if len(self.known) > 300000:
                self.known.clear()
            found = self.known[key] = self.work(speed_limit(route_type), stops, a_t, d_t)
        for i, j, kmh, km, limit in found:
            pair = (stops[i], stops[j])
            h = self.hits.get(pair)
            if h is None:
                self.hits[pair] = [1, kmh, km, lines[j], tid, limit]
            else:
                h[0] += 1

    def work(self, limit, stops, a_t, d_t):
        pts = []                    # (index, arrival, departure, km from the start)
        total, prev = 0.0, None
        for i, s in enumerate(stops):
            if s not in self.points:
                continue
            if prev is not None:
                total += self.dist(prev, s)
            prev = s
            if a_t[i] >= 0 or d_t[i] >= 0:
                pts.append((i, a_t[i] if a_t[i] >= 0 else d_t[i], d_t[i] if d_t[i] >= 0 else a_t[i], total))

        def speed(p, q):
            sec = q[1] - p[2]
            if sec <= 0:
                sec = 60
            elif not q[1] % 60 and not p[2] % 60:
                sec += 60           # times rounded to the minute can hide up to a minute
            return (q[3] - p[3]) * 3600 / sec
        out = []
        for p, q in zip(pts, pts[1:]):
            v = speed(p, q)
            if v > limit:
                out.append((p[0], q[0], v, q[3] - p[3], limit))
        if not out:                 # many short hops that only add up to an impossible distance
            lo = 0
            for hi in range(len(pts)):
                while lo + 1 < hi and pts[hi][3] - pts[lo + 1][3] > 10:
                    lo += 1
                if pts[hi][3] - pts[lo][3] > 10 and hi - lo > 1:
                    v = speed(pts[lo], pts[hi])
                    if v > limit:
                        out.append((pts[lo][0], pts[hi][0], v, pts[hi][3] - pts[lo][3], limit))
                        break
        return tuple(out)

    def report(self, add, name):
        if not self.hits:
            return
        often = Counter()
        for (a, b), h in self.hits.items():
            often[a] += 1
            if b != a:
                often[b] += 1
        for (a, b), h in sorted(self.hits.items(), key=lambda x: -min(x[1][1], 1e6)):
            text = "%s to %s: %.0f km/h over %.1f km (limit %d), %d trip%s, e.g. %s" % (
                a, b, h[1], h[2], h[5], h[0], "" if h[0] == 1 else "s", h[4])
            top = max((a, b), key=lambda s: often[s])
            if often[top] > 1:
                text += "; stop %s is in %d of these %d pairs" % (top, often[top], len(self.hits))
            add("FAST_TRAVEL", name, h[3], detail=text)


def check(feed, today=None, expiry_days=7, samples=5):
    return Checker(feed, today, expiry_days, samples).run()


__all__ = ["check", "CODES", "km_between", "trips_by_day"]
