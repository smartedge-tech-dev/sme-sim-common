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
* Anchors and aliases (sme-sim-common#40): positions of alias tokens are recorded while composing (PyYAML gives the
  anchored node for an alias). An alias use keeps its ``*name`` while the anchor, defined before it in the new text,
  reads the value of the use; otherwise only that alias token is replaced by the value and the anchor stays for the
  other uses. An edit of the anchored node itself edits the anchor (all uses that changed the same way stay aliases).
  Merge keys (``<<: *base``) stay; values that differ from the inherited ones become explicit entries.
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
import re
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Tuple, Union

import yaml
from pydantic import BaseModel
from yaml.events import AliasEvent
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
_KEEP = object()  # a node whose text is not edited
_PLAIN_TYPES = (bool, int, float, str)
_KEY_MARK = "__sme_sim_common_merge_key__"
# text between the entries of a flow collection: blanks and comments, around one separating comma (#50)
_FLOW_GAP = r"(?:[ \t\r\n]|#[^\n]*)*"
_FLOW_GAP_RE = re.compile(_FLOW_GAP)
_FLOW_SEP_RE = re.compile("(" + _FLOW_GAP + ")," + _FLOW_GAP)
_FLOW_TAIL_RE = re.compile(_FLOW_GAP + "(?:," + _FLOW_GAP + ")?")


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
    lines, instead of being dumped (undo of a delete, sme-sim-common#28). With ``normalize``, an item of the data
    that is not in ``base_text`` matches a ``donor`` item at the same list path when their normalized values are
    equal (``8`` written, ``8.0`` after a coercing model, a default filled in): the donor's raw item is used, so it
    is copied as written too (sme-sim-common#52). Unusable donors are ignored.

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
            if donor:
                eff = _donor_blend(old, eff, donor, normalize)

    if json_base:  # #29: a JSON file stays JSON
        if old == eff:
            return base_text or ""
        out = _dump_json(old, eff, text, ks, donor=donor)
        if crlf:
            out = out.replace("\n", "\r\n")
        return ("﻿" if bom else "") + out

    out: Optional[str] = None
    if isinstance(old, dict) and isinstance(eff, dict) and eff:
        if _eq(old, eff):
            return base_text or ""
        donor_items = _donor_items(donor)
        # second try (only with aliases in the text): every alias use written out as its value (#40)
        for expand in (False, True) if "*" in text else (False,):
            try:
                out = _Merger(text, ks, donor_items, expand).run(old, eff)
                if _eq(yaml.safe_load(out), eff):
                    break
                log.debug("in-place YAML merge did not round-trip (expand=%s)", expand)
            except _Fallback:
                pass
            except Exception:  # noqa: BLE001 - never lose a save over the layout
                log.debug("in-place YAML merge failed (expand=%s)", expand, exc_info=True)
            out = None
        if out is None:
            log.debug("in-place YAML merge impossible; dumping the whole document")
    if out is None:
        out = _dump(eff)
    if crlf:
        out = out.replace("\n", "\r\n")
    return ("﻿" if bom else "") + out


def _donor_blend(old: Any, eff: Any, donor: str, normalize: Callable[[Any], Any]) -> Any:
    """``eff`` with each list item that is not in ``old`` (raw) replaced by the raw item of ``donor`` at the same list
    path whose ``normalize``-d value is the same (sme-sim-common#52). The structures are paired key by key and
    index by index (a key renamed or a list resized by ``normalize`` is skipped). The result must normalize like
    ``eff``, else ``eff`` is returned unchanged; so is it when ``donor`` or ``normalize`` fails."""
    text = donor.lstrip("\ufeff")
    try:
        dd = json.loads(text) if _is_json(text) else yaml.safe_load(text)
        if not isinstance(dd, dict) or not isinstance(eff, dict):
            return eff
        dn, en = normalize(copy.deepcopy(dd)), normalize(copy.deepcopy(eff))
    except Exception:  # noqa: BLE001 - unusable donor / data: no donor items
        return eff

    def walk(raw: Any, norm: Any, path: str, visit: Callable[[str, list, list], None]) -> None:
        if isinstance(raw, dict) and isinstance(norm, dict):
            for k, v in raw.items():
                if k in norm:
                    walk(v, norm[k], _join(path, k), visit)
        elif isinstance(raw, list) and isinstance(norm, list) and len(raw) == len(norm):
            visit(path + "[]", raw, norm)
            for r, n in zip(raw, norm):
                walk(r, n, path + "[]", visit)

    pool: Dict[str, List[Tuple[Any, Any]]] = {}
    walk(dd, dn, "", lambda p, raw, norm: pool.setdefault(p, []).extend(
        (r, n) for r, n in zip(raw, norm) if isinstance(r, (dict, list))))
    known: Dict[str, List[Any]] = {}

    def collect(v: Any, path: str) -> None:
        if isinstance(v, dict):
            for k, x in v.items():
                collect(x, _join(path, k))
        elif isinstance(v, list):
            known.setdefault(path + "[]", []).extend(v)
            for x in v:
                collect(x, path + "[]")

    collect(old if old is not _MISSING else None, "")
    out = copy.deepcopy(eff)
    swapped = []

    def swap(path: str, raw: list, norm: list) -> None:
        for j, (r, n) in enumerate(zip(raw, norm)):
            if not isinstance(r, (dict, list)) or any(_eq(r, o) for o in known.get(path, ())):
                continue
            hit = next((d for d, dnorm in pool.get(path, ()) if _eq(dnorm, n)), _MISSING)
            if hit is not _MISSING and not _eq(hit, r):
                raw[j] = copy.deepcopy(hit)
                swapped.append(path)

    if not pool:
        return eff
    walk(out, en, "", swap)
    if not swapped:
        return eff
    try:
        return out if _eq(normalize(copy.deepcopy(out)), en) else eff
    except Exception:  # noqa: BLE001
        return eff


def _dump(data: Any) -> str:
    return yaml.safe_dump(data, allow_unicode=True, sort_keys=False)


def _dump_json(old: Any, new: Any, text: str, ids: Optional[Mapping[str, Tuple[str, ...]]] = None,
               donor: Optional[str] = None) -> str:
    """``new`` as JSON in the style of the JSON ``text`` (whose data is ``old``): key order, indent, escaping and
    final newline of ``text`` (sme-sim-common#29). A list item not in ``old`` that aligns with an item of the
    ``donor`` text takes that item's key order (#57)."""
    dd = None
    if donor:
        d = donor.lstrip("﻿")
        try:
            dd = json.loads(d) if _is_json(d) else yaml.safe_load(d)
        except Exception:  # noqa: BLE001 - unusable donor: no donor order
            dd = None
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
    out = json.dumps(_json_order(old, new, ids, donor=dd), indent=indent, ensure_ascii=ascii_only, default=_json_default)
    return out + "\n" if text.endswith("\n") else out


def _json_order(old: Any, new: Any, ids: Optional[Mapping[str, Tuple[str, ...]]] = None,
                path: str = "", donor: Any = None) -> Any:
    """``new`` with the dict keys of ``old`` first, in their order. List items are aligned like the text merge
    aligns them (:func:`_align` with the identity keys ``ids``), so that an item inserted or removed before another
    does not hand it its neighbour's key order (sme-sim-common#52). ``donor``: the data of an older text at the
    same place; an item with no counterpart in ``old`` takes the key order of the donor item it aligns with, so a
    restored item is written in its original key order, not the product data's (#57)."""
    if isinstance(new, dict):
        d = donor if isinstance(donor, dict) else {}
        o = old if isinstance(old, dict) else d
        keys = [k for k in o if k in new] + [k for k in new if k not in o]
        return {k: _json_order(o.get(k), new[k], ids, _join(path, k), d.get(k)) for k in keys}
    if isinstance(new, (list, tuple)):
        o = old if isinstance(old, list) else []
        dl = donor if isinstance(donor, list) else []

        def align(src: list) -> list:
            try:
                return _align(path, src, list(new), ids or {}, loose=True)
            except Exception:  # noqa: BLE001 - by index, as before
                return [i if i < len(src) else None for i in range(len(new))]
        pairs = align(o)
        dpairs = align(dl) if dl else [None] * len(new)
        return [_json_order(o[i] if i is not None else None, v, ids, path + "[]",
                            dl[di] if di is not None else None) for i, di, v in zip(pairs, dpairs, new)]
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
    kept: identity keys that occur more than once are matched among themselves (:func:`_ident_pairs`); without
    identity keys, a pure permutation is matched by value, any other change by the longest common subsequence of
    values (type-aware); then :func:`_pair_gaps` and :func:`_pair_similar` pair the items left over and
    :func:`_stable` keeps equal items in their order.
    """
    spec = keys.get(path)
    for ks, strict in ([(spec, False)] if spec else [((k,), True) for k in AUTO_IDENTITY_KEYS]):
        if loose:
            lp = _ident_pairs(old, new, ks, strict)
            if lp is not None:
                return _stable(_pair_gaps(_pair_similar(lp, old, new, ks), old, new), old, new)
            continue
        oi, ni = _index(old, ks, strict), _index(new, ks, strict)
        if oi is not None and ni is not None and (old or new):
            return [oi.get(ident) for ident in ni]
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
    return _stable(_pair_gaps(_pair_similar(pairs, old, new, ()), old, new), old, new)


def _ident_pairs(old: list, new: list, ks: Tuple[str, ...], strict: bool) -> Optional[List[Optional[int]]]:
    """Identity matching that tolerates duplicated identity keys (text merge only, sme-sim-common#33): an identity
    that occurs once on each side is matched by it; the items sharing an identity that occurs more than once are
    matched among themselves: equal values first (in order), then by similarity, then by position. ``None`` when the
    items are not all mappings (with ``strict``: carrying ``ks``) or an identity is not hashable."""
    if not (old or new) or not all(isinstance(it, dict) for it in old + new):
        return None
    if strict and not all(all(k in it for k in ks) for it in old + new):
        return None
    groups: Dict[Any, Tuple[List[int], List[int]]] = {}
    try:
        for side, items in ((0, old), (1, new)):
            for i, it in enumerate(items):
                ident = tuple((type(v), v) for v in (it.get(k) for k in ks))  # type-aware: 1 is not 1.0
                groups.setdefault(ident, ([], []))[side].append(i)
    except TypeError:  # unhashable identity value
        return None
    pairs: List[Optional[int]] = [None] * len(new)
    for os_, ns in groups.values():
        if len(os_) == 1 and len(ns) == 1:
            pairs[ns[0]] = os_[0]
            continue
        left = list(os_)
        rest = []
        for j in ns:
            i = next((i for i in left if _eq(old[i], new[j])), None)
            if i is None:
                rest.append(j)
            else:
                pairs[j] = i
                left.remove(i)
        # the rest: the most similar first (:func:`_similarity`), ties by the closer rank in the group
        cand = sorted((-(_similarity(old[i], new[j], ks) or 0.0), abs(a - b), b, a)
                      for a, i in enumerate(left) for b, j in enumerate(rest))
        taken: set = set()
        for _s, _d, b, a in cand:
            if pairs[rest[b]] is None and left[a] not in taken:
                pairs[rest[b]] = left[a]
                taken.add(left[a])
    return pairs


def _ckey(v: Any, _active: Optional[set] = None) -> Any:
    """Hashable, type-aware key of a value: equal keys <=> :func:`_eq` values (NaN aside). A container that contains
    itself (YAML alias to an enclosing anchor) is keyed ``("cycle",)`` where it recurs."""
    if isinstance(v, (dict, list, tuple)):
        active = set() if _active is None else _active
        if id(v) in active:
            return ("cycle",)
        active.add(id(v))
        try:
            if isinstance(v, dict):
                return ("map", tuple(sorted(((_ckey(k, active), _ckey(x, active)) for k, x in v.items()), key=repr)))
            return ("seq", tuple(_ckey(x, active) for x in v))
        finally:
            active.discard(id(v))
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
    the same length and the paired items are both mappings or both not. Runs of other lengths are left to
    :func:`_pair_similar`.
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


def _similarity(a: Any, b: Any, ks: Tuple[str, ...]) -> Optional[float]:
    """Share of equal entries of two mappings, ignoring the identity keys ``ks``: keys present on both sides with
    :func:`_eq` values, over all keys of either side. ``None`` when they are not both mappings or have no other
    keys."""
    if not (isinstance(a, dict) and isinstance(b, dict)):
        return None
    other = [k for k in list(a) + [k for k in b if k not in a] if k not in ks]
    if not other:
        return None
    return sum(1 for k in other if k in a and k in b and _eq(a[k], b[k])) / len(other)


def _pair_similar(pairs: List[Optional[int]], old: list, new: list, ks: Tuple[str, ...]) -> List[Optional[int]]:
    """Pair the items still left over by similarity (sme-sim-common#33).

    Rule: an unmatched old and an unmatched new mapping item are taken as one edited item (e.g. its identity key
    renamed, maybe also moved, while other items were inserted or removed around it) when more than half of the
    keys other than the identity keys ``ks`` (counted over both items) are present on both sides with equal values,
    i.e. :func:`_similarity` > 0.5. Pairs are chosen greedily, the most similar first, ties by the closer position.
    Items without such a partner are true inserts / removals.
    """
    used = {i for i in pairs if i is not None}
    gone = [i for i in range(len(old)) if i not in used]
    if not gone:
        return pairs
    cand = []
    for j, p in enumerate(pairs):
        if p is not None:
            continue
        for i in gone:
            s = _similarity(old[i], new[j], ks)
            if s is not None and s > 0.5:
                cand.append((-s, abs(i - j), j, i))
    for _s, _d, j, i in sorted(cand):
        if pairs[j] is None and i not in used:
            pairs[j] = i
            used.add(i)
    return pairs


def _stable(pairs: List[Optional[int]], old: list, new: list) -> List[Optional[int]]:
    """Among matched items whose old values are all equal and whose new values are all equal, give the old items to
    the new ones in their order (sme-sim-common#33): identical items never swap places, so their comments stay
    with the item at the same relative position."""
    groups: Dict[str, List[int]] = {}
    for j, i in enumerate(pairs):
        if i is not None:
            groups.setdefault(repr((_ckey(old[i]), _ckey(new[j]))), []).append(j)
    for js in groups.values():
        if len(js) > 1:
            for j, i in zip(js, sorted(pairs[j] for j in js)):  # type: ignore[type-var]
                pairs[j] = i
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


def _unmask(old: Any, new: Any, path: str, keys: Mapping[str, Tuple[str, ...]], mask: Optional[str],
            _memo: Optional[dict] = None) -> Any:
    if mask is None:
        return new
    if isinstance(new, str) and new == mask:
        return old if old is not None else _MISSING
    memo = {} if _memo is None else _memo  # self-referencing data: a container recurs as its own result
    if isinstance(new, (dict, list)) and id(new) in memo:
        return memo[id(new)]
    if isinstance(new, dict):
        o = old if isinstance(old, dict) else {}
        out: dict = {}
        memo[id(new)] = out
        for k, v in new.items():
            r = _unmask(o.get(k), v, _join(path, k), keys, mask, memo)
            if r is not _MISSING:
                out[k] = r
        return out
    if isinstance(new, list):
        o = old if isinstance(old, list) else []
        pairs = _align(path, o, new, keys)
        res: list = []
        memo[id(new)] = res
        for v, i in zip(new, pairs):
            r = _unmask(o[i] if i is not None else None, v, path + "[]", keys, mask, memo)
            if r is not _MISSING:
                res.append(r)
        return res
    return new


def _blend(o: Any, n: Any, on: Any, nn: Any, path: str, keys: Mapping[str, Tuple[str, ...]],
           _memo: Optional[dict] = None) -> Any:
    """Data to write: ``o`` (old raw) where the normalized values agree, else ``n`` (new raw). ``_MISSING`` = absent."""
    if _same(on, nn):
        return o
    memo = {} if _memo is None else _memo  # self-referencing data: a recurring pair yields the same result
    mk = (id(o), id(n), id(on), id(nn))
    if mk in memo:
        return memo[mk]
    if isinstance(o, dict) and isinstance(n, dict) and isinstance(on, dict) and isinstance(nn, dict):
        out: dict = {}
        memo[mk] = out
        for k in list(o) + [k for k in n if k not in o]:
            r = _blend(o.get(k, _MISSING), n.get(k, _MISSING), on.get(k, _MISSING), nn.get(k, _MISSING),
                       _join(path, k), keys, memo)
            if r is not _MISSING:
                out[k] = r
        return out
    if (isinstance(o, list) and isinstance(n, list) and isinstance(on, list) and isinstance(nn, list)
            and len(on) == len(o) and len(nn) == len(n)):
        out_l: list = []
        memo[mk] = out_l
        for j, i in enumerate(_align(path, o, n, keys)):
            if i is None:
                out_l.append(n[j])
                continue
            r = _blend(o[i], n[j], on[i], nn[j], path + "[]", keys, memo)
            if r is not _MISSING:
                out_l.append(r)
        return out_l
    return n


def _same(a: Any, b: Any) -> bool:
    return (a is _MISSING and b is _MISSING) or (a is not _MISSING and b is not _MISSING and _eq(a, b))


def _eq(a: Any, b: Any) -> bool:
    """Deep equality that also compares types (sme-sim-common#32): ``1``, ``1.0`` and ``True`` differ, at any depth
    (``==`` treats them as equal, so a change of type alone would not be written back). Mapping keys are compared
    type-aware too; a NaN equals a NaN.

    Self-referencing data (a YAML alias to an enclosing anchor) is compared without endless recursion: a pair of
    containers already under comparison is taken as equal where it recurs (any real difference still makes the
    outer comparison fail), and pairs already compared are not compared again (shared anchors)."""
    return _eq_in(a, b, set())


def _eq_in(a: Any, b: Any, seen: set) -> bool:
    if type(a) is not type(b):
        return False
    if isinstance(a, (dict, list, tuple)):
        pair = (id(a), id(b))
        if pair in seen:
            return True
        seen.add(pair)
    if isinstance(a, dict):
        if len(a) != len(b):
            return False
        bm = {(type(k), k): v for k, v in b.items()}
        return all((type(k), k) in bm and _eq_in(v, bm[(type(k), k)], seen) for k, v in a.items())
    if isinstance(a, (list, tuple)):
        return len(a) == len(b) and all(_eq_in(x, y, seen) for x, y in zip(a, b))
    if isinstance(a, float) and a != a:
        return b != b
    return bool(a == b)


# ---------------------------------------------------------------------------------------------------- text merge


class _Composer(yaml.SafeLoader):
    """The SafeLoader composer, also recording where every alias (``*name``) and anchor (``&name``) is written.

    PyYAML hands out the anchored node itself for an alias, so the node carries no position of the alias
    (sme-sim-common#40). The alias token is recorded per use: ``(id(parent), item index or id(key node))``."""

    def __init__(self, stream: str):
        super().__init__(stream)
        self.alias_marks: Dict[Tuple[int, int], Tuple[int, int]] = {}
        self.anchor_marks: Dict[int, int] = {}  # id(anchored node) -> index of its ``&name``
        self.key_alias_marks: Dict[Tuple[int, int], Tuple[int, int]] = {}  # (id(mapping), entry index) -> token

    def compose_node(self, parent: Optional[Node], index: Any) -> Node:  # type: ignore[override]
        event = self.peek_event()
        node = super().compose_node(parent, index)
        if isinstance(event, AliasEvent):
            if parent is not None and index is not None:
                ix = index if isinstance(index, int) else id(index)
                self.alias_marks[(id(parent), ix)] = (event.start_mark.index, event.end_mark.index)
            elif isinstance(parent, MappingNode):  # an alias as the key of entry ``len(parent.value)`` (#50)
                self.key_alias_marks[(id(parent), len(parent.value))] = (event.start_mark.index, event.end_mark.index)
        elif getattr(event, "anchor", None):
            self.anchor_marks[id(node)] = event.start_mark.index
        return node


def _donor_items(donor: Optional[str]) -> List[Tuple[Any, str, int]]:
    """``(value, text, blank)`` of every block list item of ``donor`` that owns its lines; ``text`` is the item with
    its leading / trailing comment lines, shifted so that its ``-`` is at column 0; ``blank`` is the number of blank
    lines right above it."""
    if not donor:
        return []
    text = donor.lstrip("﻿").replace("\r\n", "\n")
    out: List[Tuple[Any, str, int]] = []
    try:
        m = _Merger(text, {})
        root = m.compose()
    except Exception:  # noqa: BLE001 - not YAML: no donor
        return []

    seen: set = set()

    def walk(n: Optional[Node]) -> None:
        if n is None or id(n) in seen:  # an alias node is the anchored node again (maybe an enclosing one)
            return
        seen.add(id(n))
        if isinstance(n, MappingNode):
            for _k, v in n.value:
                walk(v)
        elif isinstance(n, SequenceNode):
            for it in n.value:
                walk(it)
            if n.flow_style:
                return
            for idx in range(len(n.value)):
                dash = m._dash_of(n, idx)
                if dash is None or not m._owns_line(dash) or m._alias_marks(n, idx) is not None:
                    continue
                col = m._col(dash)
                first = m._lead_start(m._line(dash), col)
                last = m._trail_end(m._item_last(n, idx), col)
                lines = m.lines[first:last + 1]
                if any(ln.strip() and m._indent_of(ln) < col for ln in lines):
                    continue
                frag = "".join(ln[col:] if ln.strip() else ln for ln in lines)
                try:
                    val = yaml.safe_load(frag)
                except yaml.YAMLError:
                    continue
                if isinstance(val, list) and len(val) == 1:
                    blank = 0  # blank lines separating it from what is above (#52)
                    while first - blank - 1 >= 0 and not m.lines[first - blank - 1].strip():
                        blank += 1
                    out.append((val[0], frag, blank))

    walk(root)
    return out


def _splice(text: str, edits: Sequence[Tuple[int, int, int, int, str]], offset: int = 0) -> str:
    for start, _kind, _seq, end, s in sorted(edits, reverse=True):
        text = text[:start - offset] + s + text[end - offset:]
    return text


class _Merger:
    def __init__(self, text: str, keys: Mapping[str, Tuple[str, ...]],
                 donor: Optional[List[Tuple[Any, str, int]]] = None, expand: bool = False):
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
        # node id -> the value its text reads in the new text (``_KEEP``: unchanged), set when the merge reaches its
        # defining (non-alias) occurrence, in the order of the new text. An alias use keeps its ``*name`` only when
        # the anchor is defined before it, not lost and reads the value of the use; otherwise the alias token is
        # replaced by the value (sme-sim-common#40). ``expand``: replace every alias use (retry).
        self.merged: Dict[int, Any] = {}
        self.expand = expand
        self.lost: set = set()  # anchored nodes whose ``&name`` was cut or rewritten
        self.olds: Dict[int, Any] = {}
        self.alias_marks: Dict[Tuple[int, int], Tuple[int, int]] = {}
        self.anchor_marks: Dict[int, int] = {}
        self.key_alias_marks: Dict[Tuple[int, int], Tuple[int, int]] = {}
        self.root: Optional[Node] = None

    # ---- driver

    def compose(self) -> Node:
        loader = _Composer(self.text)
        try:
            self.root = loader.get_single_node()
        finally:
            loader.dispose()
        self.alias_marks, self.anchor_marks = loader.alias_marks, loader.anchor_marks
        self.key_alias_marks = loader.key_alias_marks
        return self.root

    def run(self, old: dict, new: dict) -> str:
        root = self.compose()
        if not isinstance(root, MappingNode) or root.flow_style:
            raise _Fallback()
        self._detect_style(root)
        self._merge(root, old, new, "", None)
        return self._apply()

    def _apply(self) -> str:
        return _splice(self.text, self.edits)

    # ---- style

    def _detect_style(self, root: Node) -> None:
        indents: Dict[int, int] = {}
        seq_votes = [0, 0]  # [indentless, indented]

        seen: set = set()

        def walk(n: Node) -> None:
            if id(n) in seen:  # an alias node is the anchored node again (maybe an enclosing one)
                return
            seen.add(id(n))
            if isinstance(n, MappingNode):
                for k, v in n.value:
                    if not n.flow_style and isinstance(v, MappingNode) and not v.flow_style and v.value:
                        d = v.value[0][0].start_mark.column - k.start_mark.column
                        if d > 0:
                            indents[d] = indents.get(d, 0) + 1
                    if not n.flow_style and isinstance(v, SequenceNode) and not v.flow_style and v.value:
                        dash = self._dash_of(v, 0)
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

    def _alias_marks(self, parent: Node, ix: Any) -> Optional[Tuple[int, int]]:
        """``(start, end)`` of the alias token when the child ``ix`` (item index or key node) of ``parent`` is
        written as an alias (``*name``), else ``None``."""
        return self.alias_marks.get((id(parent), ix if isinstance(ix, int) else id(ix)))

    def _body(self, node: Node) -> int:
        """Start of the text of ``node`` after its anchor (``&name``), which an in-place edit keeps."""
        i, end = node.start_mark.index, node.end_mark.index
        if self.text[i:i + 1] == "&":
            while i < end and self.text[i] not in " \t\n":
                i += 1
            while i < end and self.text[i] in " \t":
                i += 1
        return i

    def _dash_before(self, idx: int) -> Optional[int]:
        j = idx - 1
        while j >= 0 and self.text[j] in " \t\n":
            j -= 1
        return j if j >= 0 and self.text[j] == "-" else None

    def _dash_of(self, seq: SequenceNode, i: int) -> Optional[int]:
        """Index of the ``-`` of item ``i`` of a block sequence (also when the item is an alias)."""
        m = self._alias_marks(seq, i)
        return self._dash_before(m[0] if m else seq.value[i].start_mark.index)

    def _item_last(self, seq: SequenceNode, i: int) -> int:
        m = self._alias_marks(seq, i)
        return self._line(m[1]) if m else self._last_line(seq.value[i])

    def _entry_last(self, node: MappingNode, k: Node, v: Node) -> int:
        m = self._alias_marks(node, k)
        return max(k.start_mark.line, self._line(m[1]) if m else self._last_line(v))

    def _last_line(self, node: Node) -> int:
        if isinstance(node, ScalarNode) or node.flow_style or not node.value:
            m = node.end_mark
            line = m.line if m.column > 0 or m.index == node.start_mark.index else m.line - 1
            return max(line, node.start_mark.line)
        if isinstance(node, MappingNode):
            k, v = node.value[-1]
            return self._entry_last(node, k, v)
        return self._item_last(node, len(node.value) - 1)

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

    def _edit(self, start: int, end: int, s: str, keep: bool = False) -> None:
        """Replace ``text[start:end]`` by ``s``. An anchor (``&name``) in the replaced text is lost (its aliases are
        then written out), unless ``keep``: the text is moved, not removed."""
        if end > start and not keep:
            for nid, at in self.anchor_marks.items():
                if start <= at < end:
                    self.lost.add(nid)
        self.edits.append((start, 0 if start == end else 1, len(self.edits), end, s))

    def _indented(self, block: str, col: int, first: bool) -> str:
        pad = " " * col
        lines = block.splitlines(keepends=True)
        return "".join((pad if (i or first) and ln.strip() else "") + ln for i, ln in enumerate(lines))

    # ---- anchors and aliases (sme-sim-common#40)

    def _old(self, node: Node) -> Any:
        """The data of ``node`` in the base text (constructed from a copy: constructing flattens merge keys)."""
        if id(node) not in self.olds:
            self.olds[id(node)] = yaml.SafeLoader("").construct_document(copy.deepcopy(node))
        return self.olds[id(node)]

    def _reads(self, node: Node, old: Any) -> Any:
        """What an alias of ``node`` reads in the new text (``old``: its data in the base), ``_MISSING`` when it
        cannot stay an alias: the anchor is not defined before it in the new text, or was cut / rewritten."""
        x = id(node)
        if self.expand or x not in self.merged or x in self.lost:
            return _MISSING
        t = self.merged[x]
        return old if t is _KEEP else t

    def _alias_ctx(self, parent: Node, ix: Any, start: int, end: int) -> Callable[[Any], None]:
        """Replace the alias token ``text[start:end]`` (child ``ix`` of ``parent``) by a value."""
        def replace(value: Any) -> None:
            if parent.flow_style:
                s = self._inline(value)
                if s is None:
                    raise _Fallback()
                self._edit(start, end, s)
            elif isinstance(parent, MappingNode):
                col = ix.start_mark.column
                block = self._block({_KEY_MARK: value}).rstrip("\n")
                block = block.replace(_KEY_MARK, self.text[ix.start_mark.index:ix.end_mark.index], 1)
                self._edit(ix.start_mark.index, end, self._indented(block, col, first=False))
            else:
                dash = self._dash_before(start)
                if dash is None:
                    raise _Fallback()
                self._edit(dash, end, self._indented(self._block([value]).rstrip("\n"), self._col(dash), first=False))
        return replace

    def _walk_same(self, node: Node) -> None:
        """``node`` (a defining occurrence) keeps its text: mark it and the nodes in it as defined, and write out
        the aliases in it whose anchor will not read their (unchanged) value."""
        if id(node) in self.merged:
            return
        self.merged[id(node)] = _KEEP
        if isinstance(node, MappingNode):
            kids: List[Tuple[Any, Node]] = [(k, v) for k, v in node.value]
        elif isinstance(node, SequenceNode):
            kids = list(enumerate(node.value))
        else:
            return
        for ix, kid in kids:
            marks = self._alias_marks(node, ix)
            if marks is None:
                self._walk_same(kid)
                continue
            old = self._old(kid)
            t = self._reads(kid, old)
            if t is _MISSING or not _eq(t, old):
                self._alias_ctx(node, ix, *marks)(old)

    # ---- contexts: how to rewrite a node as a whole

    def _entry_ctx(self, k: Node, v: Node) -> Callable[[Any], None]:
        def replace(value: Any) -> None:
            col = k.start_mark.column
            end_line = self._trail_end(self._last_line(v), col)
            block = self._block({_KEY_MARK: value})
            block = block.replace(_KEY_MARK, self.text[k.start_mark.index:k.end_mark.index], 1)
            self._edit(k.start_mark.index, self.starts[end_line + 1], self._indented(block, col, first=False))
        return replace

    def _item_ctx(self, seq: SequenceNode, i: int) -> Optional[Callable[[Any], None]]:
        dash = self._dash_of(seq, i)
        if dash is None:
            return None

        def replace(value: Any) -> None:
            col = self._col(dash)
            end_line = self._trail_end(self._item_last(seq, i), col)
            self._edit(dash, self.starts[end_line + 1], self._indented(self._block([value]), col, first=False))
        return replace

    def _flow_ctx(self, node: Node, parent_ctx: Optional[Callable[[Any], None]]) -> Callable[[Any], None]:
        """Rewrite a flow collection in place (one line, keeping its anchor), else through ``parent_ctx``."""
        def replace(value: Any) -> None:
            s = self._inline(value)
            if s is not None:
                self._edit(self._body(node), node.end_mark.index, s)
            elif parent_ctx is not None:
                parent_ctx(value)
            else:
                raise _Fallback()
        return replace

    # ---- merge

    def _merge(self, node: Node, old: Any, new: Any, path: str, ctx: Optional[Callable[[Any], None]],
               use: Optional[Tuple[Node, Any]] = None) -> None:
        """Edit the text of ``node`` from ``old`` to ``new``. ``use``: ``(parent, item index or key node)`` of this
        occurrence. When it is an alias (``*name``) the anchored node is never edited through it: the alias stays
        when the anchor reads ``new`` in the new text, else the alias token is replaced by ``new`` (the anchor stays
        for its other uses, sme-sim-common#40)."""
        if use is not None:
            marks = self._alias_marks(*use)
            if marks is not None:
                t = self._reads(node, old)
                if t is _MISSING or not _eq(t, new):
                    self._alias_ctx(use[0], use[1], *marks)(new)
                return
        if _eq(old, new):
            self._walk_same(node)
            return
        if id(node) in self.merged:
            raise _Fallback()  # a node reached twice not through an alias: cannot happen with recorded aliases
        self.merged[id(node)] = new

        def rewrite(value: Any) -> None:
            if ctx is None:
                raise _Fallback()
            ctx(value)

        if isinstance(node, MappingNode) and isinstance(old, dict) and isinstance(new, dict) and new:
            if node.flow_style:
                if not self._merge_flow(node, old, new, path, ctx):
                    self._flow_ctx(node, ctx)(new)
                return
            if not self._merge_block_map(node, old, new, path):
                rewrite(new)
            return
        if isinstance(node, SequenceNode) and isinstance(old, list) and isinstance(new, list) and new:
            if node.flow_style:
                if not self._merge_flow(node, old, new, path, ctx):
                    self._flow_ctx(node, ctx)(new)
                return
            if not self._merge_block_seq(node, old, new, path):
                rewrite(new)
            return
        if isinstance(node, ScalarNode) and not isinstance(new, (dict, list)) and node.style not in ("|", ">"):
            s = self._inline(new, node.style)
            if s is not None:
                start, end = self._body(node), node.end_mark.index
                if start == end and self.text[start - 1:start] not in ("", " ", "\t", "\n", "[", "{"):
                    s = " " + s
                self._edit(start, end, s)
                return
        if (isinstance(node, (MappingNode, SequenceNode)) and node.flow_style and node.value
                and isinstance(new, (dict, list))):
            self._flow_ctx(node, ctx)(new)
            return
        rewrite(new)

    def _flow_child_ctx(self, child: Node, fctx: Callable[[Any], None], whole: Any) -> Callable[[Any], None]:
        """Inside a flow collection a child that cannot be edited in place is written out alone on one line, keeping
        its anchor (#50); only when it needs several lines is the whole collection re-rendered."""
        def replace(value: Any) -> None:
            s = self._inline(value)
            if s is None:
                fctx(whole)
                return
            start, end = self._body(child), child.end_mark.index
            if start == end and self.text[start - 1:start] not in ("", " ", "\t", "\n", "[", "{"):
                s = " " + s
            self._edit(start, end, s)
        return replace

    def _flow_spans(self, node: Node) -> Optional[Tuple[List[Tuple[int, int]], List[int]]]:
        """``(start, end)`` of every entry of a flow collection (``key: value`` or item, an alias as its ``*name``
        token) and the index of the comma after every entry but the last; ``None`` when the text is not plain
        ``{a: 1, b: 2}`` / ``[a, b]`` syntax (e.g. explicit ``? key`` entries, an alias as a key)."""
        op, close = self._body(node), node.end_mark.index - 1
        brackets = "{}" if isinstance(node, MappingNode) else "[]"
        if self.text[op:op + 1] != brackets[0] or self.text[close:close + 1] != brackets[1]:
            return None
        spans: List[Tuple[int, int]] = []
        if isinstance(node, MappingNode):
            for t, (k, v) in enumerate(node.value):
                km, vm = self.key_alias_marks.get((id(node), t)), self._alias_marks(node, k)
                s, ke = km or (k.start_mark.index, k.end_mark.index)
                j = s  # an explicit key (``? key : value``) starts at its ``?``
                while j > op + 1 and self.text[j - 1] in " \t\r\n":
                    j -= 1
                if j < s and self.text[j - 1:j] == "?":
                    s = j - 1
                spans.append((s, max(ke, vm[1] if vm else v.end_mark.index)))
        else:
            for i, it in enumerate(node.value):
                spans.append(self._alias_marks(node, i) or (it.start_mark.index, it.end_mark.index))
        commas: List[int] = []
        prev = op + 1
        for t, (s, e) in enumerate(spans):
            if not prev <= s <= e:
                return None
            if t == 0:
                if _FLOW_GAP_RE.fullmatch(self.text, prev, s) is None:
                    return None
            else:
                m = _FLOW_SEP_RE.fullmatch(self.text, prev, s)
                if m is None:
                    return None
                commas.append(m.end(1))
            prev = e
        if _FLOW_TAIL_RE.fullmatch(self.text, prev, close) is None:
            return None
        return spans, commas

    def _merge_flow(self, node: Node, old: Any, new: Any, path: str, ctx: Optional[Callable[[Any], None]]) -> bool:
        """Edit a flow collection entry by entry (sme-sim-common#50): a removed entry is cut with one comma (and its
        own comment lines), a new one is written on one line next to its neighbour, a reordered list item is moved,
        the other entries are merged in place; the brackets, spacing, comments and anchor stay. Mapping keys keep
        their order, new keys follow (as in a block mapping). ``False`` (nothing edited) when the collection must be
        re-rendered as a whole."""
        sp = self._flow_spans(node)
        if sp is None or not node.value:
            return False
        spans, commas = sp
        n = len(spans)
        fctx = self._flow_ctx(node, ctx)
        texts: Dict[int, str] = {}
        if isinstance(node, MappingNode):
            mp = self._map_pairs(node, old, merge=True)
            if mp is None:
                return False
            entries = {t: e for t, e in zip((t for t, (k, _v) in enumerate(node.value)
                                             if k.tag != "tag:yaml.org,2002:merge"), mp[0])}
            explicit = {key for key, _k, _v in mp[0]}
            inherit: dict = {}
            write_source: Optional[Callable[[], None]] = None
            if mp[1] is not None:  # a merge entry (<<: *base) stays where it is, like in a block mapping
                src = self._merge_source(node, mp[1][0], mp[1][1], new, explicit)
                if src is None:
                    return False
                inherit, write_source = src
            pairs: List[Optional[int]] = [t for t in range(n) if t not in entries or entries[t][0] in new]
            for key in new:
                if key not in explicit and not (key in inherit and _eq(inherit[key], new[key])):
                    s = self._inline({key: new[key]})
                    if s is None:
                        return False
                    texts[len(pairs)] = s[1:-1]
                    pairs.append(None)

            def merge_item(i: int, j: int) -> None:
                if i not in entries:
                    if write_source is not None:
                        write_source()
                    return
                key, k, v = entries[i]
                self._merge(v, old[key], new[key], _join(path, key), self._flow_child_ctx(v, fctx, new), (node, k))
            stay = {i for i in pairs if i is not None}
        else:
            if len(node.value) != len(old):
                return False
            pairs = _align(path, old, new, self.keys, loose=True)
            for j, i in enumerate(pairs):
                if i is None:
                    s = self._inline(new[j])
                    if s is None:
                        return False
                    texts[j] = s

            def merge_item(i: int, j: int) -> None:
                self._merge(node.value[i], old[i], new[j], path + "[]", self._flow_child_ctx(node.value[i], fctx, new),
                            (node, i))
            stay = set(_lis([i for i in pairs if i is not None]))
        moved = {i for i in pairs if i is not None and i not in stay}

        # cut every run of removed / moved entries with the comma that separates it from the rest
        runs: List[List[int]] = []
        for i in range(n):
            if i not in stay:
                if runs and runs[-1][-1] == i - 1:
                    runs[-1].append(i)
                else:
                    runs.append([i])
        for run in runs:
            a, b = run[0], run[-1]
            s_a, e_b = spans[a][0], spans[b][1]
            cuts: List[Tuple[int, int]] = []
            if b + 1 < n:  # up to the next entry: "a, b, c" -> "a, c"
                lo, hi = s_a, spans[b + 1][0]
                if self._owns_line(lo) and self._owns_line(hi):  # one entry per line: whole lines with comments
                    lo = self.starts[self._lead_start(self._line(lo), self._col(lo))]
                    hi = self.starts[self._line(hi)]
                cuts.append((lo, hi))
            elif a > 0:  # the last entries, from the comma before them: "a, b, c" -> "a, b"
                c = commas[a - 1]
                if self._line(c) == self._line(s_a):
                    cuts.append((c, e_b))
                else:  # the comment after that comma stays with the entry before it
                    cuts.append((c, c + 1))
                    lo, hi = s_a, e_b
                    if self._owns_line(s_a):
                        lo = self.starts[self._lead_start(self._line(s_a), self._col(s_a))]
                        eol = self.text.find("\n", e_b)
                        if eol >= 0 and self.text[e_b:eol].strip() == "":
                            hi = eol + 1
                    cuts.append((lo, hi))
            else:  # every entry goes; the new ones are written in their place
                cuts.append((s_a, e_b))
            for lo, hi in cuts:
                self._edit(lo, hi, "", keep=True)
            for i in run:
                if i not in moved:
                    for nid, at in self.anchor_marks.items():
                        if spans[i][0] <= at < spans[i][1]:
                            self.lost.add(nid)

        def sep(i: int) -> str:
            s = spans[i][0]
            return ",\n" + " " * self._col(s) if self._owns_line(s) else ", "

        first = min(stay) if stay else None
        at: Optional[int] = None
        last: Optional[int] = None
        # in the order of the new text, so that an anchor is defined before the aliases that follow it
        for j, i in enumerate(pairs):
            if i is not None and i in stay:
                merge_item(i, j)
                at, last = spans[i][1], i
                continue
            if i is not None:
                t = self._sub_text(lambda: merge_item(i, j), *spans[i])  # noqa: B023 - called right away
            else:
                t = texts[j]
            if at is not None:
                self._edit(at, at, (sep(last) if last is not None else ", ") + t)
            elif first is not None:
                self._edit(spans[first][0], spans[first][0], t + sep(first))
            else:
                at = spans[0][0]
                self._edit(at, at, t)
        return True

    def _sub_text(self, merge: Callable[[], None], lo: int, hi: int) -> str:
        """``text[lo:hi]`` with the edits ``merge`` makes, which must all fall inside it, applied to it (the text
        is inserted elsewhere: a moved list item)."""
        n0 = len(self.edits)
        merge()
        sub = self.edits[n0:]
        del self.edits[n0:]
        if any(not (lo <= start <= end <= hi) for start, _k, _s, end, _t in sub):
            raise _Fallback()
        return _splice(self.text[lo:hi], sub, lo)

    def _map_pairs(self, node: MappingNode, old: dict, merge: bool = False
                   ) -> Optional[Tuple[List[Tuple[Any, Node, Node]], Optional[Tuple[Node, Node]]]]:
        """The explicit entries ``(key, key node, value node)`` of a mapping and, with ``merge``, its merge entry
        (``<<: ...``, at most one); ``None`` when the entries cannot be matched to the keys of ``old``."""
        out = []
        mrg: Optional[Tuple[Node, Node]] = None
        seen = set()
        for k, v in node.value:
            if k.tag == "tag:yaml.org,2002:merge":
                if not merge or mrg is not None:
                    return None
                mrg = (k, v)
                continue
            try:
                key = self.constructor.construct_object(k, deep=True)
                hash(key)
            except Exception:  # noqa: BLE001
                return None
            if key in seen or key not in old:
                return None
            seen.add(key)
            out.append((key, k, v))
        if mrg is None and len(out) != len(old):
            return None
        return out, mrg

    def _merge_source(self, node: MappingNode, mk: Node, mv: Node, new: dict, explicit: set
                      ) -> Optional[Tuple[dict, Callable[[], None]]]:
        """The keys a merge entry (``<<: *base``, ``<<: [*a, *b]``, ``<<: {...}``) gives the mapping in the new
        text, and the action that writes it: the aliases stay when the anchors they read leave no key of ``new``
        missing (values that differ become explicit entries); otherwise the source is written out as a flow
        mapping of the inherited keys of ``new``. ``None``: neither is possible."""
        whole = self._alias_marks(node, mk)
        parts = ([(mv, i, it) for i, it in enumerate(mv.value)]
                 if whole is None and isinstance(mv, SequenceNode) else [(node, mk, mv)])
        src: Optional[dict] = {}
        for parent, ix, n in reversed(parts):  # earlier sources win
            if self._alias_marks(parent, ix) is not None:
                t = self._reads(n, self._old(n))
            else:
                t = self._old(n) if isinstance(n, MappingNode) else _MISSING
            if not isinstance(t, dict):
                src = None
                break
            src.update(t)  # type: ignore[union-attr]
        if src is not None and all(k in new for k in src):
            def keep() -> None:
                if whole is None and isinstance(mv, MappingNode):
                    self._walk_same(mv)
                elif whole is None:  # a list of sources, checked above
                    self.merged.setdefault(id(mv), _KEEP)
                    for _p, ix, n in parts:
                        if self._alias_marks(mv, ix) is None:
                            self._walk_same(n)
            return src, keep
        base = self._old(mv)
        if isinstance(base, list):
            folded: dict = {}
            for d in reversed(base):
                if not isinstance(d, dict):
                    return None
                folded.update(d)
            base = folded
        if not isinstance(base, dict):
            return None
        span = whole or ((self._body(mv), mv.end_mark.index) if mv.flow_style else None)
        src = {k: new[k] for k in base if k in new and k not in explicit}
        s = self._inline(src)
        if span is None or s is None:
            return None
        start, end = span
        return src, lambda: self._edit(start, end, s)

    def _merge_block_map(self, node: MappingNode, old: dict, new: dict, path: str) -> bool:
        mp = self._map_pairs(node, old, merge=True)
        if mp is None:
            return False
        pairs, mrg = mp
        col = node.value[0][0].start_mark.column
        explicit = {key for key, _k, _v in pairs}
        inherit: dict = {}
        write_source: Optional[Callable[[], None]] = None
        if mrg is not None:
            src = self._merge_source(node, mrg[0], mrg[1], new, explicit)
            if src is None:
                return False
            inherit, write_source = src
        cuts = []
        for key, k, v in pairs:
            if key not in new:
                if not self._owns_line(k.start_mark.index):
                    return False
                # comments above the first top-level key are the file header: they stay
                first = (k.start_mark.line if (k is node.value[0][0] and not path)
                         else self._lead_start(k.start_mark.line, col))
                last = self._trail_end(self._entry_last(node, k, v), col)
                cuts.append((self.starts[first], self.starts[last + 1]))
        for start, end in cuts:
            self._edit(start, end, "")
        if write_source is not None:
            write_source()
        for key, k, v in pairs:
            if key in new:
                self._merge(v, old[key], new[key], _join(path, key), self._entry_ctx(k, v), (node, k))
        added = {key: val for key, val in new.items()
                 if key not in explicit and not (key in inherit and _eq(inherit[key], val))}
        if added:
            at = self.starts[self._trail_end(self._last_line(node), col) + 1]
            self._edit(at, at, self._indented(self._block(added), col, first=True))
        return True

    def _merge_block_seq(self, node: SequenceNode, old: list, new: list, path: str) -> bool:
        items = node.value
        if len(items) != len(old):
            return False
        dashes = [self._dash_of(node, i) for i in range(len(items))]
        if any(d is None or not self._owns_line(d) for d in dashes):
            return False
        pairs = _align(path, old, new, self.keys, loose=True)
        # items on a longest increasing run stay where they are; the other matched items are moved: their text (with
        # its comment lines) is cut and inserted at the new place (sme-sim-common#33)
        stay = set(_lis([i for i in pairs if i is not None]))
        moved = {i for i in pairs if i is not None and i not in stay}
        col = self._col(dashes[0])  # type: ignore[arg-type]
        item_path = path + "[]"
        plain = [it for i, it in enumerate(items) if self._alias_marks(node, i) is None]
        flow_items = bool(plain) and all(isinstance(it, (MappingNode, SequenceNode)) and it.flow_style
                                         and it.start_mark.line == it.end_mark.line for it in plain)

        def first_of(i: int) -> int:
            return self.starts[self._lead_start(self._line(dashes[i]), col)]  # type: ignore[arg-type]

        def end_of(i: int) -> int:
            return self.starts[self._trail_end(self._item_last(node, i), col) + 1]

        for i in range(len(items)):
            if i not in stay:  # removed or moved
                self._edit(first_of(i), end_of(i), "", keep=i in moved)
        at = first_of(0)
        floor = 0  # blank lines above this line belong to what is before ``at``
        # in the order of the new text, so that an anchor is defined before the aliases that follow it
        for j, i in enumerate(pairs):
            if i in stay:
                self._merge(items[i], old[i], new[j], item_path, self._item_ctx(node, i), (node, i))
                at = end_of(i)
                floor = bisect.bisect_left(self.starts, at)
                continue
            if i is not None:
                self._edit(at, at, self._moved_item(node, i, first_of(i), end_of(i), old[i], new[j], item_path))
                continue
            one = self._inline(new[j]) if flow_items and isinstance(new[j], (dict, list)) else None
            was = next(((f, b) for v, f, b in self.donor if _same(v, new[j])), None)
            if was is not None and not flow_items:  # #28: the item as it was written before (undo of a delete)
                at, lead = self._donor_spot(at, floor, was[1])
                floor = bisect.bisect_left(self.starts, at)
                self._edit(at, at, lead + self._indented(was[0], col, first=True))
            elif one is not None:  # siblings are one-line flow collections: write the new item the same way
                self._edit(at, at, " " * col + "- " + one + "\n")
            else:
                self._edit(at, at, self._indented(self._block([new[j]]), col, first=True))
        return True

    def _donor_spot(self, at: int, floor: int, blank: int) -> Tuple[int, str]:
        """Where a donor item inserted at offset ``at`` goes so that ``blank`` blank lines are above it, as in the
        donor (#52): after that many lines of the blank run around ``at`` (not above line ``floor``), plus the blank
        lines the run lacks."""
        ln = bisect.bisect_left(self.starts, at)
        if ln >= len(self.starts) or self.starts[ln] != at:
            return at, ""
        lo = ln
        while lo - 1 >= floor and not self.lines[lo - 1].strip():
            lo -= 1
        hi = ln
        while hi < len(self.lines) and not self.lines[hi].strip():
            hi += 1
        return self.starts[lo + min(blank, hi - lo)], "\n" * max(0, blank - (hi - lo))

    def _moved_item(self, seq: SequenceNode, i: int, lo: int, hi: int, old: Any, new: Any, path: str) -> str:
        """Text ``text[lo:hi]`` of block list item ``i`` with its comment lines, merged from ``old`` to ``new``, to
        be inserted elsewhere in the same list: the item is merged like any other (an alias item stays ``*name``
        or is written out) and its edits are applied to the moved text instead of the text in place."""
        return self._sub_text(lambda: self._merge(seq.value[i], old, new, path, self._item_ctx(seq, i), (seq, i)),
                              lo, hi)
