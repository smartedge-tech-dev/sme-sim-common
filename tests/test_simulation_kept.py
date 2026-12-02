"""#17: pause / time_scale survive device add / delete / duplicate / config edit / undo and import undo."""
import pytest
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
