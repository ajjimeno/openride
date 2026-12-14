# openride

Source-available indoor cycling (free for non-commercial use) on **any real-world route**. Import a GPX file and ride it in 3D.
The terrain comes from real elevation data, with satellite imagery on top. Your smart trainer
(Zwift Hub, Wahoo KICKR, Tacx, Elite, Saris, or any **FTMS** trainer) follows the road's gradient,
and your **heart-rate** strap is recorded. Structured **workouts** (Zwift `.zwo` format) run in ERG
mode, and every ride is saved with its intervals and can be exported as **TCX** for Strava,
intervals.icu, TrainingPeaks or Garmin Connect.

It's a small, portable **Python core with a CLI** (Bluetooth, physics, routes, recording), and the
3D app runs in your browser on top of it. It works on **Windows, macOS and Linux**.

![Riding Mt Hotham from Harrietville](docs/hotham.jpg)

## Features

- **Any GPX / TCX route**: tracks, routes or waypoints, with or without elevation. Missing or
  noisy elevation is rebuilt from a terrain model and smoothed to realistic road gradients.
- **Routes grouped by area**: the route list is organised by country (Australia, Spain, United
  States…), with the state or region on each route, worked out from where the route starts.
- **Realistic 3D world** built from the route: terrain mesh from the
  [AWS Terrain Tiles](https://registry.opendata.aws/terrain-tiles/), draped with satellite imagery,
  the road carved into the hillside, trees placed where the imagery shows forest, sun shadows,
  roadside guide posts and alpine snow poles. From OpenStreetMap: the **buildings** along the
  route, built from what is mapped: heights and storeys (filled from Overture Maps where
  OpenStreetMap has none), roof shapes (flat, gabled, hipped, half-hipped, pyramidal,
  skillion, gambrel, mansard, round, dome, onion; guessed from the footprint and the kind of
  building when unmapped), roof and wall colours and materials, building parts, and church
  bell towers. Facades have a row of windows per storey and a door facing the road, in brick,
  stone, plaster, timber, concrete, glass or metal (plain colours at low quality), the road at its **real
  width**, **bridges** with parapets and piers over open valleys, and **guardrails** where they
  are mapped or wherever the mountainside drops away. The sun sits where it would at mid-morning
  on that day at that latitude. Distant ranges 60–80 km away fade into the
  horizon haze, following the Earth's curvature, under a drifting cloud deck. A modelled road
  cyclist pedals at your real cadence, with feet that stay on the pedals, in jersey colours you
  choose. It rides like one too: out of the saddle for a few strokes now and then on steep
  pitches (more often the steeper it gets) and to sprint, hands on the tops on steady climbs,
  in the drops when riding hard and fast, and tucked with level pedals on fast descents. The
  shoulders rock under big efforts, the bike sways when standing, the ankles move through the
  pedal stroke, the head turns now and then (and looks back when freewheeling), and the chain
  runs with the cranks. You set up **your look** in the Rider tab (see below). Four camera views, and three graphics quality levels.
- **Repeat**: beside the Ride button, choose how many times to ride the route. A
  point-to-point route: *Once*, *Out and back* (turn at the top and descend the same road;
  the gradient, the trainer and the 3D view all follow), *Out and back ×2* to *×5*, or
  *Until I stop*; with ×2 or more, *End at the top* leaves out the last way down (hill
  repeats). A loop route: *1 lap* (the default; *Until I stop* when a workout is picked, so
  the workout sets the length), 2 to 5 laps, or *Until I stop*. The HUD shows "Lap 2/3", the
  ride ends and is saved at the finish, every repeat of a climb is timed (the best counts) and
  its milestones show again, and the summary records the laps ridden.
- **Climb signs**: on every categorised climb, a roadside plate every km (every mile in
  imperial units) with the distance to the top and the grade of the next km, banded green,
  blue, red or black like the signs on the French and Spanish cols; at the top a summit sign
  with the climb's name and altitude, and a chequered "KOM" line painted across the road.
  They follow out-and-backs and repeats (on the way down you see their backs).
- **Braking for bends**: on descents the rider brakes before tight bends to a speed it can
  corner at (0.45 g sideways: a 20 m hairpin at about 33 km/h) instead of flying through
  them; distance, recorded speed and pacers follow, power and the trainer don't change. The
  rider leans into bends, the chase camera banks a little, and the hands go to the drops
  when braking. Off in the Rider tab for free speed; races always ride free speed.
- **Ride sounds**: wind that grows with speed, tyre hum, the freewheel buzzing when you coast,
  a soft brake hiss when braking for a bend, a click on every gear change. All synthesised in the browser; `M` or the Sound button mutes.
- **Road surface**: gravel and cobbles (from OpenStreetMap) roll slower, on screen and on the
  trainer. Not in races: there everyone rolls on the same tyres and tarmac.
- **Street-level photos** (optional): Mapillary or Google Street View pictures that follow your
  position beside the 3D view, or full screen.
- **Race your ghost**: pick an earlier ride on the same route (your best time is preselected)
  and it rides beside you as a translucent cyclist. The HUD shows the gap in seconds
  (+0:12 behind, −0:05 ahead) and how far ahead or behind the ghost is. From the terminal:
  `openride ride ROUTE --ghost best`.
- **Pacers**: up to three computer riders on any ride holding a target for you to follow (a
  power, % FTP, W/kg, a speed, a finish time, your workout, a rider profile or your best ride
  on the route), on your own bike's physics. See [Pacers](#pacers).
- **Track mode**: a 250 m indoor velodrome with banked bends, a fixed gear you choose, the
  flying 200 m, 500 m, kilo, 3 and 4 km pursuits and the hour against the clock and your best,
  derny pacing (by speed, at your zone 2 or following a workout) and free laps with any
  workout. See [Track mode](#track-mode).
- **Competitions**: create an event (road race or individual time trial, on any route, with
  laps, categories, sprint and KOM points), sign up, and race a field of computer riders that
  ride with the same physics as you, draft, attack on climbs and sprint for the line. Live
  leaderboard per category, every competitor drawn on the road (about 100 riders stay
  smooth), follow any rider with the camera, or just watch. Results with points and mountains
  classifications. On your own computer with bots, or with other riders on a shared
  **race server** (`openride race-server`). See [Competitions](#competitions).
- **Smart trainer control (FTMS)**: simulation mode sends the real gradient, scaled by a
  difficulty slider like Zwift's, plus **24 virtual gears** (`+`/`−`) with the same ratios as
  Zwift's virtual shifting (0.75 to 5.49). ERG mode holds a target wattage, and eases off
  when your cadence drops so you don't stall against the trainer (see [ERG mode](#erg-mode)).
- **Climb segments**: climbs are found automatically on any route and categorised (Cat 4 to HC).
  The HUD shows the climb you're on, the distance to the top, and your time against your best
  on it, metre by metre. After the ride every completed climb gets its time, watts and VAM, with
  🏆 for a personal record.
- **Heart rate** from any Bluetooth strap or watch that broadcasts HR. An optional separate
  **power meter** (Cycling Power Service) is supported too.
- **ANT+** (optional, with a USB ANT+ stick): FE-C smart trainers, power meters, heart-rate
  straps and speed / cadence sensors, mixed freely with Bluetooth ones (see [ANT+](#ant)).
- **Workouts**: 27 built-in sessions, from a 30-minute recovery spin and 2 hours of zone 2 to
  tempo, sweet spot, threshold, VO2max (30/15, 40/20, 5×3, 6×2), anaerobic, sprints, cadence
  drills, a ramp test and a 20-minute FTP test. They can be filtered by category and show their
  length and estimated TSS. Make your own in the **workout editor**, or import any `.zwo`,
  `.erg`, `.mrc` or FIT workout file, or the custom workouts in your Zwift folder in one click. Intensity `[` `]`, skip segment `S`,
  ERG on/off `E`.
- **Training & progress (optional)**: power curve, FTP estimates from hard efforts (you
  accept them, or not), fitness / fatigue / form and weekly totals, and adaptive multi-week
  training plans with today's workout one click away. Off unless you turn it on.
- **Ride history**: power, target, HR, cadence, speed and elevation every second. Per-interval
  results (target vs. actual, % compliance, HR, cadence), NP / IF / TSS, charts. **TCX export with
  one lap per interval.** Delete rides one at a time or several at once, in the app or with
  `openride activities rm ID...`.
- **Simulator mode** (`--sim`): a virtual rider and HR strap, so you can try everything without
  hardware.
- **CLI**: scan, pair, import, ride headless with a terminal dashboard, list activities.

<p>
  <img src="docs/activity.jpg" alt="Saved ride with workout intervals" width="58%">
  <img src="docs/cyclist.jpg" alt="The cyclist model" width="38%">
</p>

## Your look

**Rider → Your look** sets how your cyclist looks, with a turning preview: jersey pattern
(plain, sash, hoops, chevron, side panels, gradient) in up to three colours, a number and a
name on the back, shorts (black, matched to the jersey, or bib with coloured bands), helmet
colour and shape (road or aero), glasses (dark, mirror, gold, clear or none), sock colour and
height, shoe colour, skin tone, an optional ponytail, height (1.50–2.05 m, the frame grows
with you) and build, and the bike's frame colour, wheels (shallow, deep or a rear disc) and bar
tape. It is saved in `settings.json` as `look`, and in a group ride the others see you as
you set yourself up (every value is checked: known keys only, colours as `#rrggbb`, choices
from fixed lists).

The **Road / Track** switch at the top of *Your look* shows your track look, which is kept
separately (`look.track`): a one-piece skinsuit with short or long sleeves in your jersey's
colours and design (no shorts line), the colour of your track helmets, a visor on the aero
helmet and overshoes (none, matching, white or black). The track bike takes your frame colour,
finish and bar tape. The helmet and wheels are chosen per kind of event: **timed events**
(pursuits, kilo, hour, flying 200, 500 m) default to the long-tailed aero helmet and a rear
disc with a tri-spoke front; **bunch** rides (derny, free ride) to your road helmet and a
spoked pair. Wheels: disc + tri-spoke, disc + deep, a deep pair or a spoked pair. The
preview shows a pursuit, a flying 200 or a derny ride. A look saved before this has no `track`:
it gets these defaults, the helmet in your road helmet's colour. An older openride in a group
ride ignores `track` and sees your road look.

Riders far away are drawn with a simpler model, and the *tablet* and *low* graphics presets
use a lighter rider up close too.

### Your own 3D rider model (optional)

You can replace the built-in body with your own rigged model: save it as
`~/.openride/models/rider.glb` (or `rider.gltf` with its `.bin` and textures next to it) and
reload the app. The local server serves only that folder, read-only, at `/models/`. No model
is bundled or downloaded. The bike, and the IK that keeps the feet on the pedals and the hands
on the bars, stay the same; the model's bones are turned to follow them. The model needs:

- a humanoid skeleton with **Mixamo-style bone names** (a `mixamorig:` or similar prefix is
  ignored): `Hips`, `Spine` (`Spine1`, `Spine2` optional), `Neck`, `Head`, `LeftUpLeg`,
  `LeftLeg`, `LeftFoot`, `RightUpLeg`, `RightLeg`, `RightFoot`, `LeftArm`, `LeftForeArm`,
  `LeftHand`, `RightArm`, `RightForeArm`, `RightHand`. Models exported from Mixamo, Blender's
  Rigify (renamed) or Ready Player Me-style avatars fit;
- Y up, standing in a T- or A-pose; it may face +Z (the glTF convention) or −Z, which is
  detected from the legs;
- any scale: it is resized so its leg length (hip to knee to ankle) matches the rider height
  set under *Your look*. Arms and torso keep the model's own proportions.

If the file is missing or a bone can't be found, the built-in rider is used (the browser
console says why). Your look's kit colours don't apply to a model's own textures.

## Languages

openride speaks **English** and **Spanish** (Español). It follows your browser's language; pick
another one in **Rider → Language** (Automatic, English, Español), and the app switches at once,
without reloading. Numbers and dates follow the language too (a decimal comma in Spanish). The
phone companion follows the phone's language, and the accounts site and race server pages follow
the browser's (or `?lang=es` in their address).

Route, workout and rider names are yours and are never translated. Messages from a server that
predates translations show in English.

Adding a language, or keeping translations complete when you change the app, is described in
[CONTRIBUTING.md](CONTRIBUTING.md#translations).

## Hardware requirements

| | Minimum | Recommended |
| --- | --- | --- |
| **Computer** | Any 64-bit Windows 10/11, macOS 11+ or Linux machine from the last ~8 years | Recent laptop/desktop, or Apple M-series |
| **CPU / RAM** | Dual-core, 4 GB RAM | Quad-core, 8 GB RAM |
| **Graphics** | WebGL 2 capable integrated GPU (Intel UHD 620 class); use *Graphics quality: low* | Intel Iris Xe / AMD Radeon 680M / Apple M1 or better for *medium*; a discrete GPU (GTX 1060 / RX 580 or newer) for *high* |
| **Browser** | Any current browser with WebGL 2: Chrome, Edge, Firefox, or Safari 16.4+ | Chrome / Edge (fastest WebGL) |
| **Bluetooth** | Bluetooth 4.0 LE, built in or a USB dongle | Bluetooth 5 dongle on a USB extension cable near the trainer (fewer dropouts) |
| **Internet** | Needed the first time you ride a route (about 50–150 MB of terrain and imagery for a 30 km route at *medium*; cached afterwards) | Broadband for faster first loads |
| **Disk** | ~200 MB plus the tile cache | 1–2 GB for a library of cached routes |

**Browsers:**

- **Chrome and Edge** draw the 3D world fastest, and Chrome is the browser the automated tests use.
- **Firefox** works, usually a little slower in 3D.
- **Safari** needs version 16.4 or later (2023): older versions can't load the terrain.
- **Tablets** on your network (`openride serve --lan`): Amazon Fire tablets get the light *tablet*
  graphics preset automatically; iPads and Android tablets work in their usual browser.
- No Web Bluetooth is needed: openride's Python side talks to the trainer and sensors, so the
  browser only draws the ride.

**Trainers and sensors (Bluetooth LE; ANT+ too with a USB stick, see [ANT+](#ant)):**

- **Smart trainer with FTMS**, so openride can control resistance: Zwift Hub / Hub One, Wahoo KICKR
  family (recent firmware), Tacx Neo / Flux / Flow Smart, Elite Suito / Direto / Justo, Saris H3,
  JetBlack, Van Rysel D500, Magene, ThinkRider, and most trainers sold since ~2020. Check that
  the spec sheet says "Bluetooth FTMS". A trainer with only ANT+ FE-C works through an
  [ANT+ USB stick](#ant).
- **Any Bluetooth power meter or classic trainer** that broadcasts the Cycling Power Service
  (read-only: you get power and speed in the game, but the resistance isn't controlled).
- **Heart rate:** any Bluetooth LE strap (Polar H9/H10, Garmin HRM-Dual/Pro, Wahoo TICKR, Coospo…)
  or a watch with HR broadcast turned on.
- Smart bikes that speak FTMS (Wahoo KICKR Bike, Zwift Ride with Hub One, Stages, Wattbike Atom)
  work the same way.

These requirements are estimates for typical hardware. The renderer was tested with Chrome's
software (CPU) renderer, which is far slower than any real GPU. If the frame rate is low, set
**Rider → Graphics quality → low**.

## Install

You need **Python 3.10 or newer** and a computer with **Bluetooth LE**. The first time you run it,
the launcher scripts create a private virtual environment and install the dependencies
(`bleak`, `aiohttp`, `pillow`).

```bash
git clone https://github.com/ajjimeno/openride.git
cd openride
```

### Windows 10 / 11

1. Install Python from <https://www.python.org/downloads/windows/> and tick
   **"Add python.exe to PATH"** in the installer.
2. Make sure Bluetooth is on (Settings → Bluetooth & devices). **Don't pair** the trainer or HR
   strap in Windows settings: openride connects to them directly.
3. Double-click **`run-windows.bat`**, or from PowerShell:

   ```powershell
   py -m venv .venv
   .venv\Scripts\pip install -e .
   .venv\Scripts\openride
   ```

Your browser opens at <http://127.0.0.1:8765/>.

> **WSL users:** WSL2 can't see the PC's Bluetooth adapter. Run openride with Windows Python as
> above, not inside WSL. You can also attach the adapter to WSL with
> [usbipd-win](https://github.com/dorssel/usbipd-win), but that's fiddly.

### macOS (Intel or Apple silicon)

1. Install Python 3.10 or newer: `brew install python`, or the installer from python.org.
   The `python3` that comes with Apple's command-line tools is 3.9, which is too old; `run.sh`
   tells you if that's the one it finds.
2. In a terminal:

   ```bash
   ./run.sh
   ```

   or manually: `python3 -m venv .venv && .venv/bin/pip install -e . && .venv/bin/openride`
3. The first time it scans, macOS asks to let **Terminal** (or iTerm/VS Code) use Bluetooth.
   Allow it under System Settings → Privacy & Security → Bluetooth. On macOS, devices have UUIDs
   instead of MAC addresses; that's normal.

### Linux

1. You need BlueZ (installed on nearly every desktop distro) and Python 3.10+ with venv:

   ```bash
   sudo apt install python3-venv bluez        # Debian/Ubuntu
   sudo dnf install python3 bluez             # Fedora
   ```

2. Make sure the adapter is up: `bluetoothctl show` should say `Powered: yes`.
3. Run `./run.sh`.

If scanning fails with a permissions error, add yourself to the `bluetooth` group
(`sudo usermod -aG bluetooth $USER`, then log out and in).

### Group rides on your network

Ride the same road with friends in the same house or office. Each rider runs openride on their
own computer, with their own trainer.

1. The host starts `openride serve --lan`. It prints an address and a 4-digit **group code**;
   the **Group ride** tab shows them too.
2. Everyone else opens the **Group ride** tab, sets the name others will see, enters the host's
   address and code, and presses **Join**.
3. Riders who are riding show up in the list with **Ride with …**. That copies their route from
   the host and selects it; press **Ride**. If your route of that name differs from theirs, the
   copy is kept beside it as "*name* (group copy)", so you ride the same road.

On the road you see the others (each in their own kit, name over their head), and a list of the
riders around you with the gap in metres and their W/kg. **Drafting** works as outside: tuck in
behind someone and you save air drag, about 30% on their wheel, a fifth at 3 m, next to nothing
past 15 m. Your speed goes up and the trainer gets lighter; the HUD shows how sheltered you are. Only positions and those numbers are
shared. The group code opens nothing else on the host: not its settings, rides or Strava
connection (that needs the PIN, which is for your own tablet).

### Group rides over the internet

For friends in different places the riders meet on a **relay**: a small server that passes the
positions (and the route being ridden) between them. openride doesn't run a public relay;
anyone can run one (see below) and share its address.

1. One rider opens the **Group ride** tab, enters the relay's address under *Ride over the
   internet* and presses **Start online ride**. That makes a 10-character **room code**
   (like `K7QF2-M9XWB`).
2. The others enter the relay's address and that code under *Join a group ride*.
3. Then as on a network: **Ride with …** copies the route (through the relay) and selects it.

Everything works as on a network, drafting included; positions are extrapolated to hide the
internet's delay. A relay keeps rooms in memory only and forgets them 15 minutes after the last
rider leaves. It sees the names, positions, speeds and W/kg of the riders in a room, and the
routes they share. A wrong code finds an empty room, never someone else's ride.

**Running a relay.** On any server with a public address (a €4/month VPS is plenty for hundreds of
riders): copy openride there, `python3 -m venv .venv && .venv/bin/pip install .`, and run
`.venv/bin/openride relay` (port 8766; no Bluetooth or graphics needed) behind an HTTPS proxy,
for example [Caddy](https://caddyserver.com/), which gets the certificate by itself:

```text
# /etc/caddy/Caddyfile
relay.example.org {
    reverse_proxy 127.0.0.1:8766
}
```

and start the relay with `.venv/bin/openride relay --host 127.0.0.1 --behind-proxy` (as a systemd service
to keep it running). Riders then enter just `relay.example.org`. Limits: 60 riders a room, 16
connections from one address, 2,000 rooms.

### Competitions

The **Events** tab is a calendar of races: *Live*, *Upcoming* and *Finished*.

**Creating an event.** *Create event*: a name, one of your routes (optionally up and back), the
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

**Same road for everyone.** Every route has a fingerprint of the road it rides. When you join a
race, your own copy of the route is used only if it matches the race's; otherwise the race
server's copy is downloaded, checked and kept as "*name* (race copy)" (your route is never
changed). A rider on another road is refused ("Your copy of the route differs from the race's;
re-join to download it").

**Racing.** *Sign up* (you can race your category or a harder one), then *Ride* when the
waiting room opens, 10 minutes before the start: the field by category and a countdown. Your
ride starts by itself on the race clock (in a time trial, at your own start time). The
leaderboard shows the overall and each category; click a rider to follow them with the
camera (*Back to me* or `Esc` to return). The elevation profile and the map show every rider.
*End ride* abandons (DNF); your ride is saved either way, with your place, which is updated
when the results are final. *Watch* opens a race without riding (`←`/`→` change rider);
*Results* shows the overall, category, points, mountains and timing-point classifications.

**Watching a race.** Anyone can watch, with nothing to do: no sign-up, no account and no
trainer or sensors. Open *Events*, pick the race and press *Watch*.
- Every competitor is drawn on the road, with the live leaderboard by category and the
  elevation profile and map showing the whole field.
- `←` / `→` switch the rider the camera follows; click a name on the leaderboard to follow
  that rider.
- The screen stays awake while you watch.
- After the finish, *Results* shows the overall, category, points, mountains and
  timing-point classifications.

To watch a race on a shared race server, point openride at the same server first (Events →
*Race server…*). A race server takes up to 2,000 spectators per race, and riders who
signed up always get in.

**Racing bots on your own computer.** Nothing to set up: with no race server configured,
openride runs one inside the app. Create an event a few minutes ahead with some bots per
category, sign up, and ride. Everything stays on this computer (`~/.openride/race/`).

**A central race server.** To race other people, everyone points openride at the same race
server: Events → *Race server…* → its address (and the create key if it has one). The server
owns the clock, the calendar, sign-ups, the race (bots ride there) and the results; each
rider's openride sends its own rider 2 times a second and gets the whole field back. Run it like
a relay (see above), on its own port:

```bash
.venv/bin/openride race-server --host 127.0.0.1 --behind-proxy --create-key "$KEY"
# port 8768; data in ~/.openride/race-server (--data DIR); OPENRIDE_RACE_CREATE_KEY also works
```

behind an HTTPS proxy (`races.example.org { reverse_proxy 127.0.0.1:8768 }` with Caddy).
Riders' names, categories, W/kg, kit colours and race positions are public on the server;
weights and FTPs are not. A race running when the server stops is cancelled.

**Who is who.** By default a race server gives each rider a secret rider key on their
first sign-up (openride keeps it in `race_tokens.json`). With
`--auth accounts --accounts-url https://accounts.example.org` (and the accounts service's
introspect key in `OPENRIDE_ACCOUNTS_INTROSPECT_KEY`) riders sign in with their openride
account instead: Settings → *openride accounts address* → Save → *Sign in*, which opens the
accounts site to approve this openride. The account's name is the rider's name there.

**Public events and private rides.** Only organisers put events on the public calendar:
whoever has the create key, or riders listed with `--organiser RIDER_ID` (repeatable).
Anyone else creates a **private ride**: not listed, joined with its invite code (Events →
*Invite code* → *Join ride*), up to 20 riders and 50 bots, 3 upcoming per rider. A server
caps events at 100 bots, and runs at most 50 races and 2000 bots at once; events start at
most 90 days ahead. Change any of these with `--config policy.json` (see
[docs/racing.md](docs/racing.md)).

**Keeping it friendly.** Names and event titles are checked (no links, no slurs or
profanity, also spelled with digits); in a race riders send only preset messages
("Ride on", "Nice pull!", ...), one every 5 s, and anyone can mute a rider. Implausible
numbers (over 25 W/kg for 5 s, 7 W/kg for 20 min, 120 km/h) are capped and the result is
marked *under review*. Three sign-ups without starting in 30 days block sign-ups for a
week. An event's organiser can remove and ban riders from it; the server's owner bans
riders or addresses and hides events:

```bash
.venv/bin/openride race-server ban rk-0123456789ab --reason "abuse"   # or an address / network
.venv/bin/openride race-server hide EVENT_ID                         # unban / unhide undo
```

Every moderation action is appended to `moderation.log.jsonl` in the server's data folder.
An organiser sees *Riders* on their event's card in the Events tab: *Remove* takes a rider out
(they may sign up again), *Ban* also keeps them out of that event.

**Admin pages.** The race server has its own admin site at `https://races.example.org/admin`
(plain pages, no script): a dashboard (live races, riders connected, bots racing against the
caps, upcoming events), every event including private and hidden ones (search, hide, cancel,
see the riders, remove or ban one), results *under review* with why and the numbers behind
the flag (accept, or disqualify: the rider is ranked last and loses their points), server
bans by rider id or address/network with a reason and an optional number of days, organisers
(added here, besides `--organiser`), the limits in effect (read-only: they come from
`--config`), and the moderation log with filters. Every sign-in and action is logged with the
admin's id. Who gets in:

```bash
# rider keys: whoever has the admin key (at least 24 characters; or OPENRIDE_RACE_ADMIN_KEY)
.venv/bin/openride race-server --behind-proxy --admin-key "$(python -c 'import secrets; print(secrets.token_urlsafe(32))')"
# openride accounts: the listed accounts, signing in on the accounts site
.venv/bin/openride race-server --behind-proxy --auth accounts --accounts-url https://accounts.example.org \
    --admin acct-12 --public-url https://races.example.org
```

With accounts, the accounts service must list the race server's callback in
`OPENRIDE_ACCOUNTS_SERVER_CALLBACKS=https://races.example.org/admin/callback`, and the admin's
account needs two-step login and a login from the last 15 minutes; no app token is made. An
admin session lasts 30 minutes (it survives a restart; a new admin key ends them all), and sign-ins are rate-limited per address.

**Rider profiles from a database.** Riders (name, weight, FTP, category, kit, country, and
which ones are bots) are read through one small interface, `ProfileStore`. openride ships a
JSON file (`profiles.json`); a database-backed store is a Python class with `get`, `get_many`
and `list`, plugged in with one setting, `"profile_store": "python:package.module:factory"`
in `settings.json`, or `openride race-server --profile-store python:package.module:factory`.
Bots marked `is_bot` in the store join races before generated ones. See
[docs/profiles-store.md](docs/profiles-store.md); the design of the whole feature is in
[docs/racing.md](docs/racing.md).

### Pacers

Optional and off by default: press **Pacers** beside *Ride* to add up to three, or **Pacer**
(`P`) during a ride. Each one is a rider on the road beside you with a name tag showing its
target and the gap (`+12 s`: it is 12 s ahead of you; `−40 m`: you are 40 m ahead of it).
The HUD lists them with the gap and their power; `−` / `+` (or `,` / `.` for the selected one,
`;` to select the next) make it 5% easier or harder on the fly, `✕` removes it. Targets:

| Target | The pacer rides |
| --- | --- |
| Power | a fixed wattage |
| % of my FTP / W/kg | from your FTP or weight (Rider tab) |
| Speed | a constant speed, whatever the gradient |
| Finish time | so it reaches the end of the route at that time (`1:05:00`): the power is solved before the start over the route's gradients, either *constant power* or *harder on climbs* (more power uphill, less downhill), and corrected gently on the way |
| Current workout | the workout's targets (a percentage of them) |
| Rider profile | someone from your rider profiles (`profiles.json` or your `ProfileStore`): their weight and FTP, paced like a time-trialling race bot |
| My earlier ride | a replay of one of your rides on this route ("My best on this route" by default), by time and distance like the ghost; a percentage makes it faster or slower |

Pacers ride on the same physics as you (your weight, bike weight, CdA, rolling resistance, the
road's gradient and surface), so a 200 W pacer goes exactly as fast as you do at 200 W.
**Strict** pacers hold their target whatever you do; **waits for me** pacers ease off once they
are more than half of the allowed gap ahead (20 s by default: the time you need to get to them
at your speed) and never get further ahead than that. With **Draft behind pacers** on, sitting
on a pacer's wheel saves the same air drag as in races. The ride summary (and the saved
activity, under `summary.pacers`) has each pacer's time and yours against it. Pacers run in
openride itself (the 4 Hz ride loop), not in the browser, so a tablet used as the screen shows
the same; they are not used in races.

### Online accounts (in development)

`openride accounts` is the start of a hosted service where riders keep a profile. So far a
rider can sign up with a name, an email address and a password, confirm the address through
a link sent by email, log in and out (on one device or all of them), change the password,
and reset a forgotten one by email. They can also sign in with Google or Microsoft, turn on
two-step login with an authenticator app, and see their devices and recent activity on a
security page. Online accounts are optional. Subscriptions and local activity upload controls are still planned.

**Rider profile.** After login, choose *Edit rider profile* to change your display name,
age, weight, height, functional threshold power (FTP), maximum heart rate, country, region,
preferred units, avatar and primary jersey colour. Only the display name is required. Clear an optional measurement
to remove it. Age is entered in years and does not update automatically. Enter weight in kg
and height in cm. The overview shows weight in your preferred units and calculates W/kg
when both FTP and weight are present. The dashboard also shows your jersey, the number of
connected apps and the most recent profile sync among active connections.

**Sync rider settings.** Sync is manual and optional. You can still ride offline.

1. On the computer running openride, save the accounts address in the Rider settings and
   choose *Sign in*. If already connected without sync permission, sign out and reconnect.
   Tick the optional profile access box on the approval page. Only approve a trusted computer.
2. Save your local edits before choosing *Compare profiles*. The comparison reads your
   online profile and shows differences from the last saved settings on this computer.
3. Select fields, then choose *Use online values* to import or *Use local values* to upload.
   Confirm the replacement. If either side changed, compare again before retrying.
   Weight is compared in kg to one decimal place. Height is in cm. Missing values, automatic
   units and values outside the supported range cannot replace a setting.
4. Revoke a connection under *Security → Apps* or sign out locally to end access.
   Revocation does not erase values already copied to a device.

The permission covers display name, weight, height, FTP, maximum heart rate, units, avatar
and primary jersey colour. Display name is also used for local group rides. To include
country and region, enable their sync in *Edit rider profile*. Age, credentials, hardware
settings and activities are excluded from profile sync. The account does not create a public profile.

**Private ride storage (API only).** When connecting a computer, you can separately allow
it to upload and read rides, including route names, power, weight and heart rate. Existing
connections have no activity access. GPS access requires a second checkbox and is off by
default. Without it, the service strips sample coordinates on upload and download. Route
names may still reveal a place. Review or revoke the connection under *Security → Apps*.
Granting permission alone uploads nothing. The local uploader and history pages are still
in development.

The service accepts rides started within the past 30 days and hides them as soon as that
window ends. Scheduled cleanup removes expired rows. Account downloads include retained
rides and deleting the account removes its online activities. Local copies are unaffected.
Initial limits per rider are 300 recordings, 32 MiB of stored JSON and 60 upload attempts
per hour. Each request is limited to 8 MiB and 43,200 samples.
The selected fields control each copy. A computer with permission can read and update
all allowed fields until revoked or expired.

**Account settings.** Confirm your password before changing your email, downloading your
account data or deleting your account. With provider-only login, confirm your identity on
the Security page first, then return to the action within five minutes. Each confirmation
allows one action.

- To change email, open the newest link in the same logged-in browser within one hour and
  confirm. The old address receives a notice. Other sessions and outstanding reset links end.
- *Download account data* saves a private JSON file with your profile, connected identities,
  devices, sessions and retained security activity. Times are Unix seconds.
- *Delete account* requires typing `DELETE`. It permanently removes the online account and
  associated records from the live database. Local rides and settings remain on your computer.
  Hashed rate-limit counters expire separately.

It runs on a server, like the relay, and uses the server extra:

```bash
.venv/bin/pip install ".[server]"
.venv/bin/openride accounts          # http://127.0.0.1:8767, mail to a local test inbox
```

To try it on one computer, run a catch-all inbox such as [Mailpit](https://mailpit.axllent.org/)
next to it (`mailpit --smtp 127.0.0.1:1025 --listen 127.0.0.1:8025`): every email the service
sends shows up at <http://127.0.0.1:8025> and nothing leaves the machine.

On a server, put it behind an HTTPS proxy (as for the relay, port 8767) and start it with
`openride accounts --behind-proxy`. It refuses to start that way without its public address.

*Running behind a proxy.* `--behind-proxy` means exactly one trusted proxy (Caddy, nginx)
sits in front, on the same machine or network, and is the only way in. The service then
takes each rider's address for its per-address limits from the **last**
`X-Forwarded-For` entry, the one that proxy adds; earlier entries come from the client and
are ignored. Bind the service to `127.0.0.1` so nobody can reach it around the proxy and
make up the header, and don't chain a second proxy or CDN in front (the last entry would be
that proxy's address). Without `--behind-proxy` the header is ignored and every rider has
the proxy's address, so they share one set of limits: when requests arrive from a proxy on
this machine (a loopback address with `X-Forwarded-For`) and the flag is off, the service
logs a warning once. Emailed links use `OPENRIDE_ACCOUNTS_URL`; a sign-up has to be confirmed
in the same browser at that same address (on one computer, `localhost` and `127.0.0.1`
count as different addresses), and the pages say so when they are opened at another one.
Settings come from the environment:

| Variable | What |
| --- | --- |
| `OPENRIDE_ACCOUNTS_URL` | the public address, e.g. `https://accounts.example.org`; it goes into the emailed links |
| `OPENRIDE_SMTP_HOST`, `OPENRIDE_SMTP_PORT` | your mail provider's SMTP server (default: `127.0.0.1:1025`). The mail settings can also be set at `/admin/mail` (see *Mail server* below); what is saved there wins |
| `OPENRIDE_SMTP_USER`, `OPENRIDE_SMTP_PASSWORD` | its login |
| `OPENRIDE_SMTP_TLS` | `starttls`, `ssl` or `none` (default: chosen from the port; `none` only works for a local server) |
| `OPENRIDE_MAIL_FROM` | the sender, e.g. `openride <no-reply@example.org>` |
| `OPENRIDE_TOTP_KEY` | 64 hexadecimal characters (32 random bytes) for authenticator encryption. See below. |
| `OPENRIDE_ACCOUNTS_DB` | the database file (default: `~/.openride/accounts/accounts.db`) |
| `OPENRIDE_ACCOUNTS_BREACH_CHECK` | `0` turns off the breached-password check |
| `OPENRIDE_GOOGLE_CLIENT_ID`, `OPENRIDE_GOOGLE_CLIENT_SECRET` | offer *Log in with Google* |
| `OPENRIDE_MICROSOFT_CLIENT_ID`, `OPENRIDE_MICROSOFT_CLIENT_SECRET` | offer *Log in with Microsoft* (personal accounts: Outlook.com, Hotmail, Live) |
| `OPENRIDE_ACCOUNTS_INTROSPECT_KEY` | a long random secret shared with race servers (`openride race-server --auth accounts`); unset, `/api/introspect` is off |
| `OPENRIDE_ACCOUNTS_ADMINS` | administrators: account ids (`acct-12`) or email addresses, separated by commas or spaces (see *Admin pages* below) |
| `OPENRIDE_ACCOUNTS_SERVER_CALLBACKS` | race servers whose admins sign in here: their exact callback addresses, e.g. `https://races.example.org/admin/callback` |

How passwords are handled (following NIST SP 800-63B-4 and the OWASP cheat sheets): at least 15
characters and up to 128, with no rules about capitals or symbols; passwords that are easy to
guess or that appear in a known data breach are refused; every form has a *Show password*
box, and pasting and password managers work. Passwords are stored only as Argon2id hashes,
upgraded at the next login if the settings are raised, and are Unicode-normalised (NFC) first
so an accented letter is the same however it was typed. Wrong passwords are slowed down (5
for one account from one network address or 20 total from that address in 15 minutes; the counts are kept in the
database, so a restart doesn't reset them), and a wrong password and an unknown address get
the same answer. A login lasts a
month at most and ends after two weeks without a visit; changing or resetting the password
logs out every other device and sends the account a notice. The breach check asks
[Have I Been Pwned](https://haveibeenpwned.com/Passwords) with the first five characters of the
password's SHA-1, never the password. The same check runs after each login, so a password that
leaks later has to be changed at the next visit. The *Terms* and *Privacy policy* pages are
placeholders: whoever runs the service has to write them before opening sign-up to the public.

**Email confirmation.** Open the confirmation link in the same browser profile that
requested it. Each link needs a matching one-hour cookie. A later request invalidates
the previous link. Existing pending links from before this update require a new sign-up.

**Authenticator keys.** Install the updated server extra before upgrading. The first startup
encrypts existing authenticator secrets with AES-256-GCM. For hosting, set `OPENRIDE_TOTP_KEY`
before that startup (generate it with `python -c "import secrets; print(secrets.token_hex(32))"`).
Otherwise the service creates a private key file beside the database with `.key` appended.
Back up the key separately and retain it across restarts. Losing the key prevents startup
with encrypted records. Protect older backups and SQLite journals that may contain plaintext.
To move a local installation to a secret manager, use the existing key file's contents.

**Two-step login.** On the security page a rider can add an authenticator app (any TOTP app:
enter the setup key by hand; there is no QR code yet). Finish in the same session within
five minutes of starting setup or authenticate again to restart. Logging in then also takes the app's
six-digit code, however they log in, including after a password reset and through Google or
Microsoft. Ten single-use recovery codes are shown once for a lost phone. Turning it off takes
the password and a code. There is no other way back in if the app and the codes are both lost.

**Security page.** Devices that are logged in (each can be logged out), and the last 25 things
that happened to the account: logins, wrong passwords, password and two-step changes. A login
from a browser the account hasn't seen before is reported by email. The log keeps the network
address and browser of each event for 180 days.

**Connecting openride.** In openride, *Settings → Sign in* (with `accounts_url` set) opens
`/connect/openride` in the browser. The rider logs in if needed and approves openride on this
computer; the browser goes back to openride with a one-time code (valid two minutes, once),
only ever to `http://127.0.0.1:PORT/api/account/callback` (or `localhost`, `[::1]`), and
openride trades the code for an *app token* that it keeps in `~/.openride`, never in the page.
An app token lasts 180 days and is listed on the security page under *Apps*, with when it was
last used and a *Revoke* button. Logging out on every device does not disconnect apps;
changing or resetting the password does. Signing out in openride revokes its token. What apps
and race servers can call:

| Call | What |
| --- | --- |
| `POST /api/connect/token` `{code, redirect_uri}` | openride exchanges the code for `{token, id, name, expires_at}` plus separate `sync_token` and `activity_token` credentials only for approved permissions |
| `GET /api/profile` with the sync bearer token | Read allowed fields and the current revision. The race sign-in token cannot access this endpoint. |
| `POST /api/profile` with the sync bearer token | Send `{revision, changes}` with selected fields. Empty changes acknowledge an import. A stale revision returns 409. |
| `POST /api/activities` | Activity bearer token. Send an uncompressed JSON recording. Returns an opaque ID with 201, 200 on an identical retry or 409 for different content under the same local ride ID. |
| `GET /api/activities?offset=0` | Activity bearer token. Up to 30 summaries, newest first. Use `next_offset` until null. |
| `GET /api/activities/{id}` | Activity bearer token. Returns the rider’s recording or 404. |
| `POST /account/activities/{id}/delete` | Signed-in owner’s browser session and CSRF form token only. Returns 204. |
| `GET /api/me`, `Authorization: Bearer TOKEN` | `{id: "acct-N", name, email_verified, created}`; never the email address; 401 for a revoked or expired token |
| `POST /api/token/revoke`, `Authorization: Bearer TOKEN` | the token ends (204) |
| `POST /api/introspect` `{token}`, `X-Openride-Introspect-Key: KEY` | for race servers: `{active: true, id, name, verified}` or `{active: false}`; not counted as a use |

For the activity API, send `Authorization: Bearer ACTIVITY_TOKEN`. Use the local activity
JSON structure with `summary`, `samples` and optional `intervals`. The local ID is
`summary.id` and the start is Unix seconds. The server keeps allowlisted performance
fields, zones, workout names and interval results. It skips the workout definition and
unrelated metadata. Optional `source` accepts `device` and `version` strings. Include
`include_gps: true` only for rides selected for coordinate sharing and omit coordinates
from the request otherwise. The activity token cannot access profile or race endpoints.

These endpoints are rate-limited per network address, and unknown tokens or wrong keys are slowed down.

**Admin pages.** Administrators (the owners listed in `OPENRIDE_ACCOUNTS_ADMINS`, and accounts
given the role on these pages) open `/admin` once they
have two-step login on. They find an account by email (or its start), id (`acct-12`) or name,
and see what its rider sees: profile summary, devices with their address, apps, the security
log; never a password hash, an authenticator secret, a token or a recovery code. With a login
from the last 15 minutes (else *Log in again* first) an admin can:

- *disable* an account (with a reason): its logins end, its apps are disconnected, it can't
  log in (only someone who types the right password is told why) and `/api/introspect`
  answers `{active: false}`; *enable* it again (apps stay disconnected);
- log it out on every device, revoke one app or all of them;
- reset its two-step login, after typing the account's email address to confirm.

- send a new confirmation link to an account that never confirmed its address (the link
  also asks for a new password, since whoever signed up may not be whoever reads the inbox),
  or mark the address confirmed;
- move an account to a new address: a link goes there, and the account moves (and its
  logins end) only when it is opened; the old address gets a notice;
- delete an account, after typing its email address: as when riders delete their own,
  everything about it goes (profile, logins, apps, links, security log); the rider gets a notice;
- invite someone: they get a link, valid for a week, to choose their name and password, which
  confirms the address;
- give an account the administrator role, or take it back.

`/admin` lists every account, 50 a page, with filters (email not confirmed, disabled,
administrators, two-step login on or off), sorted newest, oldest or by last login, and the
search above it.

*Owners and administrators.* The accounts in `OPENRIDE_ACCOUNTS_ADMINS` are the *owners*: the
pages can't take that away. An owner (or another administrator) can give a confirmed account
the administrator role from its admin page; it is kept in the database and still needs
two-step login to use. Only an owner can change an owner's account or the mail server.
Nobody can disable, delete, move or demote their own account from the admin pages.

Each change is written to the account's security log, where the rider reads "An administrator
…" (not who, nor from where), and to the admin's own log with the account's id. Disabling and
resetting two-step login also email the rider. The emails these changes send count towards
the usual three an hour per address, and 30 an hour per administrator.

**Mail server.** `/admin/mail` shows the mail settings (server, port, encryption, login,
password, from address) and where each comes from: *saved here*, *from the environment*
(`OPENRIDE_SMTP_HOST`, …) or *the built-in default*. An owner can change them there, with a
login from the last 15 minutes; they apply at once, no restart. Precedence, field by field: a
value saved on the page wins over the environment, which wins over the default. A field that
was never changed on the page keeps following the environment, and *Forget the saved
settings* goes back to the environment's entirely. The password is sealed with the same key as
authenticator secrets (`OPENRIDE_TOTP_KEY` or the `.key` file) and never shown: leave the field
empty to keep it, or tick *Clear the password*. Settings that would send mail unencrypted to
another machine are refused. *Send test email* sends one to the admin's own address now and
shows the mail server's error if it fails (ten an hour). While mail still goes to
`127.0.0.1:1025`, the local test inbox, `/admin` warns that confirmation emails aren't
really going out. Changes are written to the admin's own log (which fields, never values).
Race servers cache introspection answers for up to a minute, so a disabled rider's races
stop within a minute.

**Google and Microsoft.** Register an application with the provider (Google Cloud console →
*OAuth client ID*, type *Web application*; Microsoft Entra → *App registrations*, account type
*Personal Microsoft accounts*), give it the redirect address
`https://accounts.example.org/login/google/callback` (or `/login/microsoft/callback`), and set
the client ID and secret above. The buttons appear once both are set. openride asks only for
the rider's name and email address and never sees their Google or Microsoft password. A
provider is never joined to an existing account by matching email addresses: the account's
owner connects it from the security page. Google's verified addresses are accepted as
confirmed; an account created through Microsoft still confirms its address by email.
Enable the optional `auth_time` ID-token claim in the Microsoft registration for fresh sign-in.
The server checks RS256 signatures using public keys fetched from the provider at sign-in.
If keys are unavailable, provider sign-in must be retried.

### A tablet as the screen (Amazon Fire, iPad, Android)

Bluetooth stays on the computer (or a Raspberry Pi) that runs openride; the tablet just shows
the ride. Start it with

```
openride serve --lan
```

It prints the address to open on the tablet and a 6-digit PIN. The tablet asks for the PIN once;
this computer never does. Touch screens get bigger buttons and on-screen versions of every
keyboard shortcut. Touch-only devices start on the **tablet** graphics preset, the lightest one,
meant for Amazon Fire and other budget tablets. Connect Strava from the computer, not the tablet.

Wrong PINs are limited: 5 from one address, and 30 from all addresses together, lock the PIN
page for five minutes (group codes count too). Each attempt counts as soon as it arrives, so
sending many at once doesn't get more guesses. openride answers to this computer's IP
addresses under `--lan`; if you open it by a DNS name of your own, list that name in the
`OPENRIDE_ALLOWED_HOSTS` environment variable (comma separated).

### Security of the local server

openride trusts this computer without a sign-in, so it makes sure requests come from its own
page and not from another web site open in the same browser:

- It answers only to `127.0.0.1`, `localhost`, `[::1]` and this computer's own name (plus its
  network addresses under `--lan`): a site that re-points its own name at 127.0.0.1 (DNS
  rebinding) gets *421 Misdirected Request*.
- The ride WebSocket (`/ws`) and every request that changes something (POST, PUT, DELETE) must
  come from openride's own page, opened as `http://127.0.0.1:8765` or `http://localhost:8765`
  (or the network address under `--lan`). Browsers say where a request comes from (`Origin`,
  `Sec-Fetch-Site`); anything from another site, even another port on this computer, gets
  *403*. Programs that are not browsers (another rider's openride, scripts) send neither and
  are let through.
- Request bodies must be JSON (`Content-Type: application/json`) or a file upload; only the PIN
  page posts a form.
- `profile_store` (it can load Python code), `network_pin` and `network_secret` can't be
  changed from the browser: edit `settings.json` for those. The settings page never gets
  `network_secret`.
- `settings.json` holds your API keys, so it is written readable by you only (0600) and the
  `~/.openride` folder is 0700; openride fixes both when it starts.

### Phone companion

Use your phone as a remote and a second screen while you ride. In **Rider → Phone companion**
press **Turn on**, then **Pair a phone** and scan the QR code with the phone's camera (or open
the address shown on the phone and type the 6-digit code). The phone page shows power, heart
rate, cadence, speed, gear, grade, time and distance, the workout step with its target and
countdown, and has big buttons for: shift up / down (virtual gears; the phone gives a short
vibration where the browser allows it), ERG target ± (or workout intensity ± in a workout),
ERG on / off, pause / resume, skip a workout step (tap twice), lap marker and end ride (with a
confirm). The **Screen** tab draws the elevation profile with your position, a map, and the
standings in a race or group ride. It works in iOS Safari and Android Chrome, portrait or
landscape, updates about once a second and reconnects by itself. Browsers only let a web page
keep the screen on (Wake Lock) on https pages, so over the local network set Auto-Lock /
Screen timeout longer while you ride. Phone volume keys can't be used by web pages.

**Security model.**

- It uses **your local network only**: the phone talks straight to this computer over Wi-Fi.
  Nothing goes through the internet or a cloud service.
- openride's own server listens on `127.0.0.1` only, as always (unless you start it with
  `serve --lan` for a tablet, see above, which has its own PIN). Only while the companion is on
  does openride open a **second, separate listener** on the local network (port 8769). That
  listener serves the phone page and the companion API, nothing else: the desktop UI, settings,
  routes, activities and every other API are not reachable from the network, with or without a
  phone's token.
- Apart from the phone page itself and the pairing request, everything there needs a **device
  token**. A phone gets one by presenting the pairing code, which is valid for 2 minutes, works
  once, and is burnt after 5 wrong guesses. Pairing is rate limited: 5 wrong codes from one
  address lock it out for 5 minutes, and at most 20 pairing attempts a minute are accepted
  overall. The token is 256 random bits, kept by the phone as an HttpOnly cookie and stored on
  the computer only as a SHA-256 hash (`companion.json`). **Remove** in the list of paired phones
  signs that phone out at once; **Turn off** closes the listener.
- The connection is **plain HTTP** (no certificates to install on a phone), so someone else on
  the same network could read what is sent: your ride numbers and the token. Use it at home or
  on a network you trust, not on public Wi-Fi.

**Troubleshooting.**

- The phone must be on the **same Wi-Fi** as the computer, not a guest network (those often
  keep devices apart), and not on mobile data. A VPN on either side can also get in the way.
- **macOS** asks once whether Python / openride may "accept incoming network connections":
  choose *Allow* (System Settings → Network → Firewall → Options if you missed it).
  **Windows** shows a Defender Firewall prompt: allow *Private networks*; if your Wi-Fi is set
  to *Public*, switch it to *Private* or allow the app for public networks.
- "Could not listen on port 8769": another program uses it; set `"port"` in
  `~/.openride/companion.json` to another number and turn the companion off and on.
- If the address shown starts with an unexpected number (several network adapters), open the
  phone page with the computer's Wi-Fi address instead: `http://<address>:8769/companion/`.

### Try it without hardware

```bash
./run.sh --sim            # Windows: run-windows.bat --sim
```

A simulated trainer and HR strap connect automatically. The virtual rider rides the road in your
virtual gear: its cadence follows the road speed and the gear, it holds about 72% of FTP on the
flat rising to 95% on steep climbs, loses power grinding below ~60 rpm and spins out past
~110 rpm, so shift as you would on a bike. The *easier / harder* buttons change its effort
(50–150%, in 10% steps). Its heart rate follows the power with a lag, up to 190 bpm.
In ERG it spins at ~88 rpm whatever the gear, and its legs hold a limited torque: ask for more
watts than they can push (a high target, or *easier* a few times) and the cadence sinks under
the trainer's growing resistance until it stalls, as on a real trainer, unless ERG easing is on.

## First ride

1. **Rider** tab: set your weight and FTP. Leave trainer difficulty at 0.5 to start; that's
   Zwift's default, where a 10% climb feels like 5%.
2. **Devices** tab: pedal a few strokes to wake the trainer, **close Zwift** (and the Zwift
   Companion app, which can also hold the connection), then press **Scan**. Click *Use as trainer*
   on your trainer and *Use as hr* on your strap. They're remembered and reconnect automatically
   next time.
3. **Routes** tab: drop in a GPX file, from Strava, Komoot, RideWithGPS, Garmin Connect, or any
   route planner. [`samples/`](samples) has Victorian climbs (Falls Creek, Mt Hotham, Mt Buffalo,
   Mt Donna Buang, Mt Baw Baw, Mt Buller, Lake Mountain, Mt Macedon), both sides of the
   Desierto de las Palmas and a Vilafamés loop (Castellón), five
   California Alps passes around Markleeville (Monitor ×2, Ebbetts ×2, Carson) and nine San
   Francisco Bay Area climbs (Mt Diablo ×2, Mt Hamilton, Mt Tamalpais, Old La Honda, Kings
   Mountain, Tunitas Creek, Montebello, Mt Umunhum), one GPX per climb:
   `openride route add samples/*.gpx`.
4. Optionally pick a **workout**, then press **Ride**. Start pedalling and the ride starts by itself.

### Ride keys

| Key | Action |
| --- | --- |
| `Space` | start / pause |
| `↑` `↓` or `+` `−` | virtual gear (1–24) |
| `E` | ERG on/off |
| `[` `]` | workout intensity −/+ 5% |
| `S` | skip workout segment |
| `C` | camera: chase / first person / side / drone |
| `V` / `F` | street-level photos on/off / full screen |
| `L` | swap road side (keep left/right) |
| `M` | sound on/off |
| `P` | add a pacer |
| `,` `.` / `;` | selected pacer −/+ 5% / select the next pacer |

When you end the ride you get a summary with an interval table, and the ride is saved under
**Activities** with charts and a TCX download. Rides are also checkpointed every minute, so
nothing is lost if the computer crashes.

### While you ride: auto-pause, sensor warnings, audio cues

- **Auto-pause** (on by default; **Rider** tab → *Auto-pause*). When you stop pedalling and
  the bike has rolled to a stop (speed and power about zero, cadence zero) for more than 3 s
  (*Auto-pause after stopped for*), the ride clock stops: moving time, the workout timer and
  the recording all wait, and the HUD shows *Auto-paused*. Pedal and it carries on. Elapsed
  time still counts, and ghosts and pacers ride on. Races and group rides never auto-pause,
  because everyone else keeps going, and the HUD says so when you stop. Space still pauses
  by hand. Average power, NP and TSS are over moving time, so a coffee stop doesn't lower
  them. The summary and the saved ride show moving time and how long and how often the ride
  auto-paused. The phone companion's clock stops too.
- **Sensor warnings.** If power, cadence, heart rate or the trainer stop sending data for 5 s
  (*Warn when a sensor sends nothing for*), or a device drops and is reconnecting, a red note
  on the HUD names it. It goes away when the data comes back. Each dropout is saved with the
  ride, and the summary lists them ("Heart rate sent no data at 12:30 for 0:08"). Samples
  from those stretches are marked, so their zeros don't pull NP down. A device you remove
  on the Devices tab is not warned about.
- **Workout audio cues** (off by default; **Rider** tab → *Workout audio cues*, kept in this
  browser). During a workout a voice says what's next 10 s ahead ("Next: 3 minutes at 250
  watts in 10 seconds"), beeps 3-2-1 into each interval change, and says *Halfway*, *Last
  interval* and *Workout complete*. You can choose the voice (by default one for your
  browser's language), the volume, or *Beeps only*. Without speech in the browser, cues fall
  back to beeps. Cues follow the Sound switch (`M`), so they're silent when sound is off, and
  they never play in races.
- **Climb milestones** (on by default; **Rider** tab → *Climb milestones*). On a categorised
  climb (Cat 4 to HC), the climb panel's bar has a tick every 10 % (or every 25 %), lit once
  you pass it. Each time you pass one, a short badge on the panel says how far is left ("30%
  · 2.1 km to go"), with how you stand against your best time there if you have one. At the
  top it says "Summit! 12:34 (PB −0:15)". *On with voice* also says it ("Thirty percent. 2.1
  kilometres to go."), in your language and units, with the cue voice and volume above; like
  the cues it needs Sound on and stays quiet in races. Each milestone shows once per climb:
  riding back down or wobbling around a mark doesn't repeat it. The phone companion shows
  them too. Uncategorised climbs have none.
- **Screen stays on** (on by default; **Rider** tab → *Keep the screen awake while riding*).
  Trainer data isn't keyboard or mouse input, so a long ERG workout would otherwise let the
  screensaver or display sleep start. From the start of a ride to its end (paused included),
  and in a race's waiting room or while watching one, the browser holds a screen wake lock,
  and openride asks the computer it runs on not to sleep (`caffeinate` on macOS, the
  Windows power request, `systemd-inhibit` on Linux where it exists). Both are let go when
  the ride ends or openride quits. A browser on another device that opens openride over the
  network by IP (`http://192.168…`) isn't allowed to keep its own screen on, as that needs
  https or this computer; set that device's screen timeout instead.

## ANT+

ANT+ is optional: Bluetooth needs nothing extra, and without ANT+ installed the Devices tab
simply says so. To use ANT+ devices you need a **USB ANT+ stick** (Garmin USB-m / USB2 ANT stick,
CYCPLUS, Anself, any stick with USB id `0fcf:1008` or `0fcf:1009`) and the `ant` extra:

```sh
pip install "openride[ant]"          # or, in a checkout: .venv/bin/pip install -e ".[ant]"
```

It adds [openant](https://github.com/Tigge/openant) (MIT) and pyusb (BSD-3-Clause), which talk to
the stick through **libusb**.

**Supported devices** (the same roles as Bluetooth ones; mix them as you like):

| ANT+ profile | Role in openride | What it does |
| --- | --- | --- |
| **FE-C** (fitness equipment: Tacx, Wahoo, Elite, Saris, Zwift Hub...) | Smart trainer | power, cadence, speed (and HR if the trainer relays it); simulation mode (grade, rolling resistance, wind resistance), ERG target power, rider and bike weight |
| **Bicycle Power** (crank, pedal, hub meters) | Power meter, or a read-only trainer | power (page 16, or from wheel / crank torque), cadence |
| **Heart Rate** | Heart rate | bpm |
| **Speed & Cadence**, Cadence, Speed sensors | Speed / cadence | cadence (used before the power meter's or trainer's); wheel speed when the trainer reports none |

Pair them in **Devices → Scan**: ANT+ devices are listed next to Bluetooth ones with their
device number (*ANT+ trainer (FE-C) 12345*), and are remembered by it (`ant:fec:12345`). From
the command line: `openride scan --ant`, then e.g. `openride pair trainer ant:fec:12345`
(profiles: `fec`, `pwr`, `hr`, `spdcad`, `cad`, `spd`; roles `trainer`, `power`, `hr`, `cadence`).
One stick serves every ANT+ device (8 channels on usual sticks; a scan borrows the free ones for
a few seconds). Paired devices keep searching for their device number, so a sensor that sleeps
or drops out comes back by itself, and if the stick is unplugged openride picks it up again
when it is plugged back in.

With an FE-C trainer and a separate power meter, **Rider → Recorded power** picks which one
records your ride: *auto* and *power* use the power meter while it reports, *trainer* the trainer.
The trainer is controlled either way.

A scan's wildcard search finds **one device of each kind** (the first it hears). With two power
meters or HR straps in the room, wake only yours, or pair by number (`openride pair power
ant:pwr:NUMBER`; the number is on the device's packaging, or in its app).

### Setup per system

- **Linux:** install libusb (`sudo apt install libusb-1.0-0`, or your distribution's package)
  and let your user open the stick with a udev rule, then unplug and replug it:

  ```sh
  echo 'SUBSYSTEM=="usb", ATTRS{idVendor}=="0fcf", ATTRS{idProduct}=="100[89]", MODE="0666"' \
    | sudo tee /etc/udev/rules.d/42-ant-usb-stick.rules
  sudo udevadm control --reload-rules
  ```

  If a kernel module (`usb_serial_simple`) grabs the stick, openant detaches it.
- **macOS:** `brew install libusb`. No driver is needed. Quit Garmin Express and other ANT+ apps
  (only one program can use the stick).
- **Windows:** the stick needs the **WinUSB** driver: run [Zadig](https://zadig.akeo.ie/), pick
  *Options → List All Devices*, choose the ANT stick (`ANT USB-m Stick` / `ANT USBStick2`, USB id
  `0FCF 1009`/`1008`), select **WinUSB** and *Replace Driver*. pyusb also needs `libusb-1.0.dll` (from
  [libusb.info](https://libusb.info), the `VS2019/MS64/dll` one for 64-bit Python) next to
  `python.exe` or in `C:\Windows\System32`. Note that Garmin Express, Zwift and
  TrainerRoad on Windows expect Garmin's own driver: with WinUSB on the stick they won't see it
  (Zadig can put the original driver back).

### Troubleshooting

- **"ANT+ needs the optional extra"**: install `openride[ant]` (see above) and restart openride.
- **"ANT+ needs libusb"**: install libusb for your system (see above).
- **"no ANT+ USB stick found"**: plug it in (openride keeps looking every few seconds); on Windows
  check the WinUSB driver with Zadig.
- **"permission denied"** (Linux): add the udev rule above, then unplug and replug the stick.
- **"in use by another program"**: close Garmin Express, Zwift, TrainerRoad, GoldenCheetah...
- **A device stays at *connecting***: it isn't transmitting (pedal, wet the HR strap's contacts),
  it is too far from the stick (use a USB extension cable to put the stick near the trainer:
  USB 3 ports also disturb the 2.4 GHz radio), or another app on another computer holds the trainer.
- **"all 8 ANT+ channels are in use"**: forget a device you don't use.

What has been tested: the page decoding / encoding and the channel management, reconnects and
error paths are covered by automated tests against a simulated ANT node; real-hardware testing of
ANT+ is still to be done, so please report how your stick and devices behave.

## Zwift hardware notes

- **Zwift Hub (Classic / One)** speaks standard FTMS, so openride gets power and cadence and sets
  the resistance. Update its firmware in the Zwift Companion app first.
- **Zwift Cog / Zwift Hub One** with no derailleur: use openride's **virtual gears**
  (`+`/`−` keys, or the Zwift Ride / Play / Click shifters).

### Virtual gears

openride has 24 virtual gears with Zwift's ratios (gear 1 = 0.75, like 34×45, up to gear 24 = 5.49),
shifted with `+`/`−` (or `↑`/`↓`) or the Zwift Ride / Play / Click shifters. The ride starts in the
virtual gear closest to your real one; hover the gear on the HUD to see its ratio and how many
times the watts of your real gear it takes at your current cadence and grade.

**Set your real gear.** Leave the chain in one real gear and enter it under **Rider → Real gear
for virtual shifting** (chainring and cog teeth; default 36×15 = 2.40, which is virtual gear 12).
It matters: openride works out your wheel speed on the trainer from it (when the trainer doesn't
report a speed), and every virtual gear is felt relative to it. If the real gear is wrong, every
virtual gear feels off by the same factor. With a Zwift Cog (one cog, no derailleur), enter your
chainring and the Cog's tooth count.

**How a gear feels (setting `virtual_shifting`).** In a gear *q* times your real one, the same
cadence means *q* times the road speed, and your legs feel *q* times the road's force at that
speed: the climb, the rolling resistance and the air drag (which grows with the square of the
speed). With the default **`equivalent_grade`**, openride works that force out several times a
second and sends it to the trainer as **one grade**, the grade at which the trainer's own physics
(sent as crr 0.004 and your own air drag coefficient) resists with exactly that force at its wheel
speed. Every FTMS trainer honours the grade, so a harder gear is harder everywhere: on the flat
at 85 rpm, going from 36×15 to virtual gear 18 (×1.56) takes the trainer from ~0% to ~3.6% and
from ~95 W to ~310 W, as on a real bike. Trainer difficulty scales only the route's grade, never
the gear's effect (like Zwift): at difficulty 0.5 a 10% climb sends 5% in your real gear, plus
whatever the gear adds. On descents the grade sent goes negative, but a harder gear still adds
resistance. What is sent is clamped to ±40% (what trainers accept) and then to **Max / Min grade
sent to trainer** (20% / −10% by default: 20% at 85 rpm in 36×15 is already ~1300 W, so it
only bites in absurd gears).

`"virtual_shifting": "scaled"` (Rider tab) restores the old model: the gear scales the grade
(after difficulty), crr and air drag. Many trainers, the Zwift Hub included, ignore crr and air
drag in simulation mode, so with it the gears barely change anything on the flat.

The rider's weight + bike weight is the mass used for both the road and the trainer; trainers
that assume their own mass feel proportionally lighter or heavier on every grade.

- **Zwift Ride, Zwift Play and Zwift Click controllers** work as handlebar buttons; see below.
- A trainer can only be controlled by **one app at a time**. If openride shows the trainer as
  *read-only* or doesn't change resistance, quit Zwift, TrainerRoad and the Companion app, then
  reconnect.

## Handlebar controllers (Zwift Ride / Play / Click)

The buttons on the **Zwift Ride** hoods, a **Zwift Play** pair or a **Zwift Click** control
the ride. Pair them in **Devices → Scan → Use as controller**. A Zwift Play has two pads, so
pair both: openride has two controller slots.

| Button | Action |
| --- | --- |
| Right shifters, right paddle, Click **+** | Harder virtual gear |
| Left shifters, left paddle, Click **−** | Easier virtual gear |
| **A** | Start / pause / resume |
| **B** | ERG mode on/off |
| **Y** | Street-level photos on/off |
| **Z**, d-pad **→** | Change camera |
| d-pad **↑ / ↓** | Workout intensity ±5% (ERG: ±10 W) |
| d-pad **←** twice | Skip the current workout segment |

To remap a button, add it to `controller_buttons` in `~/.openride/settings.json`, e.g.
`"controller_buttons": {"y": "skip", "z": "none"}`. The actions are `gear_up`, `gear_down`,
`pause`, `erg`, `harder`, `easier`, `skip`, `camera`, `street` and `none`. The button names
are printed by `openride controller` (below), and shown in the Devices tab when you press one.

**Testing a controller:** run `openride controller`. It finds the controller, prints its
firmware and every message it sends, and shows the button name and action for each press.

**Locked firmware:** Zwift locks the **Zwift Ride V2** (firmware 1.3 and later) and the
**Zwift Click v2** to its own app. They hide their service until unlocked from Zwift, and
openride can't unlock them. openride says so when you connect one. Earlier Zwift Ride firmware,
the Zwift Play and the original Zwift Click are not locked.

The controller protocol was worked out by the open-source community
([BikeControl](https://github.com/OpenBikeControl/bikecontrol),
[zwiftplay](https://github.com/ajchellew/zwiftplay),
[qdomyos-zwift](https://github.com/cagnulein/qdomyos-zwift)). openride's implementation is
its own and has not yet been tested against real hardware.

## Route builder, links and famous climbs

Routes tab:

- **Build a route**: a map (road map or aerial imagery). Click to add points; the route follows
  the roads between them (untick *Follow roads* for straight lines). Drag a point to move it,
  click the line to add a point there, right-click (long-press) a point to remove it. Undo / redo
  (Ctrl+Z / Ctrl+Shift+Z), *Reverse*, *Out and back*, *Close loop*. Distance, climbing, the
  steepest grade and the elevation profile update as you go, and the line is coloured by
  gradient (hover the profile to find a spot on the map). *Save route* imports it exactly like a
  GPX file: it rides in 3D, appears in the route list and has a route fingerprint like any other.
- **Import from link**: paste a RideWithGPS route or ride (public, or with its privacy link), a
  Strava route or activity (needs *Connect Strava*; reconnect once if you connected before this
  version, so Strava asks to let openride read your routes and activities), a public Komoot tour,
  or any link to a GPX / TCX file. Komoot tours that need a sign-in can't be fetched: on
  komoot.com choose *Download → GPX file* and import the file.
- **Famous climbs**: 43 climbs (Alpe d'Huez, Ventoux from all three sides, Stelvio, Tourmalet,
  Angliru, Mortirolo, Zoncolan, Sa Calobra, the Flemish and Ardennes walls, Hardknott,
  Haleakalā, Mt Washington, the Victorian Alps…), searchable and filtered by country, with their
  published length, climbing and average grade. *Add* routes the climb from its start to the
  summit and imports it. Each entry was checked against the road (`scripts/check_climbs.py`: the
  routed length is within 15 % of the published one). Short, steep walls (Koppenberg, Mur de Huy)
  ride a little gentler than published, because terrain elevation is smoothed over ~200 m.

**Services contacted, and when** (always by openride on this computer, never by the browser):

| When | Who | What is sent |
| --- | --- | --- |
| a leg is drawn with *Follow roads*, or a climb is added | the routing service in settings, by default [BRouter](https://brouter.de) (`routing_url`, `routing_profile`; any BRouter server or OSRM API works, or empty for straight lines only) | the two ends of that leg, nothing else. At most one request a second; every answer is cached in `cache/routing/`, so a leg is asked for once |
| the builder map is open | Esri (road map and imagery tiles), as for the 3D view | tile coordinates; cached in `cache/tiles/` |
| a route is saved / imported | the elevation tile server and Nominatim, as for any GPX import | tile coordinates; the start rounded to ~1 km |
| *Import from link* | the site in the link (RideWithGPS, Komoot, the file's host), or Strava's API | the link. Your Strava token goes to `www.strava.com` only; no token or header is ever sent to any other site, including after a redirect |

Link imports only fetch `http(s)` links, at most 10 MB in 30 s, and refuse addresses on this
computer or your local network (also after redirects and DNS lookups), so a pasted link can't
reach your router or a service on localhost. A user agent naming openride, with nothing about
you, is sent to every service. Routes keep where they came from only as the site's name (no
link, share token or privacy code is stored).

## Workouts

- Built-in workouts are original sessions in the standard `.zwo` format.
- **Your Zwift custom workouts**: Workouts → *Import from my Zwift folder* (it looks in
  `Documents/Zwift/Workouts`), or `openride workout import-zwift [FOLDER]`.
- **Any `.zwo` file**: drag and drop it into the app, or `openride workout add file.zwo`.
  Free `.zwo` files are easy to find online, and TrainerRoad / intervals.icu / WhatsOnZwift can
  export them.
- **`.erg` and `.mrc` files** (TrainerRoad, Golden Cheetah, PerfPRO, ...) import the same way.
  `.erg` powers are watts, turned into % FTP with the file's `FTP =` line (or your FTP when it has
  none); `.mrc` powers are % FTP. Between two points the target goes linearly from one to the
  other (a ramp), two points at the same minute are a step. Course text (on-screen messages) is
  ignored.
- **FIT workout files** (Garmin Connect, TrainingPeaks, intervals.icu exports): timed steps with
  a power target in % FTP or watts, power zones (ridden at the middle of the zone) or a range
  (ridden at its middle), warm-up / cool-down steps and repeats (an on/off repeat becomes an
  intervals block). Steps that end on distance, heart rate, calories or the lap button have no
  time to ride and are left out; steps without a power target become free rides. openride reads
  FIT itself (no extra package).
- Every imported file becomes an ordinary workout: it is checked like one made in the editor
  (clear message on what is wrong, nothing saved), stored as `.zwo`, and can be edited and
  exported. At most 1 MB per file.
- Zwift's own built-in workout library is Zwift's content and is not bundled.

### ERG mode

In ERG the trainer holds the watts whatever your cadence, so it brakes harder as your legs slow
down: at 40 rpm a 250 W target takes twice the torque it does at 80 rpm, the legs slow further and
you grind to a halt (the "spiral of death"; some trainers also drop out of ERG then). openride
watches the cadence and eases the target before that happens (Settings, the *ERG* fields next to
the trainer ones):

- **Low cadence**: below the threshold (default 55 rpm) for 2 s at a target of half your FTP or
  more, or cadence falling fast while the watts fall short, the target sent to the trainer drops
  with the cadence (target × (cadence / 90)², never below 25% of FTP). The HUD shows
  *Cadence low: easing ERG* with what the trainer is asked for and the full target.
- **Ramp back**: once you spin above the threshold + 5 rpm for a second, the target climbs back
  over the ramp time (default 5 s; never faster than 100 W/s), with *ERG back to …* on the HUD.
- **Full stop**: no cadence and no power for a second releases the resistance (25% of FTP) and
  shows *Spin up*; pedal again and it ramps back from there.
- **Workout step-ups** are spread over a few seconds (default 3 s, 0 = at once); drops go out at
  once. Small rises (ramps, +10 W) are not touched.
- A trainer that reports no cadence is only released on a full stop (no watts). Turn easing
  off to get the plain ERG of before.
- **Pause / end**: the trainer is set to a flat road with no ERG, and the target goes back on
  when you resume. ERG is also sent again every 5 s and after the trainer reconnects, so a
  trainer that dropped out of ERG picks it up again.

Rides record when ERG was eased: each second's sample keeps the planned `target` and adds
`eased` (`low`, `stopped`, `ramp` or `step`) and `erg_w` (what the trainer was asked for); the
summary has `erg_eased_s` and each interval `eased_s`, so a missed interval reads as eased, not
as a weak one.

### Workout editor

Workouts → **New workout**, or **Edit** / **Duplicate** on a workout card (built-in workouts are
read-only: *Duplicate* one to make it yours).

- A workout is a list of blocks: **warm-up** and **cool-down** (ramps), **steady**, **ramp**,
  **intervals** (on/off × repeats), **free ride** (the trainer follows the road) and **max effort**.
  Each has a duration (`m:ss`, `h:mm:ss`, or `5m` / `30s` / `1h`; a plain number is minutes), a
  target in % FTP (0–300%, with the watts for your FTP alongside) and an optional cadence.
- Add a block with the buttons above the list (it goes after the selected block), then remove,
  duplicate or move it with its buttons, by dragging ⠿ (mouse or finger), or with
  **Alt+↑ / Alt+↓**. **Ctrl+S** saves, **Esc** closes. Tap the chart to jump to a block.
- The chart, total time, estimated TSS and IF update as you type; mistakes are marked on the
  field with a message, and the server checks everything again.
- **Save** writes a standard `.zwo` to `~/.openride/workouts/` (with the parsed copy openride
  rides from), selects it, and it is ready to ride. **Export .zwo** downloads it for Zwift,
  TrainerRoad, intervals.icu and friends; **.erg** (watts at your FTP) and **.mrc** (% FTP)
  download it for ERG apps and head units. `.erg` / `.mrc` have no free ride or max effort, so
  a workout with those blocks exports as `.zwo` only.
- Opening and saving a workout keeps everything openride reads from a `.zwo` (name, author,
  description, tags, every block's powers and cadences). Text events are not kept.
- API: `POST /api/workouts` (JSON) creates, `PUT /api/workouts/{id}` updates,
  `GET /api/workouts/{id}/edit` returns the blocks, `GET /api/workouts/{id}.zwo` downloads and
  `POST /api/workouts/zwo` (or `/erg`, `/mrc`) turns blocks into a file without saving.

## Track mode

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

## Zones

Rider tab → **Training zones**.

- **Power zones** are % of FTP. The default is Coggan's 7: Z1 up to 55 %, Z2 to 75 %, Z3 to
  90 %, Z4 to 105 %, Z5 to 120 %, Z6 to 150 %, Z7 above. Each number is the top of its zone (a
  value right on it belongs to the lower zone); 2 to 7 zones, each top higher than the one before.
- **Heart-rate zones** are % of your **max HR** (default 60 / 70 / 80 / 90 %) or of your
  **threshold HR** (LTHR, default Friel's 81 / 90 / 94 / 100 %): pick the basis and enter the
  number. With neither set there are no HR zones.
- Each zone has one colour everywhere: the zone chip next to W/kg on the HUD, workout charts
  and the editor, and the power line of activity charts. The 7 colours were checked with a
  colour-vision-deficiency palette validator (neighbouring zones stay apart for protan, deutan
  and tritan vision) and every bar is labelled Z1…Z7, so colour is never the only cue.
- **Time in zone** (power, and heart rate when you wore a strap) is shown after each ride, in
  each ride's details under Activities, as a small bar in the Activities list and, with Training
  & progress on, week by week on the Progress tab. It is worked out once when the ride is saved,
  with the zones you had then; rides saved before this feature get theirs (with the FTP they
  were ridden at) the first time the Activities list is opened.

## Training & progress (optional)

Off by default: tick *Training & progress* in the Rider tab. While it is off nothing of it
shows and nothing extra is computed or stored.

- **Progress tab**: today's fitness (CTL, the 42-day weighted average of daily TSS), fatigue
  (ATL, 7 days) and form (TSB = fitness − fatigue going into the day), charted over 6 weeks,
  4 months or a year; your **power curve** (best average power for 1 s … 60 min, all-time and
  the last 6 weeks, in W or W/kg with each ride's own weight); and weekly totals (time,
  distance, TSS, climbing). Tap a chart for the values.
- **FTP from your rides**: 95 % of your best 20 min (when it was a hard effort, at least 88 %
  of your FTP), a critical-power fit of your 3–20 min bests, or an FTP test workout (ramp:
  75 % of the best minute; 20 min test: 95 %), from the last 6 weeks. The Progress tab shows the
  estimate, how it was made and the rides it came from; *Use* sets your FTP (kept in an FTP
  history), *Ignore* hides it until the estimate changes. FTP never changes by itself, and
  ordinary rides only ever suggest raising it (an ERG sweet-spot session holds 90 % on purpose);
  a test may lower it.
- **Training plans**: *FTP builder* (6 weeks), *Base* (8 weeks) and *Climbing* (6 weeks), built
  from the workout library and generated workouts. Pick one and 2–6 rides a week; the plan puts
  the sessions on a calendar (hard days apart) and *Today's workout* appears on the Workouts
  tab, ridden with one click on the selected route. It adapts:
  - a plan workout ridden (or another ride that day with ≥ 60 % of its TSS) is *done*; a day
    that passes without one is *missed*; a finished week with half or more missed is repeated
    (at most twice) and the rest of the plan moves back;
  - after a plan ride, *How hard was it?*: *Easy* raises the next workouts' intensity 3 %,
    *Hard* lowers it 3 % (85–110 %); two *Hard* in a row also turn the next hard session into
    an endurance ride;
  - targets are in % of FTP, so accepting a new FTP rescales them; an intensity above 100 %
    is folded into the new FTP rather than counted twice;
  - *Pause* keeps the plan where it is and *Resume* moves the remaining sessions on by the days
    paused; *Quit plan* ends it (your rides stay).

The Progress tab reads a small cache, `training/index.json` (each ride's date, TSS and best
efforts), updated with new or changed rides when it is opened and rebuilt from `activities/`
if it is deleted; a few hundred rides take a second or two the first time.

## Goals & achievements

On by default and kept out of the way; untick *Goals & achievements* in the Rider tab to turn it
off (then nothing of it shows and nothing of it is computed). It lives in a box at the top of
the Rider tab.

- **Goals**: weekly (Monday to Sunday) and monthly targets for distance, time, climbing, number
  of rides or TSS, any mix. Each target is a progress ring on the Rider tab and, for the week,
  in the summary after a ride. The **streak** counts the weeks in a row you met the weekly goal,
  from the week you set it. It forgives: one missed week per calendar month is a *rest week*
  and doesn't break the streak (a second miss in the same month does).
- **Achievements**: 52, bronze, silver or gold, each with a plain rule:
  - *Rides*: your first ride; 10, 50 and 250 rides.
  - *Distance*: 100, 1,000, 5,000, 10,000 and 40,075 km (around the world) in total; 50, 100
    and 200 km in one ride.
  - *Climbing*: 1,000, 10,000 and 100,000 m in total; 1,000 and 2,500 m in one ride;
    **Everesting**, 8,848 m in one ride.
  - *Time*: 10 and 100 hours in total; 3 hours in one ride; a 250 TSS day.
  - *Famous climbs* (from the climb library, ridden to the top): the first, 5 and 15 different
    ones; Alpe d'Huez; Mont Ventoux (any side) and all three sides; the Stelvio.
  - *Power*: 1,000 W for 5 s; 3, 4 and 5 W/kg for 20 minutes; an FTP test workout completed.
  - *Consistency*: riding in 4, 12 and 52 weeks in a row (with the same rest week a month);
    meeting your weekly goal once, 4 and 12 weeks in a row; meeting your monthly goal.
  - *Workouts*: 1, 10 and 50 workouts ridden to the end (90 % of their time).
  - *Racing*: a race finished, 10 races, a podium (top 3 of 3 or more), a win (of 2 or more);
    riding with a pacer and ending a ride ahead of one.
  - *Habits*: starting a ride before 7:00, or at 21:00 or later.

  They are worked out from your saved rides (the same small ride index as Training & progress,
  so a ride is read once). The first time, your past rides count: you get a single "you already
  earned N achievements" note, not a pile of pop-ups. After a ride its summary lists what it
  earned; during a ride a small note at the top says when you pass a milestone (100 km, say),
  without covering anything. The Rider tab lists them all, earned ones with the date, the rest
  with how far you are. Once earned an achievement stays, even if you delete the ride.
- **Unlockable looks**: some achievements unlock extras for *Your look*: jersey patterns
  (polka dots: 10,000 m climbed; pinstripe: 1,000 km; split: 10 workouts; stars: a 4-week goal
  streak; rainbow bands: a race win), helmet designs (stripe, checker, dots, gold), frame
  finishes (matte, pearl, chrome, gold: Everesting), ultra-deep wheels (a 1,000 W sprint) and a
  small **badge** next to your name in group rides (first ride, century, Everest, climber,
  podium, winner, 12-week streak, 4 W/kg, around the world). Locked ones are greyed out in the
  editor with what unlocks them. Everything that was in *Your look* before stays free. The
  extras are optional fields of the look, so a rider on an older openride simply sees the plain
  version.

It is all kept in `motivation.json` (your goals, what you earned and when, the streak). Delete it
and it is rebuilt from your rides, except the goals. Nothing is sent anywhere and there are no
notifications outside the app.

## Strava and intervals.icu

Every ride can go to Strava (as a *Virtual Ride*) and/or intervals.icu, by hand from the ride
summary or the activity view, or automatically after each ride (Rider tab). Climb times and PRs go
in the description.

- **intervals.icu**: copy your API key from intervals.icu → Settings → Developer into the Rider tab.
- **Strava**: Strava only lets apps upload through an API application, so create your own (free)
  at [strava.com/settings/api](https://www.strava.com/settings/api). Any name and website will do;
  set *Authorization Callback Domain* to `localhost`. Paste its client ID and secret into the
  Rider tab, save, then press **Connect Strava** and approve. The sign-in is stored in
  `strava_token.json` in openride's folder and refreshed automatically.
- From the terminal: `openride upload ACTIVITY_ID [--to strava|intervals]`.

## Street-level photos (optional)

Rider tab → *Street-level photos*:

- **Mapillary**: open, crowd-sourced street imagery. Create a free app at
  <https://www.mapillary.com/dashboard/developers> and paste the **client token**.
- **Google Street View**: needs a Google Cloud API key with the *Maps JavaScript API* enabled.
  It uses Google's official viewer, so it follows Google's terms. Google bills Street View loads
  beyond the free monthly quota; openride only refreshes every ~30 m to keep usage low.

Coverage on remote mountain roads varies. The panel says when there's no imagery nearby.

## Command line

```text
openride                          start the app (same as `openride serve`)
openride serve [--sim] [--port N] [--host 0.0.0.0] [--no-browser]
openride scan                     list nearby trainers / power meters / HR straps / controllers
openride pair trainer ADDRESS     remember a device (roles: trainer, hr, power, controls, controls2)
openride controller [ADDRESS]     test a Zwift Ride / Play / Click: print every button message
openride route add FILE.gpx ...   import routes   (route list | route rm ID)
openride workout list             (workout add FILE.zwo|.erg|.mrc|.fit | rm ID | import-zwift [DIR])
openride ride ROUTE_ID [--sim] [--workout ID] [--erg WATTS] [--back] [--ghost best|ACTIVITY_ID]
                                  ride headless with a live terminal dashboard
openride activities               list saved rides   (activities rm ID... deletes them)
openride upload ID... [--to strava|intervals]
openride backup [PATH] [--include-secrets]
                                  everything in one .zip (see *Backup & restore*)
openride restore PATH [--mode merge|replace] [--conflicts newer|both] [--yes]
openride relay [--port 8766] [--behind-proxy]
                                  run a relay for group rides over the internet (on a server)
openride race-server [--port 8768] [--data DIR] [--create-key KEY] [--profile-store SPEC] [--behind-proxy]
                    [--auth rider-key|accounts] [--accounts-url URL] [--organiser ID] [--config policy.json]
                    [--admin-key KEY | --admin ACCOUNT_ID --public-url URL]
                    [--require-route-hash]
                                  host competitions for many riders (on a server; admin pages at /admin)
openride race-server ban|unban|hide|unhide TARGET [--reason TEXT] [--data DIR]
                                  moderate: a rider id, an address or network, or an event id
openride accounts [--port 8767] [--behind-proxy]
                                  run the online accounts service (on a server; in development)
```

## Backup & restore

Rider tab → *Backup & restore* → **Download backup** saves one `.zip` with your settings,
rides, routes, workouts, training plan and FTP history, goals & achievements, rider profiles,
your look and your own rider model. It holds a `manifest.json` (format version, openride
version, date, and every file with its size and SHA-256). Map tiles, terrain, OpenStreetMap
and routing caches are left out (openride downloads them again), and so is the training index
(rebuilt from the rides).

**API keys and tokens are left out** unless you tick *Include API keys and tokens*: the Strava
app secret and connection, the intervals.icu key, Mapillary / Google / Cesium ion tokens, your
openride accounts sign-in, race server keys, paired phones, the network PIN and group codes.
Anyone with such a file can use them, so keep it private. Paired devices (trainer, HR strap,
controllers) are included; on another computer you may have to pair them again.

To restore, choose the `.zip` under *Restore*. openride checks it first (format version,
checksums, sizes and file count, no paths outside its folder, no links) and shows what it
holds and what is here now. Then:

- **Merge** keeps what is here and adds what is new. A route, workout or ride that differs on
  both sides keeps the newer one, or (*keep both*) adds the backup's route or workout under a
  new id. Settings you changed here stay; settings still at their default take the backup's.
  FTP history and earned achievements are combined.
- **Replace** first moves your current data to `before-restore-<date>/` in the openride folder
  (nothing is deleted), then writes the backup. API keys and sign-ins the backup doesn't carry
  are kept from this computer.

A restore never runs during a ride. The page reloads afterwards with the restored data.

**Automatic backups** (off by default): give a folder (a full path, ideally another disk or a
synced folder) and how many to keep; openride then makes one a week while it runs, named
`openride-backup-<date>.zip`, without API keys, and removes the oldest of its own beyond that
number. Settings `auto_backup_dir` and `auto_backup_keep` in `settings.json`.

From the command line: `openride backup [file or folder]` (`--include-secrets` for keys and
tokens) and `openride restore FILE [--mode merge|replace] [--conflicts newer|both]`, which
shows the same preview and asks before it writes anything. Restart openride after restoring
from the command line while it runs.

## Where things are stored

Everything lives in `~/.openride` (`%USERPROFILE%\.openride` on Windows). Set the
`OPENRIDE_HOME` environment variable to move it.

| Path | What |
| --- | --- |
| `settings.json` | rider, trainer, devices, street-view and map-tile settings, API keys (readable by you only) |
| `routes/` | imported routes |
| `workouts/` | your workouts: imported or made in the editor (`.zwo` plus the parsed `.json`) |
| `activities/` | each ride as `.json` (every second + intervals) and `.tcx` |
| `cache/tiles/` | elevation and imagery cache: a route ridden once works offline |
| `cache/routing/` | road routing answers for the route builder and climb library |
| `profiles.json` | rider profiles (the JSON `profile_store`), including roster bots |
| `race/` | the in-process race server: events, results and their routes |
| `race_tokens.json` | your rider key, sign-up and event admin tokens and invite codes, per race server |
| `training/` | the ride index cache (training & progress, goals & achievements) and your FTP history (`ftp.json`) |
| `plan.json` | your training plan and how it has adapted |
| `motivation.json` | goals & achievements: your goals, the achievements you earned (date and ride) and the goal streak |
| `account.json` | your openride accounts app token, if you signed in (Settings) |
| `companion.json` | phone companion: on / off, its port, paired phones (token hashes only) |
| `race-server/` | `openride race-server`'s data (events, results, routes) |
| `models/` | optional: your own rider model, `rider.glb` (see *Your look*) |
| `before-restore-<date>/` | your data as it was before a *Replace* restore (see *Backup & restore*) |

## Map data and terms

- Elevation: [Terrain Tiles on AWS](https://registry.opendata.aws/terrain-tiles/) (SRTM, USGS,
  GMTED, ETOPO1, and others).
- Imagery: [Esri World Imagery](https://www.arcgis.com/home/item.html?id=10df2279f9684e4a9f6a7f08febac2a9)
  by default. Esri's terms allow it for personal, non-commercial use with attribution. To use a
  different provider (e.g. your own MapTiler key or EOX Sentinel-2 cloudless), edit
  `tile_sources.imagery.url` in `settings.json`; any `{z}/{x}/{y}` XYZ source works.
- Bing aerial imagery (optional): Rider tab → *Aerial imagery on the terrain* → `bing`, with a
  free [Cesium ion](https://ion.cesium.com) access token (Community plan, non-commercial use).
  Often sharper than Esri, though some areas were photographed in low sun with long shadows.
  Bing tiles are cached for 30 days, then fetched again.
- Buildings, road widths, bridges, guardrails and road surfaces: © OpenStreetMap contributors
  (ODbL), downloaded once per route from a public [Overpass API](https://wiki.openstreetmap.org/wiki/Overpass_API)
  server and cached. Turn it off under Rider (*Buildings, guardrails, bridges and road widths*).
- Building heights OpenStreetMap doesn't have: © [Overture Maps Foundation](https://overturemaps.org)
  (CDLA Permissive 2.0 / ODbL; Microsoft and Esri building heights, national cadastres), read once
  per route from Overture's public buildings PMTiles archive (only the few tiles under the route)
  and cached. Turn it off under Rider (*Fill missing building heights from Overture Maps*);
  offline, buildings keep their mapped or typical heights.
- Route areas (country and region): © OpenStreetMap contributors, from
  [Nominatim](https://nominatim.org/), asked once per route when it is imported. Only the
  route's start, rounded to about a kilometre, is sent. Routes imported offline are listed
  under *Other* until the next time the list loads with a connection.
- The sample routes' road geometry comes from OpenStreetMap (© OpenStreetMap contributors, ODbL).
- Route builder: roads routed by [BRouter](https://brouter.de) from OpenStreetMap data
  (© OpenStreetMap contributors, ODbL); the road map is Esri's World Topographic Map (same terms
  as Esri's imagery). See *Route builder, links and famous climbs* for what is sent when.

## How it works

```
┌──────────── browser (Three.js) ────────────┐      ┌────────── Python core ───────────┐
│ terrain tiles + imagery, road, trees, HUD   │◄────►│ aiohttp server: API, WebSocket,  │
│ workout & elevation charts, street photos   │  ws  │ tile proxy + disk cache          │
└─────────────────────────────────────────────┘      │ RideSession: physics, workout,   │
                                                     │   recording, trainer control     │
                                                     │ bleak: FTMS / HRS / CPS devices  │
                                                     └──────────────────────────────────┘
```

- `openride/ble/protocol.py`: FTMS / Heart Rate / Cycling Power byte parsing and control point
  commands.
- `openride/ble/devices.py`: BLE connections with auto-reconnect, plus simulators.
- `openride/physics.py`: power → speed (gravity, rolling resistance, aerodynamic drag with
  altitude, inertia).
- `openride/accounts/`: the online accounts service (database and migrations, password rules,
  two-step login, Google/Microsoft sign-in, mail, pages, web app).
- `openride/places.py`: the country and region of a route's start, for the grouped route list.
- `openride/route.py`: GPX/TCX parsing, 10 m resampling, DEM fill, median + Gaussian elevation
  smoothing, grade lookup.
- `openride/session.py`: the ride loop (4 Hz), trainer updates, workouts, recording, TCX.
- `openride/race/`: competitions: `events.py` (events, categories, timing points),
  `engine.py` + `bots.py` (the race simulation, timing and scoring), `hub.py` (the race server,
  central or in-process), `client.py` (openride talking to it), `profiles.py` (ProfileStore).
- `openride/web/`: the 3D app (`world.js` renderer, `rider.js` cyclist with three levels of
  detail, `look.js` the rider's look and its editor, `app.js` UI, `street.js` photos,
  `race.js` events and races).
- `openride/look.py`: validation of the look in settings and group rides.

Virtual speed comes from your power and the route's gradient, not from the trainer's flywheel,
so it's consistent across trainers.

## Development and testing

```bash
python -m venv .venv && .venv/bin/pip install -e ".[dev]"
.venv/bin/pytest                                  # unit + HTTP/WebSocket integration tests
.venv/bin/python scripts/smoke_browser.py         # headless Chrome: every sample route, a ride, no JS errors
.venv/bin/openride serve --sim
```

- `tests/test_erg.py`: ERG at low cadence: easing after 2 s or a fast fall, full stops,
  rate-limited ramps back, workout step-ups, easing off = plain ERG, the simulated trainer
  stalling without easing and recovering with it, and what the ride records.
- `tests/test_controls.py`: Zwift controller messages, the handshake (fake BLE client),
  button actions, and presses reaching the ride over the WebSocket.
- `tests/test_accounts.py`: the accounts service: migrations, password rules, sign-up with
  email confirmation, logging in and out, sessions, changing and resetting passwords, two-step
  login, the security log, and Google/Microsoft sign-in (with a stand-in for the provider),
  over real HTTP (in-memory outbox, no network).
- `tests/test_accounts_manage.py`: managing the accounts service from `/admin`: the mail server
  settings (sealed password, precedence over the environment, a test email through the outbox
  and a stand-in SMTP server), the account list, invitations, confirmation links, moving and
  deleting accounts, the administrator role, and the form token and fresh-login checks.
- `tests/test_builder.py`: the route builder: the routing client (fake service), waypoint
  edits (node), link import limits (no private addresses, size, time, redirects), Strava /
  Komoot / RideWithGPS parsing, the climb library's integrity, and a built route getting the same
  points and fingerprint as the same road imported from a file.
- `tests/test_i18n.py`: translations: `scripts/i18n_check.py` on the repository (every key
  used exists in every language with the same placeholders, no hard-coded English in the UI),
  the checker on fixtures, `openride/web/i18n.js` under node (placeholders, plurals, fallback,
  number formats) and the servers' Python helper.
- `tests/test_core.py`: protocol parsing, physics, routes, workouts, recording and TCX.
- `tests/test_workout_editor.py`: the workout editor: every built-in workout round-trips
  (`.zwo` → blocks → `.zwo` parses the same), validation messages, and the API (create, edit,
  update, export, read-only built-ins, path traversal, oversized and invalid input).
- `tests/test_workout_formats.py`: `.erg` / `.mrc` / FIT workouts: round trips against the
  editor model (every built-in, random workouts, several FTPs), FIT repeats, zones and watts,
  malformed and fuzzed files (a clear error, never a crash), size limits and the HTTP API.
- `tests/test_zones.py`: power / HR zones: defaults, edge cases, settings validation, time in
  zone, the lazy backfill of old rides, weekly totals, and zones.js agreeing with the server.
- `tests/test_server.py`: the browser's code paths over real HTTP and WebSocket: uploads every
  sample GPX and workout as multipart, rejects bad files with 400, rides a workout with
  simulated devices, then checks the saved activity and TCX.
- `tests/test_training.py`: training & progress: the power curve on known arrays, the FTP
  estimates, CTL/ATL/TSB against the reference recurrence, the ride index (incremental,
  rebuilt when missing, fast on 300 rides), plan scheduling and every adaptation rule, the off
  switch, and a plan workout ridden over the WebSocket.
- `tests/test_race_*.py`: competitions: events, profiles, the engine and bots, the race server
  (HTTP and websocket), the client, the UI's pure helpers, and `test_race_e2e.py` with the
  real parts together (in-process and over the network).
- `scripts/smoke_browser.py`: loads the real page in headless Chrome, builds the 3D world for
  every route, rides, ends the ride, races a ghost, makes a workout in the workout editor and
  rides it, turns training & progress on (Progress tab, a plan, today's workout) and off
  again, then rides a race against ~30 bots
  (waiting room, gun, leaderboard, follow a rider, abandon, watch), builds a route on the map
  (straight lines), saves and rides it, browses the famous climbs, and fails on any
  JavaScript error. Run it from pytest with
  `OPENRIDE_BROWSER_TEST=1`.
- Run both locally before merging: `.venv/bin/python -m pytest -q`, then
  `.venv/bin/python scripts/smoke_browser.py`. The GitHub Actions workflows (the tests on
  Windows, macOS and Linux with Python 3.10 and 3.12, and the browser smoke test) no longer run
  on every push; start them by hand from the Actions tab (*Run workflow*) when needed.

Real Bluetooth hardware can't be tested in CI. After changing `openride/ble/`, check with a
real trainer: `openride scan`, then a short ride.

## License

openride is **source-available** under the [PolyForm Noncommercial License 1.0.0](LICENSE)
(`PolyForm-Noncommercial-1.0.0`). Copyright (c) 2026 Antonio Jimeno Yepes and Maika Vicente Navarro.

- **Free for non-commercial use:** personal riding, hobby projects, research, teaching, and use by
  charities, schools, public bodies and other non-profit organisations. You may read, change and
  share the code under the license's terms; keep the `Required Notice:` line and the license with
  every copy.
- **Commercial use needs a separate license.** See [COMMERCIAL.md](COMMERCIAL.md).
- **Contributing:** pull requests are welcome; contributors sign the
  [Contributor License Agreement](CONTRIBUTING.md) first, so the project can keep offering
  commercial licenses.

Because commercial use is restricted, this is not an OSI "open source" license.

Third-party code keeps its own license: Three.js (vendored in `openride/web/vendor`: the r170 build,
Sky.js, and from the same release's examples `GLTFLoader.js` and `BufferGeometryUtils.js`) is MIT
licensed; Leaflet 1.9.4 (vendored in `openride/web/vendor/leaflet`, for the route builder's map) is
BSD-2-Clause licensed; qrcode-generator (`openride/web/vendor/qrcode.js`) is MIT licensed. The optional ANT+
support (`openride[ant]`) uses openant (MIT) and pyusb (BSD-3-Clause), installed separately, not
bundled. Map
imagery, elevation data and routing services have their own terms of use (see the sections above);
a commercial license for openride does not cover them.
