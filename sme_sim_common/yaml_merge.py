"""Format-preserving YAML write-back (sme-sim-common#21).

:func:`merge_yaml_text` turns "the current config text" plus "the new config data" into new text in which only the
nodes whose *value* changed are rewritten: comments, key order, quoting, flow / block style and indentation of
everything else stay byte for byte.

* The semantic diff is computed with PyYAML (``yaml.safe_load``, YAML 1.1: unquoted ``on`` / ``off`` are bools,
  ``8:30`` is sexagesimal 510, ``2026-01-01`` is a date), the same parser that loads the config.
* Positions come from the same parser (``yaml.compose``: every node carries its start / end mark), and the edits are
  text splices: a changed scalar is replaced in place (keeping its quote style when it was quoted), a removed key /
  list item is cut together with the comment lines right above it, a new key / item is inserted after its predecessor,
  and a node whose shape changed (scalar <-> collection, block scalar, ...) is rewritten as a whole entry.
* List items are aligned by identity: a key (or a tuple of keys) registered for the list's path, else ``name`` or
  ``id`` when every item has a unique one, else by value (a reordering, or the longest common subsequence when the
  lengths differ), else by index. An item that disappeared and one that appeared at the same place (between the
  same matched neighbours) are taken as one edited item, e.g. a renamed identity key. A reordered block list moves
  the items' text with their comment lines (sme-sim-common#33).
* New content is dumped with PyYAML using the file's indentation (mapping indent, indented / indentless lists).
* Values are compared type-aware (:func:`_eq`): ``1``, ``1.0`` and ``True`` are different values, so a change of
  type alone is written back (sme-sim-common#32).
* The result is checked: ``yaml.safe_load(result) == new data`` (type-aware, after mask resolution). If not, or the
  base text is empty / JSON / not a YAML mapping / does not parse, the plain
  :func:`sme_sim_common.config.dump_yaml` output of the new data is returned instead (comments are then lost).
"""

from __future__ import annotations

import bisect
import copy
import datetime as _dt
import json
import logging
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Tuple, Union

import yaml
from pydantic import BaseModel
from yaml.nodes import MappingNode, Node, ScalarNode, SequenceNode

__all__ = ["merge_yaml_text", "config_data", "IdentityKeys", "AUTO_IDENTITY_KEYS"]

log = logging.getLogger("sme_sim_common.yaml_merge")

#: Path of a list -> identity key of its items, or a tuple of keys (composite identity). Paths join mapping keys
#: with ``.`` and step into list items with ``[]``: ``"devices"``, ``"devices[].objects"``,
#: ``"mini_csms.auth.credentials"``, ``"chargers[].variables"``.
IdentityKeys = Mapping[str, Union[str, Sequence[str]]]

#: Keys tried, in order, for lists without a registered identity key.
AUTO_IDENTITY_KEYS: Tuple[str, ...] = ("name", "id")

_MISSING = object()
_PLAIN_TYPES = (bool, int, float, str)
_KEY_MARK = "__sme_sim_common_merge_key__"


class _Fallback(Exception):
    """The text cannot be edited in place: dump the new data instead."""


# ---------------------------------------------------------------------------------------------------- model -> dict


def config_data(obj: Any) -> Any:
    """The data of a config to hand to :func:`merge_yaml_text`: for a pydantic model only the fields that were set
    (``exclude_unset``, ``exclude_none``), so defaults are not spelled out and template overrides stay minimal.

    Values keep the types YAML has natively (``bool`` / ``int`` / ``float`` / ``str`` / ``date`` / ``datetime``);
    anything else (enums, paths, decimals, times, ...) takes its JSON-mode form. A nested model that was edited in
    place (``cfg.simulation.running = False``) is kept although its parent never marked the field as set
    (sme-sim-common#17), unless its data equals the field's default. Anything that is not a model is returned as is.
    """
    if not isinstance(obj, BaseModel):
        return obj
    return _model_data(obj)


def _model_data(m: BaseModel) -> Any:
    data = _plain(m.model_dump(mode="python", exclude_unset=True, exclude_none=True),
                  m.model_dump(mode="json", exclude_unset=True, exclude_none=True))
    if isinstance(data, dict):
        _add_touched(m, data)
    return data


def _add_touched(m: BaseModel, data: dict) -> None:
    fields = type(m).model_fields
    for name, field in fields.items():
        v = getattr(m, name, None)
        if isinstance(v, BaseModel):
            if name in data:
                if isinstance(data[name], dict):
                    _add_touched(v, data[name])
                continue
            sub = _model_data(v)
            if not sub:
                continue
            try:
                default = field.get_default(call_default_factory=True)
            except Exception:  # noqa: BLE001 - a factory needing validated data, ...
                default = _MISSING
            if isinstance(default, BaseModel) and _eq(_model_data(default), sub):
                continue
            data[name] = sub
        elif isinstance(v, (list, tuple)) and isinstance(data.get(name), list) and len(v) == len(data[name]):
            for item, sub in zip(v, data[name]):
                if isinstance(item, BaseModel) and isinstance(sub, dict):
                    _add_touched(item, sub)


def _plain(py: Any, js: Any) -> Any:
    if isinstance(py, dict) and isinstance(js, dict) and len(py) == len(js):
        return {(pk if type(pk) in _PLAIN_TYPES else jk): _plain(pv, jv)
                for (pk, pv), (jk, jv) in zip(py.items(), js.items())}
    if isinstance(py, (list, tuple)) and isinstance(js, list) and len(py) == len(js):
        return [_plain(p, j) for p, j in zip(py, js)]
    if py is None or type(py) in _PLAIN_TYPES or type(py) in (_dt.date, _dt.datetime):
        return py
    return js


# ---------------------------------------------------------------------------------------------------- public API


def merge_yaml_text(base_text: Optional[str], new_data: Any, keys: Optional[IdentityKeys] = None, *,
                    mask: Optional[str] = None, normalize: Optional[Callable[[Any], Any]] = None,
                    donor: Optional[str] = None) -> str:
    """Return YAML text for ``new_data`` that keeps the layout of ``base_text`` wherever the data did not change.

    ``base_text`` is the product's current config text (``engine.config_text``: what the user last loaded, PUT or
    imported), not the file on disk. ``new_data`` is a dict (a pydantic model is turned into one with
    :func:`config_data`); ``keys`` maps list paths to identity keys (see :data:`IdentityKeys`).

    ``mask``: placeholder of a masked secret (e.g. ``"********"``). A value of ``new_data`` equal to it means
    "unchanged": the value from ``base_text`` is kept (and the key is left out when there is none), so the
    placeholder never reaches the text.

    ``normalize``: the product's view of a config, e.g.
    ``lambda d: Config.model_validate(d).model_dump(mode="json", exclude_defaults=True)``. When given, what counts
    as changed is decided on ``normalize(old)`` vs ``normalize(new)``: a path whose normalized value is the same
    keeps the text as written even if the raw data differs (``60`` in the file, ``"60"`` after a coercing
    validator; defaults spelled out by a ``model_dump()`` rebuild are not added), and only paths that really changed
    take the raw value of ``new_data``. If ``normalize`` raises, it is ignored.

    ``donor``: an older text of the same config (e.g. from before a device was deleted). A list item that is
    inserted and equals an item of a block list of ``donor`` is copied from there as written, with its comment
    lines, instead of being dumped (undo of a delete, sme-sim-common#28). Unusable donors are ignored.

    Guarantee: ``yaml.safe_load(result) == new_data``, compared type-aware (``1`` / ``1.0`` / ``True`` differ; after
    mask resolution; with ``normalize``, the written data is the blend described above, which normalizes like
    ``new_data``). Without a usable base (empty, not a mapping, unparsable) or when an in-place edit cannot be
    verified, the result is the plain
    :func:`~sme_sim_common.config.dump_yaml` of the data. Byte order mark and CRLF line ends of the base are kept.

    JSON base (a ``.json`` config file, sme-sim-common#29): the result is JSON text again, so the file stays loadable
    as JSON. It is returned unchanged when the data did not change; otherwise the data is serialized with the key
    order of the base (new keys after the known ones), its indent (compact when the base is one line), its
    ``\\uXXXX`` escaping of non-ASCII text and its final newline. Comments do not exist in JSON; there the guarantee
    is ``json.loads(result) == new_data`` with dates / datetimes written as ISO strings.
    """
    if isinstance(new_data, BaseModel):
        new_data = config_data(new_data)
    ks: Dict[str, Tuple[str, ...]] = {p: ((k,) if isinstance(k, str) else tuple(k)) for p, k in (keys or {}).items()}
    text = base_text or ""
    bom = text.startswith("﻿")
    if bom:
        text = text[1:]
    crlf = "\r\n" in text
    if crlf:
        text = text.replace("\r\n", "\n")

    old: Any = _MISSING
    json_base = bool(text.strip()) and _is_json(text)
    if json_base:
        old = json.loads(text)
    elif text.strip():
        try:
            old = yaml.safe_load(text)
        except yaml.YAMLError:
            old = _MISSING
    eff = _unmask(None if old is _MISSING else old, new_data, "", ks, mask)
    if eff is _MISSING:
        eff = {}
    if normalize is not None and isinstance(old, dict) and isinstance(eff, dict):
        try:
            on, nn = normalize(copy.deepcopy(old)), normalize(copy.deepcopy(eff))
        except Exception:  # noqa: BLE001 - an invalid base / data: compare the raw data
            log.debug("normalize failed; comparing raw data", exc_info=True)
        else:
            blended = _blend(old, eff, on, nn, "", ks)
            eff = {} if blended is _MISSING else blended

    if json_base:  # #29: a JSON file stays JSON
        if old == eff:
            return base_text or ""
        out = _dump_json(old, eff, text)
        if crlf:
            out = out.replace("\n", "\r\n")
        return ("﻿" if bom else "") + out

    out: Optional[str] = None
    if isinstance(old, dict) and isinstance(eff, dict) and eff:
        if _eq(old, eff):
            return base_text or ""
        try:
            out = _Merger(text, ks, _donor_items(donor)).run(old, eff)
            if not _eq(yaml.safe_load(out), eff):
                log.debug("in-place YAML merge did not round-trip; dumping the whole document")
                out = None
        except _Fallback:
            out = None
        except Exception:  # noqa: BLE001 - never lose a save over the layout
            log.debug("in-place YAML merge failed; dumping the whole document", exc_info=True)
            out = None
    if out is None:
        out = _dump(eff)
    if crlf:
        out = out.replace("\n", "\r\n")
    return ("﻿" if bom else "") + out


def _dump(data: Any) -> str:
    return yaml.safe_dump(data, allow_unicode=True, sort_keys=False)


def _dump_json(old: Any, new: Any, text: str) -> str:
    """``new`` as JSON in the style of the JSON ``text`` (whose data is ``old``): key order, indent, escaping and
    final newline of ``text`` (sme-sim-common#29)."""
    indent: Union[int, str, None] = None
    body = text.strip()
    if "\n" in body:
        indent = 2
        for line in body.split("\n")[1:]:
            stripped = line.lstrip(" \t")
            if stripped and len(stripped) < len(line):
                lead = line[:len(line) - len(stripped)]
                indent = "\t" if lead.startswith("\t") else len(lead)
                break
    ascii_only = "\\u" in text and text.isascii()
    out = json.dumps(_json_order(old, new), indent=indent, ensure_ascii=ascii_only, default=_json_default)
    return out + "\n" if text.endswith("\n") else out


def _json_order(old: Any, new: Any) -> Any:
    """``new`` with the dict keys of ``old`` first, in their order (lists aligned by index)."""
    if isinstance(new, dict):
        o = old if isinstance(old, dict) else {}
        keys = [k for k in o if k in new] + [k for k in new if k not in o]
        return {k: _json_order(o.get(k), new[k]) for k in keys}
    if isinstance(new, (list, tuple)):
        o = old if isinstance(old, list) else []
        return [_json_order(o[i] if i < len(o) else None, v) for i, v in enumerate(new)]
    return new


def _json_default(v: Any) -> Any:
    if isinstance(v, (_dt.date, _dt.datetime, _dt.time)):
        return v.isoformat()
    raise TypeError(f"{type(v).__name__} is not JSON serializable")


def _is_json(text: str) -> bool:
    s = text.lstrip()
    if not s.startswith(("{", "[")):
        return False
    try:
        json.loads(s)
    except ValueError:
        return False
    return True


# ---------------------------------------------------------------------------------------------------- alignment


def _join(path: str, key: Any) -> str:
    return f"{path}.{key}" if path else str(key)


def _index(items: list, ks: Tuple[str, ...], strict: bool) -> Optional[dict]:
    if not all(isinstance(it, dict) for it in items):
        return None
    if strict and not all(all(k in it for k in ks) for it in items):
        return None
    out: dict = {}
    try:
        for i, it in enumerate(items):
            ident = tuple((type(v), v) for v in (it.get(k) for k in ks))  # type-aware: 1 is not 1.0
            if ident in out:
                return None
            out[ident] = i
    except TypeError:  # unhashable identity value
        return None
    return out


def _align(path: str, old: list, new: list, keys: Mapping[str, Tuple[str, ...]],
           loose: bool = False) -> List[Optional[int]]:
    """For every item of ``new`` the index of the same item in ``old`` (``None`` = new item).

    Items are matched by identity key (registered or auto), else by index when the lengths match, else not at all.
    ``loose`` (text merge only, sme-sim-common#33) matches more, so that the text of an item and its comments are
    kept: without identity keys, a pure permutation is matched by value, any other change by the longest common
    subsequence of values (type-aware); then :func:`_pair_gaps` pairs the items left over.
    """
    spec = keys.get(path)
    for ks, strict in ([(spec, False)] if spec else [((k,), True) for k in AUTO_IDENTITY_KEYS]):
        oi, ni = _index(old, ks, strict), _index(new, ks, strict)
        if oi is not None and ni is not None and (old or new):
            pairs = [oi.get(ident) for ident in ni]
            return _pair_gaps(pairs, old, new) if loose else pairs
    if not loose:
        return list(range(len(new))) if len(old) == len(new) else [None] * len(new)
    ok, nk = [_ckey(v) for v in old], [_ckey(v) for v in new]
    if len(old) == len(new):
        if ok != nk and sorted(map(repr, ok)) == sorted(map(repr, nk)):  # same values, other order: follow values
            free: Dict[str, List[int]] = {}
            for i, k in enumerate(ok):
                free.setdefault(repr(k), []).append(i)
            return [free[repr(k)].pop(0) for k in nk]
    # equal values stay matched (off the common subsequence they are moves); the rest is paired by place (an
    # in-place edit pairs by index, as without ``loose``)
    pairs = _lcs(ok, nk)
    free = {}
    for i in sorted(set(range(len(old))) - set(pairs)):  # type: ignore[arg-type]
        free.setdefault(repr(ok[i]), []).append(i)
    for j, i in enumerate(pairs):
        if i is None and free.get(repr(nk[j])):
            pairs[j] = free[repr(nk[j])].pop(0)
    return _pair_gaps(pairs, old, new)


def _ckey(v: Any) -> Any:
    """Hashable, type-aware key of a value: equal keys <=> :func:`_eq` values (NaN aside)."""
    if isinstance(v, dict):
        return ("map", tuple(sorted(((_ckey(k), _ckey(x)) for k, x in v.items()), key=repr)))
    if isinstance(v, (list, tuple)):
        return ("seq", tuple(_ckey(x) for x in v))
    try:
        hash(v)
    except TypeError:
        return (type(v).__name__, repr(v))
    return (type(v).__name__, v)


def _lcs(a: list, b: list) -> List[Optional[int]]:
    """For every item of ``b`` its index in ``a`` along a longest common subsequence (``None`` = not in it)."""
    out: List[Optional[int]] = [None] * len(b)
    lo = 0
    while lo < len(a) and lo < len(b) and a[lo] == b[lo]:
        out[lo] = lo
        lo += 1
    ha, hb = len(a), len(b)
    while ha > lo and hb > lo and a[ha - 1] == b[hb - 1]:
        ha, hb = ha - 1, hb - 1
        out[hb] = ha
    n, m = ha - lo, hb - lo
    dp = [[0] * (m + 1) for _ in range(n + 1)]
    for i in range(n - 1, -1, -1):
        for j in range(m - 1, -1, -1):
            dp[i][j] = dp[i + 1][j + 1] + 1 if a[lo + i] == b[lo + j] else max(dp[i + 1][j], dp[i][j + 1])
    i = j = 0
    while i < n and j < m:
        if a[lo + i] == b[lo + j]:
            out[lo + j] = lo + i
            i, j = i + 1, j + 1
        elif dp[i + 1][j] >= dp[i][j + 1]:
            i += 1
        else:
            j += 1
    return out


def _pair_gaps(pairs: List[Optional[int]], old: list, new: list) -> List[Optional[int]]:
    """Take an item that disappeared and one that appeared at the same place as one edited item (e.g. its identity
    key renamed, sme-sim-common#33): a run of unmatched new items between two matched neighbours (or the list ends)
    is paired one by one with the unmatched old items between the same neighbours in ``old``, when both runs have
    the same length and the paired items are both mappings or both not. Anything else stays unpaired.
    """
    used = {i for i in pairs if i is not None}
    j = 0
    while j < len(new):
        if pairs[j] is not None:
            j += 1
            continue
        j1 = j
        while j1 < len(new) and pairs[j1] is None:
            j1 += 1
        a = pairs[j - 1] if j > 0 else -1
        b = pairs[j1] if j1 < len(new) else len(old)
        if a is not None and b is not None and a < b:
            gone = [i for i in range(a + 1, b) if i not in used]
            if len(gone) == j1 - j and all(isinstance(old[i], dict) == isinstance(new[k], dict)
                                           for i, k in zip(gone, range(j, j1))):
                for i, k in zip(gone, range(j, j1)):
                    pairs[k] = i
                    used.add(i)
        j = j1
    return pairs


def _lis(seq: List[int]) -> List[int]:
    """A longest increasing subsequence of ``seq`` (distinct values)."""
    tails: List[int] = []  # positions in seq
    prev = [-1] * len(seq)
    for p, x in enumerate(seq):
        k = bisect.bisect_left([seq[t] for t in tails], x)
        if k:
            prev[p] = tails[k - 1]
        if k == len(tails):
            tails.append(p)
        else:
            tails[k] = p
    out: List[int] = []
    p = tails[-1] if tails else -1
    while p >= 0:
        out.append(seq[p])
        p = prev[p]
    return out[::-1]


def _unmask(old: Any, new: Any, path: str, keys: Mapping[str, Tuple[str, ...]], mask: Optional[str]) -> Any:
    if mask is None:
        return new
    if isinstance(new, str) and new == mask:
        return old if old is not None else _MISSING
    if isinstance(new, dict):
        o = old if isinstance(old, dict) else {}
        out = {}
        for k, v in new.items():
            r = _unmask(o.get(k), v, _join(path, k), keys, mask)
            if r is not _MISSING:
                out[k] = r
        return out
    if isinstance(new, list):
        o = old if isinstance(old, list) else []
        pairs = _align(path, o, new, keys)
        res = []
        for v, i in zip(new, pairs):
            r = _unmask(o[i] if i is not None else None, v, path + "[]", keys, mask)
            if r is not _MISSING:
                res.append(r)
        return res
    return new


def _blend(o: Any, n: Any, on: Any, nn: Any, path: str, keys: Mapping[str, Tuple[str, ...]]) -> Any:
    """Data to write: ``o`` (old raw) where the normalized values agree, else ``n`` (new raw). ``_MISSING`` = absent."""
    if _same(on, nn):
        return o
    if isinstance(o, dict) and isinstance(n, dict) and isinstance(on, dict) and isinstance(nn, dict):
        out = {}
        for k in list(o) + [k for k in n if k not in o]:
            r = _blend(o.get(k, _MISSING), n.get(k, _MISSING), on.get(k, _MISSING), nn.get(k, _MISSING),
                       _join(path, k), keys)
            if r is not _MISSING:
                out[k] = r
        return out
    if (isinstance(o, list) and isinstance(n, list) and isinstance(on, list) and isinstance(nn, list)
            and len(on) == len(o) and len(nn) == len(n)):
        out_l = []
        for j, i in enumerate(_align(path, o, n, keys)):
            if i is None:
                out_l.append(n[j])
                continue
            r = _blend(o[i], n[j], on[i], nn[j], path + "[]", keys)
            if r is not _MISSING:
                out_l.append(r)
        return out_l
    return n


def _same(a: Any, b: Any) -> bool:
    return (a is _MISSING and b is _MISSING) or (a is not _MISSING and b is not _MISSING and _eq(a, b))


def _eq(a: Any, b: Any) -> bool:
    """Deep equality that also compares types (sme-sim-common#32): ``1``, ``1.0`` and ``True`` differ, at any depth
    (``==`` treats them as equal, so a change of type alone would not be written back). Mapping keys are compared
    type-aware too; a NaN equals a NaN."""
    if type(a) is not type(b):
        return False
    if isinstance(a, dict):
        if len(a) != len(b):
            return False
        bm = {(type(k), k): v for k, v in b.items()}
        return all((type(k), k) in bm and _eq(v, bm[(type(k), k)]) for k, v in a.items())
    if isinstance(a, (list, tuple)):
        return len(a) == len(b) and all(_eq(x, y) for x, y in zip(a, b))
    if isinstance(a, float) and a != a:
        return b != b
    return bool(a == b)


# ---------------------------------------------------------------------------------------------------- text merge


def _donor_items(donor: Optional[str]) -> List[Tuple[Any, str]]:
    """``(value, text)`` of every block list item of ``donor`` that owns its lines; ``text`` is the item with its
    leading / trailing comment lines, shifted so that its ``-`` is at column 0."""
    if not donor:
        return []
    text = donor.lstrip("﻿").replace("\r\n", "\n")
    out: List[Tuple[Any, str]] = []
    try:
        m = _Merger(text, {})
        root = yaml.compose(m.text, Loader=yaml.SafeLoader)
    except Exception:  # noqa: BLE001 - not YAML: no donor
        return []

    def walk(n: Optional[Node]) -> None:
        if isinstance(n, MappingNode):
            for _k, v in n.value:
                walk(v)
        elif isinstance(n, SequenceNode):
            for it in n.value:
                walk(it)
            if n.flow_style:
                return
            for it in n.value:
                dash = m._dash(it)
                if dash is None or not m._owns_line(dash):
                    continue
                col = m._col(dash)
                first = m._lead_start(m._line(dash), col)
                last = m._trail_end(m._last_line(it), col)
                lines = m.lines[first:last + 1]
                if any(ln.strip() and m._indent_of(ln) < col for ln in lines):
                    continue
                frag = "".join(ln[col:] if ln.strip() else ln for ln in lines)
                try:
                    val = yaml.safe_load(frag)
                except yaml.YAMLError:
                    continue
                if isinstance(val, list) and len(val) == 1:
                    out.append((val[0], frag))

    walk(root)
    return out


class _Merger:
    def __init__(self, text: str, keys: Mapping[str, Tuple[str, ...]],
                 donor: Optional[List[Tuple[Any, str]]] = None):
        if not text.endswith("\n"):
            text += "\n"
        self.text = text
        self.keys = keys
        self.lines = text.splitlines(keepends=True)
        self.starts = [0]
        for ln in self.lines:
            self.starts.append(self.starts[-1] + len(ln))
        self.edits: List[Tuple[int, int, int, int, str]] = []  # (start, kind, seq, end, text); kind 0 insert 1 cut
        self.constructor = yaml.SafeLoader("")
        self.indent = 2
        self.indentless = True
        self.donor = donor or []

    # ---- driver

    def run(self, old: dict, new: dict) -> str:
        root = yaml.compose(self.text, Loader=yaml.SafeLoader)
        if not isinstance(root, MappingNode) or root.flow_style:
            raise _Fallback()
        self._detect_style(root)
        self._merge(root, old, new, "", None)
        return self._apply()

    def _apply(self) -> str:
        out = self.text
        for start, _kind, _seq, end, s in sorted(self.edits, reverse=True):
            out = out[:start] + s + out[end:]
        return out

    # ---- style

    def _detect_style(self, root: Node) -> None:
        indents: Dict[int, int] = {}
        seq_votes = [0, 0]  # [indentless, indented]

        def walk(n: Node) -> None:
            if isinstance(n, MappingNode):
                for k, v in n.value:
                    if not n.flow_style and isinstance(v, MappingNode) and not v.flow_style and v.value:
                        d = v.value[0][0].start_mark.column - k.start_mark.column
                        if d > 0:
                            indents[d] = indents.get(d, 0) + 1
                    if not n.flow_style and isinstance(v, SequenceNode) and not v.flow_style and v.value:
                        dash = self._dash(v.value[0])
                        if dash is not None:
                            seq_votes[0 if self._col(dash) == k.start_mark.column else 1] += 1
                    walk(v)
            elif isinstance(n, SequenceNode):
                for it in n.value:
                    walk(it)

        walk(root)
        if indents:
            best = max(indents, key=lambda d: indents[d])
            if 2 <= best <= 9:
                self.indent = best
        self.indentless = seq_votes[0] >= seq_votes[1]

    def _dumper(self) -> type:
        keep_indentless = self.indentless

        class D(yaml.SafeDumper):
            def increase_indent(self, flow: bool = False, indentless: bool = False) -> None:  # type: ignore[override]
                return super().increase_indent(flow, indentless if keep_indentless else False)

        def str_rep(dumper: yaml.SafeDumper, s: str) -> Any:
            if "\n" in s.rstrip("\n"):
                return dumper.represent_scalar("tag:yaml.org,2002:str", s, style="|")
            return dumper.represent_str(s)

        D.add_representer(str, str_rep)
        return D

    def _block(self, data: Any) -> str:
        return yaml.dump(data, Dumper=self._dumper(), allow_unicode=True, sort_keys=False, default_flow_style=False,
                         indent=self.indent, width=1 << 20)

    def _inline(self, value: Any, style: Optional[str] = None) -> Optional[str]:
        """One-line flow rendering of ``value`` (``None`` when it needs several lines)."""
        cands = []
        if style in ('"', "'") and isinstance(value, str):
            cands.append(style)
        cands.append(None)
        for st in cands:
            s = yaml.dump(value, Dumper=yaml.SafeDumper, allow_unicode=True, sort_keys=False, default_flow_style=True,
                          default_style=st, width=1 << 20)
            if s.endswith("\n...\n"):
                s = s[:-5]
            s = s.rstrip("\n")
            if "\n" in s or not s:
                continue
            try:
                if _eq(yaml.safe_load(s), value):
                    return s
            except yaml.YAMLError:
                continue
        return None

    # ---- positions

    def _line(self, idx: int) -> int:
        return bisect.bisect_right(self.starts, idx) - 1

    def _col(self, idx: int) -> int:
        return idx - self.starts[self._line(idx)]

    def _owns_line(self, idx: int) -> bool:
        return self.text[self.starts[self._line(idx)]:idx].strip() == ""

    def _dash(self, item: Node) -> Optional[int]:
        """Index of the ``-`` of a block sequence item."""
        j = item.start_mark.index - 1
        while j >= 0 and self.text[j] in " \t\n":
            j -= 1
        return j if j >= 0 and self.text[j] == "-" else None

    def _last_line(self, node: Node) -> int:
        if isinstance(node, ScalarNode) or node.flow_style or not node.value:
            m = node.end_mark
            line = m.line if m.column > 0 or m.index == node.start_mark.index else m.line - 1
            return max(line, node.start_mark.line)
        if isinstance(node, MappingNode):
            k, v = node.value[-1]
            return max(k.start_mark.line, self._last_line(v))
        return self._last_line(node.value[-1])

    @staticmethod
    def _indent_of(line: str) -> int:
        return len(line) - len(line.lstrip(" "))

    def _is_comment(self, n: int) -> bool:
        return 0 <= n < len(self.lines) and self.lines[n].lstrip().startswith("#")

    def _lead_start(self, line: int, col: int) -> int:
        """First line of the comment block right above ``line`` written at column ``col`` (``line`` if none)."""
        while self._is_comment(line - 1) and self._indent_of(self.lines[line - 1]) == col:
            line -= 1
        return line

    def _trail_end(self, line: int, col: int) -> int:
        """Last line of the entry ending at ``line``, including comment lines indented deeper than ``col``."""
        while self._is_comment(line + 1) and self._indent_of(self.lines[line + 1]) > col:
            line += 1
        return line

    # ---- edits

    def _edit(self, start: int, end: int, s: str) -> None:
        self.edits.append((start, 0 if start == end else 1, len(self.edits), end, s))

    def _indented(self, block: str, col: int, first: bool) -> str:
        pad = " " * col
        lines = block.splitlines(keepends=True)
        return "".join((pad if (i or first) and ln.strip() else "") + ln for i, ln in enumerate(lines))

    # ---- contexts: how to rewrite a node as a whole

    def _entry_ctx(self, k: Node, v: Node) -> Callable[[Any], None]:
        def replace(value: Any) -> None:
            col = k.start_mark.column
            end_line = self._trail_end(self._last_line(v), col)
            block = self._block({_KEY_MARK: value})
            block = block.replace(_KEY_MARK, self.text[k.start_mark.index:k.end_mark.index], 1)
            self._edit(k.start_mark.index, self.starts[end_line + 1], self._indented(block, col, first=False))
        return replace

    def _item_ctx(self, item: Node) -> Optional[Callable[[Any], None]]:
        dash = self._dash(item)
        if dash is None:
            return None

        def replace(value: Any) -> None:
            col = self._col(dash)
            end_line = self._trail_end(self._last_line(item), col)
            self._edit(dash, self.starts[end_line + 1], self._indented(self._block([value]), col, first=False))
        return replace

    def _flow_ctx(self, node: Node, parent_ctx: Optional[Callable[[Any], None]]) -> Callable[[Any], None]:
        """Rewrite a flow collection in place (one line), else through ``parent_ctx``."""
        def replace(value: Any) -> None:
            s = self._inline(value)
            if s is not None:
                self._edit(node.start_mark.index, node.end_mark.index, s)
            elif parent_ctx is not None:
                parent_ctx(value)
            else:
                raise _Fallback()
        return replace

    # ---- merge

    def _merge(self, node: Node, old: Any, new: Any, path: str, ctx: Optional[Callable[[Any], None]]) -> None:
        if _eq(old, new):
            return

        def rewrite(value: Any) -> None:
            if ctx is None:
                raise _Fallback()
            ctx(value)

        if isinstance(node, MappingNode) and isinstance(old, dict) and isinstance(new, dict) and new:
            if node.flow_style:
                pairs = self._map_pairs(node, old)
                added = {key: val for key, val in new.items() if key not in old}
                tail = self._inline(added)[1:-1] if added else ""
                close = node.end_mark.index - 1
                if (pairs is not None and set(old) <= set(new) and (not added or tail)
                        and self.text[close:close + 1] == "}"):
                    fctx = self._flow_ctx(node, ctx)
                    for key, k, v in pairs:
                        self._merge(v, old[key], new[key], _join(path, key), self._scalar_or(v, fctx, new))
                    if added:  # append before the closing brace: {a: 1} -> {a: 1, b: 2}
                        j = close
                        while j > node.start_mark.index + 1 and self.text[j - 1] in " \t":
                            j -= 1
                        self._edit(j, j, (", " if pairs else "") + tail)
                else:
                    self._flow_ctx(node, ctx)(new)
                return
            if not self._merge_block_map(node, old, new, path):
                rewrite(new)
            return
        if isinstance(node, SequenceNode) and isinstance(old, list) and isinstance(new, list) and new:
            if node.flow_style:
                fctx = self._flow_ctx(node, ctx)
                if len(old) == len(new) == len(node.value) and _align(path, old, new, self.keys) == list(range(len(new))):
                    for it, o, n in zip(node.value, old, new):
                        self._merge(it, o, n, path + "[]", self._scalar_or(it, fctx, new))
                else:
                    fctx(new)
                return
            if not self._merge_block_seq(node, old, new, path):
                rewrite(new)
            return
        if isinstance(node, ScalarNode) and not isinstance(new, (dict, list)) and node.style not in ("|", ">"):
            s = self._inline(new, node.style)
            if s is not None:
                start, end = node.start_mark.index, node.end_mark.index
                if start == end and self.text[start - 1:start] in (":", "-"):
                    s = " " + s
                self._edit(start, end, s)
                return
        if (isinstance(node, (MappingNode, SequenceNode)) and node.flow_style and node.value
                and isinstance(new, (dict, list))):
            self._flow_ctx(node, ctx)(new)
            return
        rewrite(new)

    @staticmethod
    def _scalar_or(child: Node, fctx: Callable[[Any], None], whole: Any) -> Callable[[Any], None]:
        """Inside a flow collection a child that cannot be edited alone makes the whole collection re-rendered."""
        def replace(_value: Any) -> None:
            fctx(whole)
        return replace

    def _map_pairs(self, node: MappingNode, old: dict) -> Optional[List[Tuple[Any, Node, Node]]]:
        out = []
        seen = set()
        for k, v in node.value:
            if k.tag == "tag:yaml.org,2002:merge":
                return None
            try:
                key = self.constructor.construct_object(k, deep=True)
                hash(key)
            except Exception:  # noqa: BLE001
                return None
            if key in seen or key not in old:
                return None
            seen.add(key)
            out.append((key, k, v))
        if len(out) != len(old):
            return None
        return out

    def _merge_block_map(self, node: MappingNode, old: dict, new: dict, path: str) -> bool:
        pairs = self._map_pairs(node, old)
        if pairs is None:
            return False
        col = pairs[0][1].start_mark.column
        cuts = []
        for n, (key, k, v) in enumerate(pairs):
            if key not in new:
                if not self._owns_line(k.start_mark.index):
                    return False
                # comments above the first top-level key are the file header: they stay
                first = k.start_mark.line if (n == 0 and not path) else self._lead_start(k.start_mark.line, col)
                last = self._trail_end(self._last_line(v), col)
                cuts.append((self.starts[first], self.starts[last + 1]))
        for start, end in cuts:
            self._edit(start, end, "")
        for key, k, v in pairs:
            if key in new:
                self._merge(v, old[key], new[key], _join(path, key), self._entry_ctx(k, v))
        added = {key: val for key, val in new.items() if key not in old}
        if added:
            _key, k, v = pairs[-1]
            at = self.starts[self._trail_end(self._last_line(v), col) + 1]
            self._edit(at, at, self._indented(self._block(added), col, first=True))
        return True

    def _merge_block_seq(self, node: SequenceNode, old: list, new: list, path: str) -> bool:
        items = node.value
        if len(items) != len(old):
            return False
        dashes = [self._dash(it) for it in items]
        if any(d is None or not self._owns_line(d) for d in dashes):
            return False
        pairs = _align(path, old, new, self.keys, loose=True)
        # items on a longest increasing run stay where they are; the other matched items are moved: their text (with
        # its comment lines) is cut and inserted at the new place (sme-sim-common#33)
        stay = set(_lis([i for i in pairs if i is not None]))
        col = self._col(dashes[0])  # type: ignore[arg-type]
        item_path = path + "[]"
        flow_items = all(isinstance(it, (MappingNode, SequenceNode)) and it.flow_style
                         and it.start_mark.line == it.end_mark.line for it in items)

        def first_of(i: int) -> int:
            return self.starts[self._lead_start(self._line(dashes[i]), col)]  # type: ignore[arg-type]

        def end_of(i: int) -> int:
            return self.starts[self._trail_end(self._last_line(items[i]), col) + 1]

        moved: Dict[int, str] = {}
        for j, i in enumerate(pairs):
            if i is not None and i not in stay:
                frag = self._moved_item(items[i], col, old[i], new[j], path)
                if frag is None:
                    return False
                moved[j] = frag
        for i in range(len(items)):
            if i not in stay:  # removed or moved
                self._edit(first_of(i), end_of(i), "")
        at = first_of(0)
        for j, i in enumerate(pairs):
            if i in stay:
                self._merge(items[i], old[i], new[j], item_path, self._item_ctx(items[i]))
                at = end_of(i)
                continue
            if j in moved:
                self._edit(at, at, moved[j])
                continue
            one = self._inline(new[j]) if flow_items and isinstance(new[j], (dict, list)) else None
            was = next((f for v, f in self.donor if _same(v, new[j])), None)
            if was is not None and not flow_items:  # #28: the item as it was written before (undo of a delete)
                self._edit(at, at, self._indented(was, col, first=True))
            elif one is not None:  # siblings are one-line flow collections: write the new item the same way
                self._edit(at, at, " " * col + "- " + one + "\n")
            else:
                self._edit(at, at, self._indented(self._block([new[j]]), col, first=True))
        return True

    def _moved_item(self, item: Node, col: int, old: Any, new: Any, path: str) -> Optional[str]:
        """Text of a block list item with its comment lines, merged from ``old`` to ``new``, ready to be inserted at
        column ``col`` elsewhere in the same list (``None``: it cannot be moved as text)."""
        dash = self._dash(item)
        if dash is None:
            return None
        first = self._lead_start(self._line(dash), col)
        last = self._trail_end(self._last_line(item), col)
        lines = self.lines[first:last + 1]
        if any(ln.strip() and self._indent_of(ln) < col for ln in lines):
            return None
        frag = "".join(ln[col:] if ln.strip() else ln for ln in lines)
        if not _eq(old, new):
            sub = _Merger(frag, self.keys, self.donor)
            sub.indent, sub.indentless = self.indent, self.indentless
            try:
                root = yaml.compose(sub.text, Loader=yaml.SafeLoader)
                if (not isinstance(root, SequenceNode) or root.flow_style or len(root.value) != 1
                        or not sub._merge_block_seq(root, [old], [new], path)):
                    return None
                frag = sub._apply()
            except _Fallback:
                return None
        return self._indented(frag, col, first=True)
