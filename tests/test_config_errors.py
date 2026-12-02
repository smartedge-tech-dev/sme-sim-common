"""Located config text errors (#23): paths, YAML / JSON lines, hints, product hooks, web and CLI output."""

from __future__ import annotations

import json
from typing import List, Literal, Optional

import pytest
import yaml
from pydantic import Field, ValidationError, model_validator
from starlette.testclient import TestClient

from sme_sim_common import cli
from sme_sim_common.config import StrictModel, parse_text
from sme_sim_common.config_errors import (BOOL_HINT, ConfigError, LocatedError, config_put_error, format_errors,
                                          load_file_checked, locate_errors)
from sme_sim_common.web import make_base_app
from sme_sim_common.xlsx import RowError, parse_row_error, pydantic_errors

from _sim_fixture import YAML, Config, Engine


class Pt(StrictModel):
    name: str
    datatype: str = "uint16"
    mode: Literal["ON", "OFF"] = "OFF"


class Dev(StrictModel):
    name: str
    unit_id: int = Field(1, alias="unit")
    points: List[Pt] = []


class Lis(StrictModel):
    id: str
    port: int = 502


class Cfg(StrictModel):
    listeners: List[Lis] = []
    devices: List[Dev] = []
    title: Optional[str] = None

    @model_validator(mode="after")
    def _overlap(self):
        if any(d.name == "clash" for d in self.devices):
            raise ValueError("device 'clash' overlaps another device")
        return self


TEXT = """\
listeners:
  - id: tcp1
    port: 502
devices:
  - name: PCS-1
    points:
      - name: p_setpoint
        datatype: nope
        mode: ON
      - name: q
        datatyp: int16
  - unit: 3
    name: 7
"""


def _errors(text, **kw):
    with pytest.raises(ValidationError) as ei:
        parse_text(text, Cfg)
    return ei.value, locate_errors(ei.value, text, model=Cfg, **kw)


def test_paths_lines_and_hints():
    _, errs = _errors(TEXT)
    by = {e.path: e for e in errs}
    mode = by["devices[PCS-1].points[p_setpoint].mode"]
    assert mode.line == 9 and mode.loc_path == "devices.0.points.0.mode" and mode.hint == BOOL_HINT
    extra = by["devices[PCS-1].points[q].datatyp"]
    assert extra.line == 11 and extra.hint == "did you mean 'datatype:'?"
    name = by["devices[7].name"]  # list item named by its (int) name
    assert name.line == 13 and name.hint is None
    assert extra.text() == "line 11: devices[PCS-1].points[q].datatyp: Extra inputs are not permitted " \
                           "(hint: did you mean 'datatype:'?)"
    assert extra.text("site.yaml").startswith("site.yaml:11: devices[PCS-1].points[q].datatyp: ")


def test_item_named_by_id_and_alias_did_you_mean():
    _, errs = _errors("listeners:\n  - id: tcp1\n    prot: 1\ndevices:\n  - name: a\n    unitt: 2\n")
    assert [(e.path, e.line, e.hint) for e in errs] == [
        ("listeners[tcp1].prot", 3, "did you mean 'port:'?"),
        ("devices[a].unitt", 6, "did you mean 'unit:'?")]


def test_json_text_lines_and_json_syntax_error():
    text = json.dumps({"devices": [{"name": "a", "bogus": 1}]}, indent=2)
    _, errs = _errors(text)
    assert errs[0].path == "devices[a].bogus" and errs[0].line == 5
    with pytest.raises(json.JSONDecodeError) as ei:
        json.loads('{\n  "a": 1,\n  "b" 2\n}')  # missing ':' (same position on every Python; a trailing comma is not)
    (e,) = locate_errors(ei.value)
    assert e.line == ei.value.lineno == 3 and e.message.startswith("JSON syntax error")


def test_yaml_syntax_error_line_and_column():
    text = "devices:\n  - name: a\n  bad: [1, 2\n"
    with pytest.raises(yaml.YAMLError) as ei:
        parse_text(text, Cfg)
    (e,) = locate_errors(ei.value, text)
    assert e.message.startswith("YAML syntax error") and e.line and e.column and e.hint
    assert e.text("c.yaml").startswith(f"c.yaml:{e.line}:{e.column}: YAML syntax error")


def test_model_level_error_located_by_hook_and_unlocated_without():
    text = "devices:\n  - name: a\n  - name: clash\n"
    exc, errs = _errors(text)
    assert [(e.path, e.line) for e in errs] == [("", None)]
    assert errs[0].text() == "device 'clash' overlaps another device"

    def locate(msg, data):
        name = msg.split("'")[1]
        return ("devices", next(i for i, d in enumerate(data["devices"]) if d["name"] == name))

    def hints(err, loc, msg):
        return "move it" if "overlaps" in msg else None

    errs = locate_errors(exc, text, locate=locate, hints=hints,
                         extra=lambda data: ["device 'clash' overlaps another device", "device 'a' is lonely"])
    assert [(e.path, e.line, e.hint) for e in errs] == [("devices[a]", 2, None),
                                                       ("devices[clash]", 3, "move it")]  # by line (#39)


def test_config_error_and_format_errors(tmp_path):
    exc, errs = _errors(TEXT)
    ce = ConfigError(errs)
    assert str(ce) == "\n".join(e.text() for e in errs) and not str(ce).startswith("x.yaml")
    assert ce.text("x.yaml").splitlines()[0].startswith("x.yaml:")
    assert format_errors(exc, TEXT, "x.yaml", model=Cfg) == ce.text("x.yaml").splitlines()
    f = tmp_path / "c.yaml"
    f.write_text(TEXT, encoding="utf-8")
    with pytest.raises(ConfigError) as ei:
        load_file_checked(f, Cfg)
    assert any(e.hint == "did you mean 'datatype:'?" for e in ei.value.errors)


def test_row_error_shape_and_single_text_rendering():
    e = LocatedError("Extra inputs are not permitted", path="devices[a].x", loc_path="devices.0.x", line=4,
                     hint="did you mean 'y:'?")
    assert e.to_row_error().to_dict() == {"sheet": "config", "path": "devices[a].x", "line": 4,
                                          "message": "Extra inputs are not permitted (hint: did you mean 'y:'?)"}
    assert parse_row_error(e.text()) == RowError(line=4, message="devices[a].x: Extra inputs are not permitted "
                                                                 "(hint: did you mean 'y:'?)")
    assert RowError(sheet="Devices", row=3, column="unit", message="m", path="unit").text() == \
        "Devices row 3, column 'unit': unit: m"
    assert RowError(sheet="site.yaml", line=7, message="m").text() == "site.yaml:7: m"


def test_excel_pydantic_errors_text_unchanged_plus_hints():
    with pytest.raises(ValidationError) as ei:
        Pt.model_validate({"name": "a", "datatyp": "x"})
    (plain,) = pydantic_errors(ei.value, "Points row 3", ["name", "datatype", "extra"])
    assert plain == "Points row 3, column 'extra': datatyp: Extra inputs are not permitted"  # option A
    (hinted,) = pydantic_errors(ei.value, "Points row 3", ["name", "datatype", "extra"], model=Pt)
    assert hinted == plain + " (hint: did you mean 'datatype:'?)"
    assert hinted.detail.row == 3 and hinted.detail.path == "datatyp"
    with pytest.raises(ValidationError) as ei:
        Pt.model_validate({"name": "a", "mode": False})
    assert pydantic_errors(ei.value, "Points row 4")[0].endswith(f"(hint: {BOOL_HINT})")


def test_config_put_error_http_shape():
    exc, _ = _errors(TEXT)
    http = config_put_error(exc, TEXT, model=Cfg)
    assert isinstance(http.detail, str) and http.detail.split("; ")[0].startswith("line ")
    assert [str(m) for m in http.import_errors] == http.detail.split("; ")


@pytest.fixture
def client(tmp_path):
    engine = Engine(parse_text(YAML, Config), config_text=YAML, config_path=tmp_path / "site.yaml")

    def locate(msg, data):
        return ("devices", 0) if msg.startswith("duplicate") else None

    app = make_base_app(engine, title="T", config_errors={"locate": locate,
                                                          "hints": lambda e, l, m: "rename one" if not l else None})
    with TestClient(app) as c:
        yield c


def test_web_put_config_located_errors(client):
    text = "devices:\n  - name: a\n    point: []\n"
    r = client.put("/api/config", content=text)
    body = r.json()
    assert r.status_code == 400 and isinstance(body["detail"], str) and body["detail"] == body["error"]
    assert body["errors"] == ["line 3: devices[a].point: Extra inputs are not permitted "
                              "(hint: did you mean 'points:'?)"]
    assert body["error_details"] == [{"sheet": "config", "message": "Extra inputs are not permitted "
                                      "(hint: did you mean 'points:'?)", "path": "devices[a].point", "line": 3}]
    r = client.put("/api/config", content="devices:\n  - name: a\n  x: [\n")
    assert r.status_code == 400 and r.json()["error_details"][0]["line"] == 3
    assert "YAML syntax error" in r.json()["error"]


def test_web_put_config_model_level_error_uses_product_hooks(client):
    r = client.put("/api/config", content="devices:\n  - name: a\n  - name: a\n")
    (d,) = r.json()["error_details"]
    assert d["message"].startswith("duplicate device name")  # the fixture's model validator: no loc
    assert d["path"] == "devices[a]" and d["line"] == 2 and d["message"].endswith("(hint: rename one)")


def test_web_put_device_config_located_errors(client):
    r = client.put("/api/devices/pcs1/config", content="name: pcs1\nunits: 3\n")
    body = r.json()
    assert r.status_code == 400 and isinstance(body["detail"], str)
    assert body["error_details"] == [{"sheet": "config", "message": "Extra inputs are not permitted "
                                      "(hint: did you mean 'unit:'?)", "path": "units", "line": 2}]


def test_cli_validate_located_lines(tmp_path, capsys):
    f = tmp_path / "c.yaml"
    f.write_text(TEXT, encoding="utf-8")
    assert cli.run_validate([str(f)], prog="x", load=lambda p: parse_text(p.read_text(encoding="utf-8"), Cfg),
                            config_model=Cfg) == 2
    err = capsys.readouterr().err.splitlines()
    assert err[0] == f"{f}: invalid, 3 error(s)"
    assert f"{f}:11: devices[PCS-1].points[q].datatyp: Extra inputs are not permitted " \
           "(hint: did you mean 'datatype:'?)" in err
    assert cli.run_validate([str(f)], prog="x", load=lambda p: load_file_checked(p, Cfg)) == 2
    assert f"{f}:9: devices[PCS-1].points[p_setpoint].mode" in capsys.readouterr().err
    f.write_text("a: [\n", encoding="utf-8")
    assert cli.run_validate([str(f)], prog="x", load=lambda p: load_file_checked(p, Cfg)) == 2
    assert f"{f}:2:" in capsys.readouterr().err


# ---- #39: errors sorted by line, repeated owner prefix dropped

class TDev(StrictModel):
    name: str
    template: Optional[str] = None
    n: int = 0

    @model_validator(mode="after")
    def _tpl(self):
        if self.template:
            raise ValueError(f"{self.name}: unknown template {self.template!r}")
        return self


class TCfg(StrictModel):
    devices: List[TDev] = []


TTEXT = "devices:\n  - name: aa\n    n: x\n  - name: zz\n    template: nope\n  - name: bb\n    n: y\n"


def _hooks():
    # appended after the pydantic errors, but located on line 2 (device aa); one more without any line
    return {"locate": lambda m, d: ("devices", 0) if m.startswith("aa:") else None,
            "extra": lambda d: ["aa: late problem", "no place for this"]}


def test_locate_errors_sorted_by_line_no_line_last():
    with pytest.raises(ValidationError) as ei:
        parse_text(TTEXT, TCfg)
    errs = locate_errors(ei.value, TTEXT, model=TCfg, **_hooks())
    assert [e.line for e in errs] == [2, 3, 4, 7, None]
    assert errs[0].message == "late problem"  # the extra error located on line 2 moved up
    assert errs[-1].message == "no place for this"


def test_owner_prefix_dropped_only_when_duplicate():
    with pytest.raises(ValidationError) as ei:
        parse_text(TTEXT, TCfg)
    errs = locate_errors(ei.value, TTEXT, model=TCfg)
    tpl = next(e for e in errs if "template" in e.message)
    assert tpl.path == "devices[zz]" and tpl.message == "unknown template 'nope'"
    assert tpl.text() == "line 4: devices[zz]: unknown template 'nope'"
    assert LocatedError("other: boom", path="devices[zz]").message == "other: boom"
    assert LocatedError("zz: boom", path="devices[zz].n").message == "zz: boom"
    assert LocatedError("zz: ", path="devices[zz]").message == "zz: "
    assert LocatedError("zzz: boom", path="devices[zz]").message == "zzz: boom"


def test_config_error_sorts_its_errors():
    e = ConfigError([LocatedError("c"), LocatedError("b", line=9), LocatedError("a", line=2),
                     LocatedError("d", line=9)])
    assert [x.message for x in e.errors] == ["a", "b", "d", "c"]


def test_web_put_config_sorted_and_owner_once(tmp_path):
    engine = Engine(parse_text(YAML, Config), config_text=YAML, config_path=tmp_path / "site.yaml")
    app = make_base_app(engine, title="T", config_model=TCfg, config_errors=_hooks())
    with TestClient(app) as c:
        body = c.put("/api/config", content=TTEXT).json()
    assert body["errors"][0].startswith("line 2: ") and body["errors"][-1] == "no place for this"
    assert [d.get("line") for d in body["error_details"]] == [2, 3, 4, 7, None]
    assert "devices[zz]: unknown template 'nope'" in body["error"] and "zz: unknown" not in body["error"]


def test_cli_validate_sorted_and_owner_once(tmp_path, capsys):
    f = tmp_path / "c.yaml"
    f.write_text(TTEXT, encoding="utf-8")
    assert cli.run_validate([str(f)], prog="x", load=lambda p: parse_text(p.read_text(encoding="utf-8"), TCfg),
                            config_model=TCfg, config_errors=_hooks()) == 2
    err = capsys.readouterr().err.splitlines()
    body = [x[len(str(f)) + 1:] for x in err if x.startswith(str(f) + ":")]
    assert [x.split(":")[0] for x in body[-5:-1]] == ["2", "3", "4", "7"] and body[-1].endswith("no place for this")
    assert f"{f}:4: devices[zz]: unknown template 'nope'" in err
