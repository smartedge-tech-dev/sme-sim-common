"""Structured import errors (1.4 D): RowError / error_details next to the unchanged ``errors`` / ``warnings``."""
import io
import json
import shutil
import subprocess

import pytest
from pydantic import ValidationError
from starlette.testclient import TestClient

from sme_sim_common import xlsx as X
from sme_sim_common.config import parse_text
from sme_sim_common.web import STATIC_DIR, make_base_app

from _sim_fixture import YAML, Config, Engine
from test_xlsx import SCHEMA


@pytest.mark.parametrize("text, want", [
    ("Devices row 4, column 'unit': not an integer",
     {"sheet": "Devices", "row": 4, "column": "unit", "message": "not an integer"}),
    ('Device Points row 12, column "a\'b": bad', {"sheet": "Device Points", "row": 12, "column": "a'b", "message": "bad"}),
    ("Devices row 3: missing column(s) name", {"sheet": "Devices", "row": 3, "message": "missing column(s) name"}),
    ("line 7: unknown object type", {"sheet": "", "line": 7, "message": "unknown object type"}),
    ("sheet 'Devices' is missing", {"sheet": "", "message": "sheet 'Devices' is missing"}),
    ("workbook: duplicate name", {"sheet": "", "message": "workbook: duplicate name"}),
])
def test_parse_row_error(text, want):
    assert X.parse_row_error(text).to_dict() == want
    assert X.error_details([text]) == [want]


def test_pydantic_errors_keep_text_and_add_path():
    try:
        Config.model_validate({"devices": [{"name": "x", "unit": "nope"}]})
    except ValidationError as e:
        err = e
    lines = X.pydantic_errors(err, "Devices row 5", columns=["name", "unit"])
    assert all(type(x) is X.RowMessage and isinstance(x, str) for x in lines)
    d = X.error_details(lines)[0]
    assert d["sheet"] == "Devices" and d["row"] == 5 and d["path"].startswith("devices.0")
    assert lines[0].startswith("Devices row 5") and d["message"] in lines[0]
    plain = X.pydantic_errors(err, "workbook")[0]
    assert X.parse_row_error(plain).sheet == "workbook" and X.parse_row_error(plain).row is None


def _client(**kw):
    eng = Engine(parse_text(YAML, Config))
    return eng, TestClient(make_base_app(eng, manage_engine=False, **kw))


def test_xlsx_import_errors_keep_strings_and_add_details():
    eng, c = _client(xlsx=SCHEMA)
    with c:
        r = c.post("/api/config/import", files={"file": ("x.xlsx", io.BytesIO(b"junk"), "x")})
        body = r.json()
        assert r.status_code == 400 and all(isinstance(m, str) for m in body["errors"])
        assert [d["message"] for d in body["error_details"]] == body["errors"]
        assert body["detail"]["error_details"] == body["error_details"]


def test_hook_messages_and_yaml_failure():
    def warn_hook(engine, files):
        return parse_text(YAML, Config), ["Devices row 2, column 'unit': clamped"]

    def fail_hook(engine, files):
        return None, ["line 3: bad object", "free text"]

    def yaml_hook(engine, files):
        return parse_text(next(iter(files.values())).decode(), Config), []

    eng, c = _client(import_hooks={".csv": warn_hook, ".ede": fail_hook, ".yaml": yaml_hook})
    with c:
        r = c.post("/api/config/import", files={"file": ("a.csv", io.BytesIO(b"x"), "text/csv")})
        assert r.json()["warnings"] == ["Devices row 2, column 'unit': clamped"]
        assert r.json()["warning_details"] == [{"sheet": "Devices", "row": 2, "column": "unit", "message": "clamped"}]
        r = c.post("/api/config/import", files={"file": ("a.ede", io.BytesIO(b"x"), "text/plain")})
        assert r.json()["errors"] == ["line 3: bad object", "free text"]
        assert r.json()["error_details"] == [{"sheet": "", "line": 3, "message": "bad object"},
                                             {"sheet": "", "message": "free text"}]
        r = c.post("/api/config/import", files={"file": ("s.yaml", io.BytesIO(b"devices: [\n  x: : y"), "text/yaml")})
        body = r.json()
        assert r.status_code == 400 and isinstance(body["detail"], str) and len(body["errors"]) == 1
        assert body["error_details"][0]["sheet"] == "s.yaml" and body["error_details"][0]["line"] >= 1
        r = c.post("/api/config/import", files={"file": ("v.yaml", io.BytesIO(b"devices: [{name: a, unit: q}]"), "t")})
        d = r.json()["error_details"]
        assert r.status_code == 400 and d and d[0]["sheet"] == "v.yaml" and d[0]["path"].startswith("devices")


def test_shell_import_result_api():
    js = (STATIC_DIR / "shell" / "shell.js").read_text(encoding="utf-8")
    assert "importResult," in js and 'feature("importResult")' in js
    for lang_key in ("shell.import.title", "shell.import.copy", "shell.import.sheet", "shell.import.failed"):
        assert js.count(f'"{lang_key}":') == 3
    assert 'id: "sh-import-result"' in js
    assert "fetch = " not in js and "window.fetch" not in js  # never wraps / watches requests


@pytest.mark.skipif(not shutil.which("node"), reason="node not installed")
def test_copy_text_is_localized_in_node():
    js = (STATIC_DIR / "shell" / "shell.js").read_text(encoding="utf-8")
    src = js[js.index("  function importCopyLines"):js.index("  function importTable")]
    ja = {"shell.import.errors": "エラー（{n}）", "shell.import.sheet": "シート", "shell.import.row": "行",
          "shell.import.column": "列", "shell.import.message": "メッセージ"}
    script = ("const S = " + json.dumps(ja) + ";\nconst t = (k, v) => S[k].replace(/\\{(\\w+)\\}/g, (_, n) => v[n]);\n"
              + src + "\nprocess.stdout.write(JSON.stringify([importCopyLines('errors', ["
              "{text: \"CSV row 2, column 'table': bad\\tvalue\", sheet: 'CSV', row: 2, column: 'table', "
              "message: 'bad\\tvalue'}, {text: 'line 7: x', sheet: '', line: 7, message: 'x', path: 'a.b'}]), "
              "importCopyLines('warnings', [])]));")
    out = json.loads(subprocess.run(["node", "-e", script], capture_output=True, text=True, check=True,
                                    encoding="utf-8").stdout)
    assert out == [["", "エラー（2）", "シート\t行\t列\tメッセージ", "CSV\t2\ttable\tbad value", "\t7\t\ta.b: x"], []]
