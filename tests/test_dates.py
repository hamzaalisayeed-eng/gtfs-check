"""Service dates and departures, against hand-worked values and a separate day-by-day method."""
import random
import unittest
from datetime import date, timedelta

from helper import BASE, FeedCase, edit


def slow_active(feed, sid, day):
    """The spec's rule, written the plain way, for comparison with the bit arithmetic."""
    on = False
    for ln in feed.get("calendar.txt", "x").splitlines()[1:]:
        f = ln.split(",")
        if f[0] == sid and f[8] <= day.strftime("%Y%m%d") <= f[9]:
            on = f[1 + day.weekday()] == "1"
    for ln in feed.get("calendar_dates.txt", "x").splitlines()[1:]:
        s, d, k = ln.split(",")
        if s == sid and d == day.strftime("%Y%m%d"):
            on = k == "1"
    return on


class Service(FeedCase):
    def test_why(self):
        path = self.zip(BASE)
        d = self.json("service", path, "--date", "2026-07-01")      # a Wednesday run as a weekend
        self.assertEqual([(s["service_id"], s["why"]) for s in d["services"]], [("WE", "added by calendar_dates.txt")])
        self.assertEqual(d["removed"], [{"service_id": "WK", "trips": 4}])
        self.assertEqual((d["trips"], d["usual_for_weekday"]), (1, 4))
        d = self.json("service", path, "--date", "20260620", "--trips")
        self.assertEqual(sorted(t["trip_id"] for t in d["trip_list"]), ["T3", "X1"])
        d = self.json("service", path, "--date", "2026-06-02", "--route", "2")
        self.assertEqual((d["trips"], [r["route_id"] for r in d["routes"]]), (1, ["R2"]))
        d = self.json("service", path, "--date", "2027-01-05")
        self.assertEqual(d["trips"], 0)
        self.assertIn("outside the feed's service span", d["notes"][0])

    def test_random_calendars_match_the_plain_method(self):
        from gtfs_feed import Calendar, Feed
        rng = random.Random(7)
        for mode in range(12):
            cal, exc, seen = ["service_id," + "a,b,c,d,e,f,g,start_date,end_date"], ["service_id,date,exception_type"], set()
            cal[0] = BASE["calendar.txt"].splitlines()[0]
            for i in range(8):
                a = date(2026, 1, 1) + timedelta(days=rng.randrange(120))
                b = a + timedelta(days=rng.randrange(0, 90))
                if mode % 3:
                    cal.append(",".join(["S%d" % i] + [rng.choice("01") for _ in range(7)] + [a.strftime("%Y%m%d"), b.strftime("%Y%m%d")]))
                for _ in range(rng.randrange(12)):
                    d = date(2025, 12, 1) + timedelta(days=rng.randrange(260))
                    if (i, d) not in seen:
                        seen.add((i, d))
                        exc.append("S%d,%s,%s" % (i, d.strftime("%Y%m%d"), rng.choice("12")))
            f = {"calendar_dates.txt": "\n".join(exc) + "\n"}
            if mode % 3:
                f["calendar.txt"] = "\n".join(cal) + "\n"
            with Feed(self.zip(f)) as feed:
                c = Calendar(feed)
                day = date(2025, 11, 20)
                while day < date(2026, 9, 30):
                    want = {"S%d" % i for i in range(8) if slow_active(f, "S%d" % i, day)}
                    self.assertEqual(c.active(day), want, (mode, day))
                    day += timedelta(days=1)

    def test_summary_counts(self):
        d = self.json("summary", self.zip(BASE), "--today", "2026-06-01")
        by = d["trips_by_date"]
        self.assertEqual((by["2026-06-02"], by["2026-06-06"], by["2026-06-20"], by["2026-07-01"]), (4, 1, 2, 1))
        self.assertEqual((d["service"]["first"], d["service"]["last"]), ("2026-05-04", "2026-08-30"))
        self.assertEqual(d["counts"]["stop_times"], 15)
        self.assertIn({"date": "2026-07-01", "weekday": "Wed", "trips": 1, "usual": 4}, d["unusual_days"])


    def test_stray_dates_decades_away_do_not_spoil_the_averages(self):
        f = edit("calendar_dates.txt", "XTRA,20260620,1\n", "XTRA,20260620,1\nXTRA,20450620,1\n")
        d = self.json("summary", self.zip(f), "--today", "2026-06-01")
        self.assertEqual(d["typical_trips"]["Tue"], 4)
        self.assertEqual([x["date"] for x in d["unusual_days"]], ["2026-07-01"])
        self.assertIn("after 2026-08-28 no date", " ".join(d["notes"]))


class Departures(FeedCase):
    def deps(self, *args, feed=None):
        d = self.json("departures", self.zip(feed or BASE), *args)
        self.last = d
        return [(x["trip_id"], x["local"], x["feed_time"], x["service_date"]) for x in d["departures"]]

    def test_calendar_day_includes_last_night(self):
        self.zones()
        got = self.deps("--stop", "P1", "--date", "2026-06-02", "--route", "1")
        self.assertEqual(got, [("NIGHT", "2026-06-02 00:30:00", "24:30:00", "2026-06-01"),
                               ("T1", "2026-06-02 08:00:00", "08:00:00", "2026-06-02")])
        # Saturday: Friday's night trip still runs; Monday: Sunday had none
        self.assertEqual([x[0] for x in self.deps("--stop", "P1", "--date", "2026-06-06", "--route", "1")], ["NIGHT", "T3"])
        self.assertEqual([x[0] for x in self.deps("--stop", "P1", "--date", "2026-06-01", "--route", "1")], ["T1"])

    def test_service_day(self):
        self.zones()
        got = self.deps("--stop", "P1", "--date", "2026-06-02", "--route", "1", "--service-day")
        self.assertEqual([(x[0], x[1]) for x in got], [("T1", "2026-06-02 08:00:00"), ("NIGHT", "2026-06-03 00:30:00")])

    def test_frequencies(self):
        self.zones()
        self.deps("--stop", "S1", "--date", "2026-06-02", "--route", "2")
        # first stop 06:00, 06:20, 06:40 exactly, then 07:00 to 07:50 every 10 minutes; S1 is 10 minutes later
        d = self.last["departures"]
        self.assertEqual([x["local"][11:16] for x in d],
                         ["06:10", "06:30", "06:50", "07:10", "07:20", "07:30", "07:40", "07:50", "08:00"])
        self.assertEqual([x["approximate"] for x in d], [False] * 3 + [True] * 6)

    def test_spec_example_for_exact_times(self):
        # end_time greater than the last departure but less than that plus the headway
        f = edit("frequencies.txt", "F1,06:00:00,07:00:00,1200,1\nF1,07:00:00,08:00:00,600,0\n", "F1,06:00:00,06:40:01,1200,1\n")
        self.zones()
        self.deps("--stop", "S1", "--date", "2026-06-02", "--route", "2", feed=f)
        self.assertEqual(len(self.last["departures"]), 3)

    def test_station_code_name_and_unknown(self):
        self.zones()
        path = self.zip(BASE)
        for stop, how, ids in (("STN", "stop_id", ["P1", "P2"]), ("101", "stop_code", ["P1"]), ("oak ave", "stop_name", ["S2"])):
            d = self.json("departures", path, "--stop", stop, "--date", "2026-06-02")
            self.assertEqual((d["matched_by"], [s["stop_id"] for s in d["stops"]]), (how, ids))
        code, _, err = self.run_cli("departures", path, "--stop", "oak", "--date", "2026-06-02")
        self.assertEqual(code, 2)
        self.assertIn("Oak Ave (S2)", err)

    def test_estimates_and_left_out(self):
        self.zones()
        got = self.deps("--stop", "S2", "--date", "2026-06-02")
        self.assertEqual(got, [("T1", "2026-06-02 08:10:00", "08:10:00", "2026-06-02")])
        self.assertTrue(self.last["departures"][0]["estimated"])
        got = self.deps("--stop", "S3", "--date", "2026-06-02")
        self.assertEqual([x[0] for x in got], ["T2"])
        self.assertIn("Left out", self.last["notes"][0])
        self.assertEqual(len(self.deps("--stop", "S3", "--date", "2026-06-02", "--all")), 3)

    def test_clock_changes(self):
        """Zero is noon minus 12 elapsed hours. Worked by hand for Toronto in 2026.

        8 March: noon EDT = 16:00 UTC, zero = 04:00 UTC = 23:00 EST on the 7th.
        1 November: noon EST = 17:00 UTC, zero = 05:00 UTC = 01:00 EDT.
        """
        self.zones()
        daily = edit("calendar.txt", "WK,1,1,1,1,1,0,0,20260504,20260828", "WK,1,1,1,1,1,1,1,20260101,20261231")
        head = daily["stop_times.txt"].splitlines()[0]

        def at(clock, day, **kw):
            f = dict(daily)
            f["stop_times.txt"] = "%s\nT1,%s,%s,P1,1,,,,\nT1,99:00:00,99:00:00,S3,2,,,,\n" % (head, clock, clock)
            args = ["--stop", "P1", "--date", day] + (["--service-day"] if kw.get("service") else [])
            self.deps(*args, feed=f)
            return [(x["local"], x["utc_offset"], x["service_date"], x["clock_shifted"]) for x in self.last["departures"]]
        self.assertEqual(at("01:30:00", "2026-03-08", service=True), [("2026-03-08 00:30:00", "-0500", "2026-03-08", True)])
        self.assertEqual(at("03:30:00", "2026-03-08", service=True), [("2026-03-08 03:30:00", "-0400", "2026-03-08", False)])
        self.assertEqual(at("00:30:00", "2026-11-01", service=True), [("2026-11-01 01:30:00", "-0400", "2026-11-01", True)])
        self.assertEqual(at("01:30:00", "2026-11-01", service=True), [("2026-11-01 01:30:00", "-0500", "2026-11-01", False)])
        # 00:30 on the 8th's service day is 23:30 on the 7th by the clock, so the 7th has two and the 8th none
        self.assertEqual([x[:1] + x[2:3] for x in at("00:30:00", "2026-03-07")],
                         [("2026-03-07 00:30:00", "2026-03-07"), ("2026-03-07 23:30:00", "2026-03-08")])
        self.assertEqual(at("00:30:00", "2026-03-08"), [])
        # 25:30 on the 7th: 24 h and 90 min after midnight EST on the 7th = 01:30 EST on the 8th
        self.assertEqual(at("25:30:00", "2026-03-08")[0][0], "2026-03-08 01:30:00")
        # 26:30 on the 7th falls into the skipped hour: riders see 03:30
        self.assertEqual(at("26:30:00", "2026-03-08")[0][0], "2026-03-08 03:30:00")

    def test_without_time_zone_data(self):
        import gtfs_query
        real = gtfs_query.get_zone
        gtfs_query.get_zone = lambda name: (None, "no-tzdata")
        self.addCleanup(setattr, gtfs_query, "get_zone", real)
        got = self.deps("--stop", "P1", "--date", "2026-06-02", "--route", "1")
        self.assertEqual([x[1] for x in got], ["2026-06-02 00:30:00", "2026-06-02 08:00:00"])
        self.assertIn("NOT applied", self.last["notes"][0])
        self.assertIsNone(self.last["departures"][0]["utc_offset"])


if __name__ == "__main__":
    unittest.main()
