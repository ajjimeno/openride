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
  the track (there are no bunch riders), and you gain half a lap, or a whole lap and come up
  behind the derny again.
- **Free ride / workout**: laps with no clock, for as long as you like or 30 to 120 minutes,
  with any workout if you want one, ERG or by feel as on the road. In ERG the trainer holds the
  power whatever your legs do, so the fixed gear can't tie your cadence to the speed: the
  cadence shown is the sensor's and the speed comes from your power.
- Track rides are saved with your activities (type *track*, no GPS positions in the TCX), with
  the result, lap times and gear.
