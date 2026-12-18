# Changelog

All notable changes to simbici. New entries are collected from `changes/` at each release (see
`changes/README.md`); this file is never edited by hand except when releasing.

## [0.3.0] - 2026-12-18

### Security
- Accounts service: the mail server settings (server, login and From address) refuse line breaks and other control characters on every Python version, and the From address must be exactly one address, so an administrator's form can't add mail headers or SMTP commands. Mail with a line break in its recipient or subject is never sent.
- Race servers ignore a category sent in a rider's own profile, so riders can no longer enter an easier category than their W/kg allows.
- A rider who joins a road race late now starts at the line instead of appearing kilometres down the road on their first report.
- Race servers flag riders who go further than their reported power can take them (with room for drafting and descents) and put their results under review; operators can also hold such riders to that distance (`speed_power_action: clamp`).
- On race servers that use simbici accounts, a rider must send their sign-in to join a race, so a disabled account can't race by leaving it out; sign-ins are only checked for real entries and are rate-limited per address.
- The group ride relay limits the routes it keeps in memory and the new rides one address can open, and makes room by dropping the longest-empty ride instead of turning everyone away.
- Spectators can no longer fill a race and lock its riders out: they have their own limit and entrants always get in.
- Other web sites open in your browser can no longer control simbici: the ride connection and every request that changes something must come from simbici's own page, opened as 127.0.0.1 or localhost.
- simbici only answers to 127.0.0.1, localhost and this computer's own name (and its network addresses with `--lan`), so a site can't reach it by pointing its own name at your computer and read your API keys.
- Requests that change something must send JSON or a file upload, so another site can't slip them in as plain-text form posts.
- Profile store, network PIN and network secret can now only be changed in settings.json, and the settings page no longer gets the network secret.
- With `--lan`, wrong PINs and group codes are limited even when many are sent at once: 5 per device and 30 overall every five minutes.
- settings.json, which holds your API keys, is now readable only by you, and so is the simbici folder; simbici fixes older files when it starts.

### Added
- Accounts service: owners can set the mail server (host, port, encryption, login, password, sender) at /admin/mail without a restart, and send themselves a test email. Saved settings win over the environment's, field by field, and the page shows where each value comes from. The password is stored encrypted and never shown again.
- Accounts service: /admin warns when mail still goes to the local test inbox, so confirmation emails aren't really going out.
- Accounts service: /admin lists every account, 50 a page, with filters (email not confirmed, disabled, administrators, two-step login on or off) and sorting by creation or last login.
- Accounts service: administrators can invite someone by email (they choose their password from the link), send a new confirmation link, mark an address confirmed, move an account to a new address (it moves once the new inbox confirms), and delete an account after typing its email address.
- Accounts service: administrators can make other accounts administrators from the admin pages, and take the role back. The owners named in SIMBICI_ACCOUNTS_ADMINS keep their role whatever the pages say, only an owner can change an owner's account, and every administrator still needs two-step login.
- ANT+ support through a USB ANT stick: FE-C smart trainers (with control), power meters, heart-rate straps and speed/cadence sensors. Install with `pip install "simbici[ant]"`; see the README for setup on each system.
- Choose which device records your power (power meter or trainer), and pair a separate speed/cadence sensor.
- Backup & restore (Rider tab): download one file with your rides, routes, workouts, plans, goals, achievements and look. Restore it on any computer with a preview, choosing to merge or replace (your current data is kept in a dated folder first).
- API keys and sign-in tokens are left out of backups unless you tick "include API keys and tokens".
- Optional weekly automatic backups to a folder you choose, plus `simbici backup` and `simbici restore` commands.
- Nine San Francisco Bay Area sample climbs: Mt Diablo from the south (South Gate) and the north (North Gate), Mt Hamilton to Lick Observatory, Mt Tamalpais East Peak, Old La Honda, Kings Mountain, Tunitas Creek, Montebello and Mt Umunhum.
- A Berkeley Hills sample loop: Rockridge, Claremont Ave and Tunnel Rd up to Skyline Blvd and Grizzly Peak Blvd, then down Centennial Dr into Berkeley and back along College Ave (23.1 km, 486 m of climbing).
- Buildings closer to the real ones: roofs follow OpenStreetMap's roof:shape (flat, gabled, hipped, half-hipped, pyramidal, skillion, gambrel, mansard, round, dome, onion), roof:height / roof:levels, roof:orientation and roof:direction, over any footprint, not only four-cornered houses. Unmapped roofs are guessed from the footprint, the kind of building and the region (pitched houses and barns, flat blocks, shops and big buildings).
- Facades have a row of windows on every storey and a door on the side facing the road, in brick, stone, plaster, timber, concrete, glass or metal from building:material (or what is usual for the kind of building and the region), tinted by building:colour; roofs in tiles, slate, metal, shingles, thatch or copper from roof:material and roof:colour. Everything is still one draw call; at low and tablet quality buildings stay plain colours.
- Building parts (min_height, building:min_level, building:part) are drawn instead of the outline where mapped, churches get a bell tower (a spire when tagged) unless their tower is mapped, and barns, sheds, garages, greenhouses, apartments, offices and industrial buildings each look like what they are.
- Building heights OpenStreetMap doesn't have come from Overture Maps (Microsoft and Esri heights, national cadastres' storeys), downloaded once per route and cached. Turn it off in the Rider tab ("Fill missing building heights from Overture Maps").
- A changelog: every update now lists what changed for riders, collected into CHANGELOG.md at each release.
- Climb signs: on every categorised climb a roadside plate every kilometre (every mile in imperial units) shows the distance to the top and the average grade of the next kilometre, with the coloured band of the French and Spanish mountain passes (green, blue, red, black). At the top a summit sign gives the climb's name and altitude, and a chequered line with "KOM" ("GPM" in Spanish) is painted across the road. Out and back and repeated rides show the signs of each way up; on the way down you see their backs.
- Braking for bends: on descents the rider now slows down before tight bends instead of flying through hairpins at 80 km/h (a 20 m hairpin is taken at about 33 km/h). The speed shown, recorded and used for distance follows it, and pacers brake for the same bends. Your power and the trainer's resistance don't change. Turn it off in the Rider tab ("Brake for corners on descents") for free speed. Races are unchanged: every racer and bot keeps free speed.
- The rider leans into bends in proportion to speed, the chase camera banks slightly with it, the hands go to the drops while braking, and a soft brake sound plays.
- Climb milestones: on categorised climbs, the climb panel's bar has a tick every 10 % (lit once passed), and each time you pass one a short badge shows how much of the climb is left and, when you have a best time, how you stand against it ("30% · 2.1 km to go −0:15 vs best"). At the top: "Summit! 12:34 (PB −0:15)".
- Rider tab → Climb milestones: Off, On (visual) or On with voice (spoken in your language and units while Sound is on, never in races), every 10 % or every 25 %. The phone companion shows them too.
- Each milestone shows once per climb: riding back down or wobbling around a mark does not repeat it.
- Col de la Faucille sample climbs (Ain, France), both sides: from Gex on the D1005 (11.0 km, 690 m, Cat 1, to 1,322 m) and from Mijoux on the D936 (8.3 km, 332 m, Cat 2).
- New sample route `desierto-de-las-palmas-loop.gpx`: both sides of the Desierto de las Palmas in one ride, up from Castelló, down to Benicàssim, back up and down to the start (32 km, 746 m, two Cat 2 climbs).
- The race server guide has a step-by-step HTTPS setup for race servers, relays and the accounts service: Caddy or nginx, systemd units and how to check it works. HTTPS is recommended, not required.
- ERG mode eases the target when your cadence drops, so you no longer stall against the trainer, then ramps back smoothly once you spin up again.
- Stopping dead in ERG releases the resistance so you can get going again, and the HUD tells you to spin up.
- Big step-ups in a workout are spread over a few seconds instead of hitting all at once.
- Settings: turn ERG easing on or off and choose the low-cadence threshold, the ramp-back time and the step-up ramp.
- Rides record when ERG was eased, so a missed interval shows up as eased rather than as a weak effort.
- The simulated trainer now stalls in ERG at low cadence like a real one, so you can try the easing without hardware.
- simbici now speaks Spanish as well as English. Rider → Language picks Automatic (your browser's language), English or Español, and the app switches at once without reloading.
- Everything is translated: the menus, the ride screen, workouts and the workout editor, the route builder, Progress, goals and achievements, devices, group rides, events and races, and the phone companion, which follows the phone's language.
- Numbers and dates follow the language, so Spanish uses a decimal comma.
- Error messages from simbici, such as a failed import, upload or race sign-up, appear in your language.
- The accounts site and its emails come in Spanish for Spanish browsers. Add `?lang=es` or `?lang=en` to an address to choose the language yourself.
- Translators: CONTRIBUTING.md explains how to add a language, and a check stops a change from leaving a language incomplete.
- Imperial units: Settings → Units shows distances in miles, heights and climbing in feet, speed in mph, weights in pounds and temperatures in °F. It starts from your browser's language and region (US English gets imperial, everyone else metric), and your own choice wins.
- The whole app follows it at once without reloading: the ride screen and its elevation profile, the route list and route builder, ride summaries and history, Progress, races and leaderboards, pacers, goals and achievements, and the phone companion.
- Weights, goals, pacer speeds and race timing points are typed in the units you chose. Everything is still saved metric, so rides, routes, exported files and backups are unchanged, and saving a form without touching a value never changes it.
- W/kg, power, heart rate and gradients (%) stay as they are.
- Race someone else's ride as a ghost: import a GPX, TCX or FIT file with times (a friend's ride, a pro's stage, your own Garmin or Strava ride) and pick it under *Ghost*. It rides its moving time, or with its stops as a second choice.
- Slow any ghost down to 50–95% of its speed beside the ghost choice, or with `simbici ride --ghost-pace`.
- Routes can be imported from FIT activity files.
- The screen and the computer stay awake while you ride: no screensaver or display sleep in the middle of a long ERG workout with no keyboard or mouse input. This covers riding, pausing, a race's waiting room and watching a race, and ends when the ride does or simbici quits.
- Rider tab → "Keep the screen awake while riding", on by default, turns it off.
- A browser on another device that opens simbici over the network by IP can't keep its own screen on; the Rider tab says so there. The computer running simbici still stays awake.
- Four more sample routes: Mt Baw Baw (from the Gantry), Mt Buller (from Mirimbah) and Lake Mountain (from Marysville) in Victoria, and a 49 km loop from Castelló through Sant Joan de Moró, Vilafamés, la Pobla Tornesa and Borriol on cycling-legal roads.
- The rider dashboard shows cycling metrics, a jersey preview, connected apps and the last profile sync.
- Riders can grant a computer profile access, compare saved settings and copy selected fields in either direction. Country and region stay private unless enabled.
- Profile sync uses the rider's body height from the look editor, so the 3D rider and the online profile agree. That height is typed in inches when imperial units are on. Names copied from the account are cut to the 24 characters shown on the road.
- Riders can grant a connected app separate access to private ride history for the last 30 days. Sharing route coordinates requires an additional choice.
- Account data downloads include stored activities. Deleting the account removes its online rides.
- Upload a saved ride to your simbici account or opt in to automatic uploads. Temporary failures retry after a restart.
- Review the last 30 days of private rides, charts and workout intervals on the accounts site.
- Opt in to private progress sync across computers for goals, achievements, streaks and FTP history.
- Review earned looks, long-term training totals, power bests and completed route records on the accounts site.
- The HUD warns, naming the sensor, when power, cadence, heart rate or the trainer stop sending data or disconnect, and the warning clears when the data comes back.
- Sensor dropouts are kept with the saved ride and listed in the ride summary, and the missing stretches no longer drag down normalized power.
- Auto-pause (on by default, Settings): the ride clock, the workout timer and the recording stop when you stop pedalling and start again when you pedal; races and group rides never auto-pause.
- Average power is now over moving time, and the ride summary shows moving time and time auto-paused.
- Optional spoken workout cues: the next interval ten seconds ahead, a 3-2-1 countdown, halfway, the last interval and the end of the workout, with a voice and volume of your choice or beeps instead.
- The ride screen shows the route's name at the top left of the elevation profile, and how much climbing is left beside the distance to go ("47.2 km to go · 820 m ↑ left"). With laps until you stop, it counts to the end of this lap; out and back, to the end of the way back. It is worked out the same way as the route's total climbing, so at the start it matches the route list.
- Things by the road from OpenStreetMap: street lamps, traffic lights, stop and give-way signs, benches, bus stops and shelters, fences, walls and hedges, and zebra crossings painted on the road. A lamp or sign mapped in the middle of the road stands at its edge. Each route's map data downloads again once to get them.
- Repeat a solo ride: the "Ride back down" tickbox is now a Repeat choice beside the Ride button. A point-to-point route can be ridden once, out and back, out and back 2 to 5 times, or until you stop; with two or more, "End at the top" leaves out the last way down for hill repeats.
- Loop routes can be ridden for 1 to 5 laps or until you stop. A loop now ends after one lap unless you choose more (a workout on a loop keeps going until you stop, as before). Your choices are remembered, and "Ride back down" carries over as "Out and back".
- The line above the Ride button shows the total distance of what you picked. While riding, the HUD shows the lap ("Lap 2/3") and the distance to the finish; the ride ends, saves and shows its summary at the finish, which records the laps ridden.
- Every repeat of a climb counts: climb milestones and the climb panel come round again, the best time is kept and the ride's climb table shows how many times you rode it. Ghosts, pacers, the elevation profile, the map and the 3D view follow each repeat, and a longer earlier ride can be raced as a ghost, timed at this ride's finish.
- Shops, cafés, bars, bakeries, banks and pharmacies mapped in OpenStreetMap get a shop front on their building's street side: big windows with the door in the middle and a coloured sign band. Cafés and food shops also get a striped awning, and some other shops do too. Each route's map data downloads again once to get them.
- The roads around you are drawn in 3D: side streets, junctions and nearby roads within about 150 m of the route, at their mapped width and on the ground. Main roads have lane lines, gravel tracks look like gravel, and a road meeting yours joins it at a filled junction. Trees no longer stand on them. Each route's map data downloads again once to get them.
- The name (or number) of the street or road you're riding, from OpenStreetMap, on a street sign above the profile.
- Test rides: tick *Test ride* before riding and nothing is saved, uploaded or counted towards progress and goals. The ride screen shows *Not saved* throughout. `simbici ride --no-save` does the same in the terminal.
- *End ride* now asks whether to save the ride or discard it. Discarding deletes what was saved during the ride. The ride summary also has a *Delete* button.
- Trees mapped in OpenStreetMap (street trees, park trees, tree rows) stand where they are mapped, broadleaf unless mapped needle-leaved, at their mapped height.
- Towns get broadleaf trees instead of the hills' pines and firs, and no countryside marker posts by the road.
- On the velodrome you now ride a track bike: no brakes and no gears, one chainring and one sprocket sized from the gear you picked with the chain running straight, a steep frame with a short rear triangle and horizontal track ends.
- The bars and your position come with the event: on aero extensions with your forearms on the pads, low and narrow, for the pursuits, the kilo and the hour; in the sprint drops for the flying 200 and the 500 m; behind the derny and on free rides in the drops or on the tops.
- Track kit: a one-piece skinsuit in your jersey's colours and design, with short or long sleeves, a long-tailed aero helmet for timed events with an optional visor, your road helmet for derny and free rides, and optional overshoes.
- Your look has a Road / Track switch in the Rider tab. The track look is kept separately and chooses the helmet and wheels for timed events (rear disc and tri-spoke front by default) and for bunch rides (a spoked pair by default); you can change both. Looks saved before this get a track look from their road colours, and older versions of simbici in a group ride simply see your road look.
- The derny is now a proper derny: a small motorbike with a long, low frame, a little engine, the roller behind the back wheel and wide swept-back bars, ridden by a driver sitting bolt upright in black leathers and an open helmet, who now and then looks back at you.
- Track mode: a new Track tab puts you on a 250 m indoor velodrome, with banked bends up to 42°, the black, red and blue lines, the 200 m and pursuit lines, the côte d'azur and an empty, brightly lit arena. Your rider leans with the banking; the camera switches between chase, trackside, infield and a view from the stands.
- Fixed gear: before each ride you pick a chainring and sprocket (44 to 66 × 12 to 18), shown with its development, gear inches and the speed it gives at 100, 120 and 140 rpm. There is no shifting and no coasting: the trainer resists as if the chain were on that gear, the cadence follows the speed, and if your legs slow while the bike is still rolling, the bike slows with them.
- The trainer always feels a flat track: the banking is never sent as a slope. A track bike on wooden boards in still indoor air has less drag and rolling resistance than a road bike, and in a standing start part of the effort of getting the bike moving is added to the resistance. You can change all of this in the Track tab under "Track bike".
- Timed events: the flying 200 m (with 1.5 to 3.5 wind-up laps, timed from the 200 m line), the 500 m and the kilo from a standing start with a countdown, the 3 km and 4 km individual pursuits from the pursuit line, and the hour (or 10, 20 or 30 minutes). The panel shows your lap, laps to go, the lap time, your splits and your gap to your best, live, with your best ride as a ghost. Results show your time, average speed, splits, power and whether you set a new best. The Track tab lists your bests for each event.
- Derny pacing (tras moto): ride behind a derny that holds a set speed and winds up every few laps. On its wheel you save up to about 60% of your air drag, and the shelter fades as you drop back. Every few laps it pulls up the track for a sprint lap, then comes round and paces you back on. The gain-a-lap drill lets you attack off the derny and try to gain half a lap or a full lap on a bunch, which is shown as a marker on the track.
- The derny can also pace you by power instead of speed: at your zone 2, at a % of your FTP, or step by step through any workout in your library. It warns you a few seconds before each step. With cruise control on, it adjusts its speed slowly to your real power, by at most 0.5 km/h a lap. ERG is off, because your power comes from following the wheel. Session presets of 45, 60, 90 and 120 minutes are included.
- Free ride / workout: ride laps of the velodrome with no clock, alone or with any workout, with ERG or by feel just as on the road. In ERG the trainer holds the power whatever your legs do, so the cadence shown is your real cadence, not one worked out from the gear.
- Track rides are saved in your history as track activities, with their result, lap times and gear.
- Track mode: bunch races against computer riders on the velodrome: a scratch race, an elimination (the Devil), a tempo race, a points race and the keirin. Choose 2 to 20 riders and how strong they are against your FTP; the race is saved with your activities with the result, and the Track tab counts your races, wins and podiums per event.
- Track races: the bunch drafts on the track by gap and lane (you too, behind any rider), rides in a line, comes past up the track and swoops down into the sprints, and holds its line in the last 200 m. Riders attack to gain a lap and the bunch chases them or lets them go; a rider who catches the back of the bunch from behind has gained a lap, and one caught by it has lost one.
- Track races: a live standings panel with points, laps gained or lost, who is out and laps to go, the bell, a sprint indicator, and the full result after the race. In the keirin the derny leads for 3 laps from 30 to 50 km/h and pulls off with 2.5 laps to go; passing it before then gets you relegated.
- Track races: as you move in and out of wheels the trainer's resistance eases in and out over a couple of seconds instead of jumping.
- Road races and track races: riders' name labels no longer fill the screen when a rider is right in front of the camera. They sit just over the rider's head (no longer drifting up to the horizon), their size on screen is limited, labels fade out within a few metres of the camera, and where labels would overlap only the nearest (or the rider you follow) is shown.
- Turn around from the handlebars: on a one-way ride without a workout or ERG, press the controller's ↓ twice to ride the same road back to the start, for when you stop short of the top and still want the descent. The ride then ends at the start, and the profile and climb signs show the way back. With a workout or ERG on, ↓ still makes it easier. Turning around isn't offered in races, group rides, on loops or with pacers.
- W′ balance on the ride screen: what is left of the work you can do above critical power, how long it lasts at your current power, and how many "matches" you have burned. The Progress tab can fill in critical power and W′ from your rides.
- Live TSS, IF and NP while you ride. The ride summary adds the lowest W′bal, matches burned, variability index, efficiency factor and Pw:HR decoupling, and the ride chart shows W′bal. A tap on "ⓘ What these numbers mean" explains each one.
- Power and heart-rate zones under Rider: Coggan's 7 power zones by default, 5 heart-rate zones from your max HR or threshold HR, and you can move every boundary.
- Time in zone (power and heart rate) after every ride, on each ride in Activities and, with Training & progress on, week by week on the Progress tab. Older rides get theirs the first time you open Activities.
- Zone colours are the same everywhere (power on the HUD, workout charts, activity charts) and chosen to stay distinguishable with colour-blindness.
- Import workouts from .erg and .mrc files and from Garmin FIT workout files, and export any workout from the editor as .erg or .mrc as well as .zwo.

### Changed
- Read the Terms and Privacy policy from any account page. Account administrators no longer see rider weight in profile summaries.
- Buildings look more solid. Facades have windows and doors on every quality setting, including low and tablet. The foot of each wall and the band under the eaves are shaded, and on low and higher settings the windows reflect the sky and catch the sun.
- The unit tests run on GitHub for every pull request and every push to main again, now that the repository is public.
- The unit tests now pass on Windows and on Python 3.10, and a test fails whenever code reads or writes text without saying it is UTF-8.
- The ride screen is easier to read from the bike: the labels and units in the top bar, the buttons and gear in the bottom bar and the elevation profile's text are larger, and the labels are a lighter grey. On laptop screens the labels no longer shrink to a tiny size.
- Rider tab: "Ride screen text size" makes all the ride screen's text Normal, Large (125%) or Extra large (150%): the top bar, the controls, the workout, group, pacer and race panels, the climb panel, the street-view caption and the elevation profile. It applies at once, without reloading. When the top bar no longer fits on one line it wraps onto two, and the panels move down under it.
- Phone companion: the labels under the numbers and on the gear buttons are larger.
- Check online ride copies, retry pending uploads and see the last successful progress sync and next retry in Rider settings.
- Transfer only changed ride summaries during repeat progress syncs and keep archive calculations outside the shared database lock.
- Added `SECURITY.md`, which explains how to report a vulnerability privately.
- Outside contributors now agree to the Contributor License Agreement by replying to a bot on their first pull request.
- The five California Alps sample routes are named after their passes (`monitor-pass-west.gpx`, `ebbetts-pass-east.gpx` and so on) instead of after an event.
- The README is shorter and organised by what you want to do (install, hardware, riding, riding with others, training, your data), with a table of contents and new screenshots. The details moved to pages under docs/: troubleshooting, hardware, routes, workouts, track mode, training, competitions, backup, online accounts, running a race server or relay, running the accounts service, security and development.
- The ride screen's zone colour hint in the Rider tab now says "ride screen" instead of "HUD", in English and Spanish.
- The ANT+ error messages and the relay and race server start-up messages point at the new pages under docs/.
- Street-level photos from Mapillary now credit their licence (© Mapillary, CC BY-SA 4.0) under the picture.
- openride is now called **simbici**: the command, the app's title and texts in English and Spanish, the accounts pages and emails, and the project's address (github.com/ajjimeno/simbici).
- Your data moves by itself: at the first start, `~/.openride` is renamed to `~/.simbici`, and a link is left at the old place where the system allows it. If both folders exist, `~/.simbici` is used and the old one is left as it is, with a warning. If the move fails, simbici keeps using `~/.openride`. Nothing is deleted.
- Every `OPENRIDE_*` environment variable still works (`OPENRIDE_HOME`, `OPENRIDE_KEEP_AWAKE`, `OPENRIDE_ACCOUNTS_INTROSPECT_KEY`, `OPENRIDE_RACE_CREATE_KEY`, ...). The new `SIMBICI_*` name wins when both are set.
- Backups made as `openride-backup-*.zip` restore as before; new backups are named `simbici-backup-*.zip` and older versions can still restore them.
- Browser settings (graphics quality, sound, language, pacers, ...) are copied to their new names; the old ones are kept for one more version.
- simbici and older openride versions still ride together: group rides, relays, races and race servers work across the rename, and route fingerprints are unchanged.
- Accounts services and race servers keep their logins: the old cookies and the old approval address (`/connect/openride`) are still accepted, and the app tokens, database and data folder layout are unchanged. What operators can update is in the accounts and race server guides.
- More realistic roads: asphalt with grain, tone changes, patches and cracks; lane paint drawn to real widths (12 cm lines, 20 cm in from the edge) and lightly worn; a dashed centre line only on roads wide enough for two lanes; dusty edges and darker wheel tracks.
- The verge beside the road varies in width and fades into the ground, instead of a uniform grey strip.
- Riders cast a soft shadow with darker tyre contact patches on every quality setting, instead of a hard-edged disc.
- Sun shadows (medium and high) are about three times sharper, sit closer to what casts them, and no longer shimmer as you ride.
- Distant hills fade into the haze more, and the light's colour follows the sun's height.
- Other riders in races, group rides, pacers and the ghost now switch between full, medium and low detail by their distance from the camera. Crowded races run noticeably smoother, and the change is hard to spot from the chase camera.
- The graphics quality setting now also sets how far away other riders keep full detail, how many of them do, and which ones cast shadows. Distant riders animate at a lower rate, and riders out of view barely animate.
- Races show more competitors as real riders instead of simple figures on the high setting (32 instead of 24). On the low and tablet settings they show fewer (16 and 10).
- Distant riders still show their look: unlockable jersey patterns appear as their overall colour, and chrome or gold frames and the gold helmet keep their colour.
- Roofs take their real colour from the satellite photo under each building: red tiles show red, grey metal grey, a dark slate roof dark. Roofs whose colour is mapped in OpenStreetMap keep it, and ones the photo can't show (under trees or in shadow) keep a colour typical of the region.
- The profile comparison panel shows which way each detail can go with an arrow. Its buttons now say "Copy N values to this computer" and "Upload N values to my profile", and are off when nothing ticked can go that way. Ticking a value that can only go the other way no longer blocks the whole copy: the panel says it will be left as it is.

### Fixed
- Ending a ride takes the resistance off the trainer at once, even while a minute checkpoint is still being written to a slow disk.
- Ending a ride just as a checkpoint finished could, rarely, save the ride twice under two ids. It is now always one ride.
- The Rider tab no longer reports an error when the Strava or account status can't be fetched, for example when the page reloads right after restoring a backup.
- On Windows, settings, routes, workouts, activities, race data and backups are always saved and read as UTF-8, so names with accents, other scripts or emoji no longer fail to save, fail to load or come back garbled. Activity files exported for upload carry such names correctly too.
- On Windows, command-line output with a name the console can't show prints a stand-in character instead of stopping with an error.
- Restoring a backup refuses Windows-style paths (C:\…, \\server\share, ..\…, NTFS streams) and file names Windows treats as devices (NUL, COM1) or silently changes (a trailing dot or space), on every system.
- ANT+: a device that takes the channel another just left no longer gets stuck searching, and closing simbici releases the ANT+ stick before it exits.
- A ride that couldn't be saved (a full disk, for example) is no longer lost when you start another ride, a track ride or a race, or leave a race. The ride is kept paused with the error shown, and ending it again retries the save. A bad choice for the next ride, such as an unknown route, is now an error and the current ride carries on.
- Pressing *End ride* just as a ride reaches its finish no longer cuts its final save short.
- Resuming a ride after a failed automatic save starts the ride clock again.
- The ride's TCX export is written in full or not at all, so a failed write never replaces a good file.
- Starting and ending rides from two tabs at once is handled one command at a time.
- A page that stops reading updates, such as a tablet gone to sleep, is disconnected after 3 seconds instead of holding up the other pages. It reconnects when it wakes.
- Group rides and race servers ignore malformed numbers and states from the network instead of failing on them.
- `simbici race-server hide` followed quickly by `unhide` no longer leaves the event hidden.
- Removing a paired phone in Settings answers at once instead of waiting for the phone to acknowledge, and the phone is reliably told it was signed out.
- The ERG target is sent again after the trainer reconnects, is replaced, or refuses a command, and is refreshed every few seconds, so the trainer no longer drops out of ERG for the rest of an interval.
- Pausing, ending or finishing a ride takes the resistance off the trainer instead of leaving it at the last ERG target or climb.
- Keep separate recordings started in the same second and merge independent training goal edits across computers.
- Bind progress sync to one rider per local data folder and allow riders to erase their online progress separately.
- Building and road scenery no longer goes missing when an Overpass server refuses the request or cuts its answer short: simbici now tries the next server instead of keeping an empty or partial result.
- In races everyone rolls at the same rolling resistance, whatever their settings or downloaded road surfaces say, so riders on the same road ride the same physics.
- After a disqualification, race results show the right gaps and category places for everyone else.
- Race servers with a long event history answer calendar requests quickly instead of slowing live races down.
- A ride is no longer lost when saving it at the end fails: it stays paused, you are told why, and ending it again retries the save.
- A ride is always saved with all its data, even if its summary can't be worked out.
- Two rides that start at the same local time on the night the clocks go back no longer overwrite each other.
- Rider settings reject empty, missing or out-of-range numbers (weight and FTP must be above zero) with a clear error, instead of failing halfway and saving only part of the form.
- A bad or empty value in settings.json no longer stops the app from starting or resets the settings after it.
- Automatic uploads still go to intervals.icu and report the problem when Strava answers with an error page or is rate limited.
- On loop routes, gravel and cobbles keep their rolling resistance after the first lap, and climbs are shown and timed on every lap.
- Cadence from power meters that send updates several times a second no longer drops to 0 between pedal strokes.
- On trainers that report cadence themselves, cadence no longer jumps between the trainer's value and the power-meter value.
- Training plans: an FTP test ridden as a plan session counts as a test, and stopping a plan workout after a minute no longer marks it done.
- Training plans: another ride the same morning no longer takes over today's session, and the real plan workout replaces a stand-in ride when it is ridden later.
- Training plans: repeating a missed week no longer moves sessions you have already ridden into the future.
- A ramp test ridden until you can't hold the target now completes it and earns "Know your numbers".
- An older FTP test no longer hides a higher estimate from newer rides, and no longer suggests lowering FTP after you raised it.
- Opening progress and achievements at the same time no longer fails now and then.
- One Zwift workout with impossible numbers no longer stops the whole Zwift folder import, and uploading it gives an error message instead of a server error.
- TCX files with empty altitude or coordinate values import, and a GPX with a few points missing elevation keeps its elevation profile.
- The minute-by-minute save of a ride in progress is written in the background, so a long ride no longer makes the ride screen stutter once a minute on a slow disk.
- Commands from the ride page are checked before anything is done with them. A malformed one (a wrong type, a number out of range, an unknown command) gets a clear error and changes nothing.
- The logo on the main page, the phone companion, the network sign-in page and the race server's admin pages now reads simbici.
- Race competitors on the low and tablet graphics settings no longer use the heaviest full-detail rider.
- Group-ride riders at the edge of the 2 km view no longer get rebuilt on every update, and riders who leave a group ride or a pacer that is removed no longer leave graphics memory behind.
- In loop races, riders a lap ahead or behind are now drawn when they are physically next to you.
- Terrain that failed to download during a short network outage is downloaded again, so the ground and distant mountains come back once the connection does.
- Aerial imagery from a provider whose maximum zoom is below 17 now shows around the rider instead of plain green tiles.
- Without WebGL the app still works (routes, settings, devices, activities and riding with the HUD) and says the 3D view is unavailable.
- Forests are much lighter to draw: distant trees use simpler shapes and the farthest are thinned, about six times fewer triangles on the medium preset.
- Trees near the road stand on the ground instead of floating over cuttings or sinking into embankments.
- Changing route or loading OpenStreetMap scenery no longer leaks graphics memory.
- On loop routes the HUD's elevation profile and minimap follow the current lap.
- The Rider tab refuses empty or impossible numbers (such as a weight of 0) with a message, and shows the server's reason when a save is refused.
- After riding today's plan workout, the next ride is the one the menu shows, not the plan workout again.
- Keys pressed in a dialog or form field during a ride no longer shift gears, pause or skip.
- End ride and the HUD no longer hang when simbici was restarted mid-ride or could not end the ride.
- Editing an event whose route is not on this computer keeps the event's route.
- Importing several files where one fails (for example one over 25 MB) shows that file's error and imports the rest.
- Clicking a route deleted from another device says it no longer exists instead of leaving Ride unresponsive.
- The phone companion's two-tap Skip can no longer skip on a single tap.
- Deleting your last own workout shows all workouts again instead of an empty list.
- Escape closes dialogs, keyboard focus stays inside them, and in a race Escape over a dialog no longer moves the camera.
- The HUD status line shows device states instead of old readings, and starting a ride with no trainer warns you.
- On 1024×600 tablets the control bar no longer covers the elevation profile.
- Backup & restore: the file picker no longer resets while the panel refreshes, so a picked backup file is never lost.

### Removed
- The old `openride` command and `python -m openride` are gone; use `simbici`. The Windows launcher now starts `simbici`.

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
