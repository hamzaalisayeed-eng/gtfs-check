"""Findings: none on valid feeds, and exactly the expected one on feeds with one planted fault."""
import os
import re
import unittest
import zipfile

from helper import BASE, ROOT, SCRIPTS, TODAY, FeedCase, edit, flex_feed

E = edit
# (what is wrong, feed, codes expected - all of them, so that a fault does not raise unrelated alarms)
PLANTED = [
    ("dangling route", E("trips.txt", "R2,XTRA,X1", "R9,XTRA,X1"), ["BROKEN_REFERENCE"]),
    ("dangling service", E("trips.txt", "R2,XTRA,X1", "R2,NOPE,X1"), ["BROKEN_REFERENCE", "SERVICE_UNUSED"]),
    ("dangling stop", E("stop_times.txt", "12:10:00,S1,2", "12:10:00,S9,2"), ["BROKEN_REFERENCE"]),
    ("dangling trip", E("stop_times.txt", "X1,12:00:00,12:00:00,P1,1", "Q,12:00:00,12:00:00,P1,1"),
     ["BROKEN_REFERENCE", "TRIP_ONE_STOP"]),
    ("dangling shape", E("trips.txt", "R1,WE,T3,Pine Rd,0,,SH1", "R1,WE,T3,Pine Rd,0,,SHX"), ["BROKEN_REFERENCE"]),
    ("dangling fare zone", E("fare_rules.txt", "F_ALL,,Z1,Z1,", "F_ALL,,Z1,Z7,"), ["BROKEN_REFERENCE"]),
    ("dangling parent", E("stops.txt", "Z1,0,STN,L0,1", "Z1,0,STX,L0,1"), ["BROKEN_REFERENCE"]),
    ("dangling translation", E("translations.txt", "Centrale,STN", "Centrale,STX"), ["BROKEN_REFERENCE"]),
    ("trip twice", E("trips.txt", "R2,XTRA,X1,Loop,0,,\n", "R2,XTRA,X1,Loop,0,,\nR2,XTRA,X1,Loop,1,,\n"), ["DUPLICATE_KEY"]),
    ("sequence twice", E("stop_times.txt", "08:35:00,P2,2", "08:35:00,P2,1"), ["DUPLICATE_KEY"]),
    ("shape point twice", E("shapes.txt", "-79.3800,2,2.2", "-79.3800,1,2.2"), ["DUPLICATE_KEY"]),
    ("same exception twice", E("calendar_dates.txt", "WE,20260701,1", "WK,20260701,2"), ["DUPLICATE_KEY"]),
    ("same fare rule twice", E("fare_rules.txt", "F_R2,R2,,,", "F_R2,R2,,,\nF_R2,R2,,,"), ["DUPLICATE_ROW"]),
    ("bad date", E("calendar.txt", "0,0,20260504,20260828", "0,0,20260504,20260231"),
     ["BAD_DATE", "SERVICE_NEVER_RUNS"]),
    ("reversed dates", E("calendar.txt", "0,0,20260504,20260828", "0,0,20260828,20260504"),
     ["DATE_RANGE_REVERSED", "SERVICE_NEVER_RUNS"]),
    ("bad time", E("stop_times.txt", "08:20:00,08:20:00,S3", "08:20,08:20:00,S3"), ["BAD_TIME"]),
    ("bad minutes", E("frequencies.txt", "06:00:00", "06:60:00"), ["BAD_TIME"]),
    ("decimal comma", E("stops.txt", "S1,201,\"Elm St, North Side\",43.6600", "S1,201,\"Elm St, North Side\",\"43,6600\""),
     ["BAD_COORDINATE"]),
    ("bad shape point", E("shapes.txt", "-79.3800,2,2.2", "-190,2,2.2"), ["BAD_COORDINATE"]),
    ("shape point not a number", E("shapes.txt", "43.6700,", "nan,"), ["BAD_COORDINATE"]),
    ("shape point empty", E("shapes.txt", "43.6700,", ","), ["MISSING_VALUE"]),
    ("null island", E("stops.txt", "Oak Ave,43.6700,-79.3800", "Oak Ave,0,0"), ["NEAR_ZERO_COORDINATE"]),
    ("no name", E("stops.txt", "Oak Ave", ""), ["STOP_NO_NAME"]),
    ("no location", E("stops.txt", "Oak Ave,43.6700,-79.3800", "Oak Ave,,"), ["STOP_NO_LOCATION"]),
    ("platform under platform", E("stops.txt", "Z1,0,STN,L0,2", "Z1,0,P1,L0,2"), ["PARENT_TYPE"]),
    ("entrance alone", E("stops.txt", ",2,STN,L0,", ",2,,L0,"), ["PARENT_REQUIRED"]),
    ("station with parent", E("stops.txt", "-79.3800,,1,,,", "-79.3800,,1,S1,,"), ["STATION_HAS_PARENT"]),
    ("trip calls at station", E("stop_times.txt", "12:00:00,P1", "12:00:00,STN"), ["STOP_NOT_BOARDABLE"]),
    ("unused stop", E("stops.txt", "S1,201", "S0,200,Old Stop,43.66,-79.38,Z1,0,,,\nS1,201"), ["STOP_UNUSED"]),
    ("unused route", E("routes.txt", "R2,A1,2", "R3,A1,3,Old,3,,\nR2,A1,2"), ["ROUTE_UNUSED"]),
    ("unused shape", E("trips.txt", "R1,WE,T3,Pine Rd,0,,SH1", "R1,WE,T3,Pine Rd,0,,"), []),
    ("no route name", E("routes.txt", "A1,2,Loop", "A1,,"), ["ROUTE_NO_NAME"]),
    ("bad route type", E("routes.txt", "Loop,3", "Loop,99"), ["BAD_ENUM"]),
    ("extended route type", E("routes.txt", "Loop,3", "Loop,704"), ["EXTENDED_ROUTE_TYPE"]),
    ("hash colour", E("routes.txt", "FFD700", "#FFD700"), ["BAD_COLOR"]),
    ("url without scheme", E("agency.txt", "https://transit.example", "transit.example"), ["BAD_URL"]),
    ("two zones", E("agency.txt", ",en\n", ",en\nA2,Other,https://other.example,America/Halifax,en\n"),
     ["AGENCY_TIMEZONE_DIFFERS"]),
    ("agency id needed", E("agency.txt", "A1,Example Transit,https://transit.example,America/Toronto,en\n",
                           "A1,Example Transit,https://transit.example,America/Toronto,en\n,Two,https://b.example,America/Toronto,en\n"),
     ["MISSING_CONDITIONAL"]),
    ("past midnight restarts", E("stop_times.txt", "25:10:00,25:10:00", "01:10:00,01:10:00"), ["TIME_BACKWARDS"]),
    ("departs early", E("stop_times.txt", "9:15:00,9:16:00", "9:16:00,9:15:00"), ["DEPARTS_BEFORE_ARRIVAL"]),
    ("no last time", E("stop_times.txt", "T3,9:15:00,9:16:00,S3,20,,,,1", "T3,,,S3,20,,,,0"), ["TRIP_END_NO_TIME"]),
    ("timepoint without time", E("stop_times.txt", "T1,,,S2,3,,,2.2,0", "T1,,,S2,3,,,2.2,1"), ["TIMEPOINT_NO_TIME"]),
    ("one time", E("stop_times.txt", "T1,,,S2,3", "T1,08:10:00,,S2,3"), ["ONE_TIME_ONLY"]),
    ("distance falls", E("stop_times.txt", ",2.2,0", ",0.5,0"), ["DISTANCE_BACKWARDS"]),
    ("shape distance falls", E("shapes.txt", "5,3.3", "5,1.3"), ["DISTANCE_BACKWARDS"]),
    ("trip without stop times", E("trips.txt", "R2,XTRA,X1", "R2,XTRA,X2,Loop,0,,\nR2,XTRA,X1"), ["TRIP_NO_STOPS"]),
    ("block overlap", E("stop_times.txt", "T2,08:20:00,08:20:00", "T2,08:10:00,08:10:00"), ["BLOCK_OVERLAP"]),
    ("headway overlap", E("frequencies.txt", "F1,07:00:00", "F1,06:50:00"), ["FREQUENCY_OVERLAP"]),
    ("headway window", E("frequencies.txt", "07:00:00,08:00:00", "08:00:00,08:00:00"), ["FREQUENCY_WINDOW"]),
    ("timed transfer without time", E("transfers.txt", "2,120", "2,"), ["MISSING_CONDITIONAL"]),
    ("in-seat without trips", E("transfers.txt", "P1,P2,2,120", "P1,P2,4,"), ["MISSING_CONDITIONAL"]),
    ("transfer at entrance", E("transfers.txt", "STN,S1", "ENT,S1"), ["TRANSFER_STOP_TYPE"]),
    ("pathway to station", E("pathways.txt", "W1,ENT", "W1,STN"), ["PATHWAY_ENDPOINT"]),
    ("two-way exit gate", E("pathways.txt", "P1,1,1", "P1,7,1"), ["PATHWAY_EXIT_GATE"]),
    ("no role", E("attributions.txt", "Example,1", "Example,"), ["ATTRIBUTION_ROLE"]),
    ("space in id", E("stop_times.txt", "12:10:00,S1,2", "12:10:00,S1 ,2"), ["WHITESPACE"]),
    ("space in header", E("routes.txt", ",route_type", ", route_type"), ["WHITESPACE"]),
    ("unknown column", E("levels.txt", "level_name", "level_nmae"), ["UNKNOWN_COLUMN"]),
    ("missing column", E("levels.txt", "level_index", "Level_Index"), ["MISSING_COLUMN", "UNKNOWN_COLUMN"]),
    ("column twice", E("levels.txt", "level_name", "level_id"), ["DUPLICATE_COLUMN"]),
    ("unquoted comma", E("routes.txt", "Elm Line", "Elm, Line"), ["ROW_LENGTH", "WHITESPACE"]),
    ("mojibake", E("stops.txt", "Oak Ave", "Ch\u00c3\u00aane"), ["MOJIBAKE"]),
    ("closed for three weeks", E("calendar.txt", "WK,1,1,1,1,1,0,0,20260504,20260828\nWE,0,0,0,0,0,1,1,20260504,20260830",
                                 "WK,1,1,1,1,1,0,0,20260504,20260529\nWE,0,0,0,0,0,1,1,20260504,20260530"),
     ["SERVICE_GAP", "SERVICE_PAST"]),
    ("continuous without shape", E("routes.txt", "route_text_color\nR1,A1,1,Elm Line,3,FFD700,000000\nR2,A1,2,Loop,3,,",
                                   "route_text_color,continuous_pickup\nR1,A1,1,Elm Line,3,FFD700,000000,\nR2,A1,2,Loop,3,,,0"),
     ["SHAPE_REQUIRED"]),
    ("record_id and field_value", E("translations.txt", "Ligne Orme,,,", "Ligne Orme,R1,,"), ["FORBIDDEN_VALUE"]),
]


class Valid(FeedCase):
    def test_full_feed_has_no_findings(self):
        self.zones()    # Windows without tzdata cannot confirm zone names, and says so
        self.assertEqual(self.codes(BASE), [])
        self.assertTrue(self.last["complete"])

    def test_flex_feed_has_no_findings(self):
        self.assertEqual(self.codes(flex_feed()), [])

    def test_folder_input(self):
        for n, text in BASE.items():
            with open(os.path.join(self.dir, n), "w", encoding="utf-8", newline="") as f:
                f.write(text)
        self.assertEqual(self.codes(self.dir), [])

    def test_legal_variations(self):
        only_dates = {k: v for k, v in BASE.items() if k != "calendar.txt"}
        only_dates["calendar_dates.txt"] = "service_id,date,exception_type\n" + "".join(
            "%s,202606%02d,1\n" % (s, d) for d in range(1, 29) for s in ("WK", "WE", "XTRA"))
        only_dates["feed_info.txt"] = only_dates["feed_info.txt"].replace("20260504,20260830", "20260601,20260628")
        self.assertEqual(self.codes(only_dates), [])
        crlf = {k: v.replace("\n", "\r\n") for k, v in BASE.items()}
        self.assertEqual(self.codes(crlf), [])
        no_final_newline = {k: v.rstrip("\n") for k, v in BASE.items()}
        self.assertEqual(self.codes(no_final_newline), [])
        # rows of a trip may be in any order and apart from each other
        head, *rows = BASE["stop_times.txt"].splitlines()
        mixed = dict(BASE, **{"stop_times.txt": "\n".join([head] + rows[::2] + rows[1::2][::-1]) + "\n"})
        self.assertEqual(self.codes(mixed), [])
        accents = edit("stops.txt", "Oak Ave", "Ch\u00eane \u6771\u4eac \u00c9t\u00e9")
        self.assertEqual(self.codes(accents), [])
        single = edit("agency.txt", "A1,Example", ",Example")
        single["routes.txt"] = single["routes.txt"].replace(",A1,", ",,")
        single["fare_attributes.txt"] = single["fare_attributes.txt"].replace(",A1\n", ",\n")
        self.assertEqual(self.codes(single), [])

    def test_bom_is_only_info(self):
        f = dict(BASE, **{"routes.txt": "\ufeff" + BASE["routes.txt"]})
        self.assertEqual(self.codes(f), ["BOM"])
        self.assertEqual(self.last["counts"]["error"] + self.last["counts"]["warning"], 0)


class Planted(FeedCase):
    def test_each_fault_raises_exactly_its_code(self):
        for what, feed, want in PLANTED:
            with self.subTest(what):
                self.assertEqual(self.codes(feed), sorted(want), self.last["findings"])

    def test_line_numbers(self):
        self.codes(edit("stop_times.txt", "12:10:00,S1,2", "12:10:00,S9,2"))
        line = BASE["stop_times.txt"].splitlines().index("X1,12:10:00,12:10:00,S1,2,,,,1") + 1
        self.assertEqual(self.last["findings"][0]["samples"][0]["line"], line)

    def test_flex_conflicts(self):
        f = flex_feed()
        f["stop_times.txt"] = f["stop_times.txt"].replace("DR1,,,,1,2,1", "DR1,09:00:00,,,1,0,1")
        self.assertEqual(self.codes(f), ["FLEX_CONFLICT"])
        self.assertEqual(self.last["findings"][0]["count"], 2)
        f = flex_feed()
        f["booking_rules.txt"] = f["booking_rules.txt"].replace("BR,1,60", "BR,1,")
        self.assertEqual(self.codes(f), ["MISSING_CONDITIONAL"])

    def test_missing_files(self):
        def without(*names):
            return {k: v for k, v in BASE.items() if k not in names}
        self.assertIn("NO_CALENDAR", self.codes(without("calendar.txt", "calendar_dates.txt")))
        self.assertFalse(self.last["complete"])
        self.assertEqual(self.codes(without("feed_info.txt", "translations.txt")), ["MISSING_RECOMMENDED_FILE"])
        self.assertEqual(self.codes(without("feed_info.txt")), ["MISSING_FILE"])
        self.assertIn("MISSING_FILE", self.codes(without("levels.txt")))
        for name in ("agency.txt", "stops.txt", "routes.txt", "trips.txt", "stop_times.txt"):
            with self.subTest(name):
                self.assertIn("MISSING_FILE", self.codes(without(name)))
                if name != "stop_times.txt":
                    self.assertTrue(self.last["not_checked"])

    def test_expiry(self):
        self.assertEqual(self.codes(BASE, "2026-08-31"), ["FEED_EXPIRED", "SERVICE_PAST"])
        self.assertIn("FEED_EXPIRES_SOON", self.codes(BASE, "2026-08-25"))
        self.assertNotIn("FEED_EXPIRES_SOON", self.codes(BASE, "2026-08-01"))
        self.assertEqual(self.codes(BASE, "2026-04-01"), ["FEED_NOT_STARTED"])
        stale = edit("feed_info.txt", "20260830", "20260531")       # forgotten when the feed was extended
        self.assertEqual(self.codes(stale), ["FEED_DATES_MISMATCH", "FEED_END_DATE_PAST"])

    def test_speed(self):
        # Pine Rd moved about 111 km north: T1, T2, T3 and NIGHT all become too fast
        f = edit("stops.txt", "Pine Rd,43.6800", "Pine Rd,44.6800")
        self.assertEqual(self.codes(f), ["FAST_TRAVEL"])
        sample = self.last["findings"][0]["samples"][0]["detail"]
        self.assertIn("stop S3", sample)
        # 1 degree of latitude is 111.2 km; T3 takes 15 minutes, plus one for rounding
        t3 = next(s["detail"] for s in self.last["findings"][0]["samples"] if s["detail"].endswith("e.g. T3") or "e.g. T3;" in s["detail"])
        km = float(re.search(r"over ([\d.]+) km", t3).group(1))
        self.assertAlmostEqual(km, 1.0299 * 111.195, delta=0.2)
        self.assertAlmostEqual(float(re.search(r": (\d+) km/h", t3).group(1)), km / 16 * 60, delta=1)

    def test_one_slip_in_time_is_one_finding(self):
        f = edit("stop_times.txt", "T1,08:00:00,08:00:00", "T1,20:00:00,20:00:00")
        self.assertIn("TIME_BACKWARDS", self.codes(f))
        self.assertEqual([x["count"] for x in self.last["findings"] if x["code"] == "TIME_BACKWARDS"], [1])

    def test_same_minute_stops_are_not_flagged(self):
        f = edit("stop_times.txt", "08:05:00,08:05:00,S1", "08:00:00,08:00:00,S1")
        self.assertEqual(self.codes(f), [])

    def test_extended_types_use_a_matching_speed_limit(self):
        import gtfs_rules
        self.assertEqual([gtfs_rules.speed_limit(t) for t in (3, 700, 101, 2, 900, 1100)], [150, 150, 500, 500, 100, 1300])

    def test_time_zone_name(self):
        self.zones()
        self.assertEqual(self.codes(BASE), [])
        self.assertEqual(self.codes(edit("agency.txt", "America/Toronto", "America/Torontoo")), ["BAD_TIMEZONE"])

    def test_no_time_zone_data_is_reported_as_unknown(self):
        import gtfs_feed
        import gtfs_rules
        real = gtfs_feed.get_zone
        for m in (gtfs_feed, gtfs_rules):
            m.get_zone = lambda name: (None, "no-tzdata")
            self.addCleanup(setattr, m, "get_zone", real)
        self.assertEqual(self.codes(BASE), [])
        self.assertFalse(self.last["complete"])
        self.assertIn("time zone", self.last["not_checked"][0])


class Text(FeedCase):
    """Encoding, quoting and line trouble, with the right line numbers."""

    def finding(self, code):
        return next(f for f in self.last["findings"] if f["code"] == code)

    def test_windows_1252(self):
        f = dict(BASE)
        f["stops.txt"] = f["stops.txt"].replace("Oak Ave", "Ch\u00eane").encode("cp1252")
        self.assertEqual(self.codes(f), ["NOT_UTF8"])
        self.assertEqual(self.finding("NOT_UTF8")["samples"][0]["line"], 8)

    def test_unclosed_quote_that_closes_later(self):
        f = edit("stops.txt", "Oak Ave", '"Oak Ave')
        f["stops.txt"] = f["stops.txt"].replace("Pine Rd", 'Pine Rd"')
        got = self.codes(f)
        self.assertIn("NEWLINE_IN_VALUE", got)
        self.assertEqual(self.finding("NEWLINE_IN_VALUE")["samples"][0]["line"], 8)

    def test_unclosed_quote_to_the_end_of_a_long_file(self):
        f = edit("shapes.txt", "SH1,43.6700", '"SH1,43.6700')
        f["shapes.txt"] += "".join("SH1,43.68,-79.38,%d,\n" % i for i in range(10, 20000))
        self.assertIn("UNREADABLE_FILE", self.codes(f))
        self.assertIn("after line 3", self.finding("UNREADABLE_FILE")["samples"][0]["detail"])
        self.assertFalse(self.last["complete"])
        self.assertNotIn("BROKEN_REFERENCE", self.codes(f))     # unknown, not wrong

    def test_utf16(self):
        f = dict(BASE, **{"routes.txt": BASE["routes.txt"].encode("utf-16")})
        self.assertIn("UNREADABLE_FILE", self.codes(f))
        self.assertIn("UTF-16", self.finding("UNREADABLE_FILE")["samples"][0]["detail"])

    def test_line_endings_and_nul(self):
        self.assertEqual(self.codes(dict(BASE, **{"routes.txt": BASE["routes.txt"].replace("\n", "\r")})), ["LINE_ENDING"])
        self.assertEqual(self.codes(edit("routes.txt", "Loop", "Lo\0op")), ["NUL_BYTE"])
        self.assertEqual(self.codes(edit("routes.txt", "Loop", "Lo\rop")), ["LINE_ENDING"])
        self.assertEqual(self.finding("LINE_ENDING")["samples"][0]["line"], 3)

    def test_reader_matches_the_csv_module(self):
        """Values and line numbers, for awkward but regular files, at several block sizes."""
        import csv
        import io
        import random
        import gtfs_feed
        old = gtfs_feed.BLOCK
        self.addCleanup(setattr, gtfs_feed, "BLOCK", old)
        rng = random.Random(11)
        for _ in range(60):
            rows = [["".join(rng.choice('ab,"\u00e9 1\n') for _ in range(rng.randrange(5))).strip() for _ in range(3)]
                    for _ in range(rng.randrange(1, 40))]
            out, where, line = io.StringIO(), [], 2
            w = csv.writer(out, lineterminator="\n")
            w.writerow(["a", "b", "c"])
            for r in rows:
                if rng.random() < 0.1:
                    out.write("\n")
                    line += 1
                before = out.tell()
                w.writerow(r)
                out.seek(before)
                where.append(line)
                line += out.read().count("\n")
            want = [(n, [" ".join(v.split("\n")) for v in r]) for n, r in zip(where, rows)]
            path = self.zip({"levels.txt": out.getvalue()})
            for size in (3, 50, 512):
                gtfs_feed.BLOCK = size
                with gtfs_feed.Feed(path) as f:
                    got = [(n, r[:-1]) for n, r in f.table("levels.txt")]
                self.assertEqual([(n, [v.strip() for v in r]) for n, r in got],
                                 [(n, [v.strip() for v in r]) for n, r in want])

    def test_newline_split_across_read_blocks(self):
        import gtfs_feed
        old = gtfs_feed.BLOCK
        self.addCleanup(setattr, gtfs_feed, "BLOCK", old)
        for size in (1, 7, 64):
            gtfs_feed.BLOCK = size
            crlf = {k: v.replace("\n", "\r\n") for k, v in edit("stops.txt", "Oak Ave", "Ch\u00eane").items()}
            self.assertEqual(self.codes(crlf), [], "block size %d" % size)


class Container(FeedCase):
    def test_subfolder(self):
        self.assertEqual(self.codes({"feed/" + k: v for k, v in BASE.items()}), ["SUBFOLDER"])
        with_mac = dict(BASE, **{"__MACOSX/._stops.txt": "x"})
        self.assertEqual(self.codes(with_mac), [])

    def test_duplicate_entry(self):
        path = self.zip(BASE)
        import warnings
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            with zipfile.ZipFile(path, "a") as z:
                z.writestr("levels.txt", BASE["levels.txt"])
        self.assertEqual(self.codes(path), ["DUPLICATE_ENTRY"])

    def test_refuses_bombs_and_junk(self):
        big = self.zip(dict(BASE, **{"extra.txt": "0" * (3 << 20)}))
        code, _, err = self.run_cli("check", big, "--max-size-mb", "2")
        self.assertEqual(code, 2)
        self.assertIn("limit", err)
        import gtfs_feed
        floor = gtfs_feed.RATIO_FLOOR
        self.addCleanup(setattr, gtfs_feed, "RATIO_FLOOR", floor)
        gtfs_feed.RATIO_FLOOR = 1 << 20
        code, _, err = self.run_cli("check", big)
        self.assertEqual(code, 2)
        self.assertIn("zip bomb", err)
        junk = os.path.join(self.dir, "junk.zip")
        with open(junk, "wb") as f:
            f.write(b"not a zip")
        self.assertEqual(self.run_cli("check", junk)[0], 2)
        self.assertEqual(self.run_cli("check", os.path.join(self.dir, "none.zip"))[0], 2)

    def test_endless_line_is_refused(self):
        self.assertIn("UNREADABLE_FILE", self.codes(dict(BASE, **{"levels.txt": "a" * (2 << 20)})))

    def test_damaged_member(self):
        path = self.zip(BASE)
        with open(path, "rb") as f:
            data = bytearray(f.read())
        with zipfile.ZipFile(path) as z:
            i = z.getinfo("levels.txt")
        at = i.header_offset + 30 + len("levels.txt")
        data[at:at + 8] = b"\xff" * 8
        with open(path, "wb") as f:
            f.write(data)
        self.assertIn("UNREADABLE_FILE", self.codes(path))


class Docs(unittest.TestCase):
    def test_every_code_is_documented_and_used(self):
        import gtfs_rules
        with open(os.path.join(ROOT, "skills", "gtfs-check", "references", "checks.md"), encoding="utf-8") as f:
            doc = f.read()
        src = ""
        for n in ("gtfs_rules.py", "gtfs_feed.py"):
            with open(os.path.join(SCRIPTS, n), encoding="utf-8") as f:
                src += f.read()
        for code, (severity, why, fix) in gtfs_rules.CODES.items():
            self.assertIn("| `%s` | %s | %s | %s |" % (code, severity, why, fix), doc)
            self.assertGreater(src.count('"%s"' % code), 1, code + " is never raised")

    def test_reference_targets_exist(self):
        from gtfs_schema import FIELDS, REFERENCED
        for file, field in REFERENCED:
            if file != "locations.geojson":
                self.assertIn(field, [f for f, _, _ in FIELDS[file]])


if __name__ == "__main__":
    unittest.main()
