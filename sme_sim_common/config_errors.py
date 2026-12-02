"""Locatable config text errors (#23): one line per error with a readable field path, the YAML / JSON line when it
can be found and a short fix hint for common mistakes.

``devices.2.points.5.datatype`` (pydantic ``loc``) becomes ``devices[PCS-1].points[p_setpoint].datatype``: list
items are named by their ``name`` / ``id`` (``item_keys``). Line numbers come from re-composing the text with
PyYAML (``yaml.compose``) and walking the same path through the node tree (best effort: flow style, anchors and
merge keys may point at the enclosing item). JSON text is YAML, so it gets line numbers too; anything that cannot
be located is reported without one.

Generic parts only. Product specific knowledge comes in through plain function parameters:

* ``locate(message, data) -> loc | None``: the pydantic-style ``loc`` of a model-level error without one (e.g.
  ``"device 'x' overlaps ..."`` -> ``("devices", 3)``), found from the names in its message. It may instead
  return ``{"loc": loc, "message": text}`` (#58) to also give the message shown at that location, e.g. without
  a product's own owner prefix (``"D1/AV2: bad"`` -> ``"bad"``) that the readable path already says; a missing
  or empty ``message`` keeps the original one.
* ``hints(err, loc, message) -> str | None``: a product hint, tried before the generic ones (``err`` is the
  pydantic error dict, ``{}`` for ``extra`` problems).
* ``extra(data) -> [message, ...]``: further problems found on the parsed data (e.g. checks pydantic would only
  report in a later round); located with ``locate``, duplicates of a pydantic message are dropped.

Generalised from sme-modbus-sim ``config_errors.py`` (issue sme-modbus-sim#19).
"""

from __future__ import annotations

import difflib
import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence, Tuple, Union, get_args

import yaml
from pydantic import BaseModel, ValidationError

__all__ = ["LocatedError", "ConfigError", "locate_errors", "format_errors", "load_file_checked", "config_put_error",
           "error_hint", "BOOL_HINT", "strip_owner_prefix"]

Locate = Callable[[str, Any], Optional[Sequence[Any]]]
Hints = Callable[[Dict[str, Any], Tuple[Any, ...], str], Optional[str]]
Extra = Callable[[Any], Iterable[str]]

#: Hint for a string / enum field that YAML turned into a bool (unquoted ON / OFF / yes / no).
BOOL_HINT = "quote the value (e.g. \"ON\"): YAML reads unquoted ON / OFF / yes / no / true / false as booleans"
YAML_SYNTAX_HINT = "check indentation, ':' after keys and closing brackets / quotes"


_OWNER_RE = re.compile(r"\[([^\[\]]+)\]$")


def strip_owner_prefix(message: str, owner: Optional[str]) -> str:
    """``message`` without a leading ``"<owner>: "`` (#39): the readable path already ends with ``[<owner>]``, so
    ``devices[zz]: zz: unknown template`` says it once. Anything else is returned as is."""
    if owner and message.startswith(owner + ": ") and message[len(owner) + 2:].strip():
        return message[len(owner) + 2:]
    return message


def _line_order(e: "LocatedError") -> Tuple[bool, int]:
    return (e.line is None, e.line or 0)


@dataclass
class LocatedError:
    """One config error: readable ``path`` (``devices[PCS-1].name``), pydantic ``loc_path`` (``devices.0.name``),
    1-based ``line`` / ``column`` when known, ``message`` (without pydantic's ``Value error, `` prefix) and an
    optional ``hint``."""

    message: str
    path: str = ""
    loc_path: str = ""
    line: Optional[int] = None
    column: Optional[int] = None
    hint: Optional[str] = None

    def __post_init__(self) -> None:
        m = _OWNER_RE.search(self.path)
        if m:
            self.message = strip_owner_prefix(self.message, m.group(1))

    def text(self, source: Optional[str] = None) -> str:
        """``<source>:<line>[:<column>]: <path>: <message> (hint: ...)``; without a ``source`` the location is
        ``line N: `` (and left out when the line is unknown)."""
        where = ""
        if source:
            where = f"{source}:{self.line}:" if self.line else f"{source}:"
            if self.line and self.column:
                where += f"{self.column}:"
            where += " "
        elif self.line:
            where = f"line {self.line}: "
        body = f"{self.path}: {self.message}" if self.path else self.message
        return where + body + (f" (hint: {self.hint})" if self.hint else "")

    def to_row_error(self, sheet: str = "config"):
        """The :class:`sme_sim_common.xlsx.RowError` of this error (``error_details`` item): ``path`` is the
        readable path (else the pydantic one), the hint is appended to ``message``."""
        from .xlsx import RowError

        return RowError(sheet=sheet, message=self.message + (f" (hint: {self.hint})" if self.hint else ""),
                        path=self.path or self.loc_path or None, line=self.line)


class ConfigError(ValueError):
    """A config text that does not parse or validate; ``str()`` is one :meth:`LocatedError.text` line per error
    (no source prefix). :meth:`text` adds ``<source>:`` to each line."""

    def __init__(self, errors: Sequence[LocatedError]) -> None:
        self.errors = sorted(errors, key=_line_order)  # by line, no line last (stable)
        super().__init__(self.text())

    def text(self, source: Optional[str] = None) -> str:
        return "\n".join(e.text(source) for e in self.errors)


# ------------------------------------------------------------------ path / line lookup

def _item_label(item: Any, index: int, item_keys: Sequence[str]) -> str:
    if isinstance(item, dict):
        for key in item_keys:
            v = item.get(key)
            if isinstance(v, (str, int)) and not isinstance(v, bool) and str(v):
                return str(v)
    return str(index)


def _walk(data: Any, node: Any, loc: Sequence[Any], item_keys: Sequence[str]) -> Tuple[str, Optional[int]]:
    """Readable path and 1-based line of ``loc`` (the deepest node found gives the line)."""
    path, line = "", None
    for x in loc:
        if isinstance(data, list) and isinstance(x, int) and 0 <= x < len(data):
            path += f"[{_item_label(data[x], x, item_keys)}]"
            data = data[x]
            if isinstance(node, yaml.SequenceNode) and x < len(node.value):
                node = node.value[x]
                line = node.start_mark.line + 1
            else:
                node = None
            continue
        if isinstance(x, int) and not isinstance(data, dict):
            path += f"[{x}]"  # list index without data (or past its end)
        else:
            path += f".{x}" if path else str(x)
        data = next((v for k, v in data.items() if str(k) == str(x)), None) if isinstance(data, dict) else None
        if isinstance(node, yaml.MappingNode):
            hit = next(((k, v) for k, v in node.value if isinstance(k, yaml.ScalarNode) and k.value == str(x)), None)
            if hit:
                line, node = hit[0].start_mark.line + 1, hit[1]
                continue
        node = None
    return path, line


# ------------------------------------------------------------------ hints

def _inner_model(tp: Any) -> Optional[type]:
    if isinstance(tp, type) and issubclass(tp, BaseModel):
        return tp
    for a in get_args(tp):  # List[X], Optional[X], Dict[str, X], Annotated[X, ...]
        m = _inner_model(a)
        if m is not None:
            return m
    return None


def _model_at(model: Optional[type], loc: Sequence[Any]) -> Optional[type]:
    """The pydantic model that owns the field at the end of ``loc`` (``loc`` without that field)."""
    cur = model
    for x in loc:
        if isinstance(x, int):
            continue  # list item: the item type was found at the list field
        if cur is None:
            return None
        fields = cur.model_fields
        f = fields.get(str(x)) or next((f for f in fields.values() if f.alias == x), None)
        if f is None:
            return None
        cur = _inner_model(f.annotation)
    return cur


def _field_names(model: Optional[type]) -> List[str]:
    if model is None:
        return []
    names = set(model.model_fields)
    names.update(f.alias for f in model.model_fields.values() if f.alias)
    return sorted(names)


def error_hint(err: Dict[str, Any], loc: Sequence[Any] = (), message: str = "", *,
               model: Optional[type] = None, hints: Optional[Hints] = None) -> Optional[str]:
    """Hint for one pydantic error dict: ``hints`` first, then the generic ones: "did you mean" for an
    ``extra_forbidden`` key close to a field of ``model`` (walked along ``loc``) and :data:`BOOL_HINT` for a bool
    where a string / enum was expected."""
    loc = tuple(loc)
    if hints is not None:
        h = hints(err, loc, message)
        if h:
            return h
    kind, last = err.get("type", ""), (loc[-1] if loc else None)
    if kind == "extra_forbidden" and isinstance(last, str):
        near = difflib.get_close_matches(last, _field_names(_model_at(model, loc[:-1])), n=1, cutoff=0.75)
        return f"did you mean '{near[0]}:'?" if near else None
    if isinstance(err.get("input"), bool) and kind in ("string_type", "literal_error", "enum"):
        return BOOL_HINT
    return None


# ------------------------------------------------------------------ entry points

def locate_errors(exc: BaseException, text: Optional[str] = None, **kw: Any) -> List[LocatedError]:
    """:func:`_locate_errors` with the errors sorted by line (errors without a line last, otherwise in original
    order) and a message's leading ``"<owner>: "`` dropped when the path already ends with ``[<owner>]`` (#39)."""
    return sorted(_locate_errors(exc, text, **kw), key=_line_order)


def _locate_errors(exc: BaseException, text: Optional[str] = None, *, model: Optional[type] = None,
                   item_keys: Sequence[str] = ("name", "id"), locate: Optional[Locate] = None,
                   hints: Optional[Hints] = None, extra: Optional[Extra] = None, data: Any = None,
                   item: Optional[Tuple[Sequence[Any], str]] = None) -> List[LocatedError]:
    """Turn a YAML / JSON syntax error or a pydantic ``ValidationError`` into :class:`LocatedError` items.
    ``text`` is the config source (for line numbers and list item names), ``model`` the root model (for "did you
    mean" hints); ``locate`` / ``hints`` / ``extra`` are the product hooks (module docstring). Other exceptions
    become one item with ``str(exc)``, located through ``locate`` when it finds them (and at ``exc.line`` /
    ``exc.column`` when the exception carries them, :class:`~sme_sim_common.config.ConfigTextError`).

    ``data``: the config data when there is no ``text`` for it (paths only). ``item``: ``(loc prefix, item text)``
    for an error of a whole config built around one edited list item (``PUT /api/devices/{device}/config``,
    sme-sim-common#39): paths are read from ``data``, lines from the item text for locations inside the prefix."""
    from .config import DuplicateKeyError, load_yaml

    if isinstance(exc, DuplicateKeyError):
        mark = exc.problem_mark
        return [LocatedError(f"duplicate key {exc.key!r} (first at line {exc.first_line})", line=mark.line + 1,
                             column=mark.column + 1, hint="remove or rename one of them: a key may appear only once "
                                                          "in a mapping")]
    if isinstance(exc, yaml.MarkedYAMLError):
        mark = exc.problem_mark or exc.context_mark
        what = " ".join(s for s in (exc.context, exc.problem) if s) or str(exc)
        return [LocatedError(f"YAML syntax error: {what}", line=mark.line + 1 if mark else None,
                             column=mark.column + 1 if mark else None, hint=YAML_SYNTAX_HINT)]
    if isinstance(exc, json.JSONDecodeError):
        return [LocatedError(f"JSON syntax error: {exc.msg}", line=exc.lineno, column=exc.colno)]
    node = None
    if text is not None:
        try:
            data, node = load_yaml(text), yaml.compose(text)
        except yaml.YAMLError:
            data, node = None, None
    item_data, item_node = None, None
    if item is not None:
        try:
            item_data, item_node = load_yaml(item[1]), yaml.compose(item[1])
        except yaml.YAMLError:
            pass

    def where(msg: str, loc: Tuple[Any, ...]) -> Tuple[str, Optional[int], str]:
        if not loc and locate is not None:
            try:
                found = locate(msg, data)
                if isinstance(found, dict):  # #58: {"loc": ..., "message": ...}
                    text_ = found.get("message")
                    if isinstance(text_, str) and text_.strip():
                        msg = text_
                    found = found.get("loc")
                loc = tuple(found or ())
            except Exception:  # best effort: a failing hook must not hide the error itself
                loc = ()
        path, line = place(loc)
        return path, line, msg

    def place(loc: Tuple[Any, ...]) -> Tuple[str, Optional[int]]:
        if not loc:
            return "", None
        if item is None:
            return _walk(data, node, loc, item_keys)
        path = _walk(data, None, loc, item_keys)[0]
        prefix = [str(x) for x in item[0]]
        if [str(x) for x in loc[:len(prefix)]] != prefix:
            return path, None  # another item: no line in the edited text
        rest = loc[len(prefix):]
        line = _walk(item_data, item_node, rest, item_keys)[1] if rest else None
        if line is None and item_node is not None:
            line = item_node.start_mark.line + 1  # the item itself
        return path, line

    if not isinstance(exc, ValidationError):
        path, line, msg = where(str(exc), ())
        line = getattr(exc, "line", None) if line is None else line
        column = getattr(exc, "column", None) if not path else None
        return [LocatedError(msg, path=path, line=line, column=column, hint=error_hint({}, (), msg, hints=hints))]

    out: List[LocatedError] = []
    for err in exc.errors():
        loc = tuple(err.get("loc") or ())
        msg = str(err.get("msg", "")).removeprefix("Value error, ")
        path, line, msg = where(msg, loc)
        out.append(LocatedError(msg, path=path, loc_path=".".join(str(x) for x in loc), line=line,
                                hint=error_hint(err, loc, msg, model=model, hints=hints)))
    if extra is not None:
        seen = {e.message for e in out}
        try:
            more = list(extra(data))
        except Exception:  # best effort, as above
            more = []
        for msg in more:
            if msg in seen:
                continue
            path, line, shown = where(msg, ())
            le = LocatedError(shown, path=path, line=line, hint=error_hint({}, (), msg, hints=hints))
            if le.message in seen:  # same problem as a pydantic one once the owner prefix is dropped
                continue
            seen.update((msg, le.message))
            out.append(le)
    return out


def format_errors(exc: BaseException, text: Optional[str] = None, source: Optional[str] = None,
                  **kw: Any) -> List[str]:
    """One formatted line per error (:meth:`LocatedError.text`); ``kw`` go to :func:`locate_errors`."""
    return [e.text(source) for e in locate_errors(exc, text, **kw)]


def load_file_checked(path: Union[str, Path], model_cls: type, **kw: Any) -> Any:
    """:func:`sme_sim_common.config.load_file` raising :class:`ConfigError` (one located line per error) for YAML /
    JSON syntax and validation errors; ``kw`` go to :func:`locate_errors`. Other errors (missing file, ...) pass
    through."""
    from .config import parse_text

    p = Path(path)
    text = p.read_text(encoding="utf-8")
    try:
        return parse_text(text, model_cls, fmt="json" if p.suffix.lower() == ".json" else "yaml")
    except (yaml.YAMLError, ValueError) as e:  # JSONDecodeError, ValidationError and ConfigTextError are ValueErrors
        raise ConfigError(locate_errors(e, text, **{"model": model_cls, **kw})) from e


def config_put_error(exc: BaseException, text: Optional[str] = None, *, status: int = 400, **kw: Any):
    """``HTTPException`` for a config text that does not parse / validate (``PUT /api/config``): ``detail`` /
    ``error`` stay one string (the :meth:`LocatedError.text` lines joined with ``"; "``); ``errors`` (one string
    per error) and ``error_details`` (``{sheet: "config", message, path?, line?}``) are added through the
    ``import_errors`` channel of :func:`sme_sim_common.web.error_response`. ``kw`` go to :func:`locate_errors`."""
    from .web import bad
    from .xlsx import RowMessage

    located = locate_errors(exc, text, **kw)
    msgs = [RowMessage(e.text(), e.to_row_error()) for e in located]
    http = bad(status, "; ".join(msgs))
    http.import_errors = msgs
    return http
