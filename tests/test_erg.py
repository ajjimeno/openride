"""ERG at low cadence: easing the target, ramping back, full stops, step-ups (openride/erg.py)."""
import asyncio
import random

import pytest

from openride.ble.devices import DeviceManager, Metrics, SimTrainer
from openride.config import Settings
from openride.erg import FLOOR_FTP, MAX_RISE_WPS, ErgEase
from openride.route import Route, build_route
from openride.session import RideSession

DT = 0.25
GPX = b"""<?xml version="1.0"?><gpx version="1.1" xmlns="http://www.topografix.com/GPX/1/1"><trk><trkseg>
<trkpt lat="45.0" lon="7.0"><ele>100</ele></trkpt><trkpt lat="45.01" lon="7.0"><ele>110</ele></trkpt>
<trkpt lat="45.02" lon="7.0"><ele>120</ele></trkpt></trkseg></trk></gpx>"""


def settings(**kw):
    s = Settings()
    s.ftp_w = 200
    for k, v in kw.items():
        setattr(s, k, v)
    return s


class Run:
    """Feeds ErgEase a cadence/power trace at 4 Hz."""

    def __init__(self, s=None):
        self.s, self.e, self.t, self.out = s or settings(), ErgEase(), 0.0, []

    def go(self, seconds, target, cadence, power=None):
        for _ in range(round(seconds / DT)):
            self.t += DT
            c = cadence(self.t) if callable(cadence) else cadence
            p = target if power is None else power
            self.out.append(self.e.update(target, c, p, self.t, self.s))
        return self.out[-1]


def test_steady_riding_sends_the_target():
    r = Run()
    assert r.go(10, 250, 90) == 250 and r.e.eased is None
    assert r.go(10, 250, 60) == 250            # above the threshold: nothing to do


def test_low_cadence_for_two_seconds_eases_the_target():
    r = Run()
    r.go(5, 250, 90)
    r.go(1.75, 250, 45)
    assert r.out[-1] == 250                     # not yet: a pedal stroke or two is no trend
    cmd = r.go(0.5, 250, 45)
    assert r.e.state == "low" and r.e.eased == "low"
    assert cmd == round(250 * (45 / 90) ** 2) and cmd < 100
    # eased with the cadence: lower cadence, lower command; never below the floor
    assert r.go(1, 250, 30) == round(FLOOR_FTP * 200)


def test_easy_targets_are_left_alone():
    r = Run()
    r.go(3, 90, 90)
    assert r.go(10, 90, 40) == 90               # 45 % of FTP: grinding it is fine


def test_cadence_falling_fast_with_power_short_eases_at_once():
    r = Run()
    r.go(3, 250, 90)
    # 20 rpm/s down, power falling short of the target: no 2 s wait
    r.go(1.0, 250, lambda t: 90 - 20 * (t - 3), power=180)
    assert r.e.state == "low" and r.out[-1] < 200
    # falling fast but the trainer still makes the watts (a deliberate cadence change): no
    r2 = Run()
    r2.go(3, 250, 90)
    r2.go(1.0, 250, lambda t: 90 - 20 * (t - 3))
    assert r2.e.state == "normal" and r2.out[-1] == 250


def test_ramp_back_is_rate_limited():
    s = settings(erg_ramp_s=5.0)
    r = Run(s)
    r.go(3, 250, 90)
    r.go(3, 250, 40)
    low = r.out[-1]
    assert low <= 60
    n0 = len(r.out)
    r.go(12, 250, 90)                           # spun up again
    ramp = r.out[n0:]
    steps = [b - a for a, b in zip(ramp, ramp[1:])]
    assert max(steps) <= 250 / 5 * DT + 1       # 50 W/s at most
    assert ramp[-1] == 250 and r.e.state == "normal" and r.e.eased is None
    # it took about ramp_s (plus the second it waits to be sure), not an instant jump
    first_full = n0 + ramp.index(250)
    assert 3.5 <= (first_full - n0) * DT <= 8.0
    # a short ramp time is still capped at MAX_RISE_WPS
    s.erg_ramp_s = 0.5
    r.go(3, 400, 40)
    n1 = len(r.out)
    r.go(6, 400, 95)
    steps = [b - a for a, b in zip(r.out[n1:], r.out[n1 + 1:])]
    assert max(steps) <= MAX_RISE_WPS * DT + 1


def test_cadence_dropping_again_during_the_ramp_eases_again():
    r = Run()
    r.go(3, 250, 90)
    r.go(3, 250, 40)
    r.go(2.0, 250, 90)
    assert r.e.state == "ramp"
    r.go(2.5, 250, 40)
    assert r.e.state == "low" and r.out[-1] < 100


def test_full_stop_releases_and_restarts_from_low():
    r = Run()
    r.go(3, 250, 90)
    r.go(1.5, 250, 0, power=0)
    assert r.e.state == "stopped" and r.out[-1] == round(FLOOR_FTP * 200)
    assert r.e.eased == "stopped"
    r.go(5, 250, 0, power=0)
    assert r.out[-1] == 50                      # stays released while stopped
    r.go(0.5, 250, 35, power=50)
    assert r.e.state == "low" and r.out[-1] == 50   # turning: eased by cadence, from the floor
    n = len(r.out)
    r.go(10, 250, 88)
    steps = [b - a for a, b in zip(r.out[n:], r.out[n + 1:])]
    assert max(steps) <= 250 / 5 * DT + 1 and r.out[-1] == 250


def test_workout_step_ups_are_spread_and_drops_go_out_at_once():
    s = settings(erg_step_ramp_s=3.0)
    r = Run(s)
    r.go(5, 150, 90)
    r.go(DT, 300, 90)
    assert r.out[-1] < 300 and r.e.eased == "step"
    n = len(r.out)
    r.go(4, 300, 90)
    took = (n + r.out[n:].index(300) - n + 1) * DT
    assert 2.5 <= took <= 3.5
    assert r.go(DT, 120, 90) == 120             # a drop: at once
    # small rises (a ramp segment, +10 W) are not steps
    assert r.go(DT, 130, 90) == 130
    # step ramp 0: at once
    s.erg_step_ramp_s = 0
    assert r.go(DT, 300, 90) == 300


def test_off_is_the_old_behaviour():
    s = settings(erg_ease=False, erg_step_ramp_s=0)
    r = Run(s)
    trace = [(3, 250, 90), (4, 250, 40), (3, 250, 0), (3, 300, 0), (2, 150, 80), (1, 320, 90)]
    for sec, tgt, cad in trace:
        r.go(sec, tgt, cad, power=0 if cad == 0 else None)
        assert r.out[-1] == tgt and r.e.eased is None


def test_no_cadence_sensor_no_easing_but_stops_release():
    r = Run()
    r.go(10, 250, 0)                            # power at target, cadence never reported
    assert r.out[-1] == 250 and r.e.state == "normal"
    r.go(1.5, 250, 0, power=0)                  # no watts: stopped, released
    assert r.e.state == "stopped" and r.out[-1] == 50
    r.go(0.5, 250, 0, power=50)                 # pedalling again (watts, still no cadence)
    assert r.e.state == "ramp"
    r.go(6, 250, 0)
    assert r.out[-1] == 250 and r.e.state == "normal"


def test_starting_from_a_standstill_under_a_hard_target():
    r = Run()
    r.go(1.5, 250, 0, power=0)                  # the ride starts before the legs do
    assert r.e.state == "stopped" and r.out[-1] == 50
    r.go(10, 250, 88)
    assert r.out[-1] == 250


def test_erg_off_resets():
    r = Run()
    r.go(3, 250, 90)
    r.go(3, 250, 40)
    assert r.e.state == "low"
    assert r.e.update(None, 40, 100, r.t + DT, r.s) is None
    assert r.e.state == "normal" and r.e.cmd is None and r.e.eased is None


# ------------------------------------------------- the simulated trainer ---

def _ride(tr, ease, seconds, target, s, t0=0.0):
    """Closed loop at 4 Hz: the sim pedals against what the ERG easing commands."""
    t, trace = t0, []
    for _ in range(round(seconds / DT)):
        t += DT
        tr.observe_ride(0.0, 2.4, 9.0)            # riding (in ERG the gear and speed don't count)
        p, c = tr.step(DT)
        cmd = ease.update(target, c, p, t, s) if ease else target
        tr.target = cmd
        trace.append((p, c, cmd))
    return t, trace


def test_sim_trainer_stalls_in_erg_without_easing():
    random.seed(3)
    s = settings(erg_ease=False)
    tr = SimTrainer(Metrics(), ftp=200)
    tr.cadence = 88.0                             # spinning when the ERG ride starts
    tr.target = 250
    t, tr_ok = _ride(tr, None, 10, 250, s)
    assert tr_ok[-1][1] == pytest.approx(88, abs=5) and tr_ok[-1][0] == pytest.approx(250, abs=25)
    tr.effort = 0.6                               # tired legs: less torque than 250 W at 88 rpm
    t, trace = _ride(tr, None, 15, 250, s, t)
    assert trace[-1][1] == 0 and trace[-1][0] == 0   # the spiral: stalled
    tr.effort = 1.0                               # even fresh legs can't restart against 250 W
    t, trace = _ride(tr, None, 10, 250, s, t)
    assert trace[-1][1] == 0


def test_sim_trainer_with_easing_keeps_turning_and_comes_back():
    random.seed(4)
    s = settings()
    tr = SimTrainer(Metrics(), ftp=200)
    ease = ErgEase()
    tr.cadence = 88.0
    tr.target = 250
    t, _ = _ride(tr, ease, 10, 250, s)
    tr.effort = 0.6
    t, trace = _ride(tr, ease, 20, 250, s, t)
    assert min(c for _, c, _ in trace) > 30       # eased before the stall, every time
    assert any(cmd < 200 for *_, cmd in trace)
    tr.effort = 1.0
    t, trace = _ride(tr, ease, 15, 250, s, t)
    assert trace[-1][2] == 250 and trace[-1][1] == pytest.approx(88, abs=5)
    rises = [b[2] - a[2] for a, b in zip(trace, trace[1:])]
    assert max(rises) <= 250 / s.erg_ramp_s * DT + 1


def test_sim_trainer_restarts_from_a_standstill_once_released():
    random.seed(5)
    s = settings()
    tr = SimTrainer(Metrics(), ftp=200)
    ease = ErgEase()
    tr.cadence = 88.0
    tr.target = 250
    t, _ = _ride(tr, ease, 8, 250, s)
    tr.cadence, tr._p = 0.0, 0.0                  # the rider stops dead
    tr.erg_cadence = 0.0
    t, trace = _ride(tr, ease, 3, 250, s, t)
    assert ease.state == "stopped" and trace[-1][2] == 50
    tr.erg_cadence = 88.0                         # and pedals again
    t, trace = _ride(tr, ease, 20, 250, s, t)
    assert trace[-1][2] == 250 and trace[-1][1] > 80


# ------------------------------------------------------------ the session ---

def _session(tmp_path, **kw):
    sess = RideSession(Route(build_route(GPX)), settings(**kw), DeviceManager(), tmp_path,
                       mode="erg", erg_watts=250)
    sent = []

    class Tr:
        controllable, state = True, "connected"

        async def set_target_power(self, w):
            sent.append(w)

        async def set_grade(self, *a):
            sent.append(("grade",) + a)

        def observe_ride(self, *a):
            pass
    sess.devices.devices["trainer"] = Tr()
    sess.state = "riding"
    clock = {"t": 0.0}
    sess.clock = lambda: clock["t"]
    return sess, sent, clock


def _drive(sess, clock, seconds, cadence, power=250):
    sess.devices.readings = lambda: {"power": power, "cadence": cadence, "hr": 0}

    async def go():
        for _ in range(round(seconds / DT)):
            clock["t"] += DT
            sess.tick(DT)
            await sess._drive_trainer()
            await asyncio.sleep(0)
    asyncio.run(go())


def test_session_eases_erg_records_it_and_shows_it(tmp_path):
    sess, sent, clock = _session(tmp_path)
    _drive(sess, clock, 3, 90)
    assert sent == [250] and sess.snapshot()["erg_eased"] is None
    _drive(sess, clock, 4, 40, power=200)
    assert sent[-1] < 100
    snap = sess.snapshot()["erg_eased"]
    assert snap == {"why": "low", "target_w": 250, "cmd_w": sent[-1]}
    eased = [x for x in sess.samples if x.get("eased")]
    assert eased and eased[-1]["eased"] == "low" and eased[-1]["target"] == 250 and eased[-1]["erg_w"] < 100
    assert "eased" not in sess.samples[0]
    _drive(sess, clock, 10, 90)
    assert sent[-1] == 250 and sess.snapshot()["erg_eased"] is None
    assert sess.summary()["erg_eased_s"] >= 3


def test_session_with_easing_off_sends_the_target(tmp_path):
    sess, sent, clock = _session(tmp_path, erg_ease=False, erg_step_ramp_s=0)
    _drive(sess, clock, 3, 90)
    _drive(sess, clock, 5, 40, power=200)
    _drive(sess, clock, 3, 0, power=0)
    assert set(sent) == {250} and not any(x.get("eased") for x in sess.samples)


def test_session_switching_to_sim_mode_forgets_the_easing(tmp_path):
    sess, sent, clock = _session(tmp_path)
    _drive(sess, clock, 3, 90)
    _drive(sess, clock, 4, 40, power=200)
    assert sess.erg_ease.state == "low"
    sess.set_mode("sim")
    _drive(sess, clock, 1, 40, power=200)
    assert sess.erg_ease.state == "normal" and sess.snapshot()["erg_eased"] is None
    assert sent[-1][0] == "grade"


# ------------------------------------------- the trainer keeps its target ---

def test_erg_is_sent_again_after_a_reconnect_and_every_5_s(tmp_path):
    sess, sent, clock = _session(tmp_path, erg_step_ramp_s=0)
    tr = sess.devices.trainer
    tr.epoch = 1
    _drive(sess, clock, 1, 90)
    assert sent == [250]
    _drive(sess, clock, 2, 90)
    assert sent == [250]                       # steady: nothing new
    tr.epoch = 2                               # dropped and reconnected (FTMS reset on setup)
    _drive(sess, clock, DT, 90)
    assert sent == [250, 250]
    _drive(sess, clock, 6, 90)                 # and a refresh every 5 s on a steady target
    assert sent == [250, 250, 250]


def test_erg_goes_to_a_replacement_trainer(tmp_path):
    from openride.ble.devices import Metrics, SimTrainer
    sess, sent, clock = _session(tmp_path, erg_step_ramp_s=0)
    _drive(sess, clock, 1, 90)
    new = SimTrainer(Metrics(), ftp=200)
    new.state = "connected"
    sess.devices.devices["trainer"] = new      # the rider reconnected / swapped the trainer
    _drive(sess, clock, DT, 90)
    assert new.target == 250


def test_a_failed_trainer_write_is_sent_again(tmp_path):
    sess, sent, clock = _session(tmp_path, erg_step_ramp_s=0)
    ok = {"v": False}

    async def flaky(w):
        sent.append(w)
        return ok["v"]
    sess.devices.trainer.set_target_power = flaky
    _drive(sess, clock, DT, 90)
    assert sent == [250] and sess._sent_erg is None      # "control not permitted": not counted
    ok["v"] = True
    _drive(sess, clock, DT, 90)
    assert sent == [250, 250] and sess._sent_erg == 250
    _drive(sess, clock, 1, 90)
    assert len(sent) == 2


def test_ble_device_is_not_connected_while_it_reconnects():
    from openride.ble.devices import Device
    d = Device(Metrics())
    d._set_state("connecting")
    d._set_state("connected")
    d._set_state("connected")
    assert d.epoch == 1
    d._set_state("connecting")
    d._set_state("connected")
    assert d.epoch == 2


def test_pause_and_end_take_the_resistance_off(tmp_path):
    sess, sent, clock = _session(tmp_path, erg_step_ramp_s=0)

    async def go():
        sess.devices.readings = lambda: {"power": 250, "cadence": 90, "hr": 0}
        await sess._drive_trainer()
        assert sent == [250]
        sess.pause()
        await sess._release_task
        assert sent[-1][0] == "grade" and sent[-1][1] == 0.0      # flat road, no ERG
        await sess._drive_trainer()
        assert len(sent) == 2                                     # nothing while paused
        await sess.start()
        await sess._drive_trainer()
        assert sent[-1] == 250                                    # resumed: ERG again
        await sess.stop()
        assert sent[-1][0] == "grade" and sent[-1][1] == 0.0
    asyncio.run(go())


def test_a_ride_that_finishes_releases_the_trainer(tmp_path):
    sess, sent, clock = _session(tmp_path, erg_step_ramp_s=0)
    sess.devices.readings = lambda: {"power": 250, "cadence": 90, "hr": 0}

    async def go():
        sess.state = "ready"
        await sess.start()
        await asyncio.sleep(0.6)
        assert 250 in sent
        sess.distance = sess.route.length         # the finish line
        await asyncio.wait_for(sess._task, 3)
        assert sess.state == "finished" and sent[-1][0] == "grade" and sent[-1][1] == 0.0
    asyncio.run(go())
