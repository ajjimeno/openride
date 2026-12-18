# Trainers, sensors and controllers in detail

The README has what you need to get going, [Hardware](../README.md#hardware). This page has
the details: ANT+ devices, how virtual gears feel, and the handlebar controllers. When
something doesn't connect, see [troubleshooting.md](troubleshooting.md).

- [ANT+ devices](#ant-devices)
- [Virtual gears](#virtual-gears)
- [Handlebar controllers](#handlebar-controllers)

## ANT+ devices

The `ant` extra (see the README, [ANT+](../README.md#ant)) adds [openant](https://github.com/Tigge/openant) (MIT) and pyusb (BSD-3-Clause), which talk to
the stick through **libusb**.

**Supported devices** (the same roles as Bluetooth ones; mix them as you like):

| ANT+ profile | Role in simbici | What it does |
| --- | --- | --- |
| **FE-C** (fitness equipment: Tacx, Wahoo, Elite, Saris, Zwift Hub...) | Smart trainer | power, cadence, speed (and HR if the trainer relays it); simulation mode (grade, rolling resistance, wind resistance), ERG target power, rider and bike weight |
| **Bicycle Power** (crank, pedal, hub meters) | Power meter, or a read-only trainer | power (page 16, or from wheel / crank torque), cadence |
| **Heart Rate** | Heart rate | bpm |
| **Speed & Cadence**, Cadence, Speed sensors | Speed / cadence | cadence (used before the power meter's or trainer's); wheel speed when the trainer reports none |

Pair them in **Devices → Scan**: ANT+ devices are listed next to Bluetooth ones with their
device number (*ANT+ trainer (FE-C) 12345*), and are remembered by it (`ant:fec:12345`). From
the command line: `simbici scan --ant`, then e.g. `simbici pair trainer ant:fec:12345`
(profiles: `fec`, `pwr`, `hr`, `spdcad`, `cad`, `spd`; roles `trainer`, `power`, `hr`, `cadence`).
One stick serves every ANT+ device (8 channels on usual sticks; a scan borrows the free ones for
a few seconds). Paired devices keep searching for their device number, so a sensor that sleeps
or drops out comes back by itself, and if the stick is unplugged simbici picks it up again
when it is plugged back in.

With an FE-C trainer and a separate power meter, **Rider → Recorded power** picks which one
records your ride: *auto* and *power* use the power meter while it reports, *trainer* the trainer.
The trainer is controlled either way.

Setting up the stick on Linux, macOS and Windows is in
[troubleshooting.md](troubleshooting.md#ant-setup-per-system).

## Virtual gears

simbici has 24 virtual gears with Zwift's ratios (gear 1 = 0.75, like 34×45, up to gear 24 = 5.49),
shifted with `+`/`−` (or `↑`/`↓`) or the Zwift Ride / Play / Click shifters. The ride starts in the
virtual gear closest to your real one; hover the gear in the ride screen's top bar to see its ratio and how many
times the watts of your real gear it takes at your current cadence and grade.

**Set your real gear.** Leave the chain in one real gear and enter it under **Rider → Real gear
for virtual shifting** (chainring and cog teeth; default 36×15 = 2.40, which is virtual gear 12).
It matters: simbici works out your wheel speed on the trainer from it (when the trainer doesn't
report a speed), and every virtual gear is felt relative to it. If the real gear is wrong, every
virtual gear feels off by the same factor. With a Zwift Cog (one cog, no derailleur), enter your
chainring and the Cog's tooth count.

**How a gear feels (setting `virtual_shifting`).** In a gear *q* times your real one, the same
cadence means *q* times the road speed, and your legs feel *q* times the road's force at that
speed: the climb, the rolling resistance and the air drag (which grows with the square of the
speed). With the default **`equivalent_grade`**, simbici works that force out several times a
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

## Handlebar controllers

The buttons on the **Zwift Ride** hoods, a **Zwift Play** pair or a **Zwift Click** control
the ride. Pair them in **Devices → Scan → Use as controller**. A Zwift Play has two pads, so
pair both: simbici has two controller slots.

| Button | Action |
| --- | --- |
| Right shifters, right paddle, Click **+** | Harder virtual gear |
| Left shifters, left paddle, Click **−** | Easier virtual gear |
| **A** | Start / pause / resume |
| **B** | ERG mode on/off |
| **Y** | Street-level photos on/off |
| **Z**, d-pad **→** | Change camera |
| d-pad **↑ / ↓** | Workout intensity ±5% (ERG: ±10 W) |
| d-pad **↓** twice, riding a route (no workout or ERG) | Turn around: ride the same road back to the start, where the ride ends |
| d-pad **←** twice | Skip the current workout segment |

To remap a button, add it to `controller_buttons` in `~/.simbici/settings.json`, e.g.
`"controller_buttons": {"y": "skip", "z": "none"}`. The actions are `gear_up`, `gear_down`,
`pause`, `erg`, `harder`, `easier`, `skip`, `turn_around`, `easier_or_turn` (the ↓ default),
`camera`, `street` and `none`. The button names
are printed by `simbici controller` (below), and shown in the Devices tab when you press one.

**Testing a controller:** run `simbici controller`. It finds the controller, prints its
firmware and every message it sends, and shows the button name and action for each press.

**Locked firmware:** Zwift locks the **Zwift Ride V2** (firmware 1.3 and later) and the
**Zwift Click v2** to its own app. They hide their service until unlocked from Zwift, and
simbici can't unlock them. simbici says so when you connect one. Earlier Zwift Ride firmware,
the Zwift Play and the original Zwift Click are not locked.

The controller protocol was worked out by the open-source community
([BikeControl](https://github.com/OpenBikeControl/bikecontrol),
[zwiftplay](https://github.com/ajchellew/zwiftplay),
[qdomyos-zwift](https://github.com/cagnulein/qdomyos-zwift)). simbici's implementation is
its own and has not yet been tested against real hardware.
