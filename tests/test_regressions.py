"""Mistakes that were once made here. Each test failed before its fix."""
import csv
import io
import os
import unittest
import warnings
import zipfile

from helper import BASE, TODAY, FeedCase, edit, flex_feed

DAY = "2026-06-02"          # a Tuesday
QUOTE = edit("trips.txt", "T1,Pine Rd", 'T1,"Pine Rd')      # swallows the rows after it


def column(feed, file, name, values=None):
    """The feed with one more column; values maps the first field of a row to its value."""
    head, *rows = feed[file].splitlines()
    rows = [r + "," + (values or {}).get(r.split(",")[0], "") for r in rows]
    return dict(feed, **{file: "\n".join([head + "," + name] + rows) + "\n"})


class DamagedRows(FeedCase):
    def said(self, code, file, *args, exit_code=1):
        """The problem is in the JSON, in the text and in the exit code."""
        d = self.json(*args, code=exit_code)
        self.assertIn((code, file), [(p["code"], p["file"]) for p in d["problems"]], args)
        got, out, err = self.run_cli(*args)
        self.assertEqual(got, exit_code)
        self.assertIn("PROBLEM", out + err)
        self.assertIn(code, out + err)
        return d

    def test_every_command_says_that_rows_were_swallowed(self):
        bad, good = self.zip(QUOTE), self.zip(BASE)
        want = ("NEWLINE_IN_VALUE", "trips.txt")
        self.said(*want, "summary", bad, "--today", TODAY)
        self.said(*want, "service", bad, "--date", DAY)
        self.said(*want, "departures", bad, "--stop", "P1", "--date", DAY)
        for args in ((good, bad), (bad, good)):
            d = self.said(*want, "diff", *args)
            self.assertEqual({p["feed"] for p in d["problems"]}, {"new" if args[1] == bad else "old"})
        self.said(*want, "subset", bad, "--route", "1")
        # an answer that could not be given at all says so too
        self.said("NEWLINE_IN_VALUE", "stops.txt", "departures", self.zip(edit("stops.txt", "Oak Ave", '"Oak Ave')), "--stop",
                  "S3", "--date", DAY, exit_code=2)
        for args in (("summary", "--today", TODAY), ("service", "--date", DAY), ("departures", "--stop", "P1", "--date", DAY)):
            self.assertEqual(self.json(args[0], good, *args[1:])["problems"], [])

    def test_subset_refuses_unless_told(self):
        src, out = self.zip(QUOTE), os.path.join(self.dir, "o.zip")
        cut = ("subset", src, "--route", "1", "--route", "2", "--out", out)
        self.said("NEWLINE_IN_VALUE", "trips.txt", *cut, exit_code=2)
        self.assertEqual([n for n in os.listdir(self.dir) if n == "o.zip" or n.endswith(".tmp")], [])
        self.said("NEWLINE_IN_VALUE", "trips.txt", *cut, "--despite-damage", "--force")
        self.assertTrue(os.path.exists(out))

    def test_bad_calendar_rows(self):
        f = edit("calendar_dates.txt", "WK,20260701,2", "WK,2026-07-01,2")
        for args in (("service", "--date", "2026-07-01"), ("departures", "--stop", "P1", "--date", "2026-07-01"),
                     ("summary", "--today", TODAY), ("subset", "--route", "1")):
            d = self.said("BAD_DATE", "calendar_dates.txt", args[0], self.zip(f), *args[1:])
            self.assertEqual(d["problems"][0]["samples"][0]["line"], 2)
            self.assertEqual(d["problems"][0]["count"], 1)
        for old, new, code, file in (("WK,20260701,2", "WK,20260701,3", "BAD_ENUM", "calendar_dates.txt"),
                                     ("WE,20260701,1", "WK,20260701,1", "DUPLICATE_KEY", "calendar_dates.txt"),
                                     ("20260504,20260828", "20260504,20260832", "BAD_DATE", "calendar.txt"),
                                     ("WK,1,1", "WK,yes,1", "BAD_ENUM", "calendar.txt"),
                                     ("WE,0,0,0,0,0,1,1", "WK,0,0,0,0,0,1,1", "DUPLICATE_KEY", "calendar.txt"),
                                     ("07:00:00,1200", "07:00:00,0", "BAD_NUMBER", "frequencies.txt")):
            with self.subTest(new):
                cmd = ("service", "--date", DAY) if file != "frequencies.txt" else ("departures", "--stop", "S1", "--date", DAY)
                self.said(code, file, cmd[0], self.zip(edit(file, old, new)), *cmd[1:])

    def test_unusable_times_and_repeated_trips(self):
        f = edit("stop_times.txt", "T1,08:00:00,08:00:00", "T1,08:00,08:00")
        self.said("BAD_TIME", "stop_times.txt", "departures", self.zip(f), "--stop", "P1", "--date", DAY)
        self.said("BAD_TIME", "stop_times.txt", "diff", self.zip(BASE), self.zip(f))
        f = dict(BASE, **{"trips.txt": BASE["trips.txt"] + "R1,WE,T1,Dup,0,,\n"})
        d = self.said("DUPLICATE_KEY", "trips.txt", "departures", self.zip(f), "--stop", "P1", "--date", DAY)
        self.assertIn("T1", [x["trip_id"] for x in d["departures"]])       # the first row counts, not the last

    def test_repeated_zip_entry(self):
        path = self.zip(BASE)
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            with zipfile.ZipFile(path, "a") as z:
                z.writestr("trips.txt", BASE["trips.txt"].splitlines()[0] + "\n")
        self.said("DUPLICATE_ENTRY", "trips.txt", "service", path, "--date", DAY)
        self.said("DUPLICATE_ENTRY", "trips.txt", "subset", path, "--route", "1", "--out", os.path.join(self.dir, "o.zip"),
                  exit_code=2)

    def test_a_folder_in_the_zip_is_named_but_harmless(self):
        d = self.json("service", self.zip({"feed/" + k: v for k, v in BASE.items()}), "--date", DAY)
        self.assertEqual([(p["code"], p["affects_answer"]) for p in d["problems"]], [("SUBFOLDER", False)])


class DiffTruth(FeedCase):
    def diff(self, a, b):
        return self.json("diff", self.zip(a), self.zip(b))

    def test_headway_cut(self):
        f = edit("frequencies.txt", "F1,06:00:00,07:00:00,1200,1\nF1,07:00:00,08:00:00,600,0", "F1,06:00:00,22:00:00,300,0")
        g = edit("frequencies.txt", "22:00:00,300", "22:00:00,1800", f)
        d = self.diff(f, g)
        t = d["trips"]
        # 16 hours: 192 departures become 32, on 84 weekdays
        self.assertEqual((t["headway_changed"], t["retimed"], t["added"], t["removed"]), (84, 0, 0, 0))
        self.assertEqual(t["old_departures"] - t["new_departures"], (192 - 32) * 84)
        e = t["headway_examples"][0]
        self.assertEqual((e["old_departures"], e["new_departures"], e["days"]), (192, 32, 84))
        r = t["by_route"][0]
        self.assertEqual((r["route"], r["headway_changed"], r["old_departures"] - r["new_departures"]), ("2", 84, 160 * 84))
        out = self.run_cli("diff", self.zip(f), self.zip(g))[1]
        self.assertIn("every 300 s -> 06:00:00 to 22:00:00 every 1800 s; 192 -> 32 departures a day", out)

    def twins(self, *services):
        f = dict(BASE)
        head = f["trips.txt"].splitlines()[0]
        f["trips.txt"] = head + "\n" + "".join("R1,%s,%s,,0,,\n" % (s, t) for s, t in services)
        head = f["stop_times.txt"].splitlines()[0]
        f["stop_times.txt"] = head + "\n" + "".join(
            "%s,09:00:00,09:00:00,P1,1,,,,1\n%s,09:20:00,09:20:00,S3,2,,,,1\n" % (t, t) for _, t in services)
        del f["frequencies.txt"]
        return f

    def test_the_right_one_of_two_alike_is_named(self):
        both = self.twins(("WK", "WEEKDAY1"), ("WE", "SATURDAY1"))
        for new in (self.twins(("WK", "WEEKDAY1")), self.twins(("WK", "Z77"))):
            t = self.diff(both, new)["trips"]
            self.assertEqual(t["removed_examples"], [{"route": "1", "trip_id": "SATURDAY1", "start": "09:00:00", "days": 33, "one_of": 1}])     # 16 weekends up to 28 August, and 1 July
        t = self.diff(self.twins(("WK", "WEEKDAY1")), both)["trips"]
        self.assertEqual([e["trip_id"] for e in t["added_examples"]], ["SATURDAY1"])
        # two vehicles at the same minute: with stable ids the missing one is known, with new ids it is one of two
        pair = self.twins(("WK", "A1"), ("WK", "A2"))
        e = self.diff(pair, self.twins(("WK", "A1")))["trips"]["removed_examples"]
        self.assertEqual([(x["trip_id"], x["one_of"]) for x in e], [("A2", 1)])
        d = self.diff(pair, self.twins(("WK", "N5")))
        self.assertEqual([x["one_of"] for x in d["trips"]["removed_examples"]], [2])
        self.assertIn("one of N", " ".join(d["notes"]))

    def line(self, first, names):
        """Stops with ids counting from 1, and one trip on 85 weekdays that calls at those from `first` on."""
        f = dict((k, BASE[k]) for k in ("agency.txt", "routes.txt", "calendar.txt"))
        f["stops.txt"] = "stop_id,stop_name,stop_lat,stop_lon\n" + "".join(
            "%d,%s,%.4f,-79.0\n" % (i + 1, n, at) for i, (n, at) in enumerate(names))
        f["trips.txt"] = "route_id,service_id,trip_id\nR1,WK,T\n"
        f["stop_times.txt"] = "trip_id,arrival_time,departure_time,stop_id,stop_sequence\n" + "".join(
            "T,08:%02d:00,08:%02d:00,%d,%d\n" % (k, k, i + 1, k) for k, i in enumerate(range(first, len(names))))
        return f

    def test_shifted_stop_ids(self):
        row = [("Stop %s" % c, 43 + 0.0015 * i) for i, c in enumerate("ABCDEFGHIJ")]
        old, new = self.line(0, row), self.line(1, [("Stop New", 42.9985)] + row)
        for a, b in ((old, new), (new, old)):       # one inserted, one taken out
            d = self.diff(a, b)
            t = d["trips"]
            self.assertEqual((t["unchanged"], t["restopped"], t["added"], t["removed"]), (85, 0, 0, 0))
            self.assertEqual(len(d["stops"]["added"]) + len(d["stops"]["removed"]), 1)
            self.assertEqual(d["matching"]["stops"]["by_name_and_place"], 10)
            self.assertIn("stand for something else", " ".join(d["notes"]))

    def test_renames_and_small_moves_are_still_the_same_stop(self):
        row = [("Stop %s" % c, 43 + 0.0015 * i) for i, c in enumerate("ABCD")]
        moved = [("Stop A", 43.0003), ("New Name", 43.0015), ("Stop C", 43.003), ("Other Name", 43.0052)]
        d = self.diff(self.line(0, row), self.line(0, moved))
        self.assertEqual((d["matching"]["stops"]["by_id"], d["trips"]["unchanged"]), (4, 85))
        self.assertIn("1 stops kept their id but have another name", " ".join(d["notes"]))      # Stop D, 78 m away

    def test_two_sides_of_a_street_with_new_ids(self):
        old = [("Main St", 43.0), ("Main St", 43.00025), ("End", 43.01)]        # 28 m apart
        f, g = self.line(0, old), self.line(0, old)
        for a, b in (("\n1,", "\nx9,"), ("\n2,", "\nx4,")):
            g["stops.txt"] = g["stops.txt"].replace(a, b)
        g["stop_times.txt"] = g["stop_times.txt"].replace(":00,1,0", ":00,x9,0").replace(":00,2,1", ":00,x4,1")
        d = self.diff(f, g)
        self.assertEqual((d["matching"]["stops"]["by_name_and_place"], d["matching"]["stops"]["ambiguous"]), (2, 0))
        self.assertEqual((d["trips"]["unchanged"], d["stops"]["moved"]), (85, []))
        # the two ids swapped: names agree, only the places tell
        g = self.line(0, [old[1], old[0], old[2]])
        g["stop_times.txt"] = g["stop_times.txt"].replace(":00,1,0", ":00,x,0").replace(":00,2,1", ":00,1,1").replace(":00,x,0", ":00,2,0")
        self.assertEqual(self.diff(f, g)["trips"]["unchanged"], 85)


class Clocks(FeedCase):
    def first(self, feed, *args):
        d = self.json("departures", self.zip(feed), "--date", DAY, "--route", "1", *args)
        self.notes = " ".join(d["notes"])
        return [(x["trip_id"], x["local"][5:16], x["utc_offset"], x["feed_time"], x["clock_shifted"]) for x in d["departures"]]

    def test_local_is_the_clock_at_the_stop(self):
        self.zones()
        f = column(BASE, "stops.txt", "stop_timezone", {"S1": "America/Chicago", "P1": "America/Vancouver", "STN": "America/Chicago"})
        self.assertEqual(self.first(f, "--stop", "S1"), [("T1", "06-02 07:05", "-0500", "08:05:00", False)])
        self.assertIn("clock at the stop", self.notes)
        # a platform follows its station. The night trip leaves at 00:30 in Toronto, so on the evening before in Chicago
        self.assertEqual(self.first(f, "--stop", "P1"), [("T1", "06-02 07:00", "-0500", "08:00:00", False),
                                                         ("NIGHT", "06-02 23:30", "-0500", "24:30:00", False)])
        self.assertEqual(self.first(f, "--stop", "P1", "--from", "07:00", "--to", "07:01")[0][0], "T1")
        # a station without a zone passes the agency's on, whatever the platform says
        f = column(BASE, "stops.txt", "stop_timezone", {"P1": "America/Vancouver"})
        self.assertEqual(self.first(f, "--stop", "P1")[-1], ("T1", "06-02 08:00", "-0400", "08:00:00", False))

    def test_each_route_uses_the_zone_of_its_agency(self):
        self.zones()
        f = dict(BASE, **{"agency.txt": BASE["agency.txt"] + "A2,West,https://w.example,America/Vancouver,en\n"})
        f["routes.txt"] = f["routes.txt"].replace("R1,A1", "R1,A2")
        self.assertEqual(self.first(f, "--stop", "S1"), [("T1", "06-02 08:05", "-0700", "08:05:00", False)])
        self.assertIn("different time zones", self.notes)
        out = self.run_cli("departures", self.zip(f), "--date", DAY, "--stop", "P1")[1]
        self.assertEqual([ln.split()[-1] for ln in out.splitlines() if " T1 " in ln], ["America/Vancouver"])


class WhereItGoes(FeedCase):
    def test_never_onto_or_into_the_input_folder(self):
        src = os.path.join(self.dir, "feed")
        os.makedirs(os.path.join(src, "sub"))
        for n, text in BASE.items():
            with open(os.path.join(src, n), "w", encoding="utf-8", newline="") as f:
                f.write(text)
        for out in ("routes.txt", "new.zip", os.path.join("sub", "new.zip"), os.path.join("sub", "..", "routes.txt")):
            code, _, err = self.run_cli("subset", src, "--route", "1", "--out", os.path.join(src, out), "--force")
            self.assertEqual(code, 2, out)
            self.assertIn("input", err)
        with open(os.path.join(src, "routes.txt"), encoding="utf-8") as f:
            self.assertEqual(f.read(), BASE["routes.txt"])
        self.assertEqual(len(os.listdir(src)), len(BASE) + 1)
        self.assertEqual(self.run_cli("subset", src, "--route", "1", "--out", os.path.join(self.dir, "ok.zip"))[0], 0)

    def test_output_that_cannot_be_replaced(self):
        src, out = self.zip(BASE), os.path.join(self.dir, "o.zip")
        with open(out, "w") as f:
            f.write("mine")
        real = os.replace

        def locked(a, b):       # what Windows does when another program has the file open
            raise PermissionError(13, "Access is denied", b)
        os.replace = locked
        try:
            code, _, err = self.run_cli("subset", src, "--route", "1", "--out", out, "--force")
        finally:
            os.replace = real
        self.assertEqual(code, 2)
        self.assertIn("open in another program", err)
        with open(out) as f:
            self.assertEqual(f.read(), "mine")
        self.assertEqual([n for n in os.listdir(self.dir) if n.endswith(".tmp")], [])

    def test_calendar_without_end_date(self):
        f = dict(BASE, **{"calendar.txt": "".join(ln.rpartition(",")[0] + "\n" for ln in BASE["calendar.txt"].splitlines())})
        for more in ((), ("--out", os.path.join(self.dir, "o.zip")), ("--out", os.path.join(self.dir, "p.zip"), "--despite-damage")):
            code, out, err = self.run_cli("subset", self.zip(f), "--route", "1", "--route", "2", "--from", "2026-06-01", *more)
            self.assertIn(code, (1, 2))
            self.assertIn("end_date", out + err)


class Contents(FeedCase):
    def cut(self, feed, *args):
        out = os.path.join(self.dir, "o%d.zip" % self.n)
        self.rep = self.json("subset", self.zip(feed), "--out", out, *args)
        with zipfile.ZipFile(out) as z:
            return {n: list(csv.DictReader(io.StringIO(z.read(n).decode()))) for n in z.namelist() if n.endswith(".txt")}

    def test_period_outside_feed_info(self):
        f = edit("calendar.txt", "0,0,20260504,20260828", "0,0,20260504,20270228")
        got = self.cut(f, "--from", "2027-01-01", "--to", "2027-01-31")
        info = got["feed_info.txt"][0]
        self.assertEqual((info["feed_start_date"], info["feed_end_date"]), ("", ""))
        self.assertIn("lies outside", " ".join(self.rep["notes"]))
        got = self.cut(f, "--from", "2026-08-01", "--to", "2027-01-31")
        info = got["feed_info.txt"][0]
        self.assertEqual((info["feed_start_date"], info["feed_end_date"]), ("20260801", "20260830"))
        self.assertIn("less than the period asked for", " ".join(self.rep["notes"]))
        code, _, err = self.run_cli("subset", self.zip(BASE), "--from", "2027-01-01", "--to", "2027-01-31")
        self.assertEqual(code, 2)
        self.assertIn("service from 2026-05-04 to 2026-08-30", err)

    def test_translations_of_attributions_that_stay(self):
        f = dict(BASE, **{"attributions.txt": "attribution_id,organization_name,is_producer,route_id\nA1,One,1,R1\nA2,Two,1,R2\n"})
        f["translations.txt"] += "attributions,organization_name,fr,Un,A1,,\nattributions,organization_name,fr,Deux,A2,,\n"
        got = self.cut(f, "--route", "1")
        self.assertEqual([r["record_id"] for r in got["translations.txt"] if r["table_name"] == "attributions"], ["A1"])

    def test_stop_in_a_group_and_trip_at_a_station(self):
        d = self.json("departures", self.zip(flex_feed()), "--stop", "S2", "--date", DAY)
        self.assertIn("On-demand service here", " ".join(d["notes"]))
        self.assertIn("areas in locations.geojson", " ".join(d["notes"]))
        d = self.json("departures", self.zip(flex_feed()), "--stop", "S2", "--date", "2026-06-06")     # it does not run on Saturday
        self.assertNotIn("n-demand", " ".join(d["notes"]))
        f = edit("stop_times.txt", "T1,08:00:00,08:00:00,P1", "T1,08:00:00,08:00:00,STN")
        d = self.json("departures", self.zip(f), "--stop", "STN", "--date", DAY)
        self.assertIn(("T1", "STN"), [(x["trip_id"], x["stop_id"]) for x in d["departures"]])
        self.assertIn("STN itself", " ".join(d["notes"]))
        self.assertEqual(self.run_cli("departures", self.zip(BASE), "--stop", "ENT", "--date", DAY)[0], 2)

    def test_checks_that_were_missing(self):
        flex = flex_feed()
        flex["trips.txt"] = flex["trips.txt"].replace("F1,Loop,0,,", "F1,Loop,0,,SH1").replace("X1,Loop,0,,", "X1,Loop,0,,SH1").replace(
            "On demand,0,,", "On demand,0,,SH1")
        more = lambda text: dict(BASE, **{"translations.txt": BASE["translations.txt"] + text + "\n"})
        for what, feed, code, file, field in (
                ("segment", edit("trip_segments.txt", "T1,1,2", "T1,1,77"), "BROKEN_REFERENCE", "trip_segments.txt", "to_stop_sequence"),
                ("translated stop time", edit("translations.txt", "T1,1,", "T1,99,"), "BROKEN_REFERENCE", "translations.txt", "record_sub_id"),
                ("attribution", more("attributions,organization_name,fr,x,NO,,"), "BROKEN_REFERENCE", "translations.txt", "record_id"),
                ("pathway", more("pathways,signposted_as,fr,x,NO,,"), "BROKEN_REFERENCE", "translations.txt", "record_id"),
                ("currency", edit("fare_attributes.txt", "F_ALL,3.25,CAD", "F_ALL,3.25,QQQ"), "BAD_CURRENCY", "fare_attributes.txt", "currency_type"),
                ("width", column(BASE, "pathways.txt", "min_width", {"W1": "0", "W2": "0.8"}), "BAD_NUMBER", "pathways.txt", "min_width"),
                ("continuous", column(flex, "routes.txt", "continuous_pickup", {"R2": "0"}), "FORBIDDEN_VALUE", "routes.txt", "continuous_pickup")):
            with self.subTest(what):
                self.codes(feed)
                self.assertEqual([(x["code"], x["file"], x["field"], x["count"]) for x in self.last["findings"]], [(code, file, field, 1)])
        self.assertEqual(self.codes(more("pathways,signposted_as,fr,x,W1,,")), [])
        self.assertEqual(self.codes(column(flex, "routes.txt", "continuous_pickup", {"R2": "1", "R1": "1"})), [])

    def test_the_first_of_two_columns_counts(self):
        f = column(BASE, "trips.txt", "service_id", {"R1": "WE", "R2": "WE"})
        d = self.json("service", self.zip(f), "--date", DAY, code=1)
        self.assertEqual(d["trips"], 4)
        self.assertEqual([p["code"] for p in d["problems"]], ["DUPLICATE_COLUMN"])
        self.assertEqual(self.codes(f), ["DUPLICATE_COLUMN"])
        out = os.path.join(self.dir, "o.zip")
        self.run_cli("subset", self.zip(f), "--route", "1", "--out", out, "--despite-damage")
        with zipfile.ZipFile(out) as z:     # copied as it was, both columns
            self.assertIn("R1,WK,T1,Pine Rd,0,B1,SH1,WE", z.read("trips.txt").decode())


if __name__ == "__main__":
    unittest.main()
