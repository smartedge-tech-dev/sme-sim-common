"""Help rows recognised by their content, not only by a leading '#' (#41)."""
import io

import pytest

openpyxl = pytest.importorskip("openpyxl")

from sme_sim_common.xlsx import Sheet, XlsxSchema  # noqa: E402

COLS = [("device", "device name"), ("address", "0-based register"), ("count", "registers"), ("note", "")]


def _schema(tables, extra=None):
    def build(t, base, errors, warnings):
        tables.update(t)
        return {"ok": True}
    export = (lambda cfg: ({"Points": []}, {"Points": extra})) if extra else None
    return XlsxSchema([Sheet("Points", COLS, open_columns=True)], build=build, export_rows=export)


def _book(*rows):
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Points"
    for r in rows:
        ws.append(list(r))
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


HEAD = ["device", "address", "count", "note"]
DATA = ["PCS-1", "10", "2", None]


@pytest.mark.parametrize("first", ["# device name", None, "device name", "PCS-9", "  "])
def test_help_row_skipped_whatever_its_first_cell(first):
    tables = {}
    cfg, msgs = _schema(tables).import_xlsx(_book(HEAD, [first, "0-based register", "registers", None], DATA), {})
    assert cfg == {"ok": True}, msgs
    assert [r.raw for r in tables["Points"]] == [{"device": "PCS-1", "address": "10", "count": "2"}]


def test_data_rows_are_not_mistaken_for_help():
    tables = {}
    rows = [["PCS-1", "0-based register", "5", None],   # one cell equal to the help text
            ["PCS-2", None, None, None],                 # only the first cell: blanks are not a help row
            ["PCS-3", "0-based register", "registers", None]]  # not right after the header: data
    cfg, msgs = _schema(tables).import_xlsx(_book(HEAD, *rows), {})
    assert [r.raw["device"] for r in tables["Points"]] == ["PCS-1", "PCS-2", "PCS-3"]
    tables.clear()
    _schema(tables).import_xlsx(_book(HEAD, ["x", "0-based register", "registers", "a note"], DATA), {})
    assert len(tables["Points"]) == 2  # a non-empty cell where the help is empty: data


def test_hash_first_cell_rows_are_still_comments():
    tables = {}
    _schema(tables).import_xlsx(_book(HEAD, ["# help", "whatever"], DATA, ["# later comment", "x"]), {})
    assert len(tables["Points"]) == 1


def test_dynamic_column_help_texts_count():
    tables = {}
    head = HEAD + ["scale"]
    schema = _schema(tables, extra=[("scale", "multiplier")])
    schema.import_xlsx(_book(head, [None, "0-based register", "registers", None, "multiplier"], DATA), object())
    assert len(tables["Points"]) == 1
    tables.clear()
    schema.import_xlsx(_book(head, [None, "0-based register", "registers", None, "2.5"], DATA), object())
    assert len(tables["Points"]) == 2


def test_exported_workbook_with_cleared_help_cell_round_trips():
    tables = {}
    schema = _schema(tables)
    wb = openpyxl.load_workbook(io.BytesIO(schema.blank_template()))
    ws = wb["Points"]
    ws.cell(2, 1).value = None
    ws.append(DATA)
    buf = io.BytesIO()
    wb.save(buf)
    cfg, msgs = schema.import_xlsx(buf.getvalue(), {})
    assert cfg == {"ok": True} and len(tables["Points"]) == 1
