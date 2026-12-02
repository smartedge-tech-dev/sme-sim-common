"""Unsaved-changes tracking (dirty): engine state, REST / WS surface, SaveTracker middleware."""

import asyncio

import pytest
from starlette.responses import JSONResponse
from starlette.routing import Route
from starlette.testclient import TestClient

from sme_sim_common.config import parse_text
from sme_sim_common.web import make_base_app

from _sim_fixture import YAML, Config, Engine


def drain(q):
    out = []
    while not q.empty():
        out.append(q.get_nowait())
    return [m for m in out if m["type"] == "dirty"]


@pytest.fixture
def eng(tmp_path):
    f = tmp_path / "site.yaml"
    f.write_text(YAML, encoding="utf-8")
    return Engine(parse_text(YAML, Config), config_text=YAML, config_path=f)


def test_loaded_engine_is_clean_and_saved_text_is_loaded_text(eng):
    assert eng.saved_text == YAML and eng.dirty is False


def test_loaded_engine_with_redumped_text_is_clean(tmp_path):
    f = tmp_path / "site.yaml"
    f.write_text(YAML, encoding="utf-8")
    e = Engine(parse_text(YAML, Config), config_path=f)  # config_text dumped, differs from the file bytes
    assert e.config_text != YAML and e.saved_text == e.config_text and not e.dirty


def test_no_config_path_is_dirty():
    e = Engine(parse_text(YAML, Config), config_text=YAML)
    assert e.saved_text is None and e.dirty


def test_reload_recomputes_and_broadcasts(eng):
    q = eng.subscribe()
    asyncio.run(eng.reload(parse_text(YAML.replace("pcs1", "x"), Config), YAML.replace("pcs1", "x")))
    assert eng.dirty and drain(q) == [{"type": "dirty", "dirty": True}]
    asyncio.run(eng.reload(parse_text(YAML, Config), YAML))  # back to the saved text
    assert not eng.dirty and drain(q) == [{"type": "dirty", "dirty": False}]


def test_mark_saved_dirty_config_changed(eng):
    q = eng.subscribe()
    eng.mark_dirty()  # command line overrides
    assert eng.dirty and drain(q) == [{"type": "dirty", "dirty": True}]
    eng.mark_saved()
    eng.mark_saved()  # idempotent: one broadcast
    assert not eng.dirty and drain(q) == [{"type": "dirty", "dirty": False}]
    eng.config.devices[0].name = "renamed"
    eng.config_changed()
    assert "renamed" in eng.config_text and eng.dirty and drain(q) == [{"type": "dirty", "dirty": True}]
    eng.set_running(False)  # runtime values never count
    assert drain(q) == []


def test_save_config(eng, tmp_path):
    eng.config.devices[0].name = "renamed"
    eng.config_changed()
    assert eng.dirty
    eng.save_config()
    assert not eng.dirty and eng.config_path.read_text(encoding="utf-8") == eng.config_text
    other = tmp_path / "other.yaml"
    eng.mark_dirty()
    assert eng.save_config(other) == other and eng.config_path == other and not eng.dirty
    with pytest.raises(ValueError):
        Engine(Config()).save_config()


def test_is_dirty_hook_override(eng):
    class Never(Engine):
        def is_dirty(self):
            return False

    e = Never(parse_text(YAML, Config), config_text=YAML)
    assert e.dirty is False


@pytest.fixture
def client(eng):
    with TestClient(make_base_app(eng, manage_engine=False)) as c:
        yield c, eng


def test_rest_flow(client):
    c, eng = client
    s = c.get("/api/state").json()
    assert s["dirty"] is False and s["has_file"] is True
    assert c.put("/api/config", content=YAML.replace("pcs1", "zz")).status_code == 200
    assert c.get("/api/state").json()["dirty"] is True
    assert c.post("/api/config/save").status_code == 200
    assert c.get("/api/state").json()["dirty"] is False
    assert eng.config_path.read_text(encoding="utf-8") == YAML.replace("pcs1", "zz")


def test_no_file_snapshot():
    with TestClient(make_base_app(Engine(Config()), manage_engine=False)) as c:
        s = c.get("/api/state").json()
        assert s["dirty"] is True and s["has_file"] is False
        assert c.post("/api/config/save").status_code == 400
        assert c.get("/api/state").json()["dirty"] is True


def test_ws_dirty_message(client):
    c, _ = client
    with c.websocket_connect("/ws") as ws:
        assert ws.receive_json()["data"]["dirty"] is False
        c.put("/api/config", content=YAML.replace("pcs1", "zz"))
        msgs = [ws.receive_json() for _ in range(3)]
        assert {"type": "dirty", "dirty": True} in msgs


def test_product_replaced_save_route_still_clears(eng):
    async def my_save(request):
        eng.config_path.write_text(eng.config_text, encoding="utf-8")  # product's own save, no mark_saved
        return JSONResponse({"ok": True})

    app = make_base_app(eng, manage_engine=False)
    app.router.routes.insert(0, Route("/api/config/save", my_save, methods=["POST"]))
    with TestClient(app) as c:
        eng.mark_dirty()
        assert c.post("/api/config/save").status_code == 200
        assert eng.dirty is False


def test_failed_save_keeps_dirty(eng):
    async def failing(request):
        return JSONResponse({"error": "disk full"}, status_code=500)

    app = make_base_app(eng, manage_engine=False)
    app.router.routes.insert(0, Route("/api/config/save", failing, methods=["POST"]))
    with TestClient(app) as c:
        eng.mark_dirty()
        c.post("/api/config/save")
        assert eng.dirty is True


def test_redump_formatting_only_is_not_dirty(tmp_path):
    import yaml
    f = tmp_path / "site.yaml"
    dumped = Engine(parse_text(YAML, Config)).config_text
    flow = yaml.safe_dump(yaml.safe_load(dumped), default_flow_style=True)  # same data, other layout
    e = Engine(parse_text(YAML, Config), config_text=flow, config_path=f)
    e.config_changed()  # re-render (#21): nothing changed, so the flow layout of the current text is kept
    assert e.config_text == flow and not e.dirty
    e.config_text = dumped  # a re-dump that only changes the formatting is not dirty either
    e._update_dirty()
    assert e.config_text != e.saved_text and not e.dirty
    asyncio.run(e.reload(parse_text(YAML, Config)))
    assert not e.dirty


def test_redump_with_defaults_is_not_dirty(eng):
    eng.config_changed()  # #21: re-rendered into the current text, comments kept and defaults not spelled out
    assert eng.config_text == eng.saved_text and "# site comment" in eng.config_text and not eng.dirty
    eng.config_text = eng.dump_config(eng.config)  # the plain re-dump (defaults spelled out) is not dirty either
    assert "time_scale" in eng.config_text and eng.config_text != eng.saved_text and not eng.dirty
    asyncio.run(eng.reload(parse_text(YAML, Config)))
    assert not eng.dirty


def test_invalid_for_model_falls_back_to_yaml_data(eng):
    eng.saved_text = "devices: [{unit: 1}]"
    eng.config_text = "devices: [ {unit: 1} ]"
    assert not eng.dirty  # model validation fails, the raw YAML data is equal
    eng.config_text = "devices: [{unit: 2}]"
    assert eng.dirty


def test_unparsable_text_falls_back_to_text_comparison(eng):
    eng.saved_text = "a: ["
    assert eng.dirty


def test_put_comment_only_is_dirty_then_save_clears(client):
    c, eng = client
    assert c.put("/api/config", content=YAML.replace("# site comment", "# edited comment")).status_code == 200
    assert c.get("/api/state").json()["dirty"] is True
    assert c.post("/api/config/save").status_code == 200
    assert c.get("/api/state").json()["dirty"] is False
    assert "# edited comment" in eng.config_path.read_text(encoding="utf-8")


def test_put_comment_only_then_back_to_saved_text_is_clean(client):
    # #31: a comment-only PUT must not drop saved_text; putting the saved text back makes the config clean again
    c, eng = client
    assert c.put("/api/config", content=YAML.replace("# site comment", "# edited comment")).status_code == 200
    assert c.get("/api/state").json()["dirty"] is True
    assert eng.saved_text == YAML
    assert c.put("/api/config", content=YAML).status_code == 200
    assert c.get("/api/state").json()["dirty"] is False
    assert c.put("/api/config", content=YAML.replace("# site comment", "# again")).status_code == 200
    assert c.get("/api/state").json()["dirty"] is True


def test_comment_only_put_is_dirty_whatever_the_product_is_dirty_says(tmp_path):
    # #43: common decides the text-edited part itself; a product's is_dirty override (here: a model comparison
    # that cannot see comments) only adds and cannot lose it
    class ModelCompare(Engine):
        def is_dirty(self):
            return self.saved_text is None or self.config != parse_text(self.saved_text, Config)

    f = tmp_path / "site.yaml"
    f.write_text(YAML, encoding="utf-8")
    e = ModelCompare(parse_text(YAML, Config), config_text=YAML, config_path=f)
    with TestClient(make_base_app(e, manage_engine=False)) as c:
        assert c.put("/api/config", content=YAML.replace("# site comment", "# edited comment")).status_code == 200
        assert e.is_dirty() is False and c.get("/api/state").json()["dirty"] is True
        assert c.put("/api/config", content=YAML).status_code == 200  # the saved text back: clean
        assert c.get("/api/state").json()["dirty"] is False
        assert c.put("/api/config", content=YAML.replace("# site comment", "# again")).status_code == 200
        assert c.post("/api/config/save").status_code == 200
        assert c.get("/api/state").json()["dirty"] is False
        assert c.put("/api/config", content=YAML.replace("pcs1", "zz")).status_code == 200  # the product adds
        assert c.get("/api/state").json()["dirty"] is True
