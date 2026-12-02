"""Behavior parameter schema, validate_behavior, GET /api/behaviors, PUT .../points/{point}/behavior (1.4 F)."""
import re

import pytest
from starlette.testclient import TestClient

from sme_sim_common.behaviors import BEHAVIOR_SCHEMA, BEHAVIORS, make_behavior, validate_behavior
from sme_sim_common.config import parse_text
from sme_sim_common.web import STATIC_DIR, make_base_app

from _sim_fixture import Config, Engine

TEXT = "devices:\n  - name: a\n    unit: 1\n  - name: b\n    unit: 2\n"
FIELDS = {"name", "kind", "default", "required", "min", "max", "choices", "path"}


def _client(**kw):
    eng = Engine(parse_text(TEXT, Config), config_text=TEXT)
    return eng, TestClient(make_base_app(eng, manage_engine=False, **kw))


# ---------------------------------------------------------------- schema

def test_schema_covers_every_behavior_type_with_all_fields():
    assert [s["type"] for s in BEHAVIOR_SCHEMA] == list(BEHAVIORS)
    for s in BEHAVIOR_SCHEMA:
        for p in s["params"]:
            assert set(p) == FIELDS
            assert p["kind"] in ("number", "expr", "text", "bool", "choice")


def test_schema_defaults_build_and_required_params_are_needed(tmp_path):
    csv = tmp_path / "r.csv"
    csv.write_text("t,v\n0,1\n10,2\n", encoding="utf-8")
    fill = {"expr": "1 + 1", "target": "5", "file": str(csv), "column": "v"}
    for s in BEHAVIOR_SCHEMA:
        spec = {"type": s["type"]}
        for p in s["params"]:
            if p["required"]:
                spec[p["name"]] = fill[p["name"]]
            elif p["default"] is not None:
                spec[p["name"]] = p["default"]
        assert make_behavior(spec) is not None
        assert validate_behavior(spec) == spec
        for p in s["params"]:
            if p["required"]:
                with pytest.raises(ValueError):
                    make_behavior({k: v for k, v in spec.items() if k != p["name"]})
    replay = next(s for s in BEHAVIOR_SCHEMA if s["type"] == "replay")["params"]
    assert [p["name"] for p in replay if p["path"]] == ["file"]


def test_validate_behavior():
    for none in (None, {}, {"type": "none"}, {"type": "static"}):
        assert validate_behavior(none) is None
    assert validate_behavior({"type": "sine", "min": "5"}) == {"type": "sine", "min": "5"}
    with pytest.raises(ValueError, match="unknown parameter 'extra'"):  # #37: unknown keys are rejected
        validate_behavior({"type": "sine", "min": "5", "extra": 1})
    with pytest.raises(ValueError, match="unknown behavior type"):
        validate_behavior({"type": "nope"})
    with pytest.raises(ValueError) as e:
        validate_behavior({"type": "follow", "tau": "x", "noise": True})
    assert len(e.value.errors) == 3 and "'target' is required" in str(e.value)
    with pytest.raises(ValueError, match="must be one of linear, step"):
        validate_behavior({"type": "replay", "file": "f.csv", "column": "v", "interpolate": "cubic"})
    with pytest.raises(ValueError, match="true or false"):
        validate_behavior({"type": "replay", "file": "f.csv", "column": "v", "loop": "yes"})
    with pytest.raises(ValueError, match="syntax error"):
        validate_behavior({"type": "expr", "expr": "1 +"})
    assert validate_behavior({"type": "ramp", "target": "sp", "rate": 2.5})["rate"] == 2.5
    schema = [{"type": "sine", "params": [{"name": "min", "kind": "number", "default": 0, "required": False,
                                           "min": 0, "max": 10, "choices": None, "path": False}]}]
    with pytest.raises(ValueError, match=">= 0"):
        validate_behavior({"type": "sine", "min": -1}, schema)
    with pytest.raises(ValueError, match="<= 10"):
        validate_behavior({"type": "sine", "min": 11}, schema)
    with pytest.raises(ValueError, match="unknown behavior type"):
        validate_behavior({"type": "random"}, schema)


# ---------------------------------------------------------------- routes

def test_get_behaviors_not_editable_without_apply_hook():
    _, c = _client()
    body = c.get("/api/behaviors").json()
    assert body == {"types": BEHAVIOR_SCHEMA, "editable": False}
    r = c.put("/api/devices/a/points/p/behavior", json={"behavior": None})
    assert r.status_code in (404, 405)
    assert c.get("/api/devices/a/behavior-targets").status_code == 404


def test_put_behavior_through_hooks():
    calls = []

    def apply(engine, key, point, spec):
        if point == "gone":
            raise KeyError(f"no point {point!r}")
        calls.append((key, point, spec))
        return {"extra": 1}

    eng, c = _client(behavior_apply_hook=apply, behavior_schema=BEHAVIOR_SCHEMA[:2])
    assert c.get("/api/behaviors").json() == {"types": BEHAVIOR_SCHEMA[:2], "editable": True}
    r = c.put("/api/devices/a/points/temp/behavior", json={"behavior": {"type": "sine", "period": 30}})
    assert r.status_code == 200 and r.json() == {"ok": True, "behavior": {"type": "sine", "period": 30}, "extra": 1}
    r = c.put("/api/devices/b/points/temp/behavior", json={"yaml": "type: random\nmin: 1\n"})
    assert r.json()["behavior"] == {"type": "random", "min": 1}
    assert c.put("/api/devices/b/points/temp/behavior", json={"behavior": {"type": "none"}}).json()["behavior"] is None
    assert calls == [("a", "temp", {"type": "sine", "period": 30}), ("b", "temp", {"type": "random", "min": 1}),
                     ("b", "temp", None)]
    bad = c.put("/api/devices/a/points/temp/behavior", json={"behavior": {"type": "expr", "expr": "1"}})
    assert bad.status_code == 400 and "unknown behavior type" in bad.json()["detail"]
    assert c.put("/api/devices/a/points/temp/behavior", json={"behavior": {"type": "sine", "min": "x"}}).status_code == 400
    assert c.put("/api/devices/a/points/temp/behavior", json={"yaml": "type: [\n"}).status_code == 400
    assert c.put("/api/devices/a/points/temp/behavior", json={}).status_code == 400
    assert c.put("/api/devices/zz/points/temp/behavior", json={"behavior": None}).status_code == 404
    assert c.put("/api/devices/a/points/gone/behavior", json={"behavior": None}).status_code == 404
    assert len(calls) == 3


def test_targets_and_validate_hooks():
    seen = []

    def validate(engine, key, point, spec):
        if spec and spec.get("max", 0) > 1000:
            raise ValueError("max too large for this point")
        return dict(spec, checked=True) if spec else None

    _, c = _client(behavior_apply_hook=lambda e, k, p, s: seen.append(s),
                   behavior_targets_hook=lambda e, k: ["p1", "p2"] if k == "a" else [],
                   behavior_validate_hook=validate)
    assert c.get("/api/devices/a/behavior-targets").json() == {"points": ["p1", "p2"]}
    assert c.get("/api/devices/b/behavior-targets").json() == {"points": []}
    assert c.get("/api/devices/zz/behavior-targets").status_code == 404
    assert c.put("/api/devices/a/points/p3/behavior", json={"behavior": None}).status_code == 404
    r = c.put("/api/devices/a/points/p1/behavior", json={"behavior": {"type": "random", "max": 5000}})
    assert r.status_code == 400 and "too large" in r.json()["detail"]
    r = c.put("/api/devices/a/points/p1/behavior", json={"behavior": {"type": "random"}})
    assert r.json()["behavior"] == {"type": "random", "checked": True}
    assert seen == [{"type": "random", "checked": True}]


def test_product_owned_behavior_routes_win():
    """sme-bacnet-sim 0.6.0 registers GET /api/behaviors (a list) and its own PUT .../objects/{key}/behavior."""
    from fastapi import APIRouter

    r = APIRouter()

    @r.get("/api/behaviors")
    async def product_behaviors():
        return [{"type": "sine", "params": []}]

    @r.put("/api/devices/{device_id}/objects/{key}/behavior")
    async def product_put(device_id: int, key: str):
        return {"product": key}

    @r.put("/api/devices/{device}/points/{point}/behavior")
    async def product_points_put(device: str, point: str):
        return {"product_point": point}

    _, c = _client(product_routers=[r], behavior_apply_hook=lambda *a: None)
    assert c.get("/api/behaviors").json() == [{"type": "sine", "params": []}]
    assert c.put("/api/devices/1/objects/analog-value:1/behavior").json() == {"product": "analog-value:1"}
    assert c.put("/api/devices/a/points/x/behavior", json={}).json() == {"product_point": "x"}
    common = [rt for rt in c.app.routes if getattr(rt, "path", "") == "/api/behaviors"]
    assert len(common) == 1


# ---------------------------------------------------------------- shell

def _lang_block(js, lang):
    m = re.search(rf"I18N\.{lang} = Object\.assign\(\{{(.*?)\n  \}}, I18N\.{lang}", js, re.S)
    assert m, lang
    return m.group(1)


def test_shell_behavior_editor_contract():
    js = (STATIC_DIR / "shell" / "shell.js").read_text(encoding="utf-8")
    keys = {lang: set(re.findall(r'"(shell\.beh\.[\w.]+)":', _lang_block(js, lang))) for lang in ("en", "ja", "zh")}
    used = set(re.findall(r't\("(shell\.beh\.[\w.]+)"', js))
    assert used and keys["en"] == keys["ja"] == keys["zh"] == used
    assert "behaviorEditor, behaviorsEditable, behaviorYaml," in js
    assert 'if (!feature("behaviorEditor")) return Promise.resolve(null);' in js
    assert "if (!info.editable) return null;" in js
    ids = set(re.findall(r'id: "([\w-]+)"', js[js.index("behavior editor"):js.index("ready-made menus")]))
    assert ids and all(i.startswith("sh-") for i in ids)


# ---------------------------------------------------------------- per-point limits (#20)

def _limited_client(seen):
    def targets(engine, key):
        if key != "a":
            return ["x"]  # plain names keep the old answer shape
        return ["p1",
                {"point": "bit", "behavior_kinds": ["pulse", "expr", "follow"]},
                {"point": "ro", "editable": False, "reason": "read-only input register"},
                {"point": "fixed", "editable": False}]

    return _client(behavior_apply_hook=lambda e, k, p, s: seen.append((p, s)), behavior_targets_hook=targets)


def test_targets_dict_form_answers_details():
    _, c = _limited_client([])
    assert c.get("/api/devices/b/behavior-targets").json() == {"points": ["x"]}
    assert c.get("/api/devices/a/behavior-targets").json() == {
        "points": ["p1", "bit"],
        "targets": [{"point": "p1", "editable": True},
                    {"point": "bit", "editable": True, "behavior_kinds": ["pulse", "expr", "follow"]},
                    {"point": "ro", "editable": False, "reason": "read-only input register"},
                    {"point": "fixed", "editable": False}]}


def test_put_checks_behavior_kinds_and_not_editable_reason():
    seen = []
    _, c = _limited_client(seen)
    r = c.put("/api/devices/a/points/bit/behavior", json={"behavior": {"type": "sine"}})
    assert r.status_code == 400
    assert "'sine'" in r.json()["detail"] and "pulse, expr, follow" in r.json()["detail"]
    r = c.put("/api/devices/a/points/bit/behavior", json={"yaml": "type: expr\nexpr: '1'\n"})
    assert r.status_code == 200, r.text
    assert c.put("/api/devices/a/points/bit/behavior", json={"behavior": None}).status_code == 200
    assert c.put("/api/devices/a/points/bit/behavior", json={"behavior": {"type": "none"}}).status_code == 200
    assert c.put("/api/devices/a/points/p1/behavior", json={"behavior": {"type": "sine"}}).status_code == 200
    r = c.put("/api/devices/a/points/ro/behavior", json={"behavior": {"type": "sine"}})
    assert r.status_code == 409 and r.json()["detail"] == "read-only input register"
    r = c.put("/api/devices/a/points/fixed/behavior", json={"behavior": None})
    assert r.status_code == 409 and "does not take a behavior" in r.json()["detail"]
    assert c.put("/api/devices/a/points/gone/behavior", json={"behavior": None}).status_code == 404
    assert [p for p, _ in seen] == ["bit", "bit", "bit", "p1"]


def test_shell_behavior_editor_limits_types_per_point():
    js = (STATIC_DIR / "shell" / "shell.js").read_text(encoding="utf-8")
    assert "behaviorTarget(o).then((target) =>" in js
    assert "/behavior-targets`" in js and "b.targets.find(" in js
    assert "if (Array.isArray(o.kinds))" in js
    assert "!allowed || allowed.includes(x.type) || x.type === spec.type" in js
    assert 'toast(target.reason || t("shell.beh.not_editable", { point: o.point }), "error");' in js


def test_unknown_param_did_you_mean():  # #48
    bad = {"type": "sine", "min": 1, "max": 2, "perod": 3}
    for fn in (validate_behavior, make_behavior):  # PUT route and config-file path
        with pytest.raises(ValueError, match=r"unknown parameter .perod. \(did you mean .period.\?"):
            fn(bad)
    with pytest.raises(ValueError, match=r"unknown parameter .zzzz. \(known: "):
        make_behavior({"type": "sine", "zzzz": 1})
    from sme_sim_common.templates import substitute
    for text in ("{voltag}", "x{voltag}y"):
        with pytest.raises(ValueError, match=r"did you mean .voltage.\?"):
            substitute(text, {"voltage": 1})


def test_make_behavior_unknown_params_follow_product_schema():
    """#48: make_behavior checks unknown keys against the product's schema, not only the built-in one."""
    import copy
    import pytest
    from sme_sim_common.behaviors import BEHAVIOR_SCHEMA, make_behavior

    with pytest.raises(ValueError, match="did you mean 'period'"):
        make_behavior({"type": "sine", "perod": 10, "period": 10, "min": 0, "max": 1})
    schema = copy.deepcopy(BEHAVIOR_SCHEMA)
    for s in schema:
        if s["type"] == "sine":
            s["params"].append({"name": "note", "kind": "text", "default": "", "required": False,
                                "min": None, "max": None, "choices": None, "path": False})
    assert make_behavior({"type": "sine", "period": 10, "min": 0, "max": 1, "note": "x"}, schema=schema) is not None
    with pytest.raises(ValueError, match="unknown parameter 'note'"):
        make_behavior({"type": "sine", "period": 10, "min": 0, "max": 1, "note": "x"})

def test_targets_hook_errors_are_404_or_400_not_500():
    # #45: KeyError from behavior_targets_hook (device gone meanwhile) is 404, any other error 400, GET and PUT
    errors = {"exc": KeyError("device 'a' is gone")}

    def targets(engine, key):
        raise errors["exc"]
    eng, c = _client(behavior_targets_hook=targets, behavior_apply_hook=lambda e, k, p, s: None)
    put = {"behavior": None}
    r = c.get("/api/devices/a/behavior-targets")
    assert r.status_code == 404 and "gone" in r.json()["detail"]
    assert c.put("/api/devices/a/points/v/behavior", json=put).status_code == 404
    errors["exc"] = RuntimeError("targets backend failed")
    r = c.get("/api/devices/a/behavior-targets")
    assert r.status_code == 400 and "targets backend failed" in r.json()["detail"]
    assert c.put("/api/devices/a/points/v/behavior", json=put).status_code == 400
    _, c2 = _client(behavior_targets_hook=lambda e, k: [{"no_point": 1}])  # malformed item
    assert c2.get("/api/devices/a/behavior-targets").status_code == 400
