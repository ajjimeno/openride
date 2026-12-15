# Track mode in detail

The README has the short version, [Track mode](../README.md#track-mode). This page is
everything the Track tab does.

The **Track** tab puts you on a 250 m indoor velodrome: two straights, two bends banked at 42°
easing to 12° on the straights through transition curves, 7 m of boards and the côte d'azur
below them. The lines are painted where the rules put them: the black measurement line 20 cm
up (the 250 m), the red sprinters' line at 85 cm, the blue stayers' line at 2.5 m, the finish
line, the 200 m line and the two pursuit lines. The arena is plain and empty (stands, roof,
lights): no map tiles, no spectators.

- **Riding**: you ride the black line; ← and → take you up and down the track (a longer lap
  higher up). The rider leans with the banking. C cycles the camera: chase, trackside, infield
  and the stands.
- **The track bike and kit**: on the velodrome you ride a track bike: no brakes and no
  gears, one chainring and one sprocket sized from the gear you picked, the chain running
  straight, a steep frame with a short rear triangle and horizontal track ends. The bars and
  the position come with the event: on the aero extensions, forearms on the pads, low and
  narrow, for the pursuits, the kilo and the hour (out of the saddle for the standing start);
  in the sprint drops for the flying 200 and the 500 m; behind the derny and on free rides in
  the drops when it's fast and on the tops when it isn't. You wear your track look (Rider →
  Your look → Track): the skinsuit, the helmet and wheels for timed or bunch events.
- **The derny**: a small motorbike with a long, low frame, a little single-cylinder engine, a
  tank between the driver's knees, wide swept-back bars, mudguards and the roller behind the
  back wheel. The driver sits bolt upright in black leathers and an open helmet, feet on the
  pegs, and now and then looks back at you. Far from the camera it is drawn with a simpler
  model.
- **A fixed gear**: pick the chainring and sprocket before the ride (44 to 66 × 12 to 18); the
  tab shows the development, the gear inches and the speed at 100, 120 and 140 rpm. There is no
  shifting and no coasting: the trainer resists as if the chain were on that gear (it works
  like a virtual gear that never changes, whatever the virtual-shifting setting), the cadence
  shown follows the speed, the freewheel never ticks, and if your legs slow while the bike
  rolls on (a trainer that reports cadence), the bike slows with them.
- **The trainer**: the track is flat to the trainer: the banking is never sent as a grade. A
  track bike (CdA 0.22 m², Crr 0.0025, 7.5 kg, in still indoor air: all in *Track bike*) has
  less drag than your road bike. In a standing start, part of the effort of getting you and
  the bike moving (*inertia*, 0 to 1) is added to the resistance, and the push is limited by
  what your legs can put through the gear, so a big gear starts slowly. Drafting behind the
  derny lowers the air drag in what the trainer resists with: it travels in the grade sent,
  which every FTMS trainer honours.
- **Timed events**: *flying 200 m* (1.5 to 3.5 wind-up laps, then the clock runs from the
  200 m line to the finish), *500 m* and *kilo* (a standing start on the finish line after a
  5 second countdown), *individual pursuit* 3 km and 4 km (from the pursuit line) and the
  *hour* (or 10, 20 or 30 minutes; as far as you can). The panel shows the event clock, the
  lap and laps to go, this lap's time and the last, your splits and the gap to your best at
  each, with your best as a ghost. The summary has the time, average speed, splits, power and
  whether it is a new best; the Track tab lists your bests.
- **Derny (tras moto)**: a derny paces you round. On its wheel you save up to about 60% of your
  air drag; the shelter fades over a few metres as you drop back, and the derny doesn't wait:
  getting back on takes a real effort. Choose what sets its pace:
  - *a speed*: a start speed, a few km/h more every few laps, up to a top speed;
  - *a power*: the middle of your zone 2 (from your FTP and zones) or a % of FTP; the derny
    rides at the speed at which holding its wheel takes that power;
  - *a workout*: any workout in your library, step by step through the derny's speed, with a
    warning a few seconds before each change.
  With *cruise control* the driver watches your real power on the wheel and corrects his
  speed, by at most 0.5 km/h a lap. Behind the derny ERG is off: your power comes from the
  wheel. Every few laps (10 by default; 0 for none) the derny pulls up the track for a sprint
  lap ("SPRINT"), then comes round and paces you back on. The session is a number of laps or
  minutes (45, 60, 90, 120 presets). *Gain a lap* is a drill: press A on the derny's wheel and
  ride away from it; it carries on at the pace as the head of a bunch, shown as a marker on
  the track, and you gain half a lap, or a whole lap and come up behind the derny again. (For
  a real bunch to gain a lap on, ride a points race: *Bunch races* below.)
- **Bunch races** against computer riders (below).
- **Free ride / workout**: laps with no clock, for as long as you like or 30 to 120 minutes,
  with any workout if you want one, ERG or by feel as on the road. In ERG the trainer holds the
  power whatever your legs do, so the fixed gear can't tie your cadence to the speed: the
  cadence shown is the sensor's and the speed comes from your power.
- Track rides are saved with your activities (type *track*, no GPS positions in the TCX), with
  the result, lap times and gear.

## Bunch races

Five races against computer riders, on your own computer: no network. Choose how many riders
(2 to 20; up to 8 in the keirin) and how strong they are (60% to 130% of your FTP: their FTPs
spread from 88% to 112% of that). They are the road races' riders (names, countries, kits),
drawn with the same rider model on track bikes, with their names over them. You start on your
drawn place in the bunch after a 5 second countdown.

- **Scratch**: a number of laps (5 to 60); first over the line wins. A rider who has gained a
  lap beats everyone who hasn't; one who has lost a lap comes after them.
- **Elimination** (the Devil): every 1, 2 or 3 laps the last rider over the finish line is out,
  until the last two sprint for the win on the next one. The race's length comes from the
  field: (riders − 1) × the laps between eliminations. A rider lapped by the bunch is pulled
  out. Once you are out, the bots race on to the end (instantly) for the result.
- **Tempo race**: after 4 laps, 1 point every lap to the first rider over the line; 4 points for
  gaining a lap (and 4 off for losing one). Ties go to the placing on the last lap.
- **Points race**: a sprint every 10 laps (or 5) for 5, 3, 2 and 1 points, double in the final
  sprint; +20 for gaining a lap, −20 for losing one. Ties go to the placing in the final sprint.
- **Keirin**: 5.5 laps, starting half a lap before the finish line. Your place behind the derny
  is drawn; it leads for 3 laps, speeding up from 30 to 50 km/h, and pulls up the track and off
  with 2.5 laps (625 m) to go. Then it's a sprint. Nobody may pass the derny before it pulls
  off: if you do, you are relegated to last.

**Laps gained and lost.** The bunch is the biggest group on the track (riders less than 12 m
apart, three at least). A rider ahead of it who comes all the way round and catches the back
of the bunch from behind (within a metre of its last wheel) has gained a lap; a rider the
front of the bunch catches from behind has lost one. From then on that rider rides with the
bunch's laps: laps to go, the lines and the sprints are the bunch's for everybody. It works the
same for you and for the bots; the race panel shows how far clear of the bunch you are and how
far you still have to its last wheel (the derny's gain-a-lap drill, for real).

**The bunch.** The riders draft each other by gap *and* lane (the same shelter as behind
another rider on the road, only straight behind a wheel: none from a metre beside it). They
ride on the black line in a queue, pull at the front for a while and swing up the track to let
the line come through, move up the track to come past and back down only where that cuts
nobody up, and nobody rides through the wheel in front. On the last lap the sprinters ride up
the banking to watch and swoop down into their sprint; in the last 200 m nobody moves down,
and a rider below the sprinter's line keeps it. Riders attack from the front of the bunch to
try to gain a lap (more in the points race); the bunch decides once per move whether to chase
(one or two strong riders lead the chase, more often near the end and when the attacker is
high in the points) or to let it go (then nobody chases or bridges across until the move is
caught or gone). After an intermediate sprint the sprinters sit up for a few seconds and the
bunch comes back together. In the elimination the riders at the back fight not to be last
when a line comes up. Each bot's legs are the road races' ([racing](racing.md), the bots): its
power from what it sees, with its anaerobic reserve.

**You in the bunch.** ← and → move you up and down the track. Sit straight behind a wheel for
up to about 30% less air drag, behind any rider. The rules for you are simple: you are never
moved and never crash, but in the keirin passing the derny before it pulls off relegates you.

**The trainer.** Still flat, with the draft in the equivalent grade, as behind the derny. In a
bunch the shelter changes every time you move in or out of a wheel, so the trainer's air drag
follows it over a couple of seconds and the resistance eases in and out instead of jerking.

**The race panel.** Your place, the standings (points, laps gained or lost, who is out), laps to
go, the next line (a sprint in N laps, the sprint lap, the final sprint with double points, a
tempo point, an elimination), the bell on the last lap, and cues for points, laps gained or
lost and eliminations. The summary shows the full result; the race is saved with your
activities as a track ride, and the Track tab lists your races, wins, podiums and best place
per race. Ending the ride early is a DNF (the bots race it out for the others' places).

**Name labels.** On the track and in road races a rider's name label sits just over the
rider's head and keeps a readable size on screen (it no longer grows to fill the screen when a
rider is right in front of the camera). It fades out within a few metres of the camera, and
where labels would overlap only the nearest one (or the rider you follow) is shown.
