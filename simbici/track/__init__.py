"""Track mode: a 250 m indoor velodrome, fixed-gear riding, solo events against the clock and
derny pacing ("tras moto").

  velodrome.py  the track: measurement line, banking, lines, lap counting
  gearing.py    the fixed gear (chainring x sprocket): development, cadence from speed
  draft.py      how much air drag a derny or a rider ahead saves you, by the gap
  field.py      everything else riding on the track (the derny now; bots in phase 2)
  derny.py      the derny: speed steps, sprints, picking you up, the gain-a-lap drill
  events.py     the events and their timing (flying 200, 500 m, kilo, pursuit, hour)
  records.py    personal bests per event, from the saved rides
  session.py    TrackSession: a RideSession on the track (trainer, recording, history)
  api.py        the HTTP API and the websocket commands

The ride itself is an ordinary RideSession (openride/session.py): devices, physics, trainer
control, recording and history are shared with road rides.
"""
