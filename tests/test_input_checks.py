"""HTTP input checks (#38)."""
import io

import pytest
from starlette.testclient import TestClient

from sme_sim_common.config import parse_text
from sme_sim_common.web import make_base_app

from _sim_fixture import Config, Engine

TEXT = "devices:\n  - name: a\n    unit: 1\n  - name: b\n    unit: 2\n"


def _client(**kw):
    eng = Engine(parse_text(TEXT, Config), config_text=TEXT)
    return eng, TestClient(make_base_app(eng, manage_engine=False, **kw))


@pytest.mark.parametrize("url", ["/api/config", "/api/devices/a/config"])
def test_non_utf8_body_is_400(url):
    eng, c = _client()
    r = c.put(url, content=b"# ok\n# caf\xe9\n")
    assert r.status_code == 400 and "UTF-8" in r.json()["error"] and "line 2" in r.json()["error"]
    assert eng.config_text == TEXT


@pytest.mark.parametrize("running", ["false", "true", 0, 1, "yes", [], {}])
def test_running_must_be_a_json_bool(running):
    eng, c = _client()
    r = c.post("/api/simulation", json={"running": running})
    assert r.status_code == 400 and "running" in r.json()["error"]
    assert eng.running is True


@pytest.mark.parametrize("ts", [True, False, "5", [2]])
def test_time_scale_must_be_a_number(ts):
    eng, c = _client()
    assert c.post("/api/simulation", json={"time_scale": ts}).status_code == 400
    assert eng.time_scale == 1.0


def test_running_bool_and_null_still_work():
    eng, c = _client()
    assert c.post("/api/simulation", json={"running": False, "time_scale": 2}).json()["running"] is False
    assert c.post("/api/simulation", json={"running": None, "time_scale": 2.5}).json() == {
        "running": False, "time_scale": 2.5}


@pytest.mark.parametrize("body", ["", "   \n", "# nothing\n", "# a\n\n# b\n", "~\n"])
def test_put_config_without_data_is_refused(body):
    eng, c = _client()
    dirty = eng.is_dirty()
    r = c.put("/api/config", content=body.encode())
    assert r.status_code == 400 and "empty" in r.json()["error"]
    assert eng.config_text == TEXT and len(eng.config.devices) == 2 and eng.is_dirty() == dirty


@pytest.mark.parametrize("name", ["x.txt", "x", "x.xls", "x.yaml.bak"])
def test_unknown_import_extension_is_refused(name):
    eng, c = _client(import_hooks={".yaml": lambda e, files: (parse_text(TEXT, Config), [], TEXT)})
    r = c.post("/api/config/import", files={"file": (name, io.BytesIO(b"x"), "application/octet-stream")})
    err = r.json()["error"]
    assert r.status_code == 400 and "unsupported file type" in err and ".yaml" in err and "zip" not in err


def test_xlsx_extension_still_goes_to_the_workbook_importer():
    from sme_sim_common.xlsx import Sheet, XlsxSchema
    schema = XlsxSchema([Sheet("Devices", [("name", "device name")])], build=lambda t, b, e, w: None)
    eng, c = _client(xlsx=schema)
    r = c.post("/api/config/import", files={"file": ("x.XLSX", io.BytesIO(b"x"), "application/octet-stream")})
    assert r.status_code == 400 and "not a readable .xlsx" in str(r.json())
    r = c.post("/api/config/import", files={"file": ("x.csv", io.BytesIO(b"x"), "text/csv")})
    assert "unsupported file type .csv" in r.json()["error"] and ".xlsx" in r.json()["error"]
