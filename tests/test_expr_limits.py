"""#36: expression evaluation is bounded in time and memory (static parts rejected at compile time, run-time
parts fail fast with ExpressionError). The heavy checks run in a subprocess with a timeout so a regression
cannot hang the test process."""

import math
import subprocess
import sys

import pytest

from sme_sim_common.behaviors import ExpressionError, compile_expr, make_behavior, validate_behavior

_BOUNDED_CHECK = r'''
import time
from sme_sim_common.behaviors import ExpressionError, compile_expr, validate_behavior

NAMES = {"t": 9, "dt": 1, "hour": 0, "s": "ab"}
static = ["9**9**9", "10**10**7", "[0]*10**9", "'a'*10**9", "(1,)*10**9", "10**9*[0]", "2**100000",
          "'%0999999999d' % 1", "sum([[0]*1000]*1000, [])", "round(10**300, -10**9)", "x + " + "1+" * 3000 + "1",
          "(" * 2000 + "1" + ")" * 2000, "-(9**9**9)", "(10**3000)*(10**3000)*t","clamp(9**9**9, 0, 1)", "t + 9**9**9"]
runtime = ["t**t**t", "s*10**9", "[t]*t**t**t", "(t*10**999)**t", "(t*10**3000)*(10**3000)","round(t, -10**9)",
           "(s*4000)+(s*4000)","s % 1", "sum([[t]*1000]*1000, [])"]
for src in static:
    t0 = time.monotonic()
    try:
        validate_behavior({"type": "expr", "expr": src})
    except ValueError as e:
        assert "'expr'" in str(e), e
    else:
        raise AssertionError(f"accepted: {src[:40]}")
    assert time.monotonic() - t0 < 1, src[:40]
for src in runtime:
    t0 = time.monotonic()
    fn = compile_expr(src)
    try:
        fn(NAMES)
    except ExpressionError as e:
        assert repr(src) in str(e), e
    else:
        raise AssertionError(f"evaluated: {src}")
    assert time.monotonic() - t0 < 1, src
print("OK")
'''


def test_issue_expressions_fail_fast_in_a_subprocess():
    r = subprocess.run([sys.executable, "-c", _BOUNDED_CHECK], capture_output=True, text=True, timeout=60)
    assert r.returncode == 0 and r.stdout.strip() == "OK", r.stderr[-2000:]


@pytest.mark.parametrize("src", ["9**9**9", "10**10**7", "[0]*10**9", "'a'*10**9"])
def test_issue_table_rejected_by_validate(src):
    with pytest.raises(ValueError, match="too"):
        validate_behavior({"type": "expr", "expr": src})


def test_runtime_dependent_power_fails_in_step():
    b = make_behavior({"type": "expr", "expr": "t**t**t"})
    assert b.step({"t": 2, "dt": 1, "hour": 0}, None, 1) == 16
    with pytest.raises(ExpressionError, match="too large"):
        b.step({"t": 9, "dt": 1, "hour": 0}, None, 1)
    ramp = make_behavior({"type": "ramp", "target": "t**t**t", "rate": 1})
    with pytest.raises(ExpressionError):
        ramp.step({"t": 9, "dt": 1, "hour": 0}, 0.0, 1)


def test_normal_expressions_unchanged():
    names = {"t": 3.0, "dt": 1, "hour": 0, "x": 4, "pv": lambda d, p: 8.0}
    cases = {"sin(t/60)*10": math.sin(3 / 60) * 10, "pv('A','p')*0.5": 4.0, "clamp(x*3, 0, 10)": 10,
             "x**2": 16, "2**10": 1024, "x % 3": 1, "-x ** 0.5": -2.0, "sum([1, 2, x])": 7, "sum([1.5], 1)": 2.5,
             "round(t*1.26, 1)": 3.8, "round(1234, -2)": 1200, "round(2.6)": 3, "[1]*3 + [x]": [1, 1, 1, 4],
             "'ab'*2": "abab", "max(x, t) + min([1, 2])": 5, "1 if x > 2 else 0": 1, "10**30 * 10**30": 10 ** 60,
             "x in [1, 2+2]": True, "2.0**-1": 0.5}
    for src, want in cases.items():
        assert compile_expr(src)(names) == want, src
    with pytest.raises(ZeroDivisionError):  # unrelated run-time errors are unchanged
        compile_expr("1/0")(names)
    with pytest.raises(OverflowError):  # float overflow is already fast
        compile_expr("10.0**t")({"t": 999})


def test_put_rejects_unbounded_expression_with_400():
    from test_behavior_edit import _client
    calls = []
    _, c = _client(behavior_apply_hook=lambda engine, key, point, spec: calls.append(spec))
    r = c.put("/api/devices/a/points/p/behavior", json={"behavior": {"type": "expr", "expr": "9**9**9"}})
    assert r.status_code == 400 and "too large" in r.json()["detail"] and calls == []


def test_expression_length_limit():
    with pytest.raises(ExpressionError, match="too long"):
        compile_expr("1+" * 3000 + "1")
