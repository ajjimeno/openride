"""A single local worker retries approved uploads. Never put credentials or ride data in the queue."""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import re
import time
from urllib.parse import urlsplit

import aiohttp

from . import account, config
from .accounts import activities

log = logging.getLogger(__name__)
ID = re.compile(r"[0-9]{8}-[0-9]{6}")


def payload(aid, gps, started):
    """Apply the accounts allowlist locally, before any data leaves this computer."""
    if not ID.fullmatch(aid):
        raise ValueError
    path = config.activities_dir() / (aid + ".json")
    with path.open("rb") as stream:
        raw = stream.read(activities.MAX_UPLOAD + 1)
    if len(raw) > activities.MAX_UPLOAD:
        raise OverflowError
    doc = json.loads(raw.decode("utf-8"))
    if not isinstance(doc, dict):
        raise ValueError
    doc["include_gps"] = gps
    summary, head, body, _ = activities.parse(json.dumps(doc).encode(), time.time(), gps)
    if summary["id"] != aid or summary["start"] != started:
        raise ValueError
    return ('{"summary":' + head + ',"include_gps":' + json.dumps(gps) + ',' + body[1:]).encode()


async def send(acc, data):
    async with aiohttp.ClientSession(timeout=account.TIMEOUT) as http:
        async with http.post(acc["url"] + "/api/activities", data=data, allow_redirects=False,
                             headers={"Authorization": "Bearer " + acc["activity_token"],
                                      "Content-Type": "application/json"}) as response:
            if response.status in (200, 201):
                result = await response.json()
                if isinstance(result, dict) and re.fullmatch("[a-f0-9]{32}", str(result.get("id", ""))):
                    return "uploaded"
                return "failed"
            if response.status in (408, 429) or response.status >= 500:
                return "retry"
            return {401: "revoked", 403: "revoked", 409: "conflict", 413: "limit"}.get(response.status, "failed")


async def inventory(acc):
    async with aiohttp.ClientSession(timeout=account.TIMEOUT) as http:
        async with http.get(acc["url"] + "/api/activities?inventory=1", allow_redirects=False,
                            headers={"Authorization": "Bearer " + acc["activity_token"]}) as response:
            if response.status != 200:
                raise ValueError
            raw = bytearray()
            async for part in response.content.iter_chunked(8192):
                raw.extend(part)
                if len(raw) > 65536:
                    raise ValueError
    data = json.loads(raw)
    items = data.get("inventory") if isinstance(data, dict) else None
    if not isinstance(items, dict) or len(items) > activities.MAX_RIDES or any(
            not ID.fullmatch(key) or type(start) not in (int, float) or not 0 < start < 1e12
            for key, start in items.items()):
        raise ValueError
    return items


class RideUploads:
    def __init__(self, settings):
        self.settings = settings
        self.path = config.home() / "ride-uploads.json"
        self.wake = asyncio.Event()
        self.running = None
        self.state = {}
        try:
            saved = json.loads(self.path.read_text(encoding="utf-8"))
            if isinstance(saved, dict) and isinstance(saved.get("jobs"), dict):
                self.state = saved
        except (OSError, ValueError):
            pass

    def connection(self):
        acc = account.current(self.settings.accounts_url)
        if not acc or not acc.get("activity_token"):
            return None
        url = urlsplit(acc["url"])
        if url.scheme != "https" and url.hostname not in ("localhost", "127.0.0.1", "::1"):
            return None
        key = hashlib.sha256(json.dumps([acc["url"], acc["id"], acc["activity_token"]]).encode()).hexdigest()
        if self.state.get("connection") != key:
            self.state = dict(connection=key, auto=False, gps=False, jobs={})
        return acc

    def persist(self):
        config.write_private(self.path, json.dumps(self.state))
        self.wake.set()

    def clear(self):
        self.state = {}
        self.persist()

    def status(self):
        if not self.connection():
            return {}
        return {"auto": self.state["auto"], "gps": self.state["gps"],
                "checked": self.state.get("checked"),
                "retry_at": {aid: job["due"] for aid, job in self.state["jobs"].items()
                             if job["status"] == "retry" and job is not self.running},
                "jobs": {aid: "sending" if job is self.running else job["status"]
                         for aid, job in self.state["jobs"].items()}}

    async def reconcile(self, acc):
        state = self.state
        tracked = [(aid, job) for aid, job in state["jobs"].items()
                   if job["status"] in ("uploaded", "missing")]
        remote = await inventory(acc)
        if self.connection() != acc or state is not self.state:
            return False
        for aid, job in tracked:
            if state["jobs"].get(aid) is job:
                job["status"] = ("missing" if aid not in remote else
                                 "uploaded" if remote[aid] == job["start"] else "conflict")
        state["checked"] = time.time()
        self.persist()
        return True

    def retry(self, aid):
        job = self.state["jobs"].get(aid)
        if not job or job is self.running or job["status"] != "retry":
            raise ValueError
        # Keep the original GPS consent, start time and automatic/manual origin.
        job.update(status="queued", due=0)
        self.persist()

    def preferences(self, auto, gps):
        acc = self.connection()
        if not acc or (gps and not acc.get("gps_allowed")):
            raise ValueError
        self.state.update(auto=auto, gps=gps)
        for aid, job in list(self.state["jobs"].items()):
            if not gps:
                job["gps"] = False
            if not auto and job["auto"] and job["status"] != "uploaded":
                self.state["jobs"].pop(aid)
        self.persist()

    def cancel(self, aid):
        if self.state.get("jobs", {}).pop(aid, None):
            self.persist()

    def bind(self, session):
        """Capture the connection at ride start so changing riders never redirects a ride."""
        session.upload_connection = self.state["connection"] if self.connection() else None
        session.on_finish = self.finished

    def finished(self, session):
        try:
            if (session.activity_id and self.connection() and self.state["auto"]
                    and session.upload_connection == self.state["connection"]):
                self.enqueue(session.activity_id, session.started_at, auto=True)
        except (OSError, ValueError):
            log.warning("Ride saved locally but could not queue online upload")

    def enqueue(self, aid, started, auto=False):
        acc = self.connection()
        if not acc or not ID.fullmatch(aid) or type(started) not in (float, int):
            raise ValueError
        jobs = self.state["jobs"]
        if started <= time.time() - activities.WINDOW:
            raise ValueError
        if jobs.get(aid) is self.running and self.running is not None:
            return
        if auto and aid in jobs:
            return
        jobs[aid] = dict(start=started, gps=bool(self.state["gps"] and acc.get("gps_allowed")),
                         auto=auto, tries=0, due=0, status="queued")
        self.persist()

    async def process(self, aid, job):
        acc = self.connection()
        if not acc or self.state["jobs"].get(aid) is not job:
            return
        self.running = job
        try:
            try:
                gps = job["gps"] and self.state["gps"] and acc.get("gps_allowed") is True
                data = await asyncio.to_thread(payload, aid, gps, job["start"])
                if self.connection() != acc or self.state["jobs"].get(aid) is not job or (gps and not job["gps"]):
                    return
                result = await send(acc, data)
            except (aiohttp.ClientError, asyncio.TimeoutError, ConnectionError):
                result = "retry"
            except OverflowError:
                result = "limit"
            except (OSError, ValueError, RecursionError):
                result = "failed"
            if self.state.get("jobs", {}).get(aid) is job:
                job["status"] = result
                job["tries"] += 1
                job["due"] = time.time() + min(3600, 15 * 2 ** min(8, job["tries"] - 1))
                self.persist()
        finally:
            self.running = None

    async def run(self):
        while True:
            self.wake.clear()
            try:
                if self.connection():
                    now = time.time()
                    for aid, job in list(self.state["jobs"].items()):
                        if job["start"] <= now - activities.WINDOW:
                            self.cancel(aid)
                        elif job["status"] in ("queued", "retry") and job["due"] <= now:
                            await self.process(aid, job)
                            break
            except (OSError, ValueError, TypeError, KeyError, AttributeError):
                log.warning("Cannot read or save the ride upload queue")
            try:
                await asyncio.wait_for(self.wake.wait(), timeout=15)
            except asyncio.TimeoutError:
                pass
