"""Undo of device deletes and imports (1.4 C): UndoStore, POST /api/undo/{token}, shell undo bar."""
import re
from typing import List

from pydantic import model_validator
from starlette.testclient import TestClient

from sme_sim_common.config import StrictModel, parse_text
from sme_sim_common.undo import UndoStore
from sme_sim_common.web import STATIC_DIR, make_base_app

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
NEW = "devices:\n  - name: z\n    unit: 9\n"
SENSITIVE = re.compile(r"password|secret|key|token", re.I)


def _client(**kw):
    eng = Engine(parse_text(TEXT, Config), config_text=TEXT)
    return eng, TestClient(make_base_app(eng, manage_engine=False, **kw))


def _names(eng):
    return [d.name for d in eng.config.devices]


def test_store_ttl_max_and_single_use():
    now = [0.0]
    s = UndoStore(ttl=120, max_entries=20, clock=lambda: now[0])
    toks = [s.put(lambda: None) for _ in range(25)]
    assert len(s) == 20 and toks[0] not in s and toks[-1] in s
    assert s.take(toks[-1]) is not None and s.take(toks[-1]) is None
    now[0] = 121
    assert s.take(toks[-2]) is None and len(s) == 0


def test_delete_undo_restores_position_and_reports_runtime():
    eng, c = _client()
    r = c.delete("/api/devices/b")
    body = r.json()
    assert r.status_code == 200 and set(body) == {"ok", "undo"} and _names(eng) == ["a", "c"]
    assert not any(SENSITIVE.search(k) for k in body)  # OCPP masks fields named like secrets
    u = c.post(f"/api/undo/{body['undo']}")
    assert u.json() == {"ok": True, "runtime_restored": False}
    assert _names(eng) == ["a", "b", "c"]
    assert c.post(f"/api/undo/{body['undo']}").status_code == 404  # single use
    assert c.post("/api/undo/nope").status_code == 404


def test_delete_undo_runtime_hooks_and_conflict():
    seen = []
    eng, c = _client(device_capture_hook=lambda e, k: {"k": k, "v": 42},
                     device_restore_hook=lambda e, k, st: seen.append((k, st)))
    tok = c.delete("/api/devices/a").json()["undo"]
    assert c.post(f"/api/undo/{tok}").json() == {"ok": True, "runtime_restored": True}
    assert seen == [("a", {"k": "a", "v": 42})] and _names(eng) == ["a", "b", "c"]

    tok = c.delete("/api/devices/c").json()["undo"]
    assert c.post("/api/devices", json={"name": "c", "unit": 7}).status_code == 200
    r = c.post(f"/api/undo/{tok}")
    assert r.status_code == 409 and set(r.json()) >= {"detail"}


def test_import_undo_restores_original_text_and_q4():
    eng, c = _client(import_hooks={".yaml": lambda e, files: (parse_text(NEW, Config), [], NEW)})
    r = c.post("/api/config/import", files={"file": ("n.yaml", NEW.encode())})
    body = r.json()
    assert body["ok"] and _names(eng) == ["z"] and not any(SENSITIVE.search(k) for k in body)
    c.post("/api/simulation", json={"running": False, "time_scale": 4})  # run / pause does not invalidate
    u = c.post(f"/api/undo/{body['undo']}")
    assert u.json() == {"ok": True, "runtime_restored": False}
    assert eng.config_text == TEXT and _names(eng) == ["a", "b", "c"]  # comment kept

    tok = c.post("/api/config/import", files={"file": ("n.yaml", NEW.encode())}).json()["undo"]
    assert c.put("/api/config", content="devices:\n  - name: q\n").status_code == 200
    assert c.post(f"/api/undo/{tok}").status_code == 409


def test_undo_feature_off():
    eng, c = _client(features={"undo": False})
    assert c.delete("/api/devices/a").json() == {"ok": True}
    assert c.post("/api/undo/x").status_code in (404, 405)
    assert c.app.state.undo is None


def test_product_entries_share_the_store():
    store = UndoStore()
    _, c = _client(undo_store=store)
    tok = store.put(lambda: {"extra": 1})
    assert c.post(f"/api/undo/{tok}").json() == {"ok": True, "runtime_restored": False, "extra": 1}


def test_shell_undo_bar_contract():
    js = (STATIC_DIR / "shell" / "shell.js").read_text(encoding="utf-8")
    css = (STATIC_DIR / "shell" / "shell.css").read_text(encoding="utf-8")
    assert "undoBar, undo," in js and 'id: "sh-undo-bar"' in js and 'feature("undo")' in js
    assert js.count('"shell.undo.runtime_reset"') == 4  # en / ja / zh + use
    assert "已恢复配置，运行状态已重置" in js
    defined = set(re.findall(r"(--[\w-]+)\s*:", css))
    block = css[css.index(".sh-undo {"):css.index(".sh-undo-btn:disabled")]
    assert set(re.findall(r"var\((--[\w-]+)\)", block)) <= defined


def test_product_owned_undo_route_wins():
    from fastapi import APIRouter

    r = APIRouter()

    @r.post("/api/undo/{token}")
    async def product_undo(token: str):
        return {"product": token}

    eng, c = _client(product_routers=[r])
    assert c.post("/api/undo/abc").json() == {"product": "abc"}
    assert c.delete("/api/devices/a").json() == {"ok": True}
    assert c.app.state.undo is None and c.app.state.features["undo"] is False


COMMENTED = """# file header
simulation:
  running: true
devices:
  - name: a
    unit: 1

  # b: the meter in cabinet 2
  - name: b   # trailing note
    # inside b
    unit: 2
  - name: c
    unit: 3
"""


def test_delete_undo_restores_the_device_text_with_comments():
    """#28: delete + undo with nothing in between gives back the text from before the delete, byte for byte."""
    eng = Engine(parse_text(COMMENTED, Config), config_text=COMMENTED)
    c = TestClient(make_base_app(eng, manage_engine=False))
    tok = c.delete("/api/devices/b").json()["undo"]
    assert "cabinet 2" not in eng.config_text
    assert c.post(f"/api/undo/{tok}").json()["ok"]
    assert eng.config_text == COMMENTED and _names(eng) == ["a", "b", "c"]


def test_delete_undo_after_other_edits_keeps_them_and_the_device_comments():
    """#28: another device changed after the delete: b comes back at its place with its comments, c keeps its edit."""
    eng = Engine(parse_text(COMMENTED, Config), config_text=COMMENTED)
    c = TestClient(make_base_app(eng, manage_engine=False))
    tok = c.delete("/api/devices/b").json()["undo"]
    assert c.put("/api/devices/c/config", content="name: c\nunit: 7\n").status_code == 200
    assert c.post(f"/api/undo/{tok}").json()["ok"]
    assert _names(eng) == ["a", "b", "c"] and eng.config.devices[2].unit == 7
    text = eng.config_text
    for kept in ("# file header", "# b: the meter in cabinet 2", "# trailing note", "# inside b"):
        assert kept in text
    assert text.index("- name: a") < text.index("cabinet 2") < text.index("- name: b") < text.index("- name: c")
    assert text == COMMENTED.replace("unit: 3", "unit: 7")  # #52: the blank line above b too


def test_failed_undo_keeps_the_token_for_a_retry():
    # #44: a failure other than UndoConflict (here the reload of the restored config fails) does not spend the token
    eng, c = _client()
    tok = c.delete("/api/devices/b").json()["undo"]

    def broken(config):
        raise ValueError("bind failed")
    eng._build = broken
    r = c.post(f"/api/undo/{tok}")
    assert r.status_code == 400 and _names(eng) == ["a", "c"]
    del eng._build  # the cause is fixed: the same token works
    assert c.post(f"/api/undo/{tok}").json() == {"ok": True, "runtime_restored": False}
    assert _names(eng) == ["a", "b", "c"]
    assert c.post(f"/api/undo/{tok}").status_code == 404  # spent by the success


def test_conflicting_undo_spends_the_token():
    eng, c = _client()
    tok = c.delete("/api/devices/c").json()["undo"]
    assert c.post("/api/devices", json={"name": "c", "unit": 7}).status_code == 200
    assert c.post(f"/api/undo/{tok}").status_code == 409
    assert c.post(f"/api/undo/{tok}").status_code == 404


def test_store_peek_keeps_the_entry():
    s = UndoStore()
    tok = s.put(lambda: None, "x")
    assert s.peek(tok)[0] == "x" and tok in s and s.peek("nope") is None


# --- #52: a product model that coerces (int -> float) and fills in a default, with yaml_normalize -------------------


class CoercingDevice(StrictModel):
    name: str
    gain: float = 1.0
    mode: str = "auto"

    @model_validator(mode="before")
    @classmethod
    def _fill_mode(cls, d):
        return {**d, "mode": "auto"} if isinstance(d, dict) and "mode" not in d else d


class CoercingConfig(StrictModel):
    devices: List[CoercingDevice] = []


class CoercingEngine(Engine):
    def yaml_normalize(self, data):
        return CoercingConfig.model_validate(data).model_dump(mode="json", exclude_defaults=True)

    def _build(self, config):
        return {d.name: {} for d in config.devices}


COERCED = """# plant
devices:
  - name: a
    gain: 2

  # b: the PID loop of pump 2
  - name: b   # tuned by hand
    gain: 8
    # mode left to its default

  - name: c
    gain: 3
"""
B_BLOCK = COERCED[COERCED.index("    gain: 2\n") + 12:COERCED.index("  - name: c")]  # blank lines included


def _coercing(text, path=None):
    eng = CoercingEngine(parse_text(text, CoercingConfig), config_text=text, config_path=path)
    return eng, TestClient(make_base_app(eng, manage_engine=False))


def test_delete_undo_after_other_edits_copies_a_coerced_device_as_written():
    """#52: b's validated data (gain 8.0, mode filled in) differs from its text; it still comes back byte for byte."""
    eng, c = _coercing(COERCED)
    tok = c.delete("/api/devices/b").json()["undo"]
    assert B_BLOCK not in eng.config_text
    assert c.put("/api/devices/c/config", content="name: c\ngain: 5\n").status_code == 200
    assert c.post(f"/api/undo/{tok}").json()["ok"]
    assert [d.name for d in eng.config.devices] == ["a", "b", "c"] and eng.config.devices[2].gain == 5
    text = eng.config_text
    assert B_BLOCK in text and text.startswith("# plant\ndevices:\n  - name: a\n    gain: 2\n" + B_BLOCK)
    assert "mode:" not in text and "8.0" not in text
    assert text == COERCED.replace("    gain: 3\n", "    gain: 5.0\n")  # the whole document as before, but c


def test_delete_undo_after_other_edits_json_keeps_the_device_as_written(tmp_path):
    """#52: the same for a .json config: b comes back with its own values and key order (gain 8, no mode)."""
    import json

    text = json.dumps({"devices": [{"name": "a", "gain": 2}, {"gain": 8, "name": "b"}, {"name": "c", "gain": 3}]},
                      indent=2) + "\n"
    eng, c = _coercing(text, tmp_path / "plant.json")
    tok = c.delete("/api/devices/b").json()["undo"]
    assert c.put("/api/devices/c/config", content="name: c\ngain: 5\n").status_code == 200
    assert c.post(f"/api/undo/{tok}").json()["ok"]
    b_text = text[text.index('    {\n      "gain": 8'):text.index('    {\n      "name": "c"')]
    out = eng.config_text
    assert b_text in out and json.loads(out)["devices"][1] == {"gain": 8, "name": "b"}
    assert type(json.loads(out)["devices"][1]["gain"]) is int and "mode" not in out
    assert out == text.replace('"gain": 3', '"gain": 5.0')


def test_donor_copy_restores_the_blank_lines_above_the_item():
    """#52: a donor item gets the blank lines it had above it, from the blank run where it goes or added."""
    from sme_sim_common.yaml_merge import merge_yaml_text

    donor = "devices:\n\n  - name: a\n\n  # b\n  - name: b\n  - name: c\n"
    data = {"devices": [{"name": "a"}, {"name": "b"}, {"name": "c"}]}
    assert merge_yaml_text("devices:\n\n  - name: a\n\n  - name: c\n", data, donor=donor) == donor
    assert merge_yaml_text("devices:\n  - name: a\n  - name: c\n", data, donor=donor) == \
        "devices:\n  - name: a\n\n  # b\n  - name: b\n  - name: c\n"
    first = {"devices": [{"name": "b"}, {"name": "a"}, {"name": "c"}]}
    assert merge_yaml_text("devices:\n\n\n  - name: a\n  - name: c\n", first,
                           donor="devices:\n\n  - name: b\n\n  - name: a\n  - name: c\n") == \
        "devices:\n\n  - name: b\n\n  - name: a\n  - name: c\n"
