"""#29: a .json config file stays JSON through structured edits, imports, undo and save."""
import datetime as dt
import json

import pytest
from starlette.testclient import TestClient

from sme_sim_common.config import load_file, parse_text, write_config_text
from sme_sim_common.web import make_base_app
from sme_sim_common.yaml_merge import merge_yaml_text

from _sim_fixture import Config, Engine

JSON_TEXT = ('{\n    "devices": [\n        {"unit": 1, "name": "a"},\n        {"unit": 2, "name": "b"}\n    ],\n'
             '    "simulation": {"tick_seconds": 0.1}\n}\n')
NEW_YAML = "devices:\n  - name: z\n    unit: 9\n"


def test_json_base_unchanged_data_returns_base():
    assert merge_yaml_text(JSON_TEXT, json.loads(JSON_TEXT)) == JSON_TEXT


def test_json_base_renders_json_in_its_style():
    new = {"simulation": {"tick_seconds": 0.1}, "devices": [{"name": "a", "unit": 1}, {"name": "c", "unit": 3}]}
    out = merge_yaml_text(JSON_TEXT, new)
    assert json.loads(out) == new
    assert out.endswith("}\n") and '\n    "devices": [' in out  # indent of the base
    assert list(json.loads(out)) == ["devices", "simulation"]  # key order of the base
    assert list(json.loads(out)["devices"][0]) == ["unit", "name"]


def test_json_base_compact_escapes_crlf_bom_and_dates():
    assert merge_yaml_text('{"a": 1}', {"a": 2, "b": "x"}) == '{"a": 2, "b": "x"}'
    assert merge_yaml_text('{"s": "\\u00e9"}', {"s": "è"}) == '{"s": "\\u00e8"}'  # escaping kept
    assert merge_yaml_text('{"s": "é"}', {"s": "è"}) == '{"s": "è"}'
    base = "﻿{\r\n  \"a\": 1\r\n}\r\n"
    assert merge_yaml_text(base, {"a": 2}) == "﻿{\r\n  \"a\": 2\r\n}\r\n"
    assert json.loads(merge_yaml_text('{"d": "2024-01-01"}', {"d": dt.date(2024, 1, 2)})) == {"d": "2024-01-02"}


def test_json_base_mask_keeps_the_secret():
    out = merge_yaml_text('{"pw": "secret", "a": 1}', {"pw": "****", "a": 2}, mask="****")
    assert json.loads(out) == {"pw": "secret", "a": 2}


def test_write_config_text_turns_yaml_into_json_for_a_json_file(tmp_path):
    f = tmp_path / "site.json"
    write_config_text(f, "# c\n" + NEW_YAML)
    assert load_file(f, Config).devices[0].name == "z"
    with pytest.raises(ValueError):
        write_config_text(f, "a: [unclosed\n")
    assert load_file(f, Config).devices[0].name == "z"  # untouched
    g = tmp_path / "site.yaml"
    write_config_text(g, NEW_YAML)
    assert g.read_text(encoding="utf-8") == NEW_YAML  # other suffixes as given


@pytest.fixture
def client(tmp_path):
    f = tmp_path / "site.json"
    f.write_text(JSON_TEXT, encoding="utf-8")
    eng = Engine(load_file(f, Config), config_text=JSON_TEXT, config_path=f)
    c = TestClient(make_base_app(eng, manage_engine=False, import_hooks={
        ".yaml": lambda e, files: (parse_text(NEW_YAML, Config), [], NEW_YAML)}))
    return c, eng, f


def _saved(c, f):
    assert c.post("/api/config/save").status_code == 200
    text = f.read_text(encoding="utf-8")
    json.loads(text)  # strict JSON
    return load_file(f, Config)


def test_structured_edits_and_save_keep_the_file_json(client):
    c, eng, f = client
    assert c.post("/api/devices", json={"name": "c", "unit": 3}).status_code == 200
    assert c.put("/api/devices/a/config", content="name: a\nunit: 7\n").status_code == 200
    tok = c.delete("/api/devices/b").json()["undo"]
    assert c.post(f"/api/undo/{tok}").json()["ok"]
    assert c.post("/api/devices/c/duplicate", json={}).status_code == 200
    cfg = _saved(c, f)
    assert [(d.name, d.unit) for d in cfg.devices] == [("a", 7), ("b", 2), ("c", 3), ("c_copy", 3)]
    assert cfg.simulation.tick_seconds == 0.1
    assert '\n    "devices": [' in f.read_text(encoding="utf-8")


def test_import_and_yaml_put_still_save_json(client):
    c, eng, f = client
    assert c.post("/api/config/import", files={"file": ("n.yaml", NEW_YAML.encode())}).status_code == 200
    assert [d.name for d in _saved(c, f).devices] == ["z"]
    assert c.put("/api/config", content="# yaml\n" + NEW_YAML.replace("9", "8")).status_code == 200
    assert [d.unit for d in _saved(c, f).devices] == [8]


def test_json_engine_without_text_renders_json(tmp_path):
    f = tmp_path / "site.json"
    f.write_text(JSON_TEXT, encoding="utf-8")
    eng = Engine(load_file(f, Config), config_path=f)  # product passing text=None for a .json file
    assert json.loads(eng.config_text)["devices"][0]["name"] == "a"


def test_yaml_put_into_a_json_config_is_json_at_once(client):
    # #29: the PUT text is converted when accepted, laid out like the current JSON text, not only on save
    c, eng, f = client
    assert c.put("/api/config", content="# yaml\n" + NEW_YAML).status_code == 200
    assert json.loads(eng.config_text)["devices"] == [{"name": "z", "unit": 9}]
    assert '\n    "devices": [' in eng.config_text  # indent of the current text
    back = "devices:\n  - {unit: 1, name: a}\n  - {unit: 2, name: b}\nsimulation: {tick_seconds: 0.1}\n"
    assert c.put("/api/config", content=JSON_TEXT).status_code == 200  # JSON is kept as written
    assert eng.config_text == JSON_TEXT
    assert c.put("/api/config", content=back).status_code == 200
    assert eng.config_text == JSON_TEXT and not eng.dirty  # same data: the JSON text itself


def test_yaml_import_into_a_json_config_is_json_at_once(client):
    c, eng, f = client
    assert c.post("/api/config/import", files={"file": ("n.yaml", NEW_YAML.encode())}).status_code == 200
    assert json.loads(eng.config_text)["devices"] == [{"name": "z", "unit": 9}]


def test_put_without_a_json_form_is_rejected(client):
    # #29: NaN has no JSON spelling: 400 with the reason, the running config is untouched
    c, eng, f = client
    r = c.put("/api/config", content="devices:\n  - name: a\n    points:\n      - {name: p, value: .nan}\n")
    assert r.status_code == 400
    assert "site.json is a JSON file" in r.text and "JSON" in r.text
    assert eng.config_text == JSON_TEXT
    with pytest.raises(ValueError, match="not a string"):
        write_config_text(f, "a:\n  1: x\n")

def test_engine_reload_with_yaml_text_for_a_json_file_keeps_json(client):
    # #29 residual: a product calling engine.reload(cfg, yaml_text) directly (not through the web layer)
    import asyncio
    _, eng, f = client
    asyncio.run(eng.reload(parse_text(NEW_YAML, Config), NEW_YAML))
    assert json.loads(eng.config_text) == {"devices": [{"name": "z", "unit": 9}]}
    assert eng.config_text.startswith("{") and eng.config.devices[0].name == "z"
    asyncio.run(eng.reload(parse_text(JSON_TEXT, Config), JSON_TEXT))
    assert eng.config_text == JSON_TEXT  # JSON kept as written
    with pytest.raises(ValueError):
        asyncio.run(eng.reload(parse_text(NEW_YAML, Config), "devices: []\nx: .nan\n"))
    assert eng.config_text == JSON_TEXT and eng.config.devices[0].name == "a"


def test_restored_json_item_keeps_the_donor_key_order():
    # #57: data in model field order; the item restored from the donor is written in its original key order
    import json as _json

    from sme_sim_common.yaml_merge import merge_yaml_text

    orig = _json.dumps({"devices": [{"name": "J1", "device_id": 1001, "description": "first"},
                                    {"name": "J2", "device_id": 1002, "description": "second"}]}, indent=2) + "\n"
    base = _json.dumps({"devices": [{"name": "J2", "device_id": 1002, "description": "second"},
                                    {"device_id": 1003, "name": "J3"}]}, indent=2) + "\n"
    data = _json.loads(base)
    data["devices"].insert(0, {"device_id": 1001, "name": "J1", "description": "first", "extra": 1})
    out = merge_yaml_text(base, data, {"devices": "device_id"}, donor=orig)
    assert [list(d) for d in _json.loads(out)["devices"]] == [
        ["name", "device_id", "description", "extra"], ["name", "device_id", "description"], ["device_id", "name"]]
    # without a donor the product order is used, as before
    out = merge_yaml_text(base, data, {"devices": "device_id"})
    assert list(_json.loads(out)["devices"][0]) == ["device_id", "name", "description", "extra"]
