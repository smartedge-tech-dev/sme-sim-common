"""Excel (.xlsx) table import / export skeleton shared by the simulators (extra ``[xlsx]``: openpyxl).

Generalised from sme-bac-sim v0.4.0 ``sme_bacnet_sim/xlsx.py`` and sme-modbus-sim 085fe59 ``xlsx.py`` (helpers
``_flow`` / ``_scalar`` / ``_sheet`` / ``_workbook`` / ``_save`` / ``blank_template`` / ``_norm`` / ``_blank`` /
``_convert`` / ``_table`` / ``_pydantic_errors``). The product describes its workbook with an :class:`XlsxSchema`
and supplies two hooks: ``export_rows(cfg)`` (config -> rows per sheet) and ``build(tables, base, errors,
warnings)`` (rows per sheet -> config). Protocol specifics (Modicon addresses, BACnet units ...) stay in the
product as custom column converters.

Workbook layout: row 1 holds the column headers; row 2 starts with ``#`` and carries the help texts. Any row whose
first non-empty cell starts with ``#`` is ignored on import.

Contracts (design §7.1 / §8.2.1): ``export_xlsx(...) -> (bytes, warnings)``; ``import_xlsx(data, base, ...)``
returns ``(config, warnings)`` on success and ``(None, errors)`` on failure and never raises.
"""

from __future__ import annotations

import io
import re
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Tuple, Union

import yaml
from pydantic import BaseModel, ValidationError

__all__ = [
    "XLSX_TYPE",
    "CELL_LIMIT",
    "MAX_ROWS",
    "FORMULA_PREFIXES",
    "XlsxUnavailable",
    "Sheet",
    "SheetRow",
    "XlsxSchema",
    "export_xlsx",
    "import_xlsx",
    "to_yaml",
    "flow",
    "convert",
    "pydantic_errors",
    "RowError",
    "RowMessage",
    "parse_row_error",
    "error_details",
]

XLSX_TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
CELL_LIMIT = 32767  # Excel's maximum characters per cell
#: Default cap on the rows read from one sheet on import (header, help and blank rows included). Reading stops
#: at the cap, so a crafted workbook (e.g. a zip bomb declaring millions of rows) cannot exhaust memory.
MAX_ROWS = 50_000
#: Leading characters that make a text cell look like a formula (``=``) or a spreadsheet injection (``+ - @``,
#: tab, carriage return). Exported text cells starting with one are written as literal text (quote prefix).
FORMULA_PREFIXES = ("=", "+", "-", "@", "\uff20", "\t", "\r")
EXTRA = "extra"  # name of the catch-all YAML column (fields without a column of their own)

Converter = Callable[[Any], Any]
#: column kind name (see :func:`convert`) or a callable ``cell value -> config value`` raising ``ValueError``
Kind = Union[str, Converter]


class XlsxUnavailable(ImportError):
    """openpyxl is not installed (install the ``[xlsx]`` extra)."""


def _openpyxl():
    try:
        import openpyxl  # noqa: F401
        from openpyxl.styles import Font, PatternFill
        from openpyxl.utils import get_column_letter
    except ImportError as e:  # pragma: no cover - exercised through monkeypatch in tests
        raise XlsxUnavailable("Excel support needs openpyxl: pip install 'sme-sim-common[xlsx]'") from e
    return openpyxl, Font, PatternFill, get_column_letter


# ---------------------------------------------------------------- small helpers

def flow(v: Any) -> str:
    """One-line YAML flow text of a value (``{a: 1, b: [2, 3]}``)."""
    return yaml.safe_dump(v, default_flow_style=True, sort_keys=False, allow_unicode=True, width=10 ** 9).strip()


def _scalar(v: Any) -> bool:
    return v is None or isinstance(v, (bool, int, float, str))


def _norm(s: Any) -> str:
    return str(s).strip().lower().replace(" ", "_").replace("-", "_") if s is not None else ""


def _blank(v: Any) -> bool:
    return v is None or (isinstance(v, str) and not v.strip())


def to_yaml(cfg: BaseModel) -> str:
    """YAML text of a config with only the fields that were set (keeps template overrides minimal)."""
    return yaml.safe_dump(cfg.model_dump(mode="json", exclude_unset=True, exclude_none=True),
                          allow_unicode=True, sort_keys=False)


def convert(kind: str, v: Any) -> Any:
    """Cell value -> config value for a built-in column kind; raises ``ValueError`` with a short reason.

    Kinds: ``str``, ``lower``, ``int``, ``float``, ``number`` (int when integral), ``bool`` (TRUE / FALSE / 1 / 0
    / yes / no), ``yaml`` (flow mapping), ``yaml_any`` (any YAML value), ``list`` (comma separated), ``port`` (int
    or text such as ``COM5``), ``value`` (as read).
    """
    if isinstance(v, str):
        v = v.strip()
    if kind == "int":
        if isinstance(v, bool):
            raise ValueError(f"not an integer: {v!r}")
        if isinstance(v, float) and v.is_integer():
            return int(v)
        if isinstance(v, int) or (isinstance(v, str) and v.lstrip("-").isdigit()):
            return int(v)
        raise ValueError(f"not an integer: {v!r}")
    if kind in ("float", "number"):
        try:
            if isinstance(v, bool):
                raise ValueError
            f = float(v)
        except (TypeError, ValueError):
            raise ValueError(f"not a number: {v!r}") from None
        return int(f) if kind == "number" and f.is_integer() else f
    if kind == "bool":
        if isinstance(v, bool):
            return v
        s = str(int(v) if isinstance(v, float) and v.is_integer() else v).strip().lower()
        if s in ("true", "1", "yes", "y", "on"):
            return True
        if s in ("false", "0", "no", "n", "off"):
            return False
        raise ValueError(f"not TRUE / FALSE: {v!r}")
    if kind == "port":
        return convert("int", v) if isinstance(v, (int, float)) or str(v).isdigit() else str(v)
    if kind in ("yaml", "yaml_any"):
        try:
            data = yaml.safe_load(str(v))
        except yaml.YAMLError as e:
            raise ValueError(f"invalid YAML: {str(e).splitlines()[0]}") from None
        if kind == "yaml" and not isinstance(data, dict):
            raise ValueError("expected a YAML mapping such as {key: value}")
        return data
    if kind == "list":
        return [x.strip() for x in str(v).split(",") if x.strip()]
    if kind in ("str", "lower"):
        s = str(int(v)) if isinstance(v, float) and v.is_integer() else str(v)
        return s.lower() if kind == "lower" else s
    if kind == "value":
        return v
    raise ValueError(f"unknown column kind {kind!r}")


# ---------------------------------------------------------------- structured import messages

@dataclass
class RowError:
    """One structured import error / warning: ``sheet`` (sheet or file name, ``""`` when unknown), the 1-based
    ``row`` and ``column`` header when known, the ``message`` text, the pydantic location ``path``
    (``"devices.0.name"``) and the 1-based text ``line`` (YAML / EDE files). :meth:`to_dict` leaves out the unknown
    optional fields; this is the item shape of ``error_details`` / ``warning_details`` in import responses."""
    sheet: str = ""
    row: Optional[int] = None
    column: Optional[str] = None
    message: str = ""
    path: Optional[str] = None
    line: Optional[int] = None

    def to_dict(self) -> Dict[str, Any]:
        d: Dict[str, Any] = {"sheet": self.sheet}
        if self.row is not None:
            d["row"] = self.row
        if self.column is not None:
            d["column"] = self.column
        d["message"] = self.message
        if self.path is not None:
            d["path"] = self.path
        if self.line is not None:
            d["line"] = self.line
        return d

    def text(self) -> str:
        """The single text rendering of an import / config error: ``"<sheet> row N, column 'x': <path>: <message>"``
        (row / column parts when known; ``"<sheet>:<line>: ..."`` for a text line without a row, the same
        location form as the CLI's ``<file>:<line>:``). :func:`pydantic_errors` builds its lines with it."""
        where = self.sheet
        if self.row is not None:
            where += f" row {self.row}"
        elif self.line is not None:
            where = f"{where}:{self.line}" if where else f"line {self.line}"
        if self.column is not None:
            where += f", column {self.column!r}"
        body = f"{self.path}: {self.message}" if self.path else self.message
        return f"{where}: {body}" if where else body


class RowMessage(str):
    """A plain message string (equal to and serialised as its text) that also carries its :class:`RowError` in
    ``.detail``. The shared importers return these inside their ``[str]`` error / warning lists, so the text stays
    exactly as before while :func:`error_details` keeps the structure (e.g. the pydantic ``path``)."""
    detail: RowError

    def __new__(cls, text: str, detail: RowError) -> "RowMessage":
        obj = super().__new__(cls, text)
        obj.detail = detail
        return obj


_ROW_RE = re.compile(r"^(?P<sheet>.+?) row (?P<row>\d+)(?:, column (?P<q>['\"])(?P<column>.*?)(?P=q))?: (?P<message>.*)$",
                     re.S)
_LINE_RE = re.compile(r"^line (?P<line>\d+): (?P<message>.*)$", re.S)
_PREFIX_RE = re.compile(r"^(?P<sheet>.+?) row (?P<row>\d+)$", re.S)


def parse_row_error(msg: Any) -> RowError:
    """Turn one import message into a :class:`RowError`. A :class:`RowMessage` / :class:`RowError` is returned as
    is; a plain string is parsed from ``"<sheet> row N, column 'x': message"`` (the column part is optional) or
    ``"line N: message"``; anything else becomes ``RowError(message=<the whole text>)``. Products use this (or
    :func:`error_details`) for their own string messages."""
    if isinstance(msg, RowError):
        return msg
    detail = getattr(msg, "detail", None)
    if isinstance(detail, RowError):
        return detail
    text = str(msg)
    m = _ROW_RE.match(text)
    if m:
        return RowError(sheet=m["sheet"], row=int(m["row"]), column=m["column"], message=m["message"])
    m = _LINE_RE.match(text)
    if m:
        return RowError(line=int(m["line"]), message=m["message"])
    return RowError(message=text)


def error_details(messages: Optional[Sequence[Any]]) -> List[Dict[str, Any]]:
    """``[RowError.to_dict(), ...]`` for a list of import messages (see :func:`parse_row_error`)."""
    return [parse_row_error(m).to_dict() for m in (messages or [])]


def pydantic_errors(e: ValidationError, prefix: str, columns: Optional[Sequence[str]] = None, *,
                    model: Optional[type] = None, hints: Any = None) -> List[str]:
    """``"<prefix>, column 'x': loc: message"`` lines; a location that is not a column is blamed on ``extra``.
    The lines are :class:`RowMessage` strings whose ``.detail`` has the sheet / row (parsed from a
    ``"<sheet> row N"`` prefix, else the whole prefix is the sheet), the column and the pydantic ``path``.
    A fix hint (:func:`sme_sim_common.config_errors.error_hint`; "did you mean" needs the row's ``model``) is
    appended to the message as ``" (hint: ...)"``; the text is :meth:`RowError.text`."""
    from .config_errors import error_hint

    cols = set(columns or ())
    pm = _PREFIX_RE.match(prefix)
    sheet, row = (pm["sheet"], int(pm["row"])) if pm else (prefix, None)
    out: List[str] = []
    for err in e.errors():
        loc = [str(x) for x in err["loc"]]
        col = (loc[0] if loc[0] in cols else EXTRA if EXTRA in cols else None) if loc and cols else None
        msg = str(err["msg"]).removeprefix("Value error, ")
        hint = error_hint(err, tuple(err["loc"]), msg, model=model, hints=hints)
        detail = RowError(sheet=sheet, row=row, column=col, message=msg + (f" (hint: {hint})" if hint else ""),
                          path=".".join(loc) or None)
        out.append(RowMessage(detail.text(), detail))
    return out


# ---------------------------------------------------------------- schema

@dataclass
class Sheet:
    """One worksheet: ``columns`` are ``(header, help)`` pairs in display order; ``kinds`` maps a header to a
    converter (kind name or callable, default ``str``); ``required`` columns must be present in the header row
    and non-empty in every data row. A sheet with an ``extra`` column round-trips fields without a column as a
    YAML flow mapping. ``optional`` sheets may be missing from an imported workbook. ``open_columns`` accepts
    unknown headers (dynamic columns such as ``text_N``) instead of warning about them and, on export, keeps the
    scalar fields without a column as dynamic columns after the known ones (see :meth:`XlsxSchema.row`).

    ``required_headers`` columns must be present in the header row but may be empty in data rows (``required``
    implies it). A data row with an empty cell in any ``skip_blank`` column is skipped silently: it is not
    converted, not checked and not returned (e.g. a ``key`` / ``value`` sheet whose rows without a ``value``
    keep the running setting).

    ``max_rows`` overrides the schema's per-sheet row cap (:attr:`XlsxSchema.max_rows`) for this sheet."""

    title: str
    columns: Sequence[Tuple[str, str]]
    kinds: Mapping[str, Kind] = field(default_factory=dict)
    required: Tuple[str, ...] = ()
    optional: bool = False
    open_columns: bool = False
    required_headers: Tuple[str, ...] = ()
    skip_blank: Tuple[str, ...] = ()
    max_rows: Optional[int] = None

    @property
    def headers(self) -> List[str]:
        return [h for h, _ in self.columns]

    def kind(self, header: str) -> Kind:
        return self.kinds.get(header, "yaml" if header == EXTRA else "str")

    def convert(self, header: str, v: Any) -> Any:
        k = self.kind(header)
        return k(v) if callable(k) else convert(k, v)


@dataclass
class SheetRow:
    """A data row read from a sheet: 1-based ``row_no``, converted ``values`` (non-empty cells only; cells that
    failed conversion are absent), the ``raw`` cell values and ``ok`` (no conversion / required error)."""

    row_no: int
    values: Dict[str, Any]
    raw: Dict[str, Any]
    ok: bool = True

    def merged(self) -> Dict[str, Any]:
        """``values`` with the ``extra`` mapping spread in (explicit columns win)."""
        v = dict(self.values)
        return {**(v.pop(EXTRA, None) or {}), **v}


_Rows = Mapping[str, List[Dict[str, Any]]]
_Cols = Optional[Mapping[str, Sequence[Tuple[str, str]]]]
#: ``cfg -> {sheet: [dict, ...]}``, ``cfg -> (rows, {sheet: [(header, help), ...]})`` or
#: ``cfg -> (rows, extra_columns, [warning, ...])``
ExportRows = Callable[[Any], Union[_Rows, Tuple[_Rows, _Cols], Tuple[_Rows, _Cols, Sequence[str]]]]
Build = Callable[[Dict[str, List[SheetRow]], Any, List[str], List[str]], Any]


class XlsxSchema:
    """A product's workbook: its sheets plus the two config <-> rows hooks.

    ``export_rows(cfg)`` returns ``{sheet title: [model dump dict, ...]}``, or ``(rows, extra_columns)`` with
    ``{sheet title: [(header, help), ...]}`` dynamic columns (``None`` for none), or ``(rows, extra_columns,
    warnings)`` with the product's own export warnings, which are reported before the shared ones (e.g. the
    Excel cell limit); :meth:`row` moves the fields that have a column into cells and the rest into ``extra``.
    Dynamic columns of ``open_columns`` sheets are also collected from the rows. ``build(tables, base, errors, warnings)`` turns
    ``{sheet title: [SheetRow, ...]}`` into a config (model instance, or a dict validated with ``model``); it
    appends row-level messages to ``errors`` / ``warnings`` and may raise ``ValidationError`` / ``ValueError``.
    """

    def __init__(self, sheets: Sequence[Sheet], *, export_rows: Optional[ExportRows] = None,
                 build: Optional[Build] = None, model: Optional[type] = None,
                 template_file: str = "template.xlsx", export_file: str = "export.xlsx",
                 max_rows: int = MAX_ROWS):
        self.sheets: Dict[str, Sheet] = {s.title: s for s in sheets}
        self.export_rows = export_rows
        self.build = build
        self.model = model
        self.template_file = template_file
        self.export_file = export_file
        #: Rows read per sheet on import before giving up (see :data:`MAX_ROWS`; ``Sheet.max_rows`` overrides).
        self.max_rows = max_rows
        self._row_names: Dict[Tuple[str, int], set] = {}  # (sheet, row) -> cell values of the last import

    # ------------------------------------------------------------ writing

    def _sheet(self, wb, title: str, columns: Sequence[Tuple[str, str]], first: bool = False):
        _, Font, PatternFill, get_column_letter = _openpyxl()
        ws = wb.active if first else wb.create_sheet()
        ws.title = title
        ws.append([h for h, _ in columns])
        ws.append(["# " + d if i == 0 else d for i, (_, d) in enumerate(columns)])
        bold, grey = Font(bold=True), Font(italic=True, color="666666")
        fill = PatternFill("solid", fgColor="DDEBF7")
        for i, (name, _) in enumerate(columns, 1):
            ws.cell(1, i).font, ws.cell(1, i).fill = bold, fill
            ws.cell(2, i).font = grey
            ws.column_dimensions[get_column_letter(i)].width = max(12, min(40, len(name) + 6))
        ws.freeze_panes = "A3"
        return ws

    def workbook(self, extra_columns: Optional[Mapping[str, Sequence[Tuple[str, str]]]] = None):
        """A workbook with every sheet's header and help rows (``extra_columns`` appends dynamic columns)."""
        openpyxl = _openpyxl()[0]
        wb = openpyxl.Workbook()
        for i, s in enumerate(self.sheets.values()):
            self._sheet(wb, s.title, [*s.columns, *((extra_columns or {}).get(s.title, ()))], first=i == 0)
        return wb

    @staticmethod
    def save(wb) -> bytes:
        buf = io.BytesIO()
        wb.save(buf)
        return buf.getvalue()

    def blank_template(self) -> bytes:
        """An empty workbook with all sheets, column headers and help rows."""
        return self.save(self.workbook())

    def row(self, title: str, d: Dict[str, Any]) -> Dict[str, Any]:
        """Pop the fields that have a column out of a model dump; what is left goes to ``extra`` (if the sheet
        has one; otherwise it is dropped). ``yaml`` columns are written as flow text, ``list`` as a comma list.
        On an ``open_columns`` sheet the remaining scalar fields are kept as dynamic columns, in their order,
        after the known columns (only non-scalar leftovers go to ``extra``)."""
        sheet, d, row = self.sheets[title], dict(d), {}
        for col in sheet.headers:
            if col == EXTRA or col not in d:
                continue
            v, kind = d[col], sheet.kind(col)
            if kind in ("yaml", "yaml_any"):
                row[col] = flow(v) if v not in ({}, None) else None
            elif kind == "list" and isinstance(v, (list, tuple)):
                if any("," in str(x) for x in v):
                    continue  # not representable as a comma list: keep in extra
                row[col] = ",".join(map(str, v))
            elif _scalar(v):
                row[col] = v
            else:
                continue
            d.pop(col)
        if sheet.open_columns:
            for k in [k for k, v in d.items() if k not in sheet.headers and _scalar(v)]:
                row[k] = d.pop(k)
        if d and EXTRA in sheet.headers:
            row[EXTRA] = flow(d)
        return row

    def write(self, rows: Mapping[str, List[Dict[str, Any]]],
              extra_columns: Optional[Mapping[str, Sequence[Tuple[str, str]]]] = None) -> Tuple[bytes, List[str]]:
        """Workbook bytes for ``{sheet: [cell dict, ...]}``. A text longer than the Excel cell limit is left out
        with a warning. A text starting with one of :data:`FORMULA_PREFIXES` is written as literal text (string
        type, quote prefix): openpyxl would otherwise store ``=...`` as a formula."""
        wb = self.workbook(extra_columns)
        warnings: List[str] = []
        for title, sheet in self.sheets.items():
            ws = wb[title]
            headers = [*sheet.headers, *(h for h, _ in (extra_columns or {}).get(title, ()))]
            for i, r in enumerate(rows.get(title, ()), 3):
                cells = []
                for c in headers:
                    v = r.get(c)
                    if isinstance(v, str) and len(v) > CELL_LIMIT:
                        warnings.append(f"{title} row {i}, column {c!r}: longer than {CELL_LIMIT} characters "
                                        f"(Excel cell limit), left out")
                        v = None
                    cells.append(v)
                ws.append(cells)
                for j, v in enumerate(cells, 1):
                    if isinstance(v, str) and v.startswith(FORMULA_PREFIXES):
                        cell = ws.cell(ws.max_row, j)
                        cell.data_type = "s"
                        cell.quotePrefix = True
        return self.save(wb), warnings

    def export_xlsx(self, cfg: Any) -> Tuple[bytes, List[str]]:
        """``(bytes, warnings)``: the product's ``export_rows`` warnings first, then the shared ones."""
        if self.export_rows is None:
            raise ValueError("this workbook schema has no export_rows hook")
        res = self.export_rows(cfg)
        given: Mapping[str, Sequence[Tuple[str, str]]] = {}
        own: List[str] = []
        if isinstance(res, tuple):
            if len(res) not in (2, 3):
                raise ValueError("export_rows must return rows, (rows, extra_columns) or "
                                 "(rows, extra_columns, warnings)")
            given = res[1] or {}
            own = list(res[2] or ()) if len(res) == 3 else []
            res = res[0]
        rows = {t: [self.row(t, d) for d in ds] for t, ds in res.items()}
        data, warnings = self.write(rows, self.extra_columns(rows, given))
        return data, own + warnings

    def extra_columns(self, rows: Mapping[str, List[Dict[str, Any]]],
                      given: Optional[Mapping[str, Sequence[Tuple[str, str]]]] = None
                      ) -> Dict[str, List[Tuple[str, str]]]:
        """Dynamic columns per sheet for :meth:`write`: the ``given`` ``(header, help)`` pairs first, then, on
        ``open_columns`` sheets, every cell key of ``rows`` that is neither a known header nor given, in order of
        first appearance (empty help)."""
        out: Dict[str, List[Tuple[str, str]]] = {}
        for title, sheet in self.sheets.items():
            cols = [(h, d) for h, d in (given or {}).get(title, ())]
            if sheet.open_columns:
                seen = {*sheet.headers, *(h for h, _ in cols)}
                for r in rows.get(title, ()):
                    for k in r:
                        if k not in seen:
                            seen.add(k)
                            cols.append((k, ""))
            if cols:
                out[title] = cols
        return out

    # ------------------------------------------------------------ reading

    def read_sheet(self, ws, errors: List[str], warnings: List[str], title: Optional[str] = None,
                   extra_help: Optional[Sequence[Tuple[str, str]]] = None) -> List[SheetRow]:
        """Read a sheet as :class:`SheetRow` s (non-empty, non-comment rows). The first row after the header is the
        help row, skipped, when its first cell starts with ``#`` or when every other cell equals the help text of
        its column (``extra_help``: the ``(header, help)`` pairs of dynamic columns; a column without help text
        matches an empty cell), whatever its first cell says (sme-sim-common#41). Conversion and required-column
        errors are appended to ``errors`` (``"<sheet> row N, column 'x': reason"``) and mark the row not ok.
        A sheet with more rows than its cap (``Sheet.max_rows``, else :attr:`max_rows`) is an error; reading
        stops at the cap."""
        sheet = self.sheets[title or ws.title]
        cap = sheet.max_rows if sheet.max_rows is not None else self.max_rows
        known = set(sheet.headers)
        header: Optional[Dict[int, str]] = None
        names: Dict[int, str] = {}
        helps = {_norm(h): str(d or "").strip() for h, d in [*sheet.columns, *(extra_help or ())]}
        help_next = False
        out: List[SheetRow] = []
        for row_no, values in enumerate(ws.iter_rows(values_only=True), 1):
            if row_no > cap:
                errors.append(f"{sheet.title}: more than {cap} rows (row limit), import refused")
                return []
            if all(_blank(v) for v in values):
                continue
            first = next((v for v in values if not _blank(v)), None)
            if isinstance(first, str) and first.lstrip().startswith("#"):
                continue
            if help_next:
                help_next = False
                if self._is_help_row(values, names, helps):
                    continue
            if header is None:
                header, help_next = {}, True
                names = {i: _norm(v) for i, v in enumerate(values) if _norm(v)}
                for i, v in enumerate(values):
                    name = _norm(v)
                    if not name:
                        continue
                    if name not in known and not sheet.open_columns:
                        warnings.append(f"{sheet.title}: unknown column {v!r} ignored")
                        continue
                    header[i] = name
                missing = [c for c in dict.fromkeys((*sheet.required, *sheet.required_headers))
                           if c not in header.values()]
                if missing:
                    errors.append(f"{sheet.title} row {row_no}: missing column(s) {', '.join(missing)}")
                    return []
                continue
            raw = {name: values[i] for i, name in header.items() if i < len(values) and not _blank(values[i])}
            if any(c not in raw for c in sheet.skip_blank):
                continue
            n = len(errors)
            conv: Dict[str, Any] = {}
            for col, v in raw.items():
                try:
                    conv[col] = sheet.convert(col, v)
                except ValueError as e:
                    errors.append(f"{sheet.title} row {row_no}, column {col!r}: {e}")
            for col in sheet.required:
                if col not in raw:
                    errors.append(f"{sheet.title} row {row_no}, column {col!r}: required")
            out.append(SheetRow(row_no, conv, raw, ok=len(errors) == n))
            self._row_names[(sheet.title, row_no)] = {str(v) for v in raw.values() if isinstance(v, (str, int))}
        return out

    @staticmethod
    def _is_help_row(values: Sequence[Any], names: Dict[int, str], helps: Dict[str, str]) -> bool:
        """Every cell but the first equals the help text of its column (blank = no help), and at least one of
        them has help text (a row of blanks after the first cell is data)."""
        width = max(len(values), max(names, default=-1) + 1)
        some = False
        for i in range(1, width):
            want = helps.get(names[i], "") if i in names else ""
            v = values[i] if i < len(values) else None
            got = "" if _blank(v) else str(v).strip()
            if got != want:
                return False
            some = some or bool(want)
        return some

    def _extra_help(self, base: Any) -> Dict[str, List[Tuple[str, str]]]:
        """Help texts of the dynamic columns an export of ``base`` writes (best effort, for :meth:`read_sheet`)."""
        if self.export_rows is None or base is None:
            return {}
        try:
            res = self.export_rows(base)
            cols = res[1] if isinstance(res, tuple) and len(res) >= 2 else None
            return {t: [(str(h), str(d or "")) for h, d in c] for t, c in (cols or {}).items()}
        except Exception:  # noqa: BLE001 - a product hook bug only loses the dynamic help texts
            return {}

    def _drop_owner(self, errors: List[str]) -> List[str]:
        """``"<sheet> row N: X: message"`` -> ``"<sheet> row N: message"`` when a cell of that row is ``X`` (#39: the
        row already names the item)."""
        out: List[str] = []
        for e in errors:
            m = _ROW_RE.match(str(e))
            names = self._row_names.get((m["sheet"], int(m["row"]))) if m else None
            owner, sep, rest = m["message"].partition(": ") if m else ("", "", "")
            if names and sep and rest.strip() and owner in names:
                head = str(e)[:m.start("message")]
                e = RowMessage(head + rest, RowError(sheet=m["sheet"], row=int(m["row"]), column=m["column"], message=rest))
            out.append(e)
        return out

    def import_xlsx(self, data: bytes, base: Any = None) -> Tuple[Any, List[str]]:
        """``(config, warnings)`` on success, ``(None, errors)`` on failure; never raises."""
        try:
            openpyxl = _openpyxl()[0]
        except XlsxUnavailable as e:
            return None, [str(e)]
        if self.build is None:
            return None, ["this workbook schema has no build hook"]
        try:
            wb = openpyxl.load_workbook(io.BytesIO(data), data_only=True, read_only=True)
        except Exception as e:  # not a zip / not a workbook
            return None, [f"not a readable .xlsx file: {e}"]
        errors: List[str] = []
        warnings: List[str] = []
        self._row_names = {}
        try:
            for title, s in self.sheets.items():
                if not s.optional and title not in wb.sheetnames:
                    errors.append(f"sheet {title!r} is missing")
            if errors:
                return None, errors
            extra = self._extra_help(base)
            tables = {t: (self.read_sheet(wb[t], errors, warnings, t, extra.get(t)) if t in wb.sheetnames else [])
                      for t in self.sheets}
            try:
                cfg = self.build(tables, base, errors, warnings)
                if errors:
                    return None, self._drop_owner(errors)
                if isinstance(cfg, dict) and self.model is not None:
                    cfg = self.model.model_validate(cfg)
            except ValidationError as e:
                return None, errors + pydantic_errors(e, "workbook")
            except ValueError as e:
                return None, errors + [f"workbook: {e}"]
            if errors or cfg is None:
                return None, errors or ["workbook: no configuration built"]
            return cfg, warnings
        except Exception as e:  # a product hook bug must not escape the never-raises contract
            return None, errors + [f"workbook: {type(e).__name__}: {e}"]
        finally:
            wb.close()


def export_xlsx(cfg: Any, *, schema: XlsxSchema) -> Tuple[bytes, List[str]]:
    """Export ``cfg`` with ``schema``: ``(bytes, warnings)``. Raises :class:`XlsxUnavailable` without openpyxl."""
    return schema.export_xlsx(cfg)


def import_xlsx(data: bytes, base: Any = None, *, schema: XlsxSchema) -> Tuple[Any, List[str]]:
    """Import a workbook: ``(config, warnings)`` on success, ``(None, errors)`` on failure; never raises."""
    return schema.import_xlsx(data, base)
