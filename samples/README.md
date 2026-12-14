# Sample routes

All files hold road geometry only. openride fills in the elevation from the terrain model
when you import them (`openride route add samples/*.gpx`, or drag them into the app).
The elevations below are what openride computes; the summits match the published heights to
within about 10 m.

## Victorian Alps and Yarra Ranges (Australia)

| File | Climb | Distance | Climbing | Start → top |
| --- | --- | --- | --- | --- |
| `falls-creek.gpx` | Mount Beauty → Falls Creek (Bogong High Plains Rd) | 30.3 km | 1,309 m | 362 → 1,587 m |
| `mt-hotham.gpx` | Harrietville → Mt Hotham (Great Alpine Rd) | 29.3 km | 1,389 m | 511 → 1,837 m |
| `mt-buffalo.gpx` | Porepunkah → Mt Buffalo Chalet (Mt Buffalo Rd) | 28.1 km | 1,135 m | 281 → 1,343 m |
| `mt-donna-buang.gpx` | Warburton → Mt Donna Buang lookout tower (Donna Buang Rd) | 16.7 km | 1,071 m | 167 → 1,240 m |

## Around Melbourne

| File | Climb | Distance | Climbing | Start → top |
| --- | --- | --- | --- | --- |
| `mt-macedon.gpx` | Macedon (Childers Rd) → Memorial Cross (Mt Macedon Rd, Cameron Dr) | 9.1 km | 535 m | 482 → 1,000 m |

## Desierto de las Palmas (Castellón, Spain)

Both sides of the CV-147, which crosses the Desert de les Palmes natural park between
Castelló de la Plana and Benicàssim:

| File | Climb | Distance | Climbing | Start → top |
| --- | --- | --- | --- | --- |
| `desierto-de-las-palmas-castellon.gpx` | From Castelló (north side of town), CV-147 | 8.7 km | 382 m | 36 → 419 m |
| `desierto-de-las-palmas-benicassim.gpx` | From Benicàssim, CV-147 | 7.3 km | 365 m | 56 → 421 m |

And both sides in one ride, `desierto-de-las-palmas-loop.gpx`: up from Castelló, down to
Benicàssim, back up from Benicàssim and down to where you started. 32.0 km and 746 m of
climbing, with two Cat 2 climbs (8.7 km, 384 m and 7.2 km, 365 m), start and finish at 36 m.

## California Alps: Monitor, Ebbetts and Carson passes (Markleeville, CA)

The five passes, one file per climb:

| File | Climb | Distance | Climbing | Start → summit |
| --- | --- | --- | --- | --- |
| `monitor-pass-west.gpx` | Monitor Pass from Monitor Junction (CA 4/89), CA 89 | 13.1 km | 783 m | 1,755 → 2,534 m |
| `monitor-pass-east.gpx` | Monitor Pass from US 395, CA 89 | 15.2 km | 971 m | 1,561 → 2,533 m |
| `ebbetts-pass-east.gpx` | Ebbetts Pass from Monitor Junction, CA 4 | 21.1 km | 910 m | 1,741 → 2,652 m |
| `ebbetts-pass-west.gpx` | Ebbetts Pass from Hermit Valley, CA 4 | 8.1 km | 496 m | 2,167 → 2,665 m |
| `carson-pass.gpx` | Carson Pass from Woodfords, CA 88 | 23.9 km | 917 m | 1,712 → 2,617 m |

Published summit elevations: Monitor 2,534 m (8,314 ft), Ebbetts 2,661 m (8,730 ft),
Carson 2,613 m (8,574 ft).

Road geometry © OpenStreetMap contributors, available under the
[Open Database License](https://www.openstreetmap.org/copyright), routed with OSRM (the
Desierto files follow the CV-147 ways directly).
