# gtfs-check

A Claude Code skill for GTFS Schedule feeds, the zip files in which transit agencies publish their timetables. It tells
you what is in a feed, what runs on a date, when things leave a stop, what is wrong, and what changed since the last version.
It can also cut a smaller feed out of a big one.

A language model reading these files directly gets the hard parts wrong: two calendar files that override each other,
trips at 25:30, headway trips, clock changes, and a `stop_times.txt` with millions of rows. Here a script does those parts,
and the skill tells Claude which command fits the question and how to report the answer.

| Command | What it does |
|---|---|
| `summary` | Agencies, routes, stops, service span, typical trips per weekday, dates that look unusual |
| `service` | Services and trips on a date, and why: weekly pattern, added, or removed by an exception |
| `departures` | Departures from a stop or station by the clock there, including last night's trips after midnight, headways and clock changes |
| `check` | About 80 kinds of finding, each with a code, line, reason and fix |
| `diff` | What riders would notice between two versions, headways included, even when every trip id was renumbered |
| `subset` | A new feed with only some routes, agencies or dates, checked after writing |

Python 3.9+, standard library only. No network access, keys or telemetry. Feeds are never changed.

**It does not replace the official validator.** The [MobilityData GTFS Validator](https://github.com/MobilityData/gtfs-validator)
covers much more of the spec, and agencies and consumers go by its report. Use that before you publish, and this
for quick answers, comparisons and cuts in between.

## Install

```bash
npx skills add hamzaalisayeed-eng/gtfs-check
```

Or as a plugin, inside Claude Code:

```
/plugin marketplace add hamzaalisayeed-eng/gtfs-check
/plugin install gtfs-check@gtfs-check
```

Or copy `skills/gtfs-check` into `~/.claude/skills/` (all projects) or `.claude/skills/` (one project).

Then check it: `python <skill folder>/scripts/gtfs_check.py doctor`

## Quick start

Ask Claude something like:

- "What's in this GTFS feed, and when does it run out?"
- "Does route 12 run on 1 January? Why not?"
- "Compare last month's feed with this one and tell me which routes lost trips."

Or use the script directly (`python3` on macOS and Linux if `python` is missing). A feed is a `.zip` or a folder.

```bash
python gtfs_check.py summary feed.zip
python gtfs_check.py service feed.zip --date 2026-12-25
python gtfs_check.py departures feed.zip --stop "Central Station" --date 2026-12-25 --from 07:00 --to 09:00
python gtfs_check.py check feed.zip
python gtfs_check.py diff old.zip new.zip
python gtfs_check.py subset feed.zip --route 12 --from 2027-01-01 --to 2027-01-31 --out small.zip
```

All commands take `--json`. Exit codes: 0 fine; 1 done, but `check` has findings at or above `--fail-on`, or parts of the feed
were damaged so that the answer may be wrong; 2 could not run.

## Best practices

- **Good for:** a feed you just received, a "why is my bus missing" question, a look before publishing, a small test feed.
  **Not for:** GTFS Realtime, trip planning, or proof that a feed meets the spec.
- **Set up time zone data** if `doctor` says it is missing, which is common on Windows: `python -m pip install tzdata`. Without it
  departures ignore clock changes and zone names are not checked.
- **Name the date.** "Sunday" is vague around holidays; "Sunday 27 December" is not.
- **Compare before you publish.** Check that the route table in `diff` shows the change you planned and nothing else.
- **Fix the cause, not the rows.** Hundreds of findings with one code usually come from one export setting.
- **Common mistake:** reading "0 errors" as "valid". See [Limitations](#limitations).

Prompts that work well: "Check feed.zip, group the errors by cause and tell me what to fix first." "Which dates in the next two
months have unusual service, and are they holidays?" "Cut out routes A and G for January and confirm nothing broke."

## What it does with awkward feeds

- **Unreadable parts are reported as unknown.** If a file breaks off at a bad quote, you get the line where that record starts and a
  list of checks that did not run, never a pass.
- **Damaged rows are never dropped in silence.** One unclosed quote can swallow half of `trips.txt`. Every command then starts its
  answer with `PROBLEM`, lists the rows under `problems` in `--json`, and exits 1. `subset` writes nothing unless you add
  `--despite-damage`.
- **One fault, one finding.** The tests plant over 60 faults one at a time and require exactly the expected codes, so a stray space does
  not turn into a list of broken references.
- **"Today" is the agency's today**, not the computer's.
- **Zip safety.** Nothing is extracted. Size, compression ratio, entry count and line length are limited, and control characters in
  feed text do not reach your terminal.

## Measured

A synthetic feed of 1,000,000 stop times (40,000 trips, 5,000 stops), Windows 11 PC, Python 3.14. The PC was busy with other
work, so the elapsed times are on the slow side:

| Command | Elapsed | CPU time | Peak memory |
|---|---|---|---|
| `summary` | 10 s | 3 s | 40 MB |
| `service` | 1 s | 1 s | 41 MB |
| `departures` | 21 s | 10 s | 62 MB |
| `check` | 19 s | 13 s | 61 MB |
| `check`, rows in random order | 36 s | 24 s | 190 MB |
| `diff`, two versions with almost every trip changed | 64 s | 37 s | 136 MB |
| `subset`, one route, including both checks | 37 s | 23 s | 62 MB |

MBTA's public feed (Boston), with 3.3 million stop times, took 175 s and 126 MB.

`check` was also run on public feeds of BART, New York City subway, MBTA, the Andalusian regional consortia and a
French regional feed with 140 MB of stop times and 436 MB of shapes (about 5 minutes). In the Andalusian feed it traced speeds of 48,000 km/h to one stop with a missing minus sign in its longitude.

## Compared with other skills and tools

Seen on 24 December 2026.

| | What it is good at | How this differs |
|---|---|---|
| [MobilityData gtfs-validator](https://github.com/MobilityData/gtfs-validator) | The reference check, with an HTML report. Needs Java or its web version | Much narrower checks. Adds questions, diff and subset, and needs less memory |
| [gtfs-validator-plugin](https://github.com/ttezer/gtfs-validator-plugin) skill | Runs the GTFS Analyzer engine: far more rules, scores, four languages. Needs a compiled Python package | No install and no scores. Adds service dates, departures, diff and subset |
| [gtfs.guru](https://github.com/abasis-ltd/gtfs.guru) skill | Runs a fast validator on an attached zip | Same as above |
| [GTFSwizard](https://github.com/nelsonquesado/GTFSwizard) skill | Headways, speeds and fleet size, using an R package | Use theirs for service planning figures. This one checks and compares feeds |
| [gtfs-data-build](https://github.com/F88/athenai-transit) skill | Builds that project's own web app data | Works on any feed |

If you want the most complete validation inside Claude, use one of the validator skills. They and this one work side by side.

## Troubleshooting

| Problem | Fix |
|---|---|
| `Python has no time zone database here` | `python -m pip install tzdata` |
| `No stop is called exactly ...` | Use a name or id from the list it prints. Names must match in full, in any letter case |
| `FEED_EXPIRED` on an old feed you are studying | Add `--today` with a date the feed covers |
| A trip seems to be missing from `departures` | Read the notes at the end: trip ends and stops without boarding are left out unless you add `--all` |
| `PROBLEM: parts of the feed are damaged` | Run `check`, repair the rows it names, and ask again |
| `subset` says nothing was written because of damage | Repair the feed, or add `--despite-damage` if the lost rows do not matter |
| `diff` shows everything as removed and added | See `matching` in `--json`: ids changed and names or places did not match one to one |
| `The zip expands to ... over the limit` | Raise `--max-size-mb` if you trust the file |
| Slow on a file that is not sorted by trip | Normal: it is regrouped through temporary files. They are deleted afterwards |

## Limitations

- Its findings have not been compared with the official validator's output on the same feeds.
- Data rows with an extra trailing comma, or with empty last values left out, are reported as damage although nothing is lost;
  `subset` then needs `--despite-damage`.
- Rules follow the GTFS Schedule reference as of 17 December 2026. Not covered: stops against shapes, whether pathways connect a
  station, flex window overlaps, GeoJSON geometry, fare logic, live web addresses, and style advice. Full list in
  [`references/checks.md`](skills/gtfs-check/references/checks.md).
- Severities are this tool's own. `FEED_EXPIRED` is an error here, though it breaks no rule of the spec.
- `diff` compares routes, stops, times and dates. It does not compare headsigns, shapes, transfers or fares. Matches not made by id
  are inferred, and labelled so. Stop ids are not believed where names and places show that they moved on to other stops.
- Missing stop times are spread evenly between timed stops and marked `est`. On-demand windows, also those for a group of stops,
  are counted in a note and not listed. On-demand areas in `locations.geojson` are not compared with the stop.
- `subset` never writes to the input or into its folder. It cuts whole trips, never parts of one. Files outside the spec are copied as they are.
- `trips.txt`, `stops.txt` and ids are held in memory; `stop_times.txt` and `shapes.txt` are not.
- Developed on Windows 11; see the tests workflow for other platforms.

## Development

```bash
python -m unittest discover -s tests
```

The tests are offline and use made-up data. Service dates are compared with a second, day-by-day method, and clock-change times
with values worked out by hand.

## Uninstall

Delete the `gtfs-check` skill folder, or run `/plugin uninstall gtfs-check@gtfs-check`. The only other thing it leaves is an empty
marker that the tips were shown, in `%LOCALAPPDATA%\gtfs-check` on Windows or `~/.cache/gtfs-check` elsewhere. Set
`GTFS_CHECK_NO_TIPS=1` to never show them.

## Credits

Format facts come from the [GTFS Schedule reference](https://gtfs.org/documentation/schedule/reference/). The speed limits per route type and the
idea of allowing a minute for rounded times come from the MobilityData validator, and its issue tracker showed what users struggle with:
memory on large feeds, the wrong "today", wrong line numbers, and checks silently skipped after a parsing problem. The code and text
here are original. MIT licence.
