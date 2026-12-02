"""Engine-level config edit lock (sme-sim-common#42): read-modify-write routes are serialized, no update is lost."""
import asyncio

import httpx

from sme_sim_common.config import parse_text
from sme_sim_common.web import make_base_app

from _sim_fixture import Config, Engine

TEXT = """# my comment survives
simulation:
  running: true
devices:
  - name: a
    unit: 1
  - name: b
    unit: 2
  - name: c
    unit: 3
"""


async def _slow_capture(engine, key):  # an await between reading the config and the reload
    await asyncio.sleep(0.02)
    return {"key": key}


async def _slow_create(engine, body):
    await asyncio.sleep(0.01)
    return body


def _gather(app, *calls):
    async def main():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
            return await asyncio.gather(*(call(c) for call in calls))
    return asyncio.run(main())


def test_concurrent_device_edits_are_all_kept():
    eng = Engine(parse_text(TEXT, Config), config_text=TEXT)
    app = make_base_app(eng, manage_engine=False, device_capture_hook=_slow_capture, create_hook=_slow_create)
    rs = _gather(app,
                 lambda c: c.delete("/api/devices/a"),
                 lambda c: c.post("/api/devices", json={"name": "x", "unit": 5}),
                 lambda c: c.delete("/api/devices/c"),
                 lambda c: c.put("/api/devices/b/config", content="name: b\nunit: 7\n"),
                 lambda c: c.post("/api/devices/b/duplicate", json={"name": "b2", "unit": 8}))
    assert [r.status_code for r in rs] == [200] * 5
    assert sorted(d.name for d in eng.config.devices) == ["b", "b2", "x"]
    assert {d.name: d.unit for d in eng.config.devices}["b"] == 7
    assert "# my comment survives" in eng.config_text


def test_concurrent_undo_and_config_put_are_serialized():
    eng = Engine(parse_text(TEXT, Config), config_text=TEXT)
    app = make_base_app(eng, manage_engine=False, device_capture_hook=_slow_capture, create_hook=_slow_create)
    tok = _gather(app, lambda c: c.delete("/api/devices/b"))[0].json()["undo"]
    rs = _gather(app,
                 lambda c: c.post(f"/api/undo/{tok}"),
                 lambda c: c.post("/api/devices", json={"name": "y", "unit": 6}))
    assert [r.status_code for r in rs] == [200, 200]
    assert sorted(d.name for d in eng.config.devices) == ["a", "b", "c", "y"]


def test_lock_is_shared_reentrant_and_given_to_plain_engines():
    eng = Engine(parse_text(TEXT, Config), config_text=TEXT)
    app = make_base_app(eng, manage_engine=False)
    assert app.state.config_lock is eng.config_lock

    async def nested():
        async with eng.config_lock:
            async with eng.config_lock:  # a hook called under the lock may take it again
                assert eng.config_lock.locked()
        return eng.config_lock.locked()
    assert asyncio.run(nested()) is False

    class Plain:  # an engine that is not a BaseEngine
        config = parse_text(TEXT, Config)
        config_text = TEXT

        def snapshot(self):
            return {}
    plain = Plain()
    app2 = make_base_app(plain, manage_engine=False, features={"devices": False})
    assert app2.state.config_lock is plain.config_lock


def test_product_undo_entry_may_take_the_lock():
    eng = Engine(parse_text(TEXT, Config), config_text=TEXT)
    app = make_base_app(eng, manage_engine=False)

    async def restore():
        async with eng.config_lock:  # the undo route already holds it: reentrant, no deadlock
            return {"product": True}
    tok = app.state.undo.put(restore, "product entry")
    r = _gather(app, lambda c: c.post(f"/api/undo/{tok}"))[0]
    assert r.status_code == 200 and r.json()["product"] is True
