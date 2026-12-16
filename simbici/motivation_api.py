"""HTTP endpoints of goals & achievements (/api/motivation/...), see motivation.py.

All answer 404 while the ``motivation_enabled`` setting is off: then nothing is read, computed
or written. Nothing hooks the end of a ride either: the post-ride summary asks
/api/motivation/ride/{id} when it opens.
"""
from __future__ import annotations

import asyncio
import re
from datetime import date
from typing import Optional

from aiohttp import web

from . import motivation

OFF = {"error": "Goals & achievements are off (turn them on in Rider settings)"}
AID = re.compile(r"^[A-Za-z0-9_-]{1,64}$")


def _today() -> date:
    return date.today()


class MotivationApi:
    def __init__(self, core):
        self.core = core
        self.lock = asyncio.Lock()

    @property
    def on(self) -> bool:
        return bool(getattr(self.core.settings, "motivation_enabled", False))

    def _off(self) -> Optional[web.Response]:
        return None if self.on else web.json_response(OFF, status=404)

    def _view(self) -> dict:
        m = motivation.Motivation(index=self.core.progress_sync.index())
        today = _today()
        return motivation.view(m, m.update(today), today)

    async def get(self, request):
        if (r := self._off()):
            return r
        async with self.lock:
            return web.json_response(await asyncio.to_thread(self._view))

    async def put_goals(self, request):
        if (r := self._off()):
            return r
        try:
            d = await request.json()
        except ValueError:
            d = None
        if not isinstance(d, dict):
            return web.json_response({"error": "JSON object expected"}, status=400)

        def run():
            m = motivation.Motivation(index=self.core.progress_sync.index())
            m.set_goals(d, _today())
            m.save()
            return self._view()
        async with self.lock:
            return web.json_response(await asyncio.to_thread(run))

    async def seen(self, request):
        """The "you already earned N achievements" note was read: don't show it again."""
        if (r := self._off()):
            return r

        def run():
            m = motivation.Motivation(index=self.core.progress_sync.index())
            if m.data.pop("intro", None) is not None:
                m.save()
        async with self.lock:
            await asyncio.to_thread(run)
        return web.json_response({"ok": True})

    async def ride(self, request):
        if (r := self._off()):
            return r
        aid = request.match_info["id"]
        if not AID.match(aid):
            raise web.HTTPNotFound()

        def run():
            m = motivation.Motivation(index=self.core.progress_sync.index())
            today = _today()
            return motivation.ride_view(m, m.update(today, current=aid), aid, today)
        async with self.lock:
            return web.json_response(await asyncio.to_thread(run))

    def enforce_look(self, new_look: dict, old_look: dict) -> dict:
        """A look being saved: still-locked unlockables are not taken on (reads the earned list
        only; nothing is computed)."""
        if not isinstance(new_look, dict) or not new_look:
            return new_look
        return motivation.enforce_look(new_look, old_look or {}, motivation.Motivation().earned_ids)


def add_routes(router, core) -> MotivationApi:
    m = MotivationApi(core)
    router.add_get("/api/motivation", m.get)
    router.add_put("/api/motivation/goals", m.put_goals)
    router.add_post("/api/motivation/seen", m.seen)
    router.add_get("/api/motivation/ride/{id}", m.ride)
    return m
