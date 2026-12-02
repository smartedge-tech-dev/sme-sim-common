"""Event log filter + CSV (1.4 E): event history in /api/state + /ws, Shell.logFilter / Shell.downloadCsv."""
import json
import os
import re
import shutil
import subprocess

import pytest
from starlette.testclient import TestClient

from sme_sim_common.config import parse_text
from sme_sim_common.web import STATIC_DIR, make_base_app
from sme_sim_common.xlsx import FORMULA_PREFIXES

from _sim_fixture import Config, Engine

TEXT = "devices:\n  - name: a\n    unit: 1\n"
JS = (STATIC_DIR / "shell" / "shell.js").read_text(encoding="utf-8")
CSS = (STATIC_DIR / "shell" / "shell.css").read_text(encoding="utf-8")


class NoEventsEngine(Engine):  # like OCPP: snapshot() overridden without events
    def snapshot(self):
        return {"custom": 1}


class OwnEventsEngine(Engine):
    def snapshot(self):
        return {"events": [{"seq": 99, "level": "info", "message": "mine"}]}


def _client(cls):
    eng = cls(parse_text(TEXT, Config), config_text=TEXT)
    eng.log_event("warning", "w1", kind="io")
    eng.log_event("info", "i1")
    return eng, TestClient(make_base_app(eng, manage_engine=False))


def test_state_and_ws_add_history_when_snapshot_has_none():
    eng, c = _client(NoEventsEngine)
    body = c.get("/api/state").json()
    assert body["custom"] == 1 and [e["message"] for e in body["events"]] == ["w1", "i1"]
    assert "events" not in eng.snapshot()  # the engine's own dict is not mutated
    with c.websocket_connect("/ws") as ws:
        first = ws.receive_json()
    assert first["type"] == "snapshot" and [e["message"] for e in first["data"]["events"]] == ["w1", "i1"]


def test_product_events_are_kept():
    _, c = _client(OwnEventsEngine)
    assert c.get("/api/state").json()["events"] == [{"seq": 99, "level": "info", "message": "mine"}]


def test_js_formula_prefixes_match_python():
    m = re.search(r"const FORMULA_PREFIXES = (\[.*?\]);", JS)
    assert m and tuple(json.loads(m.group(1))) == FORMULA_PREFIXES


def test_shell_contract():
    assert "downloadCsv, eventKind, logFilter," in JS and 'if (!feature("logFilter")) return null;' in JS
    assert JS.count('"shell.log.export"') == 4  # en / ja / zh + use
    assert not re.search(r"new WebSocket|global\.fetch\s*=|window\.fetch\s*=", JS)
    defined = set(re.findall(r"(--[\w-]+)\s*:", CSS))
    block = CSS[CSS.index("event log filter (Shell.logFilter)"):CSS.index("narrow screens */")]
    assert set(re.findall(r"var\((--[\w-]+)\)", block)) <= defined
    assert set(re.findall(r'class: "(sh-[\w-]+)', JS[JS.index("function logFilter"):])) >= {"sh-logf", "sh-logf-btn"}


@pytest.mark.skipif(not shutil.which("node"), reason="node not installed")
def test_csv_format_in_node():
    src = JS[JS.index("  const FORMULA_PREFIXES"):JS.index("  // File name time stamp")]
    script = ("const global = {}; const doc = null; const h = null;\n" + src +
              "\nprocess.stdout.write(JSON.stringify([downloadCsv('x', ['a', 'b'], "
              "[['=1+1', 'ok'], ['a,b', 'say \"hi\"'], [-5, '\\uff20x'], [null, 'l1\\nl2']]),"
              " eventKind({level: 'info'}), eventKind({kind: 'io', level: 'info'}), eventKind({})]));")
    out = json.loads(subprocess.run(["node", "-e", script], capture_output=True, text=True, check=True,
                                    encoding="utf-8").stdout)
    assert out[0] == ('﻿a,b\r\n\'=1+1,ok\r\n"a,b","say ""hi"""\r\n-5,\'＠x\r\n,"l1\nl2"\r\n')
    assert out[1:] == ["info", "io", ""]


@pytest.mark.skipif(not shutil.which("node"), reason="node not installed")
def test_export_stamp_is_local_time_in_node():
    src = JS[JS.index("  // File name time stamp"):JS.index("  function logFilter")]
    script = src + "\nprocess.stdout.write(stamp(new Date(Date.UTC(2026, 0, 2, 2, 43, 28))));"
    out = subprocess.run(["node", "-e", script], capture_output=True, text=True, check=True, encoding="utf-8",
                         env={**os.environ, "TZ": "Asia/Tokyo"}).stdout
    assert out == "20260102114328"  # 02:43:28 UTC is 11:43:28 in Tokyo
