#!/usr/bin/env python3
"""gtfs-check: look into, check, compare and cut GTFS Schedule feeds. Python 3.9+, standard library only.

Feeds are only ever read; `subset --out` is the one command that writes a file, always a new one.

Exit codes: 0 done, 1 done, but with findings at or above --fail-on (check), damaged rows that may make the answer wrong
(every other command) or new errors in the new feed (subset), 2 the command could not run, 130 interrupted.
"""
import argparse
import contextlib
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import gtfs_diff  # noqa: E402
import gtfs_query  # noqa: E402
import gtfs_rules  # noqa: E402
import gtfs_subset  # noqa: E402
from gtfs_feed import MAX_TOTAL, TIMES, Feed, FeedError, feed_today, get_zone, user_date  # noqa: E402
from gtfs_schema import REVISION  # noqa: E402

VERSION = "1.0.0"
TIPS = """gtfs-check tips (shown once; `gtfs_check.py tips` repeats them):
- Start with `summary`, then `check`. Fix errors first; one bad export step often explains hundreds of them.
- Before publishing a new version, run `diff old.zip new.zip` and see whether the route table matches the plan.
- `check` does not replace the official MobilityData validator. Run that too before you publish.{tz}"""


def clean(text, limit=0):
    """Feed text made safe for a terminal: no control characters."""
    s = "".join(c if c.isprintable() else "?" for c in str(text))
    return s[:limit - 1] + "~" if limit and len(s) > limit else s


def say(*parts):
    print(*parts)


def table(rows, head):
    rows = [[clean(c, 48) for c in r] for r in rows]
    width = [max(len(str(x)) for x in col) for col in zip(head, *rows)]
    for r in [head] + rows:
        say("  " + "  ".join(str(c).ljust(w) for c, w in zip(r, width)).rstrip())


def notes(items):
    for n in items:
        say("note: " + clean(n))


def problems(items):
    """What the reader had to skip or guess, before the answer that it may spoil."""
    bad = [x for x in items if x["affects_answer"]]
    if bad:
        say("PROBLEM: parts of the feed are damaged, so the answer below may be wrong or incomplete. Run check for the details.")
    for x in items:
        s = x["samples"][0] if x["samples"] else {}
        say("  %s%s%s: %s x%d%s" % (x["feed"] + " feed, " if x.get("feed") else "", clean(x["file"]),
                                    " line %d" % s["line"] if "line" in s else "", x["code"], x["count"],
                                    " (%s)" % clean(s["detail"], 160) if s.get("detail") else ""))


def more(total, shown):
    if total > shown:
        say("  ... and %d more (--limit N, or --json for all)" % (total - shown))


# ---------------------------------------------------------------- output

def show_summary(d, a):
    for x in d["agencies"][:a.limit]:
        say("agency   %s (id %s), %s, %d routes" % (clean(x["name"]), clean(x["agency_id"]) or "-", clean(x["timezone"]), x["routes"]))
    more(len(d["agencies"]), a.limit)
    c = d["counts"]
    say("size     %d routes (%s), %s, %d trips, %d stop times" % (
        c["routes"], ", ".join("%d %s" % (n, clean(k)) for k, n in d["route_types"].items()),
        ", ".join("%d %s" % (n, k) for k, n in c["stops.txt"].items()) or "no stops", c["trips"], c["stop_times"]))
    s = d["service"]
    if s:
        left = s["days_left"]
        say("service  %s to %s, %d dates with service, from %s; %s" % (
            s["first"], s["last"], s["days_with_service"], " + ".join(s["calendar_files"]),
            "%d days left after %s" % (left, d["today"]) if left >= 0 else "ENDED %d days before %s" % (-left, d["today"])))
    else:
        say("service  no trip runs on any date")
    f = d["feed_info"]
    if f:
        say("feed     version %s, publisher %s, period %s to %s" % tuple(clean(f[k]) or "-" for k in (
            "feed_version", "feed_publisher_name", "feed_start_date", "feed_end_date")))
    if d["typical_trips"]:
        say("typical  trips on days with service, %s to %s: %s" % (d["typical_period"][0], d["typical_period"][1], ", ".join(
            "%s %g" % x for x in d["typical_trips"].items())))
    say("next     " + ", ".join("%s %s: %d" % (x["weekday"], x["date"][5:], x["trips"]) for x in d["next_14_days"][:7]))
    u = d["unusual_days"]
    if u:
        say("unusual  dates in that period with under half or over twice the usual trips for the weekday (holidays, or mistakes):")
        table([(x["date"], x["weekday"], x["trips"], "%g" % x["usual"]) for x in u[:a.limit]], ("date", "day", "trips", "usual"))
        more(len(u), a.limit)
    notes(d["notes"])


def show_service(d, a):
    say("%s %s: %d trips on %d routes%s" % (
        d["weekday"], d["date"], d["trips"], len(d["routes"]),
        "" if d["usual_for_weekday"] is None else " (median of %d other %ss: %g)" % (
            d["weekdays_compared"], d["weekday"], d["usual_for_weekday"])))
    if d["services"]:
        say("services running:")
        table([(x["service_id"], x["trips"], x["why"]) for x in d["services"][:a.limit]], ("service_id", "trips", "why"))
        more(len(d["services"]), a.limit)
    if d["removed"]:
        say("normally runs, cancelled on this date by calendar_dates.txt:")
        table([(x["service_id"], x["trips"]) for x in d["removed"][:a.limit]], ("service_id", "trips"))
        more(len(d["removed"]), a.limit)
    if d["routes"]:
        say("trips by route:")
        table([(x["route"], x["route_id"], x["trips"]) for x in d["routes"][:a.limit]], ("route", "route_id", "trips"))
        more(len(d["routes"]), a.limit)
    if d["trip_list"] is not None:
        say("trips:")
        table([(x["trip_id"], x["route_id"], x["service_id"], x["headsign"]) for x in d["trip_list"][:a.limit]],
              ("trip_id", "route_id", "service_id", "headsign"))
        more(len(d["trip_list"]), a.limit)
    notes(d["notes"])


def show_departures(d, a):
    names = sorted({x["name"] for x in d["stops"]})
    clocks = sorted({x["timezone"] for x in d["departures"] or d["stops"]}) or [d["timezone"]]
    say("%s, %s %s, %s: %d departures" % (clean(" / ".join(names[:3])), d["mode"], d["date"], clean(" + ".join(clocks)), len(d["departures"])))
    say("stops (matched by %s): %s" % (d["matched_by"], ", ".join(clean(x["stop_id"]) for x in d["stops"][:20])))
    rows = []
    for x in d["departures"][:a.limit]:
        flags = [f for f, on in (("~every %ds" % (x["headway_secs"] or 0), x["approximate"]), ("est", x["estimated"]),
                                 ("clock change", x["clock_shifted"]), ("by request", x["by_request"]), (x["timezone"], len(clocks) > 1)) if on]
        local = x["local"] if x["local"][:10] != d["date"] or d["mode"] == "service day" else x["local"][11:]
        rows.append((local, x["feed_time"], x["service_date"], x["route"], x["headsign"], x["stop_id"], x["trip_id"], ", ".join(flags)))
    if rows:
        table(rows, ("local", "feed time", "service day", "route", "headsign", "stop", "trip", "flags"))
        more(len(d["departures"]), a.limit)
    notes(d["notes"])


def show_check(d, a):
    c = d["counts"]
    say("%d kinds of error, %d of warning, %d of info (as of %s)" % (c["error"], c["warning"], c["info"], d["today"]))
    if not d["complete"]:
        say("INCOMPLETE: these were NOT checked: " + clean("; ".join(d["not_checked"])))
    shown = [f for f in d["findings"] if a.info or f["severity"] != "info"]
    for f in shown:
        say("")
        say("%s %s  %s%s  x%d" % (f["severity"].upper(), f["code"], clean(f["file"]),
                                  " " + f["field"] if f["field"] else "", f["count"]))
        say("  " + f["why"])
        for s in f["samples"][:a.samples]:
            bits = [] if "line" not in s else ["line %d" % s["line"]]
            if "value" in s:
                bits.append("'%s'" % clean(s["value"], 80))
            if "detail" in s:
                bits.append(clean(s["detail"], 200))
            if bits:
                say("  - " + ", ".join(bits))
        say("  fix: " + f["fix"])
    if len(shown) < len(d["findings"]):
        say("")
        say("info (--info for details): " + ", ".join("%s %s x%d" % (f["code"], clean(f["file"]), f["count"])
                                                       for f in d["findings"] if f["severity"] == "info"))
    say("")
    notes(d["notes"])
    say("Not covered: " + "; ".join(d["outside_scope"]) + ". Use the MobilityData validator for a full check.")


def show_diff(d, a):
    def span(x):
        return " to ".join(x) if x else "none"
    say("service  old %s | new %s" % (span(d["old_service"]), span(d["new_service"])))
    m = d["matching"]
    r, s = d["routes"], d["stops"]
    say("routes   %d -> %d: %d added, %d removed, %d changed  (matched %d by id, %d by name)" % (
        r["old"], r["new"], len(r["added"]), len(r["removed"]), len(r["changed"]), m["routes"]["by_id"], m["routes"]["by_name"]))
    for label, sign in (("added", "+"), ("removed", "-")):
        for x in r[label][:a.limit]:
            say("  %s %s (%s)" % (sign, clean(x["route"]), clean(x["route_id"])))
        more(len(r[label]), a.limit)
    for x in r["changed"][:a.limit]:
        say("  ~ %s: %s" % (clean(x["route"]), clean("; ".join("%s '%s' -> '%s'" % (k, v[0], v[1]) for k, v in x["changes"].items()), 160)))
    more(len(r["changed"]), a.limit)
    say("stops    %d -> %d: %d added, %d removed, %d moved over 25 m, %d renamed  (matched %d by id, %d by name and place, %d by code)" % (
        s["old"], s["new"], len(s["added"]), len(s["removed"]), len(s["moved"]), len(s["renamed"]),
        m["stops"]["by_id"], m["stops"]["by_name_and_place"], m["stops"]["by_code"]))
    for label, sign in (("added", "+"), ("removed", "-")):
        for x in s[label][:a.limit]:
            say("  %s %s (%s)" % (sign, clean(x["name"]), clean(x["stop_id"])))
        more(len(s[label]), a.limit)
    for x in s["moved"][:a.limit]:
        say("  ~ %s (%s) moved %d m" % (clean(x["name"]), clean(x["stop_id"]), x["metres"]))
    for x in s["renamed"][:a.limit]:
        say("  ~ %s: '%s' -> '%s'" % (clean(x["stop_id"]), clean(x["from"]), clean(x["to"])))
    t = d["trips"]
    if t:
        c = d["compared"]
        say("trips    compared over %s, counted per trip and date" % (
            "%s to %s" % (c["from"], c["to"]) if c["mode"] == "shared dates" else "one typical week each (%s vs %s)" % (c["old_week"], c["new_week"])))
        say("  %d -> %d: %d unchanged, %d retimed, %d with another headway, %d with other stops, %d added, %d removed" % (
            t["old_runs"], t["new_runs"], t["unchanged"], t["retimed"], t["headway_changed"], t["restopped"], t["added"], t["removed"]))
        if (t["old_departures"], t["new_departures"]) != (t["old_runs"], t["new_runs"]):
            say("  departures, with every one that a headway gives: %d -> %d" % (t["old_departures"], t["new_departures"]))
        if t["retimed"]:
            say("  retimed: median change %.1f min, largest %.1f min; %d matched by trip_id, %d inferred from the nearest time" % (
                t["median_shift_secs"] / 60, t["largest_shift_secs"] / 60, t["retimed_by_trip_id"], t["retimed_inferred"]))
        if t["by_route"]:
            keys = ("old_runs", "new_runs", "retimed", "headway_changed", "restopped", "added", "removed", "old_departures", "new_departures")
            table([[x["route"]] + [x[k] for k in keys] for x in t["by_route"][:a.limit]],
                  ("route", "old", "new", "retimed", "headway", "other stops", "added", "removed", "old dep.", "new dep."))
            more(len(t["by_route"]), a.limit)
        for e in t["retimed_examples"][:3]:
            say("  e.g. route %s: %s -> %s, largest change %+.1f min, %d days" % (
                clean(e["route"]), e["old_start"], e["new_start"], e["largest_shift_secs"] / 60, e["days"]))
        for e in t["headway_examples"][:5]:
            say("  headway of route %s, trip %s: %s -> %s; %d -> %d departures a day, %d days" % (
                clean(e["route"]), clean(e["old_trip"]), e["old_headway"], e["new_headway"], e["old_departures"],
                e["new_departures"], e["days"]))
        for word in ("removed", "added"):
            for e in t[word + "_examples"][:3]:
                say("  %s: route %s, trip %s%s, starts %s, %d days" % (
                    word, clean(e["route"]), clean(e["trip_id"]), " (or one of %d alike)" % e["one_of"] if e["one_of"] > 1 else "",
                    e["start"], e["days"]))
        v = m["trip_ids"]
        say("trip ids %s: %d of %d old ids are in the new feed, %d of those with the same route and stops" % (
            v["verdict"], v["in_both"], v["old"], v["same_id_same_route_and_stops"]))
    notes(d["notes"])


def show_subset(d, a):
    say(("wrote %s" % d["written"]) if d["written"] else "dry run: nothing written. Add --out FILE.zip to write it")
    say("%d routes, %d trips" % (len(d["routes"]), d["trips"]))
    table([(n, k, d["dropped"].get(n, 0)) for n, k in d["kept"].items()], ("file", "rows kept", "rows dropped"))
    v = d["verify"]
    if v:
        say("checked the new feed: %d kinds of error, %d that the input did not have%s" % (
            v["errors"], len(v["new_errors"]), ": " + ", ".join(v["new_errors"]) if v["new_errors"] else ""))
    notes(d["notes"])


# ---------------------------------------------------------------- commands

def open_feed(path, a, which=None):
    feed = Feed(path, a.max_size_mb << 20)
    a.feeds.append((which, feed))
    return feed


def trouble(a):
    """The reading problems of every feed that the command opened."""
    return [dict(x, feed=which) if which else x for which, feed in a.feeds for x in feed.trouble()]


def cmd_check(a):
    with open_feed(a.feed, a) as f:
        d = gtfs_rules.check(f, a.today, a.expiry_days, a.samples)
    level = gtfs_rules.SEVERITIES.index(a.fail_on) if a.fail_on != "never" else -1
    failed = any(gtfs_rules.SEVERITIES.index(x["severity"]) <= level for x in d["findings"])
    return d, show_check, 1 if failed else 0


def cmd_subset(a):
    with open_feed(a.feed, a) as f:
        d = gtfs_subset.subset(f, a.out, a.route, a.agency, user_date(a.start) if a.start else None,
                               user_date(a.end) if a.end else None, a.force, a.despite_damage)
        d["verify"] = None
        code = 0
        if d["written"]:
            day = a.today or a.start
            if not day:
                day = feed_today(f)[0].isoformat()
            before = {(x["code"], x["file"], x["field"]) for x in gtfs_rules.check(f, day)["findings"]}
            with Feed(d["written"], a.max_size_mb << 20) as g:
                after = [x for x in gtfs_rules.check(g, day)["findings"] if x["severity"] == "error"]
            new = ["%s %s" % (x["code"], x["file"]) for x in after
                   if (x["code"], x["file"], x["field"]) not in before and x["code"] != "FEED_EXPIRED"]
            d["verify"] = {"errors": len(after), "new_errors": new}
            code = 1 if new else 0
    return d, show_subset, code


def cmd_summary(a):
    with open_feed(a.feed, a) as f:
        return gtfs_query.summary(f, a.today), show_summary, 0


def the_date(a, f):
    return user_date(a.date) if a.date else feed_today(f)[0]


def cmd_service(a):
    with open_feed(a.feed, a) as f:
        return gtfs_query.service(f, the_date(a, f), a.route, a.trips), show_service, 0


def clock(text):
    if text is None:
        return None
    v = TIMES[text if text.count(":") == 2 else text + ":00"]
    if v < 0:
        raise FeedError("'%s' is not a time. Use HH:MM" % text)
    return v


def cmd_departures(a):
    with open_feed(a.feed, a) as f:
        return gtfs_query.departures(f, a.stop, the_date(a, f), a.route, clock(a.start), clock(a.end), a.service_day,
                                     a.all), show_departures, 0


def cmd_diff(a):
    with open_feed(a.old, a, "old") as x, open_feed(a.new, a, "new") as y:
        return gtfs_diff.diff(x, y, a.align), show_diff, 0


def cmd_codes(a):
    d = {"codes": {k: {"severity": s, "why": w, "fix": f} for k, (s, w, f) in gtfs_rules.CODES.items()}}

    def show(d, a):
        for k, v in d["codes"].items():
            say("%-8s%s: %s" % (v["severity"], k, v["why"]))
    return d, show, 0


def cmd_doctor(a):
    zone, problem = get_zone("America/New_York")
    d = {"version": VERSION, "python": sys.version.split()[0], "python_ok": sys.version_info >= (3, 9),
         "time_zones": problem is None, "spec": REVISION}

    def show(d, a):
        say("gtfs-check %s, Python %s %s" % (VERSION, d["python"], "ok" if d["python_ok"] else "TOO OLD, 3.9 or later is needed"))
        say("time zones " + ("ok" if d["time_zones"] else "MISSING: departures ignore clock changes and zone names are not checked. Run: %s -m pip install tzdata" % os.path.basename(sys.executable)))
        say("checked against the GTFS Schedule reference of " + REVISION)
    return d, show, 0 if d["python_ok"] and d["time_zones"] else 1


def tips():
    tz = "" if get_zone("America/New_York")[1] is None else \
        "\n- Python has no time zone data here, so clock changes are ignored. Fix: python -m pip install tzdata"
    return TIPS.format(tz=tz)


def first_run():
    """Print the tips once per user, on stderr. Never fails, and stays quiet in CI."""
    if os.environ.get("GTFS_CHECK_NO_TIPS") or os.environ.get("CI"):
        return
    base = os.environ.get("LOCALAPPDATA") if os.name == "nt" else os.environ.get("XDG_CACHE_HOME")
    folder = os.path.join(base or os.path.join(os.path.expanduser("~"), ".cache"), "gtfs-check")
    try:
        os.makedirs(folder, exist_ok=True)
        with open(os.path.join(folder, "tips-shown"), "x"):
            pass
        print(tips(), file=sys.stderr)
    except (OSError, ValueError):
        pass


def parser():
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--json", action="store_true", help="print JSON with everything, nothing shortened")
    common.add_argument("--limit", type=int, default=20, help="rows per list in the text output (default 20)")
    common.add_argument("--max-size-mb", type=int, default=MAX_TOTAL >> 20, help="refuse feeds that unpack to more than this")
    p = argparse.ArgumentParser(prog="gtfs_check.py", description="Look into, check, compare and cut GTFS Schedule feeds "
                                "(a .zip or a folder). Feeds are never changed.",
                                epilog="Exit codes: 0 fine, 1 done but with findings at or above --fail-on, damaged rows or "
                                "new errors, 2 could not run.")
    p.add_argument("--version", action="version", version=VERSION)
    sub = p.add_subparsers(dest="cmd", required=True)

    def cmd(name, fn, text, feed=True):
        s = sub.add_parser(name, parents=[common], help=text, description=text)
        s.set_defaults(fn=fn)
        if feed:
            s.add_argument("feed", help="GTFS .zip or folder")
        return s
    s = cmd("summary", cmd_summary, "agencies, sizes, service span, trips by date, unusual dates")
    s.add_argument("--today", help="date to count from (default: today in the agency's time zone)")
    s = cmd("service", cmd_service, "which services and trips run on a date, and why")
    s.add_argument("--date", help="YYYY-MM-DD (default: today in the agency's time zone)")
    s.add_argument("--route", action="append", help="route_id or short name; repeatable")
    s.add_argument("--trips", action="store_true", help="list every trip")
    s = cmd("departures", cmd_departures, "departures from a stop on a date")
    s.add_argument("--stop", required=True, help="stop_id, stop_code or exact stop name; a station covers its platforms")
    s.add_argument("--date", help="YYYY-MM-DD (default: today in the agency's time zone)")
    s.add_argument("--route", action="append", help="route_id or short name; repeatable")
    s.add_argument("--from", dest="start", help="HH:MM, inclusive")
    s.add_argument("--to", dest="end", help="HH:MM, exclusive")
    s.add_argument("--service-day", action="store_true", help="list one GTFS service day (times may pass 24:00) "
                   "instead of midnight to midnight")
    s.add_argument("--all", action="store_true", help="include trip ends and stops without boarding")
    s = cmd("check", cmd_check, "find errors and likely mistakes")
    s.add_argument("--today", help="date for the expiry checks (default: today in the agency's time zone)")
    s.add_argument("--expiry-days", type=int, default=7, help="warn when service ends within this many days (default 7)")
    s.add_argument("--fail-on", choices=("error", "warning", "info", "never"), default="error", help="exit 1 from this severity up")
    s.add_argument("--samples", type=int, default=5, help="examples per finding (default 5)")
    s.add_argument("--info", action="store_true", help="show info findings in full")
    s = cmd("diff", cmd_diff, "what changed between two versions of a feed", feed=False)
    s.add_argument("old")
    s.add_argument("new")
    s.add_argument("--align", choices=("auto", "dates", "week"), default="auto", help="compare the shared dates, or a "
                   "typical week of each; auto uses shared dates when there are any")
    s = cmd("subset", cmd_subset, "write a smaller feed with only some routes or dates (dry run without --out)")
    s.add_argument("--route", action="append", help="route_id or short name to keep; repeatable")
    s.add_argument("--agency", action="append", help="agency_id or exact name to keep; repeatable")
    s.add_argument("--from", dest="start", help="first service date to keep")
    s.add_argument("--to", dest="end", help="last service date to keep")
    s.add_argument("--out", help="new .zip to write")
    s.add_argument("--force", action="store_true", help="replace --out if it exists")
    s.add_argument("--despite-damage", action="store_true", help="write even if rows of the input may be lost or misread")
    s.add_argument("--today", help=argparse.SUPPRESS)
    cmd("codes", cmd_codes, "list every finding code", feed=False)
    cmd("doctor", cmd_doctor, "check Python and time zone data", feed=False)
    cmd("tips", None, "show the first-use tips again", feed=False)
    return p


def main(argv=None):
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
    a = parser().parse_args(argv)
    if a.cmd == "tips":
        print(tips())
        return 0
    a.limit = max(0, a.limit)
    a.feeds = []
    try:
        d, show, code = a.fn(a)
        found = trouble(a)
        if a.cmd != "check" and a.feeds:        # check has them among its findings
            d["problems"] = found
            if any(x["affects_answer"] for x in found):
                code = max(code, 1)
    except (FeedError, OSError) as e:
        found = trouble(a)
        if a.json:
            print(json.dumps({"error": str(e), "problems": found}, ensure_ascii=False))
        print("gtfs-check: " + clean(e), file=sys.stderr)
        if found and a.cmd != "check":
            with contextlib.redirect_stdout(sys.stderr):
                problems(found)
        return 2
    except KeyboardInterrupt:
        return 130
    try:
        if a.json:
            print(json.dumps(d, ensure_ascii=False, indent=1))
        else:
            problems(d.get("problems") or ())
            show(d, a)
        sys.stdout.flush()
    except BrokenPipeError:
        os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
        return code
    first_run()
    return code


if __name__ == "__main__":
    sys.exit(main())
