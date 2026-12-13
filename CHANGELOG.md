# Changelog

All notable changes to openride. New entries are collected from `changes/` at each release (see
`changes/README.md`); this file is never edited by hand except when releasing.

## [0.2.0] - 2026-12-12

### Security
- **Online accounts:**
  - two-step login;
  - a fresh sign-in before sensitive changes;
  - encrypted TOTP secrets;
  - limits against abuse;
  - disabled accounts are refused on race servers.
- **Race server access:** rider keys or accounts, rate limits and abuse protection.
- **Phone companion:**
  - pairing codes are one-time and short-lived;
  - devices use revocable tokens;
  - the desktop app stays reachable from this computer only.

### Added
- **Competitions:** time trials and road races with categories and scheduled events on a central race server. You see every rider, and spectating is supported.
- **Local pacers:** ride with steady, effort-based or profile pacers that can wait for you.
- **Online accounts:** rider profiles and account management, used for hosted races and group rides.
- **Admin pages** for the race server and the accounts service.
- **Route fingerprints:** everyone in a race or group ride rides exactly the same road.
- **Virtual gears:** harder gears mean more watts on any trainer, and the Sim rider has a visible effort level.
- **Training & progress (optional):** power curve, FTP suggestions, fitness/fatigue/form, weekly totals, and adaptive training plans with today's workout.
- **Workout editor:** create, edit and duplicate workouts as blocks; saved as standard `.zwo` files.
- **Route builder:**
  - draw a route on a map following roads;
  - import from a RideWithGPS, Strava, Komoot or GPX link;
  - a library of 43 famous climbs.
- **Goals and achievements:** 52 achievements and weekly/monthly goals, with kit designs, frame finishes, wheels and badges to unlock.
- **Phone companion:** a controller and second screen on your phone over the local network.
- **Aerial imagery:** optional Bing imagery through Cesium ion.
- **Routes tab:** routes are grouped by country.

### Changed
- **Rider:** a smooth, realistic body with a face, hands on the bars, a riding posture and natural motion. Levels of detail and a "Your look" editor.
- **Licence:** PolyForm Noncommercial 1.0.0. Commercial licences are available by agreement; see COMMERCIAL.md.
- **Python:** 3.10 or newer is required.
- **Ride bar:** only shown on the tabs where you set up a ride.

### Fixed
- Terrain no longer covers the road (for example at the start of Mt Macedon).
- Trainer commands never hold up the ride.
- "Loading terrain…" no longer covers the menu.

## [0.1.0]

- First version: ride any GPX route in 3D on an FTMS smart trainer with heart rate, plus workouts, activities, and Strava and intervals.icu uploads.
