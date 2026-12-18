"""The sample routes shipped in the package: a fresh install's starter set, and the Routes
tab's "Add sample routes" (the ones not there yet)."""
import asyncio
from pathlib import Path

from aiohttp.test_utils import TestClient, TestServer

import simbici.server as server
from simbici import sample_routes

from test_server import FakeDem


def test_the_samples_and_the_starter_set_are_in_the_package():
    names = {p.stem for p in sample_routes.files()}
    assert len(names) >= 30
    assert set(sample_routes.STARTER) <= names
    assert [p.stem for p in sample_routes.files(sample_routes.STARTER)] == sorted(sample_routes.STARTER)


def test_first_run_until_done_and_not_over_existing_routes(tmp_path, monkeypatch):
    monkeypatch.delenv("SIMBICI_SAMPLES", raising=False)
    assert sample_routes.first_run(tmp_path, has_routes=False)
    assert sample_routes.first_run(tmp_path, has_routes=True)            # not all in last time: again
    sample_routes.done(tmp_path)
    assert not sample_routes.first_run(tmp_path, has_routes=False)       # deleted them all: not again
    other = tmp_path / "b"; other.mkdir()
    assert not sample_routes.first_run(other, has_routes=True)           # an existing install
    third = tmp_path / "c"; third.mkdir()
    monkeypatch.setenv("SIMBICI_SAMPLES", "0")
    assert not sample_routes.first_run(third, has_routes=False)


def test_wanted_skips_routes_already_there_by_name():
    every = sample_routes.wanted(set())
    assert len(every) == len(sample_routes.files())
    first = every[0].read_text(encoding="utf-8")
    name = first[first.index("<name>") + 6:first.index("</name>")].strip()
    assert every[0] not in sample_routes.wanted({name})


def test_fresh_install_gets_the_starter_routes_then_the_rest_on_request(tmp_path, monkeypatch):
    monkeypatch.setenv("SIMBICI_HOME", str(tmp_path))
    monkeypatch.delenv("SIMBICI_SAMPLES", raising=False)
    monkeypatch.setattr(server, "DemSampler", FakeDem)

    async def go():
        c = TestClient(TestServer(server.make_app(sim=True, starter=True)))
        await c.start_server()
        try:
            routes = await (await c.get("/api/routes")).json()        # waits for the starter set
            assert len(routes) == len(sample_routes.STARTER)
            r = await c.post("/api/routes/samples", json={})
            j = await r.json()
            assert r.status == 200 and len(j["added"]) == j["total"] - len(sample_routes.STARTER) and j["missing"] == 0
            assert len(await (await c.get("/api/routes")).json()) == j["total"]
            j = await (await c.post("/api/routes/samples", json={})).json()
            assert j["added"] == []                                      # nothing twice
        finally:
            await c.close()
        # started again: the starter set isn't added a second time
        c = TestClient(TestServer(server.make_app(sim=True, starter=True)))
        await c.start_server()
        try:
            assert len(await (await c.get("/api/routes")).json()) == len(sample_routes.files())
        finally:
            await c.close()

    asyncio.run(go())


def test_offline_the_samples_arent_saved_flat_and_come_next_time(tmp_path, monkeypatch):
    monkeypatch.setenv("SIMBICI_HOME", str(tmp_path))
    monkeypatch.delenv("SIMBICI_SAMPLES", raising=False)

    class NoDem:
        def __init__(self, *a, **k): pass
        def __call__(self, *a, **k): return None
        def sample(self, *a, **k): return None
    monkeypatch.setattr(server, "DemSampler", NoDem)

    async def go():
        c = TestClient(TestServer(server.make_app(sim=True, starter=True)))
        await c.start_server()
        try:
            assert await (await c.get("/api/routes")).json() == []
            assert (Path(tmp_path) / sample_routes.MARKER).read_text(encoding="utf-8").strip() == "pending"
        finally:
            await c.close()
        monkeypatch.setattr(server, "DemSampler", FakeDem)              # back online
        c = TestClient(TestServer(server.make_app(sim=True, starter=True)))
        await c.start_server()
        try:
            assert len(await (await c.get("/api/routes")).json()) == len(sample_routes.STARTER)
            assert (Path(tmp_path) / sample_routes.MARKER).read_text(encoding="utf-8").strip() == "done"
        finally:
            await c.close()

    asyncio.run(go())


def test_tests_and_scripts_dont_seed(tmp_path, monkeypatch):
    monkeypatch.setenv("SIMBICI_HOME", str(tmp_path))
    monkeypatch.delenv("SIMBICI_SAMPLES", raising=False)

    async def go():
        c = TestClient(TestServer(server.make_app(sim=True)))      # make_app's default: no starter routes
        await c.start_server()
        try:
            assert await (await c.get("/api/routes")).json() == []
        finally:
            await c.close()

    asyncio.run(go())
    assert not (Path(tmp_path) / sample_routes.MARKER).exists()
