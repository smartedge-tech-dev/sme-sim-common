# Shared by the SME simulators. Taken from sme-modbus-sim sme_modbus_sim/behaviors.py @ 085fe59
# (itself generalised from sme-bac-sim @ ebd27ec: Replay takes ``discrete`` / ``coerce`` hooks instead of
# BACnet object types). ``reserved_names`` / ``check_point_names`` come from sme-modbus-sim config.py @ 085fe59.
"""Value simulation behaviors and a restricted expression evaluator.

Expressions are plain Python expressions restricted to arithmetic, comparisons,
boolean logic, conditional expressions and a whitelist of functions.  Names
refer to points of the same device (point name with non-identifier chars
replaced by ``_``); other devices are reachable with ``pv("Device", "point")``.
The engine supplies ``t`` (sim seconds), ``dt``, ``hour`` and ``pv`` in the name map
(``ENGINE_NAMES``); together with ``FUNCTIONS`` they are reserved (``reserved_names``).
"""

from __future__ import annotations

import ast
import bisect
import csv
import difflib
import math
import random as _random
import re
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional, Tuple

_ALLOWED_NODES = (
    ast.Expression, ast.BoolOp, ast.BinOp, ast.UnaryOp, ast.Compare, ast.IfExp,
    ast.Call, ast.Name, ast.Load, ast.Constant, ast.Tuple, ast.List,
    ast.And, ast.Or, ast.Not, ast.USub, ast.UAdd,
    ast.Add, ast.Sub, ast.Mult, ast.Div, ast.FloorDiv, ast.Mod, ast.Pow,
    ast.Eq, ast.NotEq, ast.Lt, ast.LtE, ast.Gt, ast.GtE, ast.In, ast.NotIn,
)


def ident(name: str) -> str:
    """Point name -> expression identifier."""
    s = re.sub(r"\W", "_", name)
    return "_" + s if s[:1].isdigit() else s


def _clamp(v, lo, hi):
    return max(lo, min(hi, v))


class ExpressionError(ValueError):
    pass


# Evaluation limits. An expression has no loops, so its work is bounded by its size (MAX_EXPR_LEN) as long as
# no single operation can explode: integer results are capped at MAX_INT_BITS, sequence (str / list / tuple)
# results at MAX_SEQ_LEN items, and the operations that could build huge values (``**``, ``*``, ``+``, ``%``,
# ``sum``, ``round``) are routed through the guards below. A guard fails fast with ExpressionError.
MAX_EXPR_LEN = 4096
MAX_INT_BITS = 10_000
MAX_SEQ_LEN = 10_000
_SEQ = (str, bytes, list, tuple)


def _limit(v):
    if isinstance(v, int) and v.bit_length() > MAX_INT_BITS:
        raise ExpressionError(f"integer result too large (more than {MAX_INT_BITS} bits)")
    if isinstance(v, _SEQ) and len(v) > MAX_SEQ_LEN:
        raise ExpressionError(f"result too long ({len(v)} items, limit {MAX_SEQ_LEN})")
    return v


def _g_pow(a, b):
    if isinstance(a, int) and isinstance(b, int) and b > 0 and abs(a) > 1 \
            and (abs(a).bit_length() - 1) * b > MAX_INT_BITS:
        raise ExpressionError(f"integer result too large: {a}**{b} (limit {MAX_INT_BITS} bits)")
    return _limit(a ** b)


def _g_mul(a, b):
    for seq, n in ((a, b), (b, a)):
        if isinstance(seq, _SEQ) and isinstance(n, int) and len(seq) * max(n, 0) > MAX_SEQ_LEN:
            raise ExpressionError(f"repetition too long: {len(seq)} items * {n} (limit {MAX_SEQ_LEN})")
    if isinstance(a, int) and isinstance(b, int) and a.bit_length() + b.bit_length() > MAX_INT_BITS + 1:
        raise ExpressionError(f"integer result too large (more than {MAX_INT_BITS} bits)")
    return _limit(a * b)


def _g_add(a, b):
    return _limit(a + b)


def _g_mod(a, b):
    if isinstance(a, (str, bytes)):
        raise ExpressionError("string formatting with % is not allowed")
    return a % b


def _sum(items, start=0):
    if not isinstance(start, (int, float)):
        raise ExpressionError("sum() only adds numbers")
    return _limit(sum(items, start))


def _round(x, ndigits=None):
    if ndigits is None:
        return _limit(round(x))
    if isinstance(ndigits, int) and abs(ndigits) > 400:  # round(int, -n) computes 10**n
        raise ExpressionError(f"round(): ndigits {ndigits} out of range (-400..400)")
    return round(x, ndigits)


_GUARDS = {"__g_pow": _g_pow, "__g_mul": _g_mul, "__g_add": _g_add, "__g_mod": _g_mod}
_GUARDED_OPS = {ast.Pow: "__g_pow", ast.Mult: "__g_mul", ast.Add: "__g_add", ast.Mod: "__g_mod"}


FUNCTIONS: Dict[str, Any] = {
    "sin": math.sin, "cos": math.cos, "tan": math.tan, "exp": math.exp, "log": math.log,
    "sqrt": math.sqrt, "pi": math.pi, "abs": abs, "min": min, "max": max, "round": _round,
    "int": int, "float": float, "bool": bool, "sum": _sum, "clamp": _clamp,
    "random": _random.random, "uniform": _random.uniform,
    "noise": lambda a=1.0: _random.uniform(-a, a),
    "gauss": lambda sigma=1.0: _random.gauss(0, sigma),
}


ENGINE_NAMES: Tuple[str, ...] = ("t", "dt", "hour", "pv")
"""Names the engine puts into every expression's name map."""


def reserved_names(extra: Iterable[str] = ()) -> set:
    """Identifiers a point may not take: ``ENGINE_NAMES`` + ``FUNCTIONS`` (+ product-specific ``extra``)."""
    return set(ENGINE_NAMES) | set(FUNCTIONS) | set(extra)


def check_point_names(owner: str, names: Iterable[str], reserved: Optional[Iterable[str]] = None,
                      *, kind: str = "point") -> None:
    """Reject names whose expression identifier (``ident(name)``) collides with a reserved name.

    ``owner`` is used in the message (typically the device name); ``names`` is any iterable of
    point / object names; ``kind`` is the noun used in the message (``"point"``, ``"object"`` ...).
    """
    reserved = reserved_names() if reserved is None else set(reserved)
    bad = [f"{n!r}" + (f" (as {ident(n)!r})" if ident(n) != n else "")
           for n in names if ident(n) in reserved]
    if bad:
        raise ValueError(f"device {owner!r}: {kind} name {', '.join(bad)} is reserved in behavior expressions "
                         f"(reserved: {', '.join(sorted(reserved))}); rename the {kind}")


_CALLABLE_NAMES = frozenset({n for n, f in FUNCTIONS.items() if callable(f)} | {"pv"})
_VALUE_NAMES = frozenset({n for n, f in FUNCTIONS.items() if not callable(f)} | {"t", "dt", "hour"})


def _guard_tree(tree: ast.Expression) -> None:
    """Replace every ``**`` / ``*`` / ``+`` / ``%`` by a call to its guard (in place, without recursion)."""
    calls: Dict[int, ast.Call] = {}
    nodes = list(ast.walk(tree))
    for n in nodes:
        if isinstance(n, ast.BinOp) and type(n.op) in _GUARDED_OPS:
            calls[id(n)] = ast.Call(func=ast.Name(id=_GUARDED_OPS[type(n.op)], ctx=ast.Load()),
                                    args=[n.left, n.right], keywords=[])
    for n in nodes + list(calls.values()):
        for field, value in ast.iter_fields(n):
            if isinstance(value, ast.AST) and id(value) in calls:
                setattr(n, field, calls[id(value)])
            elif isinstance(value, list):
                value[:] = [calls.get(id(v), v) if isinstance(v, ast.AST) else v for v in value]
    ast.fix_missing_locations(tree)


def compile_expr(src: str) -> Callable[[Dict[str, Any]], Any]:
    """Compile a restricted expression; returns fn(names) -> value.

    Evaluation is bounded (``MAX_EXPR_LEN`` / ``MAX_INT_BITS`` / ``MAX_SEQ_LEN``): an operation that would build
    a huge number or sequence raises :class:`ExpressionError` instead of hanging the process. Constant parts
    (``9**9**9``, ``[0]*10**9``) are rejected here already, parts that depend on run-time values (``t**t**t``)
    when ``fn`` is called (the behavior's step then fails like any other behavior error).
    """
    src = str(src)
    if len(src) > MAX_EXPR_LEN:
        raise ExpressionError(f"expression too long ({len(src)} characters, limit {MAX_EXPR_LEN})")
    try:
        tree = ast.parse(src, mode="eval")
    except SyntaxError as e:
        raise ExpressionError(f"syntax error in {src!r}: {e.msg}") from None
    except (RecursionError, MemoryError):
        raise ExpressionError(f"expression too deeply nested: {src!r}") from None
    for node in ast.walk(tree):
        if not isinstance(node, _ALLOWED_NODES):
            raise ExpressionError(f"not allowed in expression {src!r}: {type(node).__name__}")
        if isinstance(node, ast.Name) and node.id.startswith("__"):
            raise ExpressionError(f"dunder names not allowed in {src!r}")
        if isinstance(node, ast.Call) and not isinstance(node.func, ast.Name):
            raise ExpressionError(f"only plain function calls allowed in {src!r}")
        if isinstance(node, ast.Constant) and isinstance(node.value, float) and not math.isfinite(node.value):
            raise ExpressionError(f"non-finite number in {src!r}")
    # A function used as a value (``pv > 3``) or a value called (``t(1)``) would only fail on every tick.
    called = {id(n.func) for n in ast.walk(tree) if isinstance(n, ast.Call)}
    for node in ast.walk(tree):
        if not isinstance(node, ast.Name):
            continue
        if id(node) in called:
            if node.id in _VALUE_NAMES:
                raise ExpressionError(f"{node.id!r} is a value, not a function; use {node.id} without (...) "
                                      f"in {src!r}")
        elif node.id in _CALLABLE_NAMES:
            hint = "pv(device, point)" if node.id == "pv" else f"{node.id}(...)"
            raise ExpressionError(f"{node.id!r} is a function; call it as {hint} in {src!r}")
    _guard_tree(tree)
    env = {"__builtins__": {}, **FUNCTIONS, **_GUARDS}
    try:
        code = compile(tree, "<expr>", "eval")
    except (RecursionError, MemoryError):
        raise ExpressionError(f"expression too deeply nested: {src!r}") from None
    # Constant parts: evaluate every maximal call / guarded operation without point or engine names now (bounded
    # by the guards),
    # so ``9**9**9`` is rejected when the behavior is set, not on the first tick. Other errors (``1/0``) are
    # left to run time, as before.
    stack: List[ast.AST] = [tree.body]
    while stack:
        node = stack.pop()
        if isinstance(node, ast.Call) and all(not isinstance(n, ast.Name) or n.id in _GUARDS or n.id in FUNCTIONS
                                              for n in ast.walk(node)):
            try:
                eval(compile(ast.Expression(body=node), "<expr>", "eval"), env, {})  # noqa: S307
            except ExpressionError as e:
                raise ExpressionError(f"{e} in {src!r}") from None
            except Exception:  # noqa: BLE001 - left to run time
                pass
            continue
        stack.extend(ast.iter_child_nodes(node))

    def run(names: Dict[str, Any]) -> Any:
        try:
            return eval(code, env, names)  # noqa: S307 - AST-whitelisted, guarded
        except ExpressionError as e:
            raise ExpressionError(f"{e} in {src!r}") from None

    return run


class Behavior:
    """Base class: step() returns the new value, or None to leave it unchanged."""

    def __init__(self, spec: Dict[str, Any]):
        self.spec = spec

    def step(self, names: Dict[str, Any], current: float, dt: float) -> Optional[float]:
        raise NotImplementedError


class Sine(Behavior):
    def __init__(self, spec):
        super().__init__(spec)
        self.lo, self.hi = float(spec.get("min", 0)), float(spec.get("max", 100))
        self.period = float(spec.get("period", 60))
        self.phase = float(spec.get("phase", 0))
        self.noise = float(spec.get("noise", 0))

    def step(self, names, current, dt):
        mid, amp = (self.hi + self.lo) / 2, (self.hi - self.lo) / 2
        v = mid + amp * math.sin(2 * math.pi * (names["t"] / self.period) + self.phase)
        return v + (_random.uniform(-self.noise, self.noise) if self.noise else 0)


class Random(Behavior):
    def step(self, names, current, dt):
        return _random.uniform(float(self.spec.get("min", 0)), float(self.spec.get("max", 100)))


class RandomWalk(Behavior):
    def step(self, names, current, dt):
        lo, hi = float(self.spec.get("min", 0)), float(self.spec.get("max", 100))
        step = float(self.spec.get("step", (hi - lo) / 50))
        v = (current if current is not None else (lo + hi) / 2) + _random.uniform(-step, step)
        return _clamp(v, lo, hi)


class Expr(Behavior):
    def __init__(self, spec):
        super().__init__(spec)
        self.fn = compile_expr(spec["expr"])

    def step(self, names, current, dt):
        return self.fn(names)


class Follow(Behavior):
    """First-order lag toward a target expression (e.g. room temperature)."""

    def __init__(self, spec):
        super().__init__(spec)
        self.target = compile_expr(spec["target"])
        self.tau = max(float(spec.get("tau", 60)), 1e-3)
        self.noise = float(spec.get("noise", 0))

    def step(self, names, current, dt):
        target = float(self.target(names))
        cur = target if current is None else float(current)
        v = cur + (target - cur) * (1 - math.exp(-dt / self.tau))
        return v + (_random.uniform(-self.noise, self.noise) if self.noise else 0)


class Ramp(Behavior):
    """Slew-rate limited tracking: moves toward ``target`` by at most ``rate`` units per (sim) second.

    ``target`` is an expression (a plain point name works too); ``rate`` is a number or an expression.
    Typical use: a PCS active power output following its setpoint (kW/s).
    """

    def __init__(self, spec):
        super().__init__(spec)
        self.target = compile_expr(spec["target"])
        self.rate = compile_expr(spec.get("rate", 1))

    def step(self, names, current, dt):
        target = float(self.target(names))
        if current is None:
            return target
        cur = float(current)
        limit = abs(float(self.rate(names))) * dt
        diff = target - cur
        if abs(diff) <= limit:
            return target
        return cur + math.copysign(limit, diff)


class Counter(Behavior):
    """Integrates a rate expression (units per second), e.g. energy from power."""

    def __init__(self, spec):
        super().__init__(spec)
        self.rate = compile_expr(spec.get("rate", 1))

    def step(self, names, current, dt):
        return float(current or 0) + float(self.rate(names)) * dt


class Pulse(Behavior):
    """Pulse counter for accumulators: adds ``rate`` pulses per second (fractions carried over).

    Wrapping (if any) is up to the product (e.g. a BACnet accumulator's max-pres-value).
    """

    def __init__(self, spec):
        super().__init__(spec)
        self.rate = compile_expr(spec.get("rate", 1))
        self.frac = 0.0

    def step(self, names, current, dt):
        x = max(0.0, float(self.rate(names))) * dt + self.frac
        n = math.floor(x)
        self.frac = x - n
        return int(current or 0) + n


# --------------------------------------------------------------------------- CSV replay

_HMS = re.compile(r"^(\d+):([0-5]?\d)(?::([0-5]?\d(?:\.\d*)?))?$")


def parse_elapsed(value: Any) -> Optional[float]:
    """``HH:MM:SS`` / ``HH:MM`` / plain seconds -> seconds; None if it is neither."""
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return float(value)
    s = str(value).strip()
    m = _HMS.match(s)
    if m:
        return int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3) or 0)
    try:
        v = float(s)
    except ValueError:
        return None
    return v if math.isfinite(v) else None


def parse_iso(value: Any) -> Optional[float]:
    """ISO 8601 datetime -> epoch seconds; None if it is not one."""
    try:
        return datetime.fromisoformat(str(value).strip().replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def fmt_elapsed(sec: float) -> str:
    sec = int(sec)
    return f"{sec // 3600:02d}:{sec // 60 % 60:02d}:{sec % 60:02d}"


class ReplayTable:
    """A parsed replay CSV: times relative to the first row (seconds) and one value list per column."""

    def __init__(self, path: Path):
        self.path = path
        try:
            with open(path, newline="", encoding="utf-8-sig") as f:
                rows = [r for r in csv.reader(f) if any(c.strip() for c in r)]
        except OSError as e:
            raise ValueError(f"replay: cannot read {path}: {e.strerror or e}") from None
        if len(rows) < 2:
            raise ValueError(f"replay: {path}: needs a header row and at least one data row")
        header = [h.strip() for h in rows[0]]
        if len(header) < 2:
            raise ValueError(f"replay: {path}: needs a timestamp column and at least one value column")
        self.columns: Dict[str, List[Any]] = {h: [] for h in header[1:] if h}
        times: List[float] = []
        self.iso = parse_elapsed(rows[1][0]) is None  # format decided by the first data row
        for n, row in enumerate(rows[1:], start=2):
            cell = row[0].strip() if row else ""
            t = parse_iso(cell) if self.iso else parse_elapsed(cell)
            if t is None:
                kind = "an ISO datetime" if self.iso else "HH:MM:SS or seconds"
                raise ValueError(f"replay: {path} line {n}: bad timestamp {cell!r} (expected {kind})")
            if times and t < times[-1]:
                raise ValueError(f"replay: {path} line {n}: timestamp {cell!r} goes backwards")
            times.append(t)
            for i, h in enumerate(header[1:], start=1):
                if not h:
                    continue
                raw = row[i].strip() if i < len(row) else ""
                col = self.columns[h]
                if raw == "":
                    if not col:
                        raise ValueError(f"replay: {path} line {n}: column {h!r} has no value")
                    col.append(col[-1])  # an empty cell holds the previous value
                    continue
                try:
                    col.append(float(raw))
                except ValueError:
                    col.append(raw)  # non-numeric text (e.g. enum labels); converted by ``coerce``
        self.t0 = times[0]
        self.times = [t - self.t0 for t in times]
        self.duration = self.times[-1]

    def column(self, name: str) -> List[Any]:
        if name not in self.columns:
            raise ValueError(f"replay: {self.path}: no column {name!r} (columns: {', '.join(self.columns)})")
        return self.columns[name]


_TABLES: Dict[Path, Tuple[Tuple[float, int], ReplayTable]] = {}


def load_table(path: Path) -> ReplayTable:
    """Parse a replay CSV once per path (shared by all points); re-parsed when the file changes."""
    path = path.resolve()
    try:
        st = path.stat()
    except OSError as e:
        raise ValueError(f"replay: cannot read {path}: {e.strerror or e}") from None
    sig = (st.st_mtime, st.st_size)
    hit = _TABLES.get(path)
    if hit and hit[0] == sig:
        return hit[1]
    table = ReplayTable(path)
    _TABLES[path] = (sig, table)
    return table


class Replay(Behavior):
    """Plays one column of a CSV time series on the simulation clock.

    Replay time 0 is the first row. It advances with the simulated time (so it follows
    ``simulation.time_scale``), starts at ``offset`` and optionally loops; past the end without
    ``loop`` the last value is held. ``discrete`` points (e.g. bool / bit / enum / binary /
    multi-state) always step-hold; ``coerce`` (optional) converts each produced value to the point's
    datatype (e.g. label -> enum int, ``active`` -> 1). Both are decided by the product from its point model.
    """

    def __init__(self, spec, base_dir: Optional[Path] = None, discrete: bool = False,
                 coerce: Optional[Callable[[Any], Any]] = None):
        super().__init__(spec)
        p = Path(str(spec["file"]))
        if not p.is_absolute():
            p = (base_dir or Path.cwd()) / p
        self.table = load_table(p)
        self.values = self.table.column(str(spec["column"]))
        mode = str(spec.get("interpolate", "linear")).lower()
        if mode not in ("linear", "step"):
            raise ValueError(f"replay: interpolate must be 'linear' or 'step', got {mode!r}")
        self.coerce = coerce
        self.linear = mode == "linear" and not discrete
        self.loop = bool(spec.get("loop", False))
        off = spec.get("offset", 0)
        o = parse_elapsed(off)
        if o is None:
            iso = parse_iso(off)
            if iso is None:
                raise ValueError(f"replay: bad offset {off!r} (HH:MM:SS, seconds or an ISO datetime)")
            if not self.table.iso:
                raise ValueError("replay: an ISO datetime offset needs a CSV with ISO timestamps")
            o = iso - self.table.t0
        self.offset = max(0.0, o)
        self.start: Optional[float] = None
        self.pos = min(self.offset, self.table.duration)

    def position(self, t: float) -> float:
        """Simulated time -> replay time (seconds from the first row)."""
        pos = self.offset + (t - self.start)
        dur = self.table.duration
        if self.loop and dur > 0:
            return pos % dur
        return min(pos, dur)

    def value_at(self, pos: float) -> Any:
        times, vals = self.table.times, self.values
        i = max(0, bisect.bisect_right(times, pos) - 1)
        if i >= len(times) - 1 or not self.linear:
            return vals[i]
        a, b = vals[i], vals[i + 1]
        t0, t1 = times[i], times[i + 1]
        if not isinstance(a, float) or not isinstance(b, float) or t1 <= t0:
            return a
        return a + (b - a) * (pos - t0) / (t1 - t0)

    def step(self, names, current, dt):
        if self.start is None:
            self.start = names["t"] - dt  # replay time `offset` = when the behavior started
        self.pos = self.position(names["t"])
        v = self.value_at(self.pos)
        return self.coerce(v) if self.coerce else v

    def progress(self) -> Dict[str, Any]:
        dur = self.table.duration
        return {"t": fmt_elapsed(self.pos), "pct": int(100 * self.pos / dur) if dur > 0 else 100}


BEHAVIORS = {
    "sine": Sine,
    "random": Random,
    "random_walk": RandomWalk,
    "expr": Expr,
    "follow": Follow,
    "ramp": Ramp,
    "counter": Counter,
    "pulse": Pulse,
    "replay": Replay,
}


def make_behavior(spec: Optional[Dict[str, Any]], base_dir: Optional[Path] = None,
                  discrete: bool = False, coerce: Optional[Callable[[Any], Any]] = None,
                  schema: Optional[List[Dict[str, Any]]] = None) -> Optional[Behavior]:
    """Build a behavior; ``base_dir`` resolves relative replay files (the config file's directory).

    ``schema`` (default :data:`BEHAVIOR_SCHEMA`) is the product's behavior schema, the same list it passes to
    ``create_app(behavior_schema=...)``; unknown parameters are checked against it (#48). A product that adds
    parameters or types passes its schema here. A type the schema does not list is not checked for unknown keys.

    ``discrete`` / ``coerce`` only affect ``replay`` (step-hold and value conversion for the point's datatype;
    the product derives both from its own point model).
    """
    if not spec:
        return None
    kind = spec.get("type")
    if kind in (None, "none", "static"):
        return None
    cls = BEHAVIORS.get(kind)
    if cls is None:
        raise ValueError(f"unknown behavior type: {kind!r} (known: {', '.join(BEHAVIORS)})")
    check_behavior_values(spec, schema)
    try:
        if cls is Replay:
            return Replay(spec, base_dir, discrete, coerce)
        return cls(spec)
    except KeyError as e:
        raise ValueError(f"behavior {kind!r} missing parameter {e}") from None


# --------------------------------------------------------------------------- parameter schema

BEHAVIOR_PARAM_KINDS = ("number", "expr", "text", "bool", "choice")
"""``number``: a float; ``expr``: a number or an expression (see :func:`compile_expr`); ``text``: a string;
``bool``: true / false; ``choice``: one of ``choices``."""


def _p(name: str, kind: str, default: Any = None, *, required: Optional[bool] = None, min: Optional[float] = None,
       max: Optional[float] = None, choices: Optional[List[str]] = None, path: bool = False) -> Dict[str, Any]:
    req = default is None if required is None else required
    return {"name": name, "kind": kind, "default": default, "required": req, "min": min, "max": max,
            "choices": choices, "path": path}


# Parameters of every BEHAVIORS type, read off the classes above (keep both in sync; tests check the type list).
# ``default`` is the value the class uses when the key is missing (None + required = the class needs it;
# None + not required = computed, e.g. random_walk ``step`` = (max - min) / 50). ``path``: the value is a file
# path, relative paths resolve against the config file's directory.
BEHAVIOR_SCHEMA: List[Dict[str, Any]] = [
    {"type": "sine", "params": [_p("min", "number", 0), _p("max", "number", 100), _p("period", "number", 60),
                                _p("phase", "number", 0), _p("noise", "number", 0)]},
    {"type": "random", "params": [_p("min", "number", 0), _p("max", "number", 100)]},
    {"type": "random_walk", "params": [_p("min", "number", 0), _p("max", "number", 100),
                                       _p("step", "number", required=False)]},
    {"type": "expr", "params": [_p("expr", "expr")]},
    {"type": "follow", "params": [_p("target", "expr"), _p("tau", "number", 60), _p("noise", "number", 0)]},
    {"type": "ramp", "params": [_p("target", "expr"), _p("rate", "expr", 1)]},
    {"type": "counter", "params": [_p("rate", "expr", 1)]},
    {"type": "pulse", "params": [_p("rate", "expr", 1)]},
    {"type": "replay", "params": [_p("file", "text", path=True), _p("column", "text"),
                                  _p("interpolate", "choice", "linear", choices=["linear", "step"]),
                                  _p("loop", "bool", False), _p("offset", "text", 0)]},
]

NO_BEHAVIOR = ("none", "static")
"""``type`` values meaning "no behavior" (as in :func:`make_behavior`)."""


def _is_number(v: Any) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def _non_finite(value: Any, where: str) -> List[str]:
    """Messages for every non-finite float (``inf`` / ``-inf`` / ``nan``) in ``value``, nested values included."""
    out: List[str] = []
    stack = [value]
    while stack:
        v = stack.pop()
        if isinstance(v, float) and not math.isfinite(v):
            out.append(f"{where} must not contain a non-finite number, got {v!r}")
        elif isinstance(v, dict):
            stack.extend(v.keys())
            stack.extend(v.values())
        elif isinstance(v, (list, tuple, set)):
            stack.extend(v)
    return out


def _relation_errors(kind: str, nums: Dict[str, float]) -> List[str]:
    """Checks that involve a parameter's sign or two parameters (values already parsed, defaults filled in)."""
    errors: List[str] = []
    if kind == "sine" and "period" in nums and nums["period"] <= 0:
        errors.append(f"sine: 'period' must be > 0, got {nums['period']:g}")
    if kind in ("random", "random_walk") and "min" in nums and "max" in nums and nums["min"] > nums["max"]:
        errors.append(f"{kind}: 'min' ({nums['min']:g}) must be <= 'max' ({nums['max']:g})")
    return errors


def _unknown_param_msg(kind: str, key: Any, known: Iterable[str]) -> str:
    """``unknown parameter 'perod' (did you mean 'period'?; known: ...)`` (#48)."""
    known = list(known)
    close = difflib.get_close_matches(str(key), known, n=1)
    hint = f"did you mean {close[0]!r}?; " if close else ""
    return f"{kind}: unknown parameter {key!r} ({hint}known: {', '.join(known) or 'none'})"


def check_behavior_values(spec: Dict[str, Any], schema: Optional[List[Dict[str, Any]]] = None) -> None:
    """Value checks :func:`make_behavior` runs on every spec (also one read from a config file, which may not have
    gone through :func:`validate_behavior`): no non-finite number anywhere, ``sine.period`` > 0 and
    ``random`` / ``random_walk`` ``min`` <= ``max``, and no unknown parameter (with a did-you-mean hint, #48). Raises ``ValueError`` listing every problem."""
    kind = str(spec.get("type"))
    errors = _non_finite(spec, kind)
    entry = next((s for s in (BEHAVIOR_SCHEMA if schema is None else schema) if s["type"] == kind), None)
    if entry is not None:  # a type the schema does not describe is the product's own: no unknown-key check
        known = [p["name"] for p in entry["params"]]
        errors += [_unknown_param_msg(kind, k, known) for k in spec if k != "type" and k not in known]
    nums: Dict[str, float] = {}
    for s in BEHAVIOR_SCHEMA:
        if s["type"] != kind:
            continue
        for p in s["params"]:
            if p["kind"] != "number":
                continue
            v = spec.get(p["name"], p["default"])
            try:
                if v is not None and not isinstance(v, bool):
                    nums[p["name"]] = float(v)
            except (TypeError, ValueError, OverflowError):
                errors.append(f"{kind}: {p['name']!r} must be a finite number, got {v!r}")
    errors += _relation_errors(kind, {k: x for k, x in nums.items() if math.isfinite(x)})
    if errors:
        err = ValueError("; ".join(errors))
        err.errors = errors  # type: ignore[attr-defined]
        raise err


def validate_behavior(spec: Any, schema: Optional[List[Dict[str, Any]]] = None) -> Optional[Dict[str, Any]]:
    """Check a behavior spec against ``schema`` (default :data:`BEHAVIOR_SCHEMA`); returns the spec, or ``None``
    for no behavior (``None`` / ``{}`` / type ``none`` / ``static``).

    Checks the type, required parameters, the kind of every known parameter (numeric strings count as numbers,
    expression strings are compiled), ``min`` / ``max`` and ``choices``, the relations between parameters
    (``sine.period`` > 0, ``random`` / ``random_walk`` ``min`` <= ``max``, see :func:`check_behavior_values`),
    and rejects keys the schema does not know and non-finite numbers (``inf`` / ``nan``) anywhere in the spec.
    Raises ``ValueError`` listing every problem (``.errors``: the list); nothing is applied by this function.
    """
    if spec is None or spec == {}:
        return None
    if not isinstance(spec, dict):
        raise ValueError("behavior must be an object with a 'type'")
    kind = spec.get("type")
    if kind in (None,) + NO_BEHAVIOR:
        return None
    types = {s["type"]: s for s in (BEHAVIOR_SCHEMA if schema is None else schema)}
    if kind not in types:
        raise ValueError(f"unknown behavior type: {kind!r} (known: {', '.join(types)})")
    errors: List[str] = []
    pkinds = {p["name"]: p["kind"] for p in types[kind]["params"]}
    for key, v in spec.items():
        if key != "type" and key not in pkinds:
            errors.append(_unknown_param_msg(kind, key, pkinds))
        if pkinds.get(key) not in ("number", "expr"):  # those two check their own value below
            errors += _non_finite(v, f"{kind}: {key!r}")
    nums: Dict[str, float] = {}
    for p in types[kind]["params"]:
        name, v = p["name"], spec.get(p["name"])
        if v is None or (isinstance(v, str) and not v.strip() and p["kind"] != "text"):
            if p.get("required"):
                errors.append(f"{kind}: {name!r} is required")
            elif p["kind"] == "number" and _is_number(p.get("default")):
                nums[name] = float(p["default"])
            continue
        k = p["kind"]
        num: Optional[float] = None
        if k == "number":
            try:
                num = float(v) if not isinstance(v, bool) else None
            except (TypeError, ValueError, OverflowError):
                num = None
            if num is None or not math.isfinite(num):
                errors.append(f"{kind}: {name!r} must be a finite number, got {v!r}")
                continue
            nums[name] = num
        elif k == "expr":
            if _is_number(v):
                try:
                    num = float(v)
                except OverflowError:
                    num = math.inf
                if not math.isfinite(num):
                    errors.append(f"{kind}: {name!r} must be a finite number or an expression, got {v!r}")
                    continue
            elif isinstance(v, str):
                try:
                    compile_expr(v)
                except ExpressionError as e:
                    errors.append(f"{kind}: {name!r}: {e}")
                continue
            else:
                errors.append(f"{kind}: {name!r} must be a number or an expression, got {v!r}")
                continue
        elif k == "bool":
            if not isinstance(v, bool):
                errors.append(f"{kind}: {name!r} must be true or false, got {v!r}")
            continue
        elif k == "choice":
            if v not in (p.get("choices") or ()):
                errors.append(f"{kind}: {name!r} must be one of {', '.join(map(str, p.get('choices') or ()))}, "
                              f"got {v!r}")
            continue
        elif k == "text":
            if not isinstance(v, (str, int, float)) or isinstance(v, bool) or (p.get("required") and not str(v).strip()):
                errors.append(f"{kind}: {name!r} must be text, got {v!r}")
            continue
        if num is not None and p.get("min") is not None and num < p["min"]:
            errors.append(f"{kind}: {name!r} must be >= {p['min']}, got {v!r}")
        if num is not None and p.get("max") is not None and num > p["max"]:
            errors.append(f"{kind}: {name!r} must be <= {p['max']}, got {v!r}")
    errors += _relation_errors(str(kind), nums)
    if errors:
        err = ValueError("; ".join(errors))
        err.errors = errors  # type: ignore[attr-defined]
        raise err
    return spec
