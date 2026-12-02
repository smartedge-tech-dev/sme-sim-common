"""Error locations and messages (#39)."""
import io
import json

import pytest
from pydantic import model_validator
from starlette.testclient import TestClient

from sme_sim_common import cli
from sme_sim_common.config import ConfigTextError, DuplicateKeyError, load_file, load_yaml, parse_text
from sme_sim_common.config_errors import ConfigError, load_file_checked
from sme_sim_common.web import make_base_app

from _sim_fixture import Config, Engine

TEXT = "devices:\n  - name: a\n    unit: 1\n  - name: b\n    unit: 2\n"


class UConfig(Config):
    @model_validator(mode="after")
    def _units(self):
        seen = {}
        for d in self.devices:
            if d.unit in seen:
                raise ValueError(f"unit {d.unit} used by both '{seen[d.unit]}' and '{d.name}'")
            seen[d.unit] = d.name
        return self


def _locate(msg, data):
    devs = (data or {}).get("devices") or []
    for i, d in enumerate(devs):
        if isinstance(d, dict) and f"'{d.get('name')}'" in msg.split("both")[-1].split(" and ")[-1]:
            return ("devices", i, "unit")
        if isinstance(d, dict) and f"device {d.get('name')} " in msg:
            return ("devices", i)
    return None


HOOKS = {"locate": _locate, "hints": lambda err, loc, msg: "give each device its own unit" if "unit" in msg else None}


def _client(model=UConfig, **kw):
    eng = Engine(parse_text(TEXT, model), config_text=TEXT)
    return eng, TestClient(make_base_app(eng, manage_engine=False, config_model=model, config_errors=HOOKS, **kw))


def test_device_put_cross_item_error_is_located():
    eng, c = _client()
    r = c.put("/api/devices/a/config", content=b"name: a\n# comment\nunit: 2\n")
    body = r.json()
    assert r.status_code == 400 and body["errors"] and body["error_details"]
    d = body["error_details"][0]
    # the conflicting item is the other device: path given, no line of the edited text
    assert d["path"] == "devices[b].unit" and "line" not in d and "own unit" in d["message"]
    assert eng.config_text == TEXT


def test_device_put_reload_error_is_located_in_the_device_text():
    eng, c = _client()
    r = c.put("/api/devices/a/config", content=b"# my device\nname: boom\nunit: 1\n")
    body = r.json()
    assert r.status_code == 400 and body["error_details"][0]["path"] == "devices[boom]"
    assert body["error_details"][0]["line"] == 2 and body["error"].startswith("line 2: devices[boom]:")


def _boom_import(text):
    return {".yaml": lambda e, files: (parse_text(text, Config), [], text) if text else
            (parse_text("devices:\n  - name: boom\n", Config), [])}


def test_import_apply_failure_has_details_with_the_file_name_and_row():
    boom = "devices:\n  - name: x\n  - name: boom\n"
    seen = []
    eng, c = _client(model=Config, import_hooks=_boom_import(boom),
                     import_locate=lambda f, e: seen.append((f, e.path)) or (3, "name"))
    r = c.post("/api/config/import", files={"file": ("site.yaml", io.BytesIO(b"x"))})
    d = r.json()["error_details"]
    assert r.status_code == 400 and len(d) == 1
    assert d[0] == {"sheet": "site.yaml", "row": 3, "column": "name", "message": "device boom cannot be built",
                    "path": "devices[boom]", "line": 3}
    assert seen == [("site.yaml", "devices[boom]")]


def test_import_apply_failure_without_text_has_no_line():
    eng, c = _client(model=Config, import_hooks=_boom_import(None))
    d = c.post("/api/config/import", files={"file": ("s.yaml", io.BytesIO(b"x"))}).json()["error_details"]
    assert d[0]["sheet"] == "s.yaml" and d[0]["path"] == "devices[boom]" and "line" not in d[0]


DUP = "simulation:\n  running: true\ndevices: []\nsimulation:\n  running: false\n"


def test_duplicate_keys_are_errors_everywhere(tmp_path):
    with pytest.raises(DuplicateKeyError):
        load_yaml(DUP)
    f = tmp_path / "c.yaml"
    f.write_text(DUP, encoding="utf-8")
    with pytest.raises(DuplicateKeyError):
        load_file(f, Config)
    with pytest.raises(ConfigError, match=r"line 4: duplicate key 'simulation' \(first at line 1\)"):
        load_file_checked(f, Config)
    eng, c = _client(model=Config)
    r = c.put("/api/config", content=DUP.encode())
    assert r.status_code == 400 and "line 4" in r.json()["error"] and "'simulation'" in r.json()["error"]
    r = c.put("/api/devices/a/config", content=b"name: a\nunit: 1\nunit: 3\n")
    assert r.status_code == 400 and r.json()["error_details"][0]["line"] == 3
    assert eng.config_text == TEXT
    # merge keys may still override, nested duplicates are found too
    assert load_yaml("b: &x {k: 1}\nc:\n  <<: *x\n  k: 2\n") == {"b": {"k": 1}, "c": {"k": 2}}
    with pytest.raises(DuplicateKeyError):
        load_yaml("a:\n  k: 1\n  k: 2\n")


def test_duplicate_json_keys(tmp_path):
    f = tmp_path / "c.json"
    f.write_text('{"devices": [],\n "devices": []}', encoding="utf-8")
    with pytest.raises(ConfigError, match="line 2: duplicate key 'devices'"):
        load_file_checked(f, Config)


@pytest.mark.parametrize("body, kind", [("- a\n- b\n", "a list"), ("hello\n", "a string"), ("42\n", "a number")])
def test_top_level_must_be_a_mapping(body, kind, tmp_path, capsys):
    with pytest.raises(ConfigTextError):
        parse_text(body, Config)
    eng, c = _client(model=Config)
    err = c.put("/api/config", content=body.encode()).json()["error"]
    assert "mapping" in err and kind in err and "Config" not in err
    f = tmp_path / "c.yaml"
    f.write_text(body, encoding="utf-8")
    assert cli.run_validate([str(f)], prog="x", load=lambda p: load_file_checked(p, Config)) == 2
    out = capsys.readouterr().err
    assert "mapping" in out and kind in out and "Config" not in out


def test_validate_file_errors_are_readable(tmp_path, capsys):
    load = lambda p: load_file(p, Config)  # noqa: E731
    bad = tmp_path / "l1.yaml"
    bad.write_bytes(b"devices: []\na: \xe9\n")
    for path, want in ((tmp_path, "is a directory"), (tmp_path / "nope.yaml", "file not found"),
                       (bad, "l1.yaml:2: not UTF-8 text")):
        assert cli.run_validate([str(path)], prog="x", load=load) == 2
        out = capsys.readouterr().err
        assert want in out and "Errno" not in out and "codec" not in out


def test_valid_configs_are_unaffected():
    assert parse_text(TEXT, Config).devices[1].name == "b"
    assert parse_text("", Config).devices == []
    assert parse_text(json.dumps({"devices": [{"name": "a"}]}), Config, fmt="json").devices[0].name == "a"


class _LocatingEngine(Engine):
    def locate_import_error(self, filename, located_error):  # #39 product interface
        return (7, "unit") if located_error.path == "devices[boom]" else None


def test_import_apply_failure_uses_the_engine_locate_method_without_a_param():
    eng = _LocatingEngine(parse_text(TEXT, Config), config_text=TEXT)
    c = TestClient(make_base_app(eng, manage_engine=False, config_model=Config, config_errors=HOOKS,
                                 import_hooks=_boom_import("devices:\n  - name: boom\n")))
    d = c.post("/api/config/import", files={"file": ("s.yaml", io.BytesIO(b"x"))}).json()["error_details"]
    assert (d[0]["row"], d[0]["column"]) == (7, "unit")
    # the make_base_app parameter still wins over the method
    c = TestClient(make_base_app(eng, manage_engine=False, config_model=Config, config_errors=HOOKS,
                                 import_hooks=_boom_import("devices:\n  - name: boom\n"),
                                 import_locate=lambda f, e: (2, "name")))
    d = c.post("/api/config/import", files={"file": ("s.yaml", io.BytesIO(b"x"))}).json()["error_details"]
    assert (d[0]["row"], d[0]["column"]) == (2, "name")


# ---- #53: build errors raised by engine.reload on a whole-config PUT are located like parse errors

PUT_TEXT = ("devices:\n  - name: a\n    unit: 1\n  - name: b\n    unit: 2\n    points:\n      - name: p\n"
            "        value: 9\n")


class _NestedBuildErrorEngine(Engine):
    """Reload fails with a pydantic ValidationError whose ``loc`` points at a nested device field."""

    def _build(self, config):
        from pydantic import ValidationError
        for i, d in enumerate(config.devices):
            for j, p in enumerate(d.points):
                if p.value > 5:
                    raise ValidationError.from_exception_data("Config", [
                        {"type": "value_error", "loc": ("devices", i, "points", j, "value"), "input": p.value,
                         "ctx": {"error": ValueError(f"value {p.value} out of range")}}])
        return super()._build(config)


class _UnlocatableEngine(Engine):
    def _build(self, config):
        if len(config.devices) > 2:
            raise RuntimeError("controller bind failed")
        return super()._build(config)


def _put_client(engine_cls, **kw):
    eng = engine_cls(parse_text(TEXT, Config), config_text=TEXT)
    return eng, TestClient(make_base_app(eng, manage_engine=False, config_model=Config, **kw))


def test_config_put_reload_validation_error_has_path_and_line():
    eng, c = _put_client(_NestedBuildErrorEngine)
    r = c.put("/api/config", content=PUT_TEXT.encode())
    body = r.json()
    assert r.status_code == 400 and eng.config_text == TEXT
    assert body["error_details"] == [{"sheet": "config", "message": "value 9.0 out of range",
                                      "path": "devices[b].points[p].value", "line": 8}]
    assert body["error"] == body["detail"] and body["error"].startswith("line 8: devices[b].points[p].value:")
    assert body["errors"] == [body["error"]]


def test_config_put_reload_error_located_by_the_locate_hook():
    eng, c = _put_client(Engine, config_errors=HOOKS)
    text = "devices:\n  - name: a\n  # the new one\n  - name: boom\n    unit: 3\n"
    d = c.put("/api/config", content=text.encode()).json()["error_details"]
    assert d == [{"sheet": "config", "message": "device boom cannot be built", "path": "devices[boom]", "line": 4}]
    assert eng.config_text == TEXT


def test_config_put_reload_error_in_a_masked_text_is_located_in_the_sent_text():
    eng, c = _put_client(Engine, config_errors=HOOKS)
    eng.yaml_mask = "***"
    text = "devices:\n  - name: a\n    description: '***'\n  - name: boom\n"
    d = c.put("/api/config", content=text.encode()).json()["error_details"]
    assert d[0]["path"] == "devices[boom]" and d[0]["line"] == 4


def test_config_put_reload_error_that_cannot_be_located_is_unchanged():
    eng, c = _put_client(_UnlocatableEngine, config_errors=HOOKS)
    r = c.put("/api/config", content=b"devices:\n  - name: a\n  - name: b\n  - name: c\n")
    body = r.json()
    assert r.status_code == 400 and body["error"] == body["detail"] == "controller bind failed"
    assert "error_details" not in body and "errors" not in body
    eng2, c2 = _put_client(Engine)  # no locate hook: a plain build error stays a plain 400 as before
    body = c2.put("/api/config", content=b"devices: [{name: boom}]").json()
    assert body["error"] == "device boom cannot be built" and "error_details" not in body

# ---- #55: the import's own context reaches the product's locator (sheet / row / column, no shared state)

def _hook_with_locate(text):
    """Import hook returning a per-import ``locate`` built from the uploaded bytes (the 4th item)."""
    def hook(engine, files):
        name, data = next(iter(files.items()))
        sheet = data.decode()  # each upload names its own sheet: a shared mapping would mix them up

        def locate(err):
            return {"sheet": sheet, "row": 4, "col": "type"} if err.path == "devices[boom]" else None
        return parse_text(text, Config), [], None, locate
    return {".xlsx": hook}


def test_import_hook_locate_gives_sheet_row_and_column():
    eng, c = _client(model=Config, import_hooks=_hook_with_locate("devices:\n  - name: boom\n"),
                     import_locate=lambda f, e: (99, "never"))  # the hook's own locate is asked first
    d = c.post("/api/config/import", files={"file": ("site.xlsx", io.BytesIO(b"Objects"))}).json()["error_details"]
    assert (d[0]["sheet"], d[0]["row"], d[0]["column"]) == ("Objects", 4, "type")
    assert d[0]["path"] == "devices[boom]" and "line" not in d[0]


def test_concurrent_imports_keep_their_own_locate():
    import asyncio

    import httpx

    eng, _ = _client(model=Config, import_hooks=_hook_with_locate("devices:\n  - name: boom\n"))
    app = make_base_app(eng, manage_engine=False, config_model=Config, config_errors=HOOKS,
                        import_hooks=_hook_with_locate("devices:\n  - name: boom\n"))

    async def run():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as ac:
            rs = await asyncio.gather(*[ac.post("/api/config/import", files={"file": (f"{n}.xlsx", n.encode())})
                                        for n in ("A", "B", "C", "D")])
        return [r.json()["error_details"][0]["sheet"] for r in rs]
    assert asyncio.run(run()) == ["A", "B", "C", "D"]


def test_locate_gets_the_upload_content_when_it_accepts_it():
    seen = {}

    def locate(filename, err, content=None):
        seen.update(content)
        return ("Points", 5, None)  # (sheet, row, column); None column is left out
    eng, c = _client(model=Config, import_hooks=_boom_import(None), import_locate=locate)
    d = c.post("/api/config/import", files={"file": ("s.yaml", io.BytesIO(b"raw-bytes"))}).json()["error_details"]
    assert seen == {"s.yaml": b"raw-bytes"}
    assert (d[0]["sheet"], d[0]["row"]) == ("Points", 5) and "column" not in d[0]


class _ContentEngine(Engine):
    def locate_import_error(self, filename, located_error, content=None):  # #55 product interface
        return {"row": len(content[filename])}


def test_engine_locate_method_gets_content():
    eng = _ContentEngine(parse_text(TEXT, Config), config_text=TEXT)
    c = TestClient(make_base_app(eng, manage_engine=False, config_model=Config, config_errors=HOOKS,
                                 import_hooks=_boom_import(None)))
    d = c.post("/api/config/import", files={"file": ("s.yaml", io.BytesIO(b"12345"))}).json()["error_details"]
    assert d[0]["sheet"] == "s.yaml" and d[0]["row"] == 5 and "column" not in d[0]


def test_a_failing_hook_locate_keeps_the_error():
    def hook(engine, files):
        return parse_text("devices:\n  - name: boom\n", Config), [], None, lambda e: 1 / 0
    eng, c = _client(model=Config, import_hooks={".yaml": hook})
    r = c.post("/api/config/import", files={"file": ("s.yaml", io.BytesIO(b"x"))})
    assert r.status_code == 400 and r.json()["error_details"][0]["sheet"] == "s.yaml"


# ---- #58: the product's locate hook can also give the message shown at the location (its own owner prefix out)

def test_locate_hook_can_rewrite_the_message():
    from sme_sim_common.config_errors import locate_errors

    data_text = "devices:\n  - name: D1\n    unit: 1\n"

    def locate(msg, data):
        owner, _, rest = msg.partition(": ")
        if owner == "D1/AV2":
            return {"loc": ("devices", 0), "message": rest}
        if owner == "D1/X":
            return {"loc": ("devices", 0)}  # no message: the original is kept
        return None
    e = locate_errors(ValueError("D1/AV2: bad value"), data_text, model=Config, locate=locate)[0]
    assert e.text() == "line 2: devices[D1]: bad value"
    e = locate_errors(ValueError("D1/X: other"), data_text, model=Config, locate=locate)[0]
    assert e.message == "D1/X: other" and e.path == "devices[D1]"
    # a plain loc keeps working, and the single-owner prefix is still dropped
    e = locate_errors(ValueError("D1: boom"), data_text, model=Config, locate=lambda m, d: ("devices", 0))[0]
    assert e.message == "boom"
