"""#17: pause / time_scale survive device add / delete / duplicate / config edit / undo and import undo."""
import pytest
import yaml
from starlette.testclient import TestClient

from sme_sim_common.config import parse_text
from sme_sim_common.web import make_base_app

from _sim_fixture import Config, Engine

NO_SIM = "devices:\n  - name: a\n    unit: 1\n  - name: b\n    unit: 2\n"
WITH_SIM = "simulation:\n  tick_seconds: 0.1\n" + NO_SIM
NEW = "devices:\n  - name: z\n    unit: 9\n"


def _client(text):
    eng = Engine(parse_text(text, Config), config_text=text)
    c = TestClient(make_base_app(eng, manage_engine=False, import_hooks={
        ".yaml": lambda e, files: (parse_text(NEW, Config), [], NEW)}))
    assert c.post("/api/simulation", json={"running": False, "time_scale": 5}).status_code == 200
    return eng, c


def _paused(eng):
    assert (eng.running, eng.time_scale) == (False, 5.0)
    assert (eng.config.simulation.running, eng.config.simulation.time_scale) == (False, 5.0)


@pytest.mark.parametrize("text", [NO_SIM, WITH_SIM], ids=["no-simulation-block", "simulation-block"])
def test_device_actions_keep_the_clock(text):
    eng, c = _client(text)
    _paused(eng)
    tok = c.delete("/api/devices/a").json()["undo"]
    _paused(eng)
    assert c.post(f"/api/undo/{tok}").json()["ok"]
    _paused(eng)
    assert c.post("/api/devices", json={"name": "c", "unit": 3}).status_code == 200
    _paused(eng)
    assert c.post("/api/devices/c/duplicate", json={}).status_code == 200
    _paused(eng)
    assert c.put("/api/devices/c/config", content="name: c\nunit: 4\n").status_code == 200
    _paused(eng)
    if text == WITH_SIM:
        assert eng.config.simulation.tick_seconds == 0.1  # the file's other simulation fields stay
    c.post("/api/simulation", json={"running": True, "time_scale": 2})
    assert c.delete("/api/devices/b").status_code == 200
    assert (eng.running, eng.time_scale) == (True, 2.0)


@pytest.mark.parametrize("text", [NO_SIM, WITH_SIM], ids=["no-simulation-block", "simulation-block"])
def test_import_undo_keeps_the_clock(text):
    eng, c = _client(text)
    tok = c.post("/api/config/import", files={"file": ("n.yaml", NEW.encode())}).json()["undo"]
    c.post("/api/simulation", json={"running": False, "time_scale": 5})
    assert c.post(f"/api/undo/{tok}").json()["ok"]
    _paused(eng)
    assert eng.config_text == text  # the restored text itself is untouched


def _sim_block(text):
    return (yaml.safe_load(text) or {}).get("simulation")


@pytest.mark.parametrize("text", [NO_SIM, WITH_SIM], ids=["no-simulation-block", "simulation-block"])
def test_clock_never_leaks_into_the_text(text, tmp_path):
    # #30: run / pause and time_scale are run-time values; device edits, duplicate, import, undo and save keep the
    # file's simulation block as it was, while the clock itself stays paused (#17)
    eng, c = _client(text)
    f = tmp_path / "site.yaml"
    f.write_text(text, encoding="utf-8")
    eng.config_path = f
    want = _sim_block(text)
    steps = [lambda: c.post("/api/devices", json={"name": "c", "unit": 3}),
             lambda: c.put("/api/devices/c/config", content="name: c\nunit: 4\n"),
             lambda: c.post("/api/devices/c/duplicate", json={}),
             lambda: c.delete("/api/devices/a")]
    for step in steps:
        r = step()
        assert r.status_code == 200
        _paused(eng)
        assert _sim_block(eng.config_text) == want
        assert "running" not in eng.config_text and "time_scale" not in eng.config_text
    assert c.post(f"/api/undo/{r.json()['undo']}").json()["ok"]
    _paused(eng)
    assert _sim_block(eng.config_text) == want
    tok = c.post("/api/config/import", files={"file": ("n.yaml", NEW.encode())}).json()["undo"]
    c.post("/api/simulation", json={"running": False, "time_scale": 5})  # the imported text set its own clock
    assert c.post(f"/api/undo/{tok}").json()["ok"]
    _paused(eng)
    assert _sim_block(eng.config_text) == want
    assert c.post("/api/devices", json={"name": "d", "unit": 5}).status_code == 200
    assert c.post("/api/config/save").status_code == 200
    saved = f.read_text(encoding="utf-8")
    assert _sim_block(saved) == want
    assert "running" not in saved and "time_scale" not in saved
    _paused(eng)


def test_clock_written_by_the_user_is_kept_as_written():
    # #30: a running / time_scale the file sets stays as written, not replaced by the run-time value
    text = "simulation:\n  running: true\n  time_scale: 2\n" + NO_SIM
    eng, c = _client(text)
    assert c.post("/api/devices", json={"name": "c", "unit": 3}).status_code == 200
    _paused(eng)
    assert _sim_block(eng.config_text) == {"running": True, "time_scale": 2}


def _keys(eng):
    return set(eng.__dict__.get("_clock_keys") or ())


def test_clock_record_is_reset_by_a_user_text(tmp_path):
    # #30: PUT /api/config, an import with text and an undo restoring a text replace the clock record: the
    # text's clock is the file's
    eng, c = _client(NO_SIM)
    assert _keys(eng) == {"running", "time_scale"}
    assert c.put("/api/config", content="simulation:\n  running: false\n" + NO_SIM).status_code == 200
    assert _keys(eng) == set() and eng.running is False
    assert c.post("/api/devices", json={"name": "c", "unit": 3}).status_code == 200
    assert _sim_block(eng.config_text) == {"running": False}  # the user's own value stays written
    c.post("/api/simulation", json={"time_scale": 5})
    assert _keys(eng) == {"running", "time_scale"}
    tok = c.post("/api/config/import", files={"file": ("n.yaml", NEW.encode())}).json()["undo"]
    assert _keys(eng) == set()
    c.post("/api/simulation", json={"running": True, "time_scale": 3})
    assert c.post(f"/api/undo/{tok}").json()["ok"]
    assert (eng.running, eng.time_scale) == (True, 3.0)  # #17: kept over the undo
    assert c.post("/api/devices", json={"name": "d", "unit": 4}).status_code == 200
    assert _sim_block(eng.config_text) == {"running": False}  # the restored text's value, not the run-time one


def test_clock_set_through_the_config_is_written():
    # #30: a deliberate structured change of simulation.running / time_scale is written and ends the record
    eng, c = _client(WITH_SIM)
    eng.config.simulation.running = True
    eng.config.simulation.time_scale = 2.0
    eng.config_changed()
    assert _sim_block(eng.config_text) == {"tick_seconds": 0.1, "running": True, "time_scale": 2.0}
    assert _keys(eng) == set()


def test_clock_set_by_an_import_without_text_is_written():
    # #30: an import whose config sets its own clock (re-rendered, no text) writes it
    imported = "simulation:\n  running: true\n  time_scale: 2\n" + NEW
    eng = Engine(parse_text(NO_SIM, Config), config_text=NO_SIM)
    c = TestClient(make_base_app(eng, manage_engine=False, import_hooks={
        ".yaml": lambda e, files: (parse_text(imported, Config), [])}))
    c.post("/api/simulation", json={"running": False, "time_scale": 5})
    assert c.post("/api/config/import", files={"file": ("n.yaml", b"x")}).status_code == 200
    assert _sim_block(eng.config_text) == {"running": True, "time_scale": 2}
    assert (eng.running, eng.time_scale) == (True, 2.0) and _keys(eng) == set()

class _PlainEngine:
    """An engine without render_config_text / the clock record: web.py re-renders with merge_yaml_text."""

    def __init__(self, inner):
        object.__setattr__(self, "_inner", inner)

    def __getattr__(self, name):
        if name in ("render_config_text", "_clock_keys"):
            raise AttributeError(name)
        return getattr(self._inner, name)

    def __setattr__(self, name, value):
        setattr(self._inner, name, value)


@pytest.mark.parametrize("text", [NO_SIM, WITH_SIM], ids=["no-simulation-block", "simulation-block"])
def test_clock_never_leaks_through_the_merge_fallback(text):
    # #30: engines without render_config_text get the same protection from regen_text's merge_yaml_text path
    inner = Engine(parse_text(text, Config), config_text=text)
    eng = _PlainEngine(inner)
    c = TestClient(make_base_app(eng, manage_engine=False))
    assert c.post("/api/simulation", json={"running": False, "time_scale": 5}).status_code == 200
    want = _sim_block(text)
    assert c.post("/api/devices", json={"name": "c", "unit": 3}).status_code == 200
    assert c.post("/api/devices/c/duplicate", json={}).status_code == 200
    tok = c.delete("/api/devices/a").json()["undo"]
    assert c.post(f"/api/undo/{tok}").json()["ok"]
    _paused(inner)
    assert _sim_block(inner.config_text) == want
    inner.config.simulation.time_scale = 2.0  # a deliberate change differing from the run-time value is written
    assert c.post("/api/devices", json={"name": "d", "unit": 4}).status_code == 200
    assert _sim_block(inner.config_text) == {**(want or {}), "time_scale": 2.0}

@pytest.mark.parametrize("plain", [False, True], ids=["base-engine", "merge-fallback"])
def test_import_clock_equal_to_the_run_time_value_is_written(plain):
    # #30 residual: an import without text setting exactly the current run-time clock is deliberate: written
    imported = yaml.safe_dump({"simulation": {"running": False, "time_scale": 5}, "devices": [{"name": "z"}]})
    if plain:
        eng = _PlainEngine(Engine(parse_text(NO_SIM, Config), config_text=NO_SIM))
    else:
        eng = Engine(parse_text(NO_SIM, Config), config_text=NO_SIM)
    c = TestClient(make_base_app(eng, manage_engine=False, import_hooks={
        ".yaml": lambda e, files: (parse_text(imported, Config), [])}))
    assert c.post("/api/simulation", json={"running": False, "time_scale": 5}).status_code == 200
    assert c.post("/api/config/import", files={"file": ("n.yaml", b"x")}).status_code == 200
    assert _sim_block(eng.config_text) == {"running": False, "time_scale": 5}
    if not plain:
        assert _keys(eng) == set()
        assert c.post("/api/devices", json={"name": "y"}).status_code == 200  # a later edit keeps them
        assert _sim_block(eng.config_text) == {"running": False, "time_scale": 5}


class _ProductClockEngine(Engine):
    """A product deciding itself which clock keys it changed on purpose (#30 product interface)."""

    product_keys = set()

    def clock_keys_to_write(self, old_config, new_config):
        return set(self.product_keys) | super().clock_keys_to_write(old_config, new_config)


@pytest.mark.parametrize("override", [False, True], ids=["default", "override"])
def test_product_clock_keys_to_write(override):
    # #30: a product setting simulation.running in place to the run-time value: written only when its
    # clock_keys_to_write names the key; the default keeps it as the run-time mirror (text unchanged)
    eng = _ProductClockEngine(parse_text(WITH_SIM, Config), config_text=WITH_SIM)
    c = TestClient(make_base_app(eng, manage_engine=False))
    assert c.post("/api/simulation", json={"running": False, "time_scale": 5}).status_code == 200
    eng.product_keys = {"running"} if override else set()
    eng.config.simulation.running = False
    eng.config_changed()
    want = {"tick_seconds": 0.1, "running": False} if override else {"tick_seconds": 0.1}
    assert _sim_block(eng.config_text) == want
    assert _keys(eng) == ({"time_scale"} if override else {"running", "time_scale"})
    # a later device edit keeps what was decided
    assert c.post("/api/devices", json={"name": "c", "unit": 3}).status_code == 200
    assert _sim_block(eng.config_text) == want


def test_product_clock_keys_for_a_reload_without_text_and_the_merge_fallback():
    # #30: an import-like reload whose simulation block was rebuilt without fields set: the override gets
    # (running config, new config) and its keys are written, also through web.py's merge fallback
    seen = []

    class Eng(_ProductClockEngine):
        def clock_keys_to_write(self, old_config, new_config):
            seen.append((old_config is self.config, new_config is not self.config))
            return {"time_scale"}

    eng = Eng(parse_text(NO_SIM, Config), config_text=NO_SIM)
    eng.set_running(False, 5)
    new = parse_text(NEW, Config)
    new.simulation = type(eng.config.simulation).model_construct(running=False, time_scale=5.0)
    import asyncio
    asyncio.run(eng.reload(new))
    assert seen and seen[-1] == (True, True)
    assert _sim_block(eng.config_text) == {"time_scale": 5.0} and _keys(eng) == {"running"}
    plain = _PlainEngine(Eng(parse_text(NO_SIM, Config), config_text=NO_SIM))
    c = TestClient(make_base_app(plain, manage_engine=False))
    assert c.post("/api/simulation", json={"running": False, "time_scale": 5}).status_code == 200
    assert c.post("/api/devices", json={"name": "c", "unit": 3}).status_code == 200
    assert _sim_block(plain._inner.config_text) == {"time_scale": 5.0}