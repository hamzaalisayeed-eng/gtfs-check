# How diff matches two feeds

## Routes and stops

1. By id. An id is refused if it now names something else. For a route: the names differ, and the old or the new
   name belongs to another id in the other version. For a stop: the name differs and it is over 200 m away; or the names
   differ and the old stop is found under another new id, or the new stop under another old id, within 50 m; or the names
   agree but another id is on the exact spot (2 m). Refused ids are in `ids_reused`, and a note gives their number.
2. What is left, by content. Routes: same short name, long name and type, if unique on both sides. Stops: same
   name, location type and platform code, first on the same spot (2 m), then within 50 m, if there is one candidate. Then
   the same `stop_code` within 200 m.
3. What is still left counts as added or removed. Where several candidates fitted, `ambiguous` is raised instead of guessing.
   Stops without coordinates can only match by id or not at all.

## Trips

A trip is described by its route, stops in order, times, headway windows and the dates it runs. For each description the
number of runs per date is compared, so it does not matter how the dates are split over services or what the trips
are called. Times are read as the feed gives them; an empty time is not the same as a filled one.

Runs that exist on one side only are then paired on the same dates, in this order:

| Result | Rule | Certainty |
|---|---|---|
| retimed, by `trip_id` | same id, route and stops, less than 2 hours apart | good, if ids are stable |
| retimed, inferred | same route and stops, start within 30 minutes, nearest first | likely |
| headway changed | paired like the two above, but the headway windows in `frequencies.txt` differ | the same |
| other stops | same route, at least half of the stops shared, and the same id or the same start time | likely |
| added, removed | everything else | as good as the route and stop matching |

A run is one trip on one date. `old_departures` and `new_departures` count every departure that the headways give, in total,
per route and in `headway_examples`.

Trips that are alike to a rider cannot be told apart by content. An example names the trip that ran on the dates in question
and whose id is gone from the other feed. If several fit, `one_of` says how many.

`matching.trip_ids.verdict` says whether trip ids are `stable`, `mostly new ids`, or `ids reused for other trips`.

## Dates

- `--align auto` (default): the dates both feeds cover, or a typical week of each when they share none.
- `--align dates`: shared dates only. No trip comparison when there are none.
- `--align week`: always the typical week. Useful when a new feed only overlaps the old one during a holiday.

The typical week is the Monday-to-Sunday week whose seven daily trip counts occur most often in the feed.

Not compared: headsigns, shapes, transfers, fares, pickup and drop-off types, accessibility of trips.
