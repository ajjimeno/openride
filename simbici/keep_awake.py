"""Keep the computer awake while a ride is on.

Trainer and Bluetooth data are not user input to the operating system, so a long ERG workout
with no keyboard or mouse would let the screensaver or sleep start mid-ride. The browser holds
a Screen Wake Lock (web/wake-lock.js); this is the fallback on the computer running simbici,
for browsers without that API and so the computer itself doesn't sleep:

- macOS: ``caffeinate -d -i -w <our pid>``. With ``-w`` it exits when simbici does, even
  after a crash or a kill, so it never outlives us.
- Windows: ``SetThreadExecutionState(ES_CONTINUOUS | ES_SYSTEM_REQUIRED | ES_DISPLAY_REQUIRED)``.
  Windows drops it when the thread or the process ends.
- Linux: ``systemd-inhibit --what=idle:sleep`` around ``tail --pid=<our pid> -f /dev/null``,
  so the inhibitor goes when simbici does. Without systemd-inhibit: nothing.

start() and stop() can be called any number of times. A missing tool is logged once and
otherwise ignored. SIMBICI_KEEP_AWAKE=off turns it all off (the tests and the browser smoke
set it, so they never keep a developer's computer awake).
"""
from __future__ import annotations

import atexit
import logging
import os
import shutil
import subprocess
import sys
from typing import Callable, Optional

from . import names

log = logging.getLogger(__name__)

ENV = names.ENV_PREFIX + "KEEP_AWAKE"      # or under the old prefix (names.env)

ES_CONTINUOUS = 0x80000000
ES_SYSTEM_REQUIRED = 0x00000001
ES_DISPLAY_REQUIRED = 0x00000002


def disabled_by_env() -> bool:
    return names.env("KEEP_AWAKE", "").strip().lower() in ("0", "off", "false", "no")


def command(platform: Optional[str] = None, pid: Optional[int] = None,
            which: Callable[[str], Optional[str]] = shutil.which) -> Optional[list[str]]:
    """The child process that holds the lock on macOS and Linux; None when there is none."""
    platform = platform or sys.platform
    pid = pid or os.getpid()
    if platform == "darwin":
        exe = which("caffeinate")
        return [exe, "-d", "-i", "-w", str(pid)] if exe else None
    if platform.startswith("linux"):
        inhibit, tail = which("systemd-inhibit"), which("tail")
        if not (inhibit and tail):
            return None
        return [inhibit, "--what=idle:sleep", "--who=simbici", "--why=A ride is on", "--mode=block",
                tail, f"--pid={pid}", "-f", "/dev/null"]
    return None


def _kernel32():
    import ctypes
    return ctypes.windll.kernel32      # type: ignore[attr-defined]


class KeepAwake:
    """Asks the operating system not to sleep between start() and stop()."""

    def __init__(self, platform: Optional[str] = None, enabled: Optional[bool] = None,
                 spawn: Callable[..., subprocess.Popen] = subprocess.Popen,
                 which: Callable[[str], Optional[str]] = shutil.which,
                 kernel32: Optional[Callable[[], object]] = None, pid: Optional[int] = None):
        self.platform = platform or sys.platform
        self.enabled = (not disabled_by_env()) if enabled is None else enabled
        self._spawn, self._which, self._kernel32 = spawn, which, kernel32 or _kernel32
        self._pid = pid
        self._proc: Optional[subprocess.Popen] = None
        self._win = False                  # SetThreadExecutionState is on
        self._unavailable = False          # no tool here: don't look again on every tick
        self._atexit = False

    @property
    def active(self) -> bool:
        if self._proc is not None:
            return self._proc.poll() is None
        return self._win

    def set(self, on: bool) -> None:
        if on:
            self.start()
        else:
            self.stop()

    def start(self) -> bool:
        """Hold the lock (again: a no-op). True when the OS was asked."""
        if not self.enabled or self._unavailable:
            return False
        if self._proc is not None or self._win:
            return True
        if not self._atexit:
            atexit.register(self.stop)
            self._atexit = True
        if self.platform == "win32":
            try:
                ok = self._kernel32().SetThreadExecutionState(ES_CONTINUOUS | ES_SYSTEM_REQUIRED | ES_DISPLAY_REQUIRED)
            except Exception as e:      # no ctypes / windll: carry on without
                ok = 0
                log.info("keep awake: not available (%s)", e)
            if not ok:
                self._unavailable = True
                return False
            self._win = True
            log.info("keep awake: on (SetThreadExecutionState)")
            return True
        cmd = command(self.platform, self._pid, self._which)
        if cmd is None:
            self._unavailable = True
            log.info("keep awake: no caffeinate / systemd-inhibit here, the computer may sleep during rides")
            return False
        try:
            self._proc = self._spawn(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                     stderr=subprocess.DEVNULL)
        except OSError as e:
            self._unavailable = True
            log.info("keep awake: %s did not start (%s)", os.path.basename(cmd[0]), e)
            return False
        log.info("keep awake: on (%s)", os.path.basename(cmd[0]))
        return True

    def stop(self) -> None:
        """Let the computer sleep again (a no-op when it already may)."""
        proc, self._proc = self._proc, None
        if proc is not None:
            try:
                if proc.poll() is None:
                    proc.terminate()
                    try:
                        proc.wait(timeout=2)
                    except subprocess.TimeoutExpired:
                        proc.kill()
                        proc.wait(timeout=2)
            except Exception:
                log.exception("keep awake: could not stop the helper")
            log.info("keep awake: off")
        if self._win:
            self._win = False
            try:
                self._kernel32().SetThreadExecutionState(ES_CONTINUOUS)
            except Exception:
                log.exception("keep awake: could not clear SetThreadExecutionState")
            log.info("keep awake: off")
