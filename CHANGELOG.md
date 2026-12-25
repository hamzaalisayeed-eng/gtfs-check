# Changelog

## 1.0.0 - 2026-12-24

First release.

- `summary`, `service` and `departures`: what is in a feed, what runs on a date and why, and what leaves a stop,
  with times past midnight, time zones, clock changes and `frequencies.txt` handled.
- `check`: findings with a stable code, line, reason and fix, and a list of what could not be checked.
- `diff`: compares schedules by route, stops, times, headways and dates, so renumbered trips are not reported as changes.
- `subset`: cuts out routes, agencies or dates into a new feed and checks the result.
- Every command reports damaged rows in its output, in `--json` and in the exit code. `subset` refuses such a feed unless told.
- `codes`, `doctor` and `tips`.
