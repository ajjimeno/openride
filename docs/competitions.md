# Competitions in detail

The README has how to race and watch, [Competitions](../README.md#competitions). This page
has creating an event, the formats and how they are scored, and how everyone rides the same
road. Running a race server is in [race-server.md](race-server.md), and the design in
[racing.md](racing.md).

- [Creating an event](#creating-an-event)
- [Same road for everyone](#same-road-for-everyone)

## Creating an event

*Create event*: a name, one of your routes (optionally up and back), the
format, the start time, laps (loop routes), bot difficulty (easy / normal / hard), drafting,
and the categories. The default categories go by W/kg (FTP / weight): **A** 4.0 and up,
**B** 3.2-4.0, **C** 2.5-3.2, **D** under 2.5, each with its own bots, start offset, ranking,
points and KOM; change them or add your own. Timing points are *auto* (a KOM at the top of each
categorised climb and an intermediate sprint half-way) or your own (sprint, KOM or split, at a
distance).

- **Road race**: mass start per category, drafting, packs. Ranked by finish order; points
  for the finish and intermediate sprints (25, 20, 16, … and 10, 8, 6, …) and mountain points
  by climb category (HC 20, 15, 12, … down to Cat 4: 1).
- **Time trial**: riders start one at a time (every 30 s by default), no drafting, ranked by
  time; timing points are splits.

## Same road for everyone

Every route has a fingerprint of the road it rides. When you join a
race, your own copy of the route is used only if it matches the race's; otherwise the race
server's copy is downloaded, checked and kept as "*name* (race copy)" (your route is never
changed). A rider on another road is refused ("Your copy of the route differs from the race's;
re-join to download it").
