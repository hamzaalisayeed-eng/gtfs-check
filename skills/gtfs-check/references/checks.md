# Finding codes

`check --json` gives, for each finding: `code`, `severity`, `file`, `field`, `count`, `why`, `fix` and `samples`
(line, value, detail). `count` is the number of rows or records concerned. For `FAST_TRAVEL` it is the number of
different stop pairs; the detail gives the number of trips.

- **error**: the spec forbids it, or no trip planner could use it. Errors make `check` exit 1.
- **warning**: allowed or uncertain, but usually a mistake.
- **info**: allowed; worth knowing.

These severities are this tool's own and do not always equal those of the MobilityData validator. `FEED_EXPIRED` in
particular is not a spec violation.

| Code | Severity | What and why | Fix |
|---|---|---|---|
| `SUBFOLDER` | error | The files sit in a folder inside the zip. The spec wants them at the root, and many importers find nothing. | Zip the files themselves, not the folder that holds them. |
| `DUPLICATE_ENTRY` | error | The zip holds two entries with the same name, and readers differ on which one they use. | Rebuild the zip. |
| `UNREADABLE_FILE` | error | The file could not be read to the end, so checks that need it did not run or saw only part of it. | Fix the named line or re-export the file, then check again. |
| `MISSING_FILE` | error | A required file is absent. | Add the file. Names are case-sensitive. |
| `MISSING_RECOMMENDED_FILE` | info | The spec recommends this file. | Add it if you can. |
| `EMPTY_FILE` | error | A required file has no data rows. | Export it again. |
| `UNKNOWN_FILE` | info | Not a file in the GTFS Schedule reference. Consumers ignore it. | Fine if it is a known extension. Otherwise check the spelling. |
| `NOT_UTF8` | error | The file has bytes that are not valid UTF-8, so names show as garbage or the import fails. | Export as UTF-8. This run read those lines as Windows-1252. |
| `BOM` | info | The file starts with a byte-order mark. That is allowed, but simple parsers then miss the first column. | Export as UTF-8 without BOM if a consumer reports a missing first column. |
| `MOJIBAKE` | warning | Text looks as if UTF-8 was decoded with the wrong encoding and saved again (for example 'Ã©' for 'é'). | Fix the encoding step in the export. The damage is in the data, not the display. |
| `WHITESPACE` | warning | Values or headers have leading or trailing spaces. Many consumers keep them, so ids stop matching. | Trim the values. This run compared trimmed values. |
| `LINE_ENDING` | error | Lines must end in LF or CRLF, without stray carriage returns. | Export with normal line endings. |
| `NUL_BYTE` | error | The file contains NUL bytes. | Export it again; the data may be damaged. |
| `NEWLINE_IN_VALUE` | error | A quoted value runs over several lines. Often an unclosed quote has swallowed the rows after it. | Close the quote, or remove the line break from the value. |
| `ROW_LENGTH` | error | The row has more or fewer values than the header, often from an unquoted comma, so values may be in the wrong column. | Quote values that contain commas. |
| `EMPTY_ROW` | info | Blank lines in the file. | Remove them. |
| `MISSING_COLUMN` | error | A required column is absent. | Add the column. Names are case-sensitive. |
| `DUPLICATE_COLUMN` | error | Two columns have the same name; only the first was used here. | Remove or rename one. |
| `UNKNOWN_COLUMN` | info | Not a field in the GTFS Schedule reference. Consumers ignore it. | Fine if it is a known extension. Otherwise check the spelling. |
| `MISSING_VALUE` | error | A required value is empty. | Fill it in. |
| `MISSING_CONDITIONAL` | error | A value is required here because of another field or file. | Fill it in; the detail says which condition applies. |
| `FORBIDDEN_VALUE` | error | This field must be empty here because of another field or file. | Clear it, or fix the field that forbids it. |
| `BAD_ENUM` | error | The value is not one of the options the spec lists. | Use a listed option. |
| `EXTENDED_ROUTE_TYPE` | info | A code from the extended route types (100 to 1702). It is widely used but is not in the core spec. | Keep it if your consumers support it. Otherwise use 0-7, 11 or 12. |
| `BAD_DATE` | error | Not a real date in YYYYMMDD form. | Correct it. Rows with bad dates were left out of the service calculations. |
| `BAD_TIME` | error | Not a time in H:MM:SS or HH:MM:SS form. After midnight, use hours of 24 and above. | Correct it. |
| `BAD_NUMBER` | error | Not a valid number for this field, or out of range. | Correct it. |
| `BAD_COORDINATE` | error | Latitude or longitude is not a number in range. | Correct it. A decimal comma is a common cause. |
| `NEAR_ZERO_COORDINATE` | error | The location is within about 100 m of latitude 0, longitude 0, which almost always means missing data. | Enter the real coordinates. |
| `BAD_COLOR` | error | Not a six-digit hex colour. The leading # must be left out. | Write it like FFD700. |
| `BAD_URL` | error | Not a full http:// or https:// address. | Write the full address. |
| `BAD_EMAIL` | error | Not an email address. | Correct it. |
| `BAD_LANGUAGE` | error | Not a BCP 47 language code such as en or fr-CA. | Correct it. |
| `BAD_TIMEZONE` | error | Not an IANA time zone name. | Use a name like America/Toronto. |
| `BAD_CURRENCY` | error | Not an active ISO 4217 currency code (list of December 2026). | Use a code like EUR. |
| `DUPLICATE_KEY` | error | Two rows have the same primary key. Consumers keep one of them or reject the file. | Remove or renumber one. |
| `DUPLICATE_ROW` | warning | The same row appears twice. | Remove the copy. |
| `BROKEN_REFERENCE` | error | The id does not exist in the file it refers to. | Add the missing record or correct the id. |
| `AGENCY_TIMEZONE_DIFFERS` | error | All agencies in a feed must share one time zone, because it defines every stop time. | Use one zone, or publish separate feeds. |
| `STOP_NO_NAME` | error | stop_name is required for stops, stations and entrances. | Add the name. |
| `STOP_NO_LOCATION` | error | Coordinates are required for stops, stations and entrances. | Add stop_lat and stop_lon. |
| `PARENT_TYPE` | error | parent_station points at the wrong kind of location. Platforms, entrances and nodes need a station (1), boarding areas need a platform (0). | Correct location_type or parent_station. |
| `PARENT_REQUIRED` | error | Entrances, generic nodes and boarding areas must have a parent_station. | Add it. |
| `STATION_HAS_PARENT` | error | A station (location_type 1) must not have a parent_station. | Clear it, or correct location_type. |
| `PARENT_FAR` | warning | The location is more than 1 km from its parent. | Check the coordinates of both and the parent id. |
| `STOP_UNUSED` | warning | No trip serves this stop. Riders can find it but nothing leaves from it. | Remove it, or find out why its trips are missing. |
| `STATION_EMPTY` | info | The station has no platforms in stops.txt. | Remove it or link its platforms. |
| `STOP_NOT_BOARDABLE` | error | stop_times.txt refers to a station, entrance, node or boarding area. Trips may only call at stops or platforms (location_type 0). | Point to the platform. |
| `ROUTE_NO_NAME` | error | Both route_short_name and route_long_name are empty. | Fill in at least one. |
| `ROUTE_UNUSED` | warning | The route has no trips. | Remove it, or find out why its trips are missing. |
| `SHAPE_REQUIRED` | error | The trip allows continuous pickup or drop-off, so it needs a shape. | Add shape_id, or remove the continuous pickup values. |
| `SHAPE_UNUSED` | info | No trip uses this shape. | Remove it, or add the shape_id to its trips. |
| `NO_CALENDAR` | error | Neither calendar.txt nor calendar_dates.txt is present, so no trip runs on any date. | Add one of them. |
| `DATE_RANGE_REVERSED` | error | The end date is before the start date. | Swap or correct them. |
| `SERVICE_NEVER_RUNS` | warning | The service is not active on any date once calendar.txt and calendar_dates.txt are combined, so its trips never run. | Check the weekday flags, the date range and the exceptions. |
| `SERVICE_UNUSED` | info | No trip uses this service_id. | Remove it, or find out why its trips are missing. |
| `SERVICE_PAST` | info | The last date of this service is in the past. | The spec recommends removing old services. |
| `NO_SERVICE` | error | No trip runs on any date. | Check calendars and service_id values. |
| `FEED_EXPIRED` | error | The last service date has passed, so trip planners show nothing. (A feed kept as a record is fine.) | Publish a current feed. For a past feed, pass --today with a date it covers. |
| `FEED_END_DATE_PAST` | warning | feed_end_date in feed_info.txt has passed although trips still run after it. Consumers may treat the whole feed as expired. | Update feed_end_date with every export. |
| `FEED_EXPIRES_SOON` | warning | The feed runs out within the --expiry-days limit (7 by default; the spec says at least 7 days, ideally 30). | Publish the next feed before then. |
| `FEED_NOT_STARTED` | warning | The first service date is in the future. If this feed replaces the current one now, riders see no service until then. | Publish a feed that also covers current service. |
| `SERVICE_GAP` | warning | No trip runs for 7 or more days in a row, between dates that do have service. | Confirm that this is a real closure and not a missing calendar period. |
| `SERVICE_FAR_FUTURE` | info | Service runs more than two years ahead, which is often a typing error in a year. | Check the end dates. |
| `FEED_DATES_MISMATCH` | info | Some service lies outside the feed_info.txt period, which marks it as not authoritative. | Correct feed_start_date and feed_end_date if that is not intended. |
| `TRIP_NO_STOPS` | warning | The trip has no rows in stop_times.txt. | Remove it, or export its stop times. |
| `TRIP_ONE_STOP` | warning | The trip has only one stop, so nobody can travel on it. | Complete it or remove it. |
| `TRIP_END_NO_TIME` | error | The first and last stops of a trip need an arrival_time. | Fill it in. |
| `TIMEPOINT_NO_TIME` | error | timepoint=1 says the time is exact, but arrival_time or departure_time is empty. | Add the time or set timepoint=0. |
| `ONE_TIME_ONLY` | warning | Only one of arrival_time and departure_time is given. | Use the same value for both if the vehicle does not wait. |
| `TIME_BACKWARDS` | error | Times go back along the trip. Often a trip past midnight restarts at 00:00 instead of 24:00. | Continue past midnight with hours of 24 and above, or correct stop_sequence. |
| `DEPARTS_BEFORE_ARRIVAL` | error | departure_time is earlier than arrival_time at the same stop. | Correct one of them. |
| `DISTANCE_BACKWARDS` | error | shape_dist_traveled goes down along the trip or shape. | Correct the distances or the sequence. |
| `FAST_TRAVEL` | warning | The straight-line speed between stops is not plausible for this route type. | Look at the stops named most often first: usually one has wrong coordinates. Otherwise check the times. |
| `FLEX_CONFLICT` | error | On-demand fields are combined in a way that the spec forbids. | See the detail. |
| `BLOCK_OVERLAP` | warning | Two trips in the same block, active on the same date, overlap in time. One vehicle cannot run both. | Correct block_id or the times. |
| `DUPLICATE_TRIP` | info | Another trip has the same route, service, stops and times, so riders may see the departure twice. | Remove one unless two vehicles really run. |
| `FREQUENCY_WINDOW` | error | end_time is not after start_time, so the headway never applies. | Correct the window. |
| `FREQUENCY_OVERLAP` | error | Headway windows of one trip overlap. | Let each window start when the previous one ends. |
| `TRANSFER_STOP_TYPE` | error | Transfers must be between stops or stations. In-seat types 4 and 5 need stops. | Use another stop_id. |
| `TRANSFER_TRIP_ROUTE` | error | The trip in the transfer does not belong to the route given beside it. | Correct one of them. |
| `PATHWAY_ENDPOINT` | error | A pathway cannot start or end at a station, or at a stop with stop_access=1. | Use a platform, entrance, node or boarding area. |
| `PATHWAY_EXIT_GATE` | error | Exit gates (pathway_mode 7) must not be bidirectional. | Set is_bidirectional=0. |
| `ATTRIBUTION_ROLE` | warning | The organisation has no role: is_producer, is_operator and is_authority are all empty or 0. | Set at least one to 1. |

## How some checks work

- **Speed.** Straight-line distance between timed stops, against the limits per route type that the MobilityData
  validator uses (bus 150 km/h, rail 500, metro 150, tram 100, ferry 80). Whole-minute times get one extra minute,
  because rounding can hide it. A run of short hops is also tested over more than 10 km. Trips whose times go
  backwards are not tested.
- **Damaged rows.** A row with extra values is reported as `ROW_LENGTH`, and its values are not judged further.
- **Spaces.** Ids are compared after trimming, so one stray space gives `WHITESPACE` and not a list of broken references.
- **Unreadable files.** Checks that depend on such a file are listed in `not_checked`, and `complete` is false.

- **On-demand windows.** `routes.txt` fields that a window forbids are reported at the route, once per field.
- **Currencies** are compared with the active ISO 4217 list of December 2026, so a later code is reported wrongly.

The other commands report under `problems` what they could not read or use, with the same codes. There, `affects_answer` is
false for what was read without loss, such as files in a subfolder.

## Not covered

- Distance of stops from their shape, and stop order along it
- Whether pathways connect every platform to an entrance
- On-demand (flex) window overlaps and GeoJSON geometry
- Fare amounts, currency decimals and whether fare rules make sense together
- Whether web addresses respond
- Style advice such as capitals, abbreviations and colour contrast
- `shape_dist_traveled` values that stay equal between two different places (only falling values are reported)
- Fare zones, translations and pathways beyond references, presence rules and value types. A translation of a field that
  does not exist, for example, is not reported
