"""Exit codes, output safety, first-use tips, and rows out of order at some size."""
import json
import os
import random
import subprocess
import sys
import unittest

from helper import BASE, ROOT, SCRIPTS, FeedCase, edit

CLI = os.path.join(SCRIPTS, "gtfs_check.py")


class Cli(FeedCase):
    def test_exit_codes(self):
        good, warn = self.zip(BASE), self.zip(edit("stops.txt", "S1,201", "S0,200,Old,43.66,-79.38,Z1,0,,,\nS1,201"))
        bad = self.zip(edit("trips.txt", "R2,XTRA,X1", "R9,XTRA,X1"))
        t = ("--today", "2026-06-01")
        self.assertEqual(self.run_cli("check", good, *t)[0], 0)
        self.assertEqual(self.run_cli("check", warn, *t)[0], 0)
        self.assertEqual(self.run_cli("check", warn, *t, "--fail-on", "warning")[0], 1)
        self.assertEqual(self.run_cli("check", bad, *t)[0], 1)
        self.assertEqual(self.run_cli("check", bad, *t, "--fail-on", "never")[0], 0)
        self.assertEqual(self.run_cli("service", good, "--date", "31/12/2026")[0], 2)
        code, out, err = self.run_cli("check", "missing.zip", "--json")
        self.assertEqual(code, 2)
        self.assertIn("missing.zip", json.loads(out)["error"])

    def test_text_output_of_every_command(self):
        a, b = self.zip(BASE), self.zip(edit("stop_times.txt", "T3,9:00:00,9:00:00", "T3,8:58:00,8:58:00"))
        for args, words in ((("summary", a, "--today", "2026-06-01"), "Example Transit"),
                            (("service", a, "--date", "2026-07-01", "--trips"), "added by calendar_dates.txt"),
                            (("departures", a, "--stop", "P1", "--date", "2026-06-02"), "24:30:00"),
                            (("check", a, "--today", "2026-06-01"), "0 kinds of error"),
                            (("diff", a, b), "35 retimed"), (("subset", a, "--route", "2"), "dry run"),
                            (("codes",), "BROKEN_REFERENCE"), (("tips",), "summary")):
            code, out, err = self.run_cli(*args)
            self.assertEqual(code, 0, err)
            self.assertIn(words, out)
            self.assertLess(max(map(len, out.splitlines())), 900)

    def test_control_characters_do_not_reach_the_terminal(self):
        f = edit("stops.txt", "Oak Ave", "Oak\x1b[2J Ave")
        f = edit("agency.txt", "Example Transit", "Ex\x1b]0;x\x07ample", f)
        path = self.zip(f)
        for args in (("summary", path), ("departures", path, "--stop", "S2", "--date", "2026-06-02"), ("diff", self.zip(BASE), path)):
            _, out, _ = self.run_cli(*args)
            self.assertNotIn("\x1b", out)
            self.assertNotIn("\x07", out)

    def test_unsorted_file_gives_the_same_answer(self):
        rng = random.Random(3)
        trips, rows = [], []
        for t in range(300):
            trips.append("R1,WK,Z%d,,0,," % t)
            at = 20000 + t * 60
            for k, s in enumerate(("P1", "S1", "S2", "S3")):
                c = "%d:%02d:%02d" % ((at + k * 300) // 3600, (at + k * 300) % 3600 // 60, (at + k * 300) % 60)
                rows.append("Z%d,%s,%s,%s,%d,,,," % (t, c, c, s if t != 7 or k != 2 else "S9", k + 1))
        f = dict(BASE)
        f["trips.txt"] += "\n".join(trips) + "\n"
        g = dict(f)
        f["stop_times.txt"] += "\n".join(rows) + "\n"
        rng.shuffle(rows)
        g["stop_times.txt"] += "\n".join(rows) + "\n"
        self.assertEqual(self.codes(f), self.codes(g))
        self.assertEqual(self.last["rows"]["stop_times.txt"], 1215)
        text = g["stop_times.txt"].splitlines()
        self.assertIn("S9", text[self.last["findings"][0]["samples"][0]["line"] - 1])
        d = self.json("diff", self.zip(f), self.zip(g))
        self.assertEqual((d["trips"]["added"], d["trips"]["removed"], d["trips"]["retimed"]), (0, 0, 0))

    def test_tips_once_on_stderr(self):
        env = dict(os.environ, LOCALAPPDATA=self.dir, XDG_CACHE_HOME=self.dir)
        for k in ("GTFS_CHECK_NO_TIPS", "CI"):
            env.pop(k, None)
        path = self.zip(BASE)

        def go(**extra):
            return subprocess.run([sys.executable, CLI, "summary", path, "--json"], env=dict(env, **extra),
                                  capture_output=True, text=True, encoding="utf-8", timeout=60)
        self.assertEqual(go(CI="1").stderr, "")
        first = go()
        self.assertIn("tips", first.stderr)
        json.loads(first.stdout)
        self.assertEqual(go().stderr, "")
        blocked = os.path.join(self.dir, "file")
        with open(blocked, "w"):
            pass
        r = go(LOCALAPPDATA=blocked, XDG_CACHE_HOME=blocked)
        self.assertEqual((r.returncode, r.stderr), (0, ""))

    def test_python_39_syntax(self):
        import ast
        for folder in (SCRIPTS, os.path.join(ROOT, "tests")):
            for n in os.listdir(folder):
                if n.endswith(".py"):
                    with open(os.path.join(folder, n), encoding="utf-8") as f:
                        ast.parse(f.read(), n, feature_version=(3, 9))


if __name__ == "__main__":
    unittest.main()
