"""diff and subset."""
import csv
import io
import os
import unittest
import zipfile

from helper import BASE, FeedCase, edit, flex_feed


def renumber(feed):
    """The same schedule with every route, stop, trip and service id replaced, and rows reversed."""
    f = {}
    maps = {}

    def new(kind, v):
        return v and maps.setdefault((kind, v), "%s-%d" % (kind, 900 - len(maps)))
    kinds = {"route_id": "r", "stop_id": "s", "parent_station": "s", "trip_id": "t", "service_id": "c",
             "from_stop_id": "s", "to_stop_id": "s"}
    for name, text in feed.items():
        if name in ("translations.txt", "notice_assignments.txt", "notices.txt", "trip_segments.txt"):
            continue
        rows = list(csv.reader(io.StringIO(text)))
        out = io.StringIO()
        w = csv.writer(out, lineterminator="\n")
        w.writerow(rows[0])
        for r in rows[:0:-1]:
            w.writerow([new(kinds[h], v) if h in kinds else v for h, v in zip(rows[0], r)])
        f[name] = out.getvalue()
    return f


class Diff(FeedCase):
    def diff(self, a, b, *args):
        return self.json("diff", self.zip(a), self.zip(b), *args)

    def test_same_feed(self):
        d = self.diff(BASE, BASE)
        t = d["trips"]
        self.assertEqual((t["retimed"], t["restopped"], t["added"], t["removed"]), (0, 0, 0, 0))
        # by hand: 17 weeks of 5 weekdays less 1 July = 84 dates, times 4 trips; 34 weekend days plus 1 July; one extra
        self.assertEqual(t["unchanged"], 84 * 4 + 35 + 1)
        self.assertEqual(d["matching"]["trip_ids"]["verdict"], "stable")

    def test_all_ids_renumbered(self):
        d = self.diff(BASE, renumber(BASE))
        t = d["trips"]
        self.assertEqual((t["unchanged"], t["retimed"], t["added"], t["removed"]), (372, 0, 0, 0))
        self.assertEqual(d["matching"]["trip_ids"]["verdict"], "mostly new ids")
        self.assertEqual(d["matching"]["routes"]["by_name"], 2)
        self.assertEqual((d["routes"]["added"], d["routes"]["removed"], d["stops"]["renamed"]), ([], [], []))
        # the unnamed node without coordinates cannot be matched, and is said to be so
        self.assertEqual([s["stop_id"] for s in d["stops"]["removed"]], ["NODE"])

    def retime(self, feed):
        return edit("stop_times.txt", "T2,08:20:00,08:20:00,S3,1,,,,1\nT2,08:35:00,08:35:00",
                    "T2,08:24:00,08:24:00,S3,1,,,,1\nT2,08:41:00,08:41:00", feed)

    def test_retimed(self):
        changed = self.retime(BASE)
        for b, by_id in ((changed, 84), (renumber(changed), 0)):
            t = self.diff(BASE, b)["trips"]
            self.assertEqual((t["retimed"], t["added"], t["removed"], t["unchanged"]), (84, 0, 0, 372 - 84))
            self.assertEqual((t["retimed_by_trip_id"], t["largest_shift_secs"]), (by_id, 360))

    def test_added_removed_and_route_table(self):
        b = edit("trips.txt", "R1,WK,T2,Central,1,B1,\n", "")
        b["stop_times.txt"] = "".join(ln + "\n" for ln in b["stop_times.txt"].splitlines() if not ln.startswith("T2"))
        d = self.diff(BASE, b)
        self.assertEqual((d["trips"]["removed"], d["trips"]["added"]), (84, 0))
        self.assertEqual([(r["route"], r["old_runs"] - r["new_runs"]) for r in d["trips"]["by_route"]], [("1", 84)])
        back = self.diff(b, BASE)
        self.assertEqual((back["trips"]["removed"], back["trips"]["added"]), (0, 84))

    def test_other_stops(self):
        b = edit("stop_times.txt", "T1,,,S2,3,,,2.2,0\n", "")
        for new in (b, renumber(b)):
            t = self.diff(BASE, new)["trips"]
            self.assertEqual((t["restopped"], t["retimed"], t["added"], t["removed"]), (84, 0, 0, 0))

    def test_changed_dates(self):
        b = edit("calendar_dates.txt", "WE,20260701,1\n", "WE,20260701,1\nWK,20260803,2\n")
        t = self.diff(BASE, b)["trips"]
        self.assertEqual((t["removed"], t["added"], t["unchanged"]), (4, 0, 368))

    def test_moved_renamed_and_changed(self):
        b = edit("stops.txt", "Oak Ave,43.6700", "Oak Avenue,43.6710")
        b = edit("routes.txt", "Elm Line,3,FFD700", "Elm Line,3,0000FF", b)
        d = self.diff(BASE, b)
        self.assertEqual(d["stops"]["renamed"], [{"stop_id": "S2", "from": "Oak Ave", "to": "Oak Avenue"}])
        self.assertAlmostEqual(d["stops"]["moved"][0]["metres"], 111, delta=1)
        self.assertEqual(d["routes"]["changed"][0]["changes"], {"route_color": ["FFD700", "0000FF"]})

    def test_reused_ids(self):
        b = dict(BASE)
        b["routes.txt"] = b["routes.txt"].replace("R1,A1,1,Elm Line", "Rx,A1,1,Elm Line").replace(
            "R2,A1,2,Loop", "R1,A1,2,Loop").replace("Rx,", "R2,")
        b["trips.txt"] = b["trips.txt"].replace("R1,", "Rx,").replace("R2,", "R1,").replace("Rx,", "R2,")
        d = self.diff(BASE, b)
        self.assertEqual(sorted(d["matching"]["routes"]["ids_reused"]), ["R1", "R2"])
        self.assertEqual(d["trips"]["unchanged"], 372)

    def test_no_shared_dates(self):
        b = {k: v.replace("202605", "202705").replace("202606", "202706").replace("202607", "202707").replace("202608", "202708")
             for k, v in BASE.items()}
        d = self.diff(BASE, b)
        self.assertEqual(d["compared"]["mode"], "typical week")
        t = d["trips"]
        self.assertEqual((t["unchanged"], t["added"], t["removed"]), (5 * 4 + 2, 0, 0))
        self.assertIn("share no service date", d["notes"][0])
        self.assertIsNone(self.diff(BASE, b, "--align", "dates")["trips"])


class Subset(FeedCase):
    def cut(self, feed, *args, code=0):
        src, out = self.zip(feed), os.path.join(self.dir, "out%d.zip" % self.n)
        with open(src, "rb") as f:
            before = f.read()
        self.rep = self.json("subset", src, "--out", out, *args, code=code)
        with open(src, "rb") as f:
            self.assertEqual(f.read(), before)
        with zipfile.ZipFile(out) as z:
            return out, {n: z.read(n).decode() for n in z.namelist()}

    def rows(self, text):
        return list(csv.DictReader(io.StringIO(text)))

    def test_route(self):
        out, f = self.cut(BASE, "--route", "2")
        self.assertEqual({r["trip_id"] for r in self.rows(f["stop_times.txt"])}, {"F1", "X1"})
        # the station keeps its other platform and node, because its pathways need them
        self.assertEqual({r["stop_id"] for r in self.rows(f["stops.txt"])}, {"STN", "P1", "P2", "ENT", "NODE", "S1"})
        # F_Z2 needs zone Z2, which is gone. Without its rules it would apply to every trip, so it goes too
        self.assertEqual({r["fare_id"] for r in self.rows(f["fare_attributes.txt"])}, {"F_ALL", "F_R2"})
        self.assertNotIn("shapes.txt", f)
        self.assertEqual({r["notice_id"] for r in self.rows(f["notice_assignments.txt"])}, {"N2"})
        self.assertNotIn("trip_segments.txt", f)
        self.assertEqual(self.rep["verify"]["new_errors"], [])
        errors = [x["code"] for x in self.json("check", out, "--today", "2026-06-01")["findings"] if x["severity"] == "error"]
        self.assertEqual(errors, [])

    def test_dates_give_the_same_departures(self):
        self.zones()
        out, f = self.cut(BASE, "--from", "2026-06-15", "--to", "2026-07-02")
        src = self.zip(BASE)
        for day, inside in (("2026-06-16", 1), ("2026-06-20", 1), ("2026-07-01", 1), ("2026-07-02", 1), ("2026-07-06", 0)):
            for stop in ("P1", "S3"):
                a = self.json("departures", src, "--stop", stop, "--date", day, "--service-day")["departures"]
                b = self.json("departures", out, "--stop", stop, "--date", day, "--service-day")["departures"]
                self.assertEqual(b, a if inside else [], (stop, day))
        cal = {r["service_id"]: (r["start_date"], r["end_date"]) for r in self.rows(f["calendar.txt"])}
        self.assertEqual(cal["WK"], ("20260615", "20260702"))
        self.assertEqual(self.rows(f["feed_info.txt"])[0]["feed_end_date"], "20260702")

    def test_service_that_only_lives_by_exceptions(self):
        f = edit("calendar_dates.txt", "XTRA,20260620,1\n", "XTRA,20260620,1\nWK,20260912,1\n")
        f = edit("feed_info.txt", "20260830", "20260912", f)
        _, got = self.cut(f, "--from", "2026-09-01")
        self.assertNotIn("calendar.txt", got)
        self.assertEqual(self.rows(got["calendar_dates.txt"]), [{"service_id": "WK", "date": "20260912", "exception_type": "1"}])

    def test_flex_group_keeps_its_stops(self):
        f = flex_feed()
        f["routes.txt"] += "R3,A1,3,On demand,3,,\n"
        f["trips.txt"] = f["trips.txt"].replace("R2,WK,DR1", "R3,WK,DR1")
        _, got = self.cut(f, "--route", "3")
        self.assertEqual({r["stop_id"] for r in self.rows(got["stops.txt"])}, {"S2", "S3"})
        self.assertIn("locations.geojson", got)
        self.assertEqual(self.rep["verify"]["new_errors"], [])

    def test_quotes_and_unknown_columns_survive(self):
        f = dict(BASE)
        f["stops.txt"] = "".join(ln + (",my_field\n" if i == 0 else ',"a ""b"", c"\n') for i, ln in enumerate(f["stops.txt"].splitlines()))
        _, got = self.cut(f, "--route", "R1")
        r = next(r for r in self.rows(got["stops.txt"]) if r["stop_id"] == "S1")
        self.assertEqual((r["stop_name"], r["my_field"]), ("Elm St, North Side", 'a "b", c'))

    def test_refusals(self):
        src = self.zip(BASE)
        for args in ([], ["--route", "99"], ["--route", "2", "--from", "2027-01-01"], ["--agency", "Nobody"],
                     ["--route", "2", "--out", src], ["--from", "2026-06-10", "--to", "2026-06-01"]):
            self.assertEqual(self.run_cli("subset", src, *args)[0], 2, args)
        self.assertEqual(self.run_cli("subset", src, "--route", "2", "--out", src, "--force")[0], 2)
        out = os.path.join(self.dir, "x.zip")
        with open(out, "w") as f:
            f.write("mine")
        self.assertEqual(self.run_cli("subset", src, "--route", "2", "--out", out)[0], 2)
        with open(out) as f:
            self.assertEqual(f.read(), "mine")
        self.assertEqual(self.run_cli("subset", src, "--route", "2", "--out", out, "--force")[0], 0)
        self.assertEqual([n for n in os.listdir(self.dir) if n.endswith(".tmp")], [])

    def test_dry_run_and_same_bytes(self):
        src = self.zip(BASE)
        before = sorted(os.listdir(self.dir))
        d = self.json("subset", src, "--route", "2")
        self.assertIsNone(d["written"])
        self.assertEqual(sorted(os.listdir(self.dir)), before)
        a, _ = self.cut(BASE, "--route", "2")
        self.assertEqual({k: v for k, v in d["kept"].items()}, self.rep["kept"])
        b, _ = self.cut(BASE, "--route", "2")
        with open(a, "rb") as x, open(b, "rb") as y:
            self.assertEqual(x.read(), y.read())


if __name__ == "__main__":
    unittest.main()
