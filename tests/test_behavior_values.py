"""#37: behavior specs are fully checked before anything is applied (non-finite numbers anywhere, unknown keys,
sine.period <= 0, random / random_walk min > max) and a bad PUT answers 400 with nothing changed."""

import math

import pytest

from sme_sim_common.behaviors import make_behavior, validate_behavior

from test_behavior_edit import _client


def _put_client(validate_hook=None, out=None):
    applied = []

    def apply(engine, key, point, spec):
        applied.append(spec)
        return out

    _, c = _client(behavior_apply_hook=apply, behavior_validate_hook=validate_hook)
    return c, applied


BAD_SPECS = [
    ({"type": "sine", "amplitude": 1e400}, "unknown parameter 'amplitude'"),
    ({"type": "sine", "amplitude": 1}, "unknown parameter 'amplitude'"),
    ({"type": "sine", "max": math.nan}, "'max' must be a finite number"),
    ({"type": "sine", "max": "inf"}, "'max' must be a finite number"),
    ({"type": "sine", "max": 10 ** 400}, "'max' must be a finite number"),
    ({"type": "ramp", "target": math.inf}, "'target' must be a finite number"),
    ({"type": "ramp", "target": "sp", "rate": -math.inf}, "'rate' must be a finite number"),
    ({"type": "ramp", "target": 10 ** 400}, "'target' must be a finite number"),
    ({"type": "expr", "expr": "1e400 * t"}, "non-finite"),
    ({"type": "replay", "file": "f.csv", "column": "v", "offset": math.inf}, "non-finite"),
    ({"type": "replay", "file": "f.csv", "column": math.nan}, "non-finite"),
    ({"type": "sine", "period": 0}, "'period' must be > 0"),
    ({"type": "sine", "period": -5}, "'period' must be > 0"),
    ({"type": "random", "min": 10, "max": 0}, "'min' (10) must be <= 'max' (0)"),
    ({"type": "random", "min": 150}, "'min' (150) must be <= 'max' (100)"),
    ({"type": "random_walk", "min": 5, "max": "1"}, "'min' (5) must be <= 'max' (1)"),
]


@pytest.mark.parametrize("spec, msg", BAD_SPECS)
def test_validate_rejects(spec, msg):
    with pytest.raises(ValueError, match=msg.replace("(", r"\(").replace(")", r"\)")):
        validate_behavior(spec)


def test_validate_accepts_edges():
    assert validate_behavior({"type": "random", "min": 3, "max": 3})
    assert validate_behavior({"type": "sine", "period": 0.001})
    assert validate_behavior({"type": "random_walk", "min": -1})


@pytest.mark.parametrize("spec", [
    {"type": "sine", "period": 0}, {"type": "random", "min": 10, "max": 0}, {"type": "random_walk", "min": 200},
    {"type": "sine", "amplitude": math.inf}, {"type": "ramp", "target": math.inf},
    {"type": "follow", "target": "x", "tau": math.nan}])
def test_make_behavior_rejects_bad_values_from_config(spec):
    with pytest.raises(ValueError):
        make_behavior(spec)


@pytest.mark.parametrize("body", [
    {"yaml": "type: ramp\ntarget: .inf"},
    {"yaml": "type: sine\nmax: .nan"},
    {"yaml": "type: sine\nperiod: 0"},
    {"yaml": "type: random\nmin: 10\nmax: 0"},
    {"yaml": "type: sine\nfoo: {bar: [-.inf]}"},
])
def test_put_rejects_with_400_and_applies_nothing(body):
    c, applied = _put_client()
    r = c.put("/api/devices/a/points/p/behavior", json=body)
    assert r.status_code == 400, r.text
    assert applied == []
    assert c.get("/api/state").status_code == 200


@pytest.mark.parametrize("raw", [b'{"behavior": {"type": "sine", "amplitude": 1e400}}',
                                 b'{"behavior": {"type": "ramp", "target": "sp", "rate": 1e400}}',
                                 b'{"behavior": {"type": "sine", "max": NaN}}',
                                 b'{"behavior": {"type": "sine", "max": Infinity}}',
                                 b'{"behavior": {"type": "sine", "x": -Infinity}}'])
def test_put_rejects_json_nan_literals(raw):
    c, applied = _put_client()
    r = c.put("/api/devices/a/points/p/behavior", content=raw, headers={"content-type": "application/json"})
    assert r.status_code == 400 and applied == []
    assert c.get("/api/state").status_code == 200


def test_put_validate_hook_replacement_is_checked_before_apply():
    c, applied = _put_client(validate_hook=lambda engine, key, point, spec: {**spec, "max": math.inf})
    r = c.put("/api/devices/a/points/p/behavior", json={"behavior": {"type": "sine"}})
    assert r.status_code == 400 and "JSON" in r.json()["detail"] and applied == []


def test_put_unserializable_apply_result_still_answers_ok():
    c, applied = _put_client(out={"extra": math.inf})
    r = c.put("/api/devices/a/points/p/behavior", json={"behavior": {"type": "sine", "period": 30}})
    assert r.status_code == 200 and r.json() == {"ok": True, "behavior": {"type": "sine", "period": 30}}
    assert applied == [{"type": "sine", "period": 30}]
