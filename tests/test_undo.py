"""Undo of device deletes and imports (1.4 C): UndoStore, POST /api/undo/{token}, shell undo bar."""
import re

from starlette.testclient import TestClient

from sme_sim_common.config import parse_text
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
