"""Layout-preserving YAML write-back (sme-sim-common#21): merge_yaml_text, config_data and their wiring."""

import asyncio
import copy
import datetime as dt
import difflib
import enum
from typing import List, Optional

import yaml
from pydantic import BaseModel
from starlette.testclient import TestClient

from sme_sim_common.config import StrictModel, parse_text
from sme_sim_common.web import make_base_app
from sme_sim_common.yaml_merge import config_data, merge_yaml_text

from _sim_fixture import YAML, Config, Engine

DOC = """# Demo site (hand written)
simulation:
  tick_seconds: 0.5   # fast
devices:
  # the PCS
  - name: pcs1
    unit: 1
    tags: {kind: pcs, mode: "ON"}
    points:
      - name: p      # active power
        value: 1.5
      - {name: q, value: 0}
  # the meter
  - name: meter
    unit: 2
    # unit: 9   (old address)
  # the battery
  - name: bat
    unit: 3
# schedule (YAML 1.1 on purpose)
schedule:
  enabled: on
  start: 8:30
  day: 2026-12-24
  label: "OFF"
  note: 'single'
"""


def changed(a: str, b: str) -> List[str]:
    return [ln for ln in difflib.unified_diff(a.splitlines(), b.splitlines(), n=0, lineterm="")
            if ln[:1] in "+-" and not ln.startswith(("+++", "---"))]


def merged(new, base=DOC, **kw):
    out = merge_yaml_text(base, new, **kw)
    assert yaml.safe_load(out) == new  # #21: the result reads back as the new data (YAML 1.1)
    return out


def data(base=DOC):
    return copy.deepcopy(yaml.safe_load(base))


# ---------------------------------------------------------------- acceptance criteria


def test_unchanged_data_returns_text_as_is():
    assert merge_yaml_text(DOC, data()) == DOC


def test_one_field_changes_one_line():
    new = data()
    new["devices"][0]["points"][0]["value"] = 2.5
    out = merged(new)
    assert changed(DOC, out) == ["-        value: 1.5", "+        value: 2.5"]


def test_delete_middle_device_keeps_other_comments():
    new = data()
    del new["devices"][1]
    out = merged(new)
    assert changed(DOC, out) == ["-  # the meter", "-  - name: meter", "-    unit: 2", "-    # unit: 9   (old address)"]
    assert "  # the battery\n  - name: bat\n" in out and "  # the PCS\n  - name: pcs1\n" in out


def test_add_device_writes_only_given_fields_and_keeps_section_comment():
    new = data()
    new["devices"].append({"name": "pv", "unit": 4})
    new["devices"].insert(1, {"name": "ess"})
    out = merged(new)
    assert changed(DOC, out) == ["+  - name: ess", "+  - name: pv", "+    unit: 4"]
    assert out.index("name: pv") < out.index("# schedule")


def test_yaml11_semantics_survive_unrelated_edit():
    new = data()
    assert new["schedule"] == {"enabled": True, "start": 510, "day": dt.date(2026, 12, 24), "label": "OFF",
                               "note": "single"}
    new["simulation"]["tick_seconds"] = 1.0
    out = merged(new)
    assert "  enabled: on\n  start: 8:30\n  day: 2026-12-24\n  label: \"OFF\"\n" in out


def test_yaml11_new_values_are_written_so_pyyaml_reads_them_back():
    new = data()
    new["schedule"].update(enabled=False, start=600, day=dt.date(2027, 1, 1), label="on", note="8:30")
    new["schedule"]["extra"] = {"a": "yes", "b": "2026-01-01", "c": "ON"}
    out = merged(new)
    assert '  label: "on"\n' in out and "  note: '8:30'\n" in out  # quote style of the old value kept
    assert "  enabled: false\n" in out and "  start: 600\n" in out and "  day: 2027-01-01\n" in out


def test_flow_style_is_kept():
    new = data()
    new["devices"][0]["tags"]["mode"] = "OFF"
    new["devices"][0]["points"][1]["value"] = 7
    out = merged(new)
    assert changed(DOC, out) == ['-    tags: {kind: pcs, mode: "ON"}', '+    tags: {kind: pcs, mode: "OFF"}',
                                 "-      - {name: q, value: 0}", "+      - {name: q, value: 7}"]
    new["devices"][0]["tags"]["extra"] = 1
    assert "    tags: {kind: pcs, mode: \"OFF\", extra: 1}\n" in merged(new)


def test_removed_key_and_shape_change():
    new = data()
    del new["simulation"]["tick_seconds"]
    new["simulation"]["time_scale"] = 2.0
    new["devices"][2]["unit"] = [1, 2]
    out = merged(new)
    assert "tick_seconds" not in out and "  time_scale: 2.0\n" in out
    assert "  - name: bat\n    unit:\n      - 1\n      - 2\n" in out  # indented lists like the file


def test_multiline_string_is_literal_block():
    new = data()
    new["schedule"]["note"] = "line 1\nline 2"
    assert "  note: |-\n    line 1\n    line 2\n" in merged(new)


# ---------------------------------------------------------------- identity keys


BAC = """devices:
  - device_id: 100   # first
    name: same
    objects:
      - name: ai1
        description: room
      # second object
      - name: ai2
  - device_id: 200
    name: same
"""


def test_registered_identity_keys():
    keys = {"devices": "device_id", "devices[].objects": "name"}
    new = data(BAC)
    new["devices"][0]["objects"].pop(0)
    new["devices"].insert(0, {"device_id": 50, "name": "same"})
    out = merged(new, BAC, keys=keys)
    assert changed(BAC, out) == ["+  - device_id: 50", "+    name: same", "-      - name: ai1",
                                 "-        description: room"]


def test_composite_identity_key():
    base = """variables:
  - {component: A, variable: X, value: 1}
  # B / X
  - {component: B, variable: X, value: 2}
"""
    keys = {"variables": ("component", "variable")}
    new = data(base)
    new["variables"] = [new["variables"][1], {"component": "C", "variable": "X", "value": 3}]
    new["variables"][0]["value"] = 5
    out = merged(new, base, keys=keys)
    assert out == """variables:
  # B / X
  - {component: B, variable: X, value: 5}
  - {component: C, variable: X, value: 3}
"""


def test_auto_identity_id_and_index_fallback():
    base = "chargers:\n  - id: cp1\n    # note\n    password: x\n  - id: cp2\nlist: [1, 2, 3]\n"
    new = data(base)
    new["chargers"].reverse()  # reorder: the list is rewritten, data still right
    merged(new, base)
    new = data(base)
    new["list"][1] = 9
    assert merged(new, base).endswith("list: [1, 9, 3]\n")


# ---------------------------------------------------------------- mask


SECRET = """chargers:
  - id: cp1   # main charger
    password: s3cret
mini_csms:
  auth:
    credentials:
      - id: u1
        password: other
"""


def test_masked_value_means_unchanged():
    new = data(SECRET)
    new["chargers"][0]["password"] = "********"
    new["mini_csms"]["auth"]["credentials"][0]["password"] = "********"
    out = merge_yaml_text(SECRET, new, mask="********")
    assert out == SECRET and "********" not in out
    new["chargers"].append({"id": "cp2", "password": "********"})  # nothing to keep: left out
    out = merge_yaml_text(SECRET, new, mask="********")
    assert "********" not in out and yaml.safe_load(out)["chargers"][1] == {"id": "cp2"}


def test_masked_put_reloads_from_model(tmp_path):
    f = tmp_path / "site.yaml"
    f.write_text(YAML, encoding="utf-8")

    class Masked(Engine):
        yaml_mask = "********"

    eng = Masked(parse_text(YAML, Config), config_text=YAML, config_path=f)
    with TestClient(make_base_app(eng, manage_engine=False)) as c:
        text = YAML.replace("unit: 1", "unit: 1\n    description: '********'")
        assert c.put("/api/config", content=text).status_code == 200
        assert "********" not in eng.config_text and "# site comment" in eng.config_text


# ---------------------------------------------------------------- fallbacks / encoding


def test_fallbacks_dump_plain_yaml():
    new = {"a": 1, "b": [1, 2]}
    plain = yaml.safe_dump(new, allow_unicode=True, sort_keys=False)
    for base in (None, "", "   \n", "a: [unclosed\n", "- just\n- a list\n"):  # a JSON base stays JSON (#29)
        assert merge_yaml_text(base, new) == plain


def test_crlf_and_bom_kept():
    base = "﻿# c\r\na: 1\r\nb: 2\r\n"
    assert merge_yaml_text(base, {"a": 1, "b": 3}) == "﻿# c\r\na: 1\r\nb: 3\r\n"


# ---------------------------------------------------------------- config_data / engine / web


class Kind(str, enum.Enum):
    pcs = "pcs"


class Sim(StrictModel):
    running: bool = True


class Cfg(StrictModel):
    simulation: Sim = Sim()
    kind: Kind = Kind.pcs
    day: Optional[dt.date] = None
    items: List[int] = []


def test_config_data_set_fields_native_types_and_touched_nested_model():
    cfg = Cfg.model_validate({"kind": "pcs", "day": "2026-01-02"})
    assert config_data(cfg) == {"kind": "pcs", "day": dt.date(2026, 1, 2)}
    cfg.simulation.running = False  # #17: edited in place, parent's fields_set unchanged
    assert config_data(cfg)["simulation"] == {"running": False}
    assert config_data({"x": 1}) == {"x": 1}


def test_engine_config_changed_keeps_comments():
    e = Engine(parse_text(YAML, Config), config_text=YAML)
    e.config.devices[0].points[0].value = 2.0
    e.config_changed()
    assert changed(YAML, e.config_text) == ["-        value: 1.5", "+        value: 2.0"]
    asyncio.run(e.reload(parse_text(e.config_text.replace("unit: 1", "unit: 5"), Config)))  # reload(cfg), no text
    assert "  - name: pcs1   # inline comment\n    unit: 5\n" in e.config_text and "# site comment" in e.config_text


def test_engine_dump_config_override():
    class AsDict(Engine):
        yaml_identity_keys = {"devices": "name"}

        def dump_config(self, config):
            return {"devices": [{"name": d.name} for d in config.devices]}

    class AsText(Engine):
        def dump_config(self, config):
            return "legacy: true\n"

    e = AsDict(parse_text(YAML, Config), config_text=YAML)
    e.config_changed()
    assert e.config_text == "# site comment\ndevices:\n  - name: pcs1   # inline comment\n"
    e = AsText(parse_text(YAML, Config), config_text=YAML)
    e.config_changed()
    assert e.config_text == "legacy: true\n"


def test_device_edits_keep_comments(tmp_path):
    eng = Engine(parse_text(YAML, Config), config_text=YAML, config_path=tmp_path / "site.yaml")
    with TestClient(make_base_app(eng, manage_engine=False)) as c:
        assert c.post("/api/devices", json={"name": "pcs2", "unit": 2}).status_code == 200
        assert changed(YAML, eng.config_text) == ["+  - name: pcs2", "+    unit: 2"]
        put = "# my edit\nsimulation: {tick_seconds: 0.05}\ndevices:\n- name: pcs1\n"
        assert c.put("/api/config", content=put).status_code == 200
        assert c.post("/api/config/save").status_code == 200
        assert (tmp_path / "site.yaml").read_text(encoding="utf-8") == put  # whole-text edit saved as sent


# ---------------------------------------------------------------- normalize (1.5.1)


from pydantic import BeforeValidator  # noqa: E402
from typing import Annotated, Dict  # noqa: E402

Str = Annotated[str, BeforeValidator(lambda v: str(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else v)]


class OCharger(StrictModel):
    id: str
    heartbeat: int = 60
    config_keys: Dict[str, Str] = {}
    note: Optional[str] = None


class OCfg(StrictModel):
    chargers: List[OCharger] = []
    level: str = "info"


OCPP = """# chargers
chargers:
  - id: cp1   # main
    config_keys: {HeartbeatInterval: 60, Mode: fast}
  - id: cp2
    note: second
"""


def _norm(d):
    return OCfg.model_validate(d).model_dump(mode="json", exclude_defaults=True)


def test_normalize_keeps_coerced_values_as_written():
    cfg = OCfg.model_validate(yaml.safe_load(OCPP))  # HeartbeatInterval: 60 -> "60"
    cfg.chargers[1].note = "changed"
    out = merge_yaml_text(OCPP, config_data(cfg), normalize=_norm)
    assert changed(OCPP, out) == ["-    note: second", "+    note: changed"]
    assert _norm(yaml.safe_load(out)) == _norm(config_data(cfg))


def test_normalize_does_not_add_defaults_of_a_full_rebuild():
    cfg = OCfg.model_validate(OCfg.model_validate(yaml.safe_load(OCPP)).model_dump())  # every field set
    assert "heartbeat" in config_data(cfg)["chargers"][0] and "level" in config_data(cfg)
    assert merge_yaml_text(OCPP, config_data(cfg), normalize=_norm) == OCPP
    cfg.chargers[0].heartbeat = 30  # a real change still lands, and only it
    out = merge_yaml_text(OCPP, config_data(cfg), normalize=_norm)
    assert changed(OCPP, out) == ["+    heartbeat: 30"]


def test_normalize_back_to_default_and_failures():
    base = "chargers:\n  - id: cp1\n    heartbeat: 30\n"
    assert merge_yaml_text(base, {"chargers": [{"id": "cp1"}]}, normalize=_norm) == "chargers:\n  - id: cp1\n"
    boom = lambda d: 1 / 0  # noqa: E731 - a failing normalize is ignored
    assert merge_yaml_text(base, {"chargers": [{"id": "cp1", "heartbeat": 5}]}, normalize=boom).endswith("heartbeat: 5\n")


def test_engine_yaml_normalize_hook():
    class Norm(Engine):
        def yaml_normalize(self, data):
            return Config.model_validate(data).model_dump(mode="json", exclude_defaults=True)

    e = Norm(parse_text(YAML, Config), config_text=YAML)
    asyncio.run(e.reload(Config.model_validate(e.config.model_dump())))  # full rebuild: nothing to write
    assert e.config_text == YAML


# ---------------------------------------------------------------- CRLF / BOM files on save (1.5.1)


def test_save_keeps_crlf_and_bom_of_the_file(tmp_path):
    from sme_sim_common.config import load_file, write_config_text

    f = tmp_path / "site.yaml"
    f.write_bytes(b"\xef\xbb\xbf" + YAML.replace("\n", "\r\n").encode())
    text = f.read_text(encoding="utf-8-sig")  # universal newlines: LF in memory, like the products
    e = Engine(load_file(f, Config), config_text=text, config_path=f)
    e.config.devices[0].points[0].value = 2.0
    e.config_changed()
    e.save_config()
    raw = f.read_bytes()
    assert raw.startswith(b"\xef\xbb\xbf") and raw.count(b"\r\n") == raw.count(b"\n")
    assert changed(YAML, raw[3:].decode().replace("\r\n", "\n")) == ["-        value: 1.5", "+        value: 2.0"]
    with TestClient(make_base_app(e, manage_engine=False)) as c:  # the web Save route too
        e.config.devices[0].unit = 7
        e.config_changed()
        assert c.post("/api/config/save").status_code == 200
    raw = f.read_bytes()
    assert b"    unit: 7\r\n" in raw and raw.count(b"\r\n") == raw.count(b"\n")
    new = tmp_path / "new.yaml"
    write_config_text(new, "a: 1\n")
    assert new.read_bytes() == b"a: 1\n"


def test_donor_item_copied_as_written_only_when_equal():
    """#28: a list item that comes back is copied from ``donor`` with its comments; a changed one is dumped."""
    base = "devices:\n    - name: a\n      unit: 1\n"
    donor = "devices:\n  # the b meter\n  - name: b  # note\n    unit: 2\n  - name: a\n    unit: 1\n"
    out = merge_yaml_text(base, {"devices": [{"name": "b", "unit": 2}, {"name": "a", "unit": 1}]}, donor=donor)
    assert out == "devices:\n    # the b meter\n    - name: b  # note\n      unit: 2\n    - name: a\n      unit: 1\n"
    out = merge_yaml_text(base, {"devices": [{"name": "b", "unit": 3}, {"name": "a", "unit": 1}]}, donor=donor)
    assert "note" not in out and yaml.safe_load(out)["devices"][0] == {"name": "b", "unit": 3}
    assert merge_yaml_text(base, {"devices": [{"name": "a", "unit": 1}, {"name": "b", "unit": 2}]},
                           donor="not: [yaml") .startswith("devices:")


def _typed_eq(a, b):
    from sme_sim_common.yaml_merge import _eq
    return _eq(a, b)


def test_type_changes_written_back():  # sme-sim-common#32
    base = "# head\na: 1   # keep\nb: 2.0\nc: true\n"
    for new in ({"a": 1.0, "b": 2.0, "c": True}, {"a": True, "b": 2.0, "c": True},
                {"a": 1, "b": 2, "c": True}, {"a": 1, "b": 2.0, "c": 1}):
        out = merge_yaml_text(base, new)
        assert _typed_eq(yaml.safe_load(out), new), (new, out)
        assert out.startswith("# head\na: ") and "# keep" in out
    assert merge_yaml_text(base, {"a": 1.0, "b": 2.0, "c": True}) == "# head\na: 1.0   # keep\nb: 2.0\nc: true\n"


def test_nested_type_changes_written_back():  # sme-sim-common#32
    base = "x:\n  y: 1  # c1\n  z: [1, 2]\nl:\n  - v: 0  # c2\n"
    new = {"x": {"y": 1.0, "z": [1, True]}, "l": [{"v": False}]}
    out = merge_yaml_text(base, new)
    assert _typed_eq(yaml.safe_load(out), new)
    assert out == "x:\n  y: 1.0  # c1\n  z: [1, true]\nl:\n  - v: false  # c2\n"
    # unchanged including types: the text is returned as is
    assert merge_yaml_text(base, yaml.safe_load(base)) == base


def test_scalar_list_item_removed_keeps_comments():  # sme-sim-common#33 case 1
    base = "ports:\n  - 1  # one\n  # about two\n  - 2  # two\n  - 3  # three\nstates: [a, b]\n"
    assert merge_yaml_text(base, {"ports": [1, 3], "states": ["a", "b"]}) == \
        "ports:\n  - 1  # one\n  - 3  # three\nstates: [a, b]\n"
    # removal + insertion elsewhere: the untouched items keep their comments
    out = merge_yaml_text(base, {"ports": [0, 1, 3], "states": ["a", "b"]})
    assert out == "ports:\n  - 0\n  - 1  # one\n  - 3  # three\nstates: [a, b]\n"
    # type-aware: 1.0 is not the item 1
    out = merge_yaml_text(base, {"ports": [1.0, 3], "states": ["a", "b"]})
    assert _typed_eq(yaml.safe_load(out)["ports"], [1.0, 3]) and "- 3  # three" in out


def test_reordered_scalar_list_moves_comments():  # sme-sim-common#33
    base = "ports:\n  - 1  # one\n  - 2  # two\n  - 3  # three\n"
    assert merge_yaml_text(base, {"ports": [3, 1, 2]}) == "ports:\n  - 3  # three\n  - 1  # one\n  - 2  # two\n"


REORDER = """items:
  # i1 c
  - name: x  # x c
    v: 1
    # x trailer
  # lead y
  - name: y  # y c
    v: 2
  - name: z
    v: 3
flow:  # flow c
  - 1
"""


def test_reordered_identity_list_moves_item_text():  # sme-sim-common#33 case 2
    x, y, z = {"name": "x", "v": 1}, {"name": "y", "v": 2}, {"name": "z", "v": 3}
    out = merge_yaml_text(REORDER, {"items": [y, z, x], "flow": [1]})
    assert out == """items:
  # lead y
  - name: y  # y c
    v: 2
  - name: z
    v: 3
  # i1 c
  - name: x  # x c
    v: 1
    # x trailer
flow:  # flow c
  - 1
"""
    # moved and edited at the same time (a nested change inside the moved item)
    out = merge_yaml_text(REORDER, {"items": [z, {"name": "x", "v": 1.5}, y], "flow": [1]})
    assert _typed_eq(yaml.safe_load(out), {"items": [z, {"name": "x", "v": 1.5}, y], "flow": [1]})
    for c in ("# i1 c", "# x c", "# x trailer", "# lead y", "# y c", "# flow c"):
        assert c in out
    assert "  - name: x  # x c\n    v: 1.5\n" in out


def test_renamed_identity_key_keeps_item_text():  # sme-sim-common#33 case 3
    base = "objects:\n  # analog value 1\n  - name: AV1  # main\n    unit: 1\n  - name: AV2\n    unit: 2\n"
    out = merge_yaml_text(base, {"objects": [{"name": "AV1x", "unit": 1}, {"name": "AV2", "unit": 2}]})
    assert out == "objects:\n  # analog value 1\n  - name: AV1x  # main\n    unit: 1\n  - name: AV2\n    unit: 2\n"
    # registered key, rename + other edit in the same item
    out = merge_yaml_text(base, {"objects": [{"name": "AV1x", "unit": 7}, {"name": "AV2", "unit": 2}]},
                          {"objects": "name"})
    assert out == "objects:\n  # analog value 1\n  - name: AV1x  # main\n    unit: 7\n  - name: AV2\n    unit: 2\n"
    # one item gone, a new one somewhere else: not a rename
    out = merge_yaml_text(base, {"objects": [{"name": "AV2", "unit": 2}, {"name": "AV3", "unit": 3}]})
    assert "AV1" not in out and "# analog value 1" not in out and out.startswith("objects:\n  - name: AV2\n")


_OBJS = ("objects:\n  # c1\n  - name: AV1  # m1\n    unit: 1\n    kind: a\n"
         "  # c2\n  - name: AV2  # m2\n    unit: 2\n    kind: b\n")


def _av(name, unit, kind):
    return {"name": name, "unit": unit, "kind": kind}


def test_renamed_item_paired_by_similarity():  # sme-sim-common#33: rename + insert / remove / move
    new = {"objects": [_av("AV1x", 1, "a"), _av("NEW", 9, "z"), _av("AV2", 2, "b")]}
    out = merge_yaml_text(_OBJS, new)
    assert _typed_eq(yaml.safe_load(out), new)
    assert out.startswith("objects:\n  # c1\n  - name: AV1x  # m1\n    unit: 1\n") and "# c2\n  - name: AV2  # m2" in out
    new = {"objects": [_av("AV2x", 2, "b")]}  # rename + remove
    assert merge_yaml_text(_OBJS, new) == "objects:\n  # c2\n  - name: AV2x  # m2\n    unit: 2\n    kind: b\n"
    base = _OBJS + "  - name: AV3\n    unit: 3\n    kind: c\n"
    new = {"objects": [_av("AV3", 3, "c"), _av("AV1", 1, "a"), _av("AV2x", 2, "b")]}  # rename + move
    out = merge_yaml_text(base, new)
    assert _typed_eq(yaml.safe_load(out), new) and "  # c2\n  - name: AV2x  # m2\n" in out and "# c1" in out
    # registered key; half of the other keys equal is not enough: a remove + an insert
    new = {"objects": [_av("Z", 1, "q"), _av("NEW", 9, "z"), _av("AV2", 2, "b")]}
    out = merge_yaml_text(_OBJS, new, {"objects": "name"})
    assert "# m1" not in out and "# c1" not in out and "# m2" in out


def test_duplicated_identity_keys_match_unique_ones_by_identity():  # sme-sim-common#33
    base = ("objects:\n  # first\n  - name: A\n    unit: 1\n    kind: x\n  # second\n  - name: A\n    unit: 2\n"
            "    kind: y\n  # bee\n  - name: B  # b\n    unit: 3\n    kind: z\n")
    new = {"objects": [_av("B", 4, "z"), _av("A", 1, "x"), _av("A", 5, "y")]}
    out = merge_yaml_text(base, new)
    assert out == ("objects:\n  # bee\n  - name: B  # b\n    unit: 4\n    kind: z\n  # first\n  - name: A\n"
                   "    unit: 1\n    kind: x\n  # second\n  - name: A\n    unit: 5\n    kind: y\n")
    # the duplicated ones are matched by similarity: the second A edited, the first renamed
    new = {"objects": [_av("R", 1, "x"), _av("A", 9, "y"), _av("B", 3, "z")]}
    out = merge_yaml_text(base, new)
    assert _typed_eq(yaml.safe_load(out), new)
    assert "  # first\n  - name: R\n" in out and "  # second\n  - name: A\n    unit: 9\n" in out


def test_equal_values_keep_their_order():  # sme-sim-common#33
    base = "xs:\n  - 1  # one-a\n  - 2\n  - 1  # one-b\n"
    assert merge_yaml_text(base, {"xs": [2, 1, 1]}) == "xs:\n  - 2\n  - 1  # one-a\n  - 1  # one-b\n"
    assert merge_yaml_text(base, {"xs": [1, 1, 2]}) == "xs:\n  - 1  # one-a\n  - 1  # one-b\n  - 2\n"
    assert merge_yaml_text(base, {"xs": [1, 3, 2, 1]}) == "xs:\n  - 1  # one-a\n  - 3\n  - 2\n  - 1  # one-b\n"
    base = "xs:\n  - 1  # one-a\n  - 9\n  - 1  # one-b\n"
    assert merge_yaml_text(base, {"xs": [9, 1, 1]}) == "xs:\n  - 9\n  - 1  # one-a\n  - 1  # one-b\n"


def test_self_referencing_and_shared_anchors():  # sme-sim-common#33: recursion guard
    from sme_sim_common.yaml_merge import _eq
    cyc = "a: &a\n  x: 1\n  self: *a\nb: 2  # bee\n"
    d1, d2 = yaml.safe_load(cyc), yaml.safe_load(cyc)
    assert _eq(d1, d2) and merge_yaml_text(cyc, d2) == cyc
    d2["b"] = 3
    assert not _eq(d1, d2) and merge_yaml_text(cyc, d2) == "a: &a\n  x: 1\n  self: *a\nb: 3  # bee\n"
    d2 = yaml.safe_load(cyc)
    d2["a"]["x"] = 5
    out = merge_yaml_text(cyc, d2)
    assert out == "a: &a\n  x: 5\n  self: *a\nb: 2  # bee\n" and _eq(yaml.safe_load(out), d2)
    assert merge_yaml_text(cyc, d2, mask="***") == out
    shared = "base: &b\n  port: 1  # p\nx: *b\nl:\n  - *b\ny: 2  # why\n"
    same = {"base": {"port": 7}, "x": {"port": 7}, "l": [{"port": 7}], "y": 2}
    out = merge_yaml_text(shared, same)  # #40: the anchor is edited, every alias (also the list item) stays
    assert out == "base: &b\n  port: 7  # p\nx: *b\nl:\n  - *b\ny: 2  # why\n"
    apart = {"base": {"port": 1}, "x": {"port": 7}, "l": [{"port": 8}], "y": 2}
    out = merge_yaml_text(shared, apart)
    assert out == "base: &b\n  port: 1  # p\nx:\n  port: 7\nl:\n  - port: 8\ny: 2  # why\n"


# ---- sme-sim-common#40: shared anchors are edited in place

ANCHORED = """# top
devices:
  - name: A  # a
    unit_id: 1
    params: &p {voltage_v: 230}
    template: power_meter
  # dev B
  - name: B
    unit_id: 2
    template: power_meter
    params: *p
"""


def _no_dump(monkeypatch):
    from sme_sim_common import yaml_merge

    def boom(_data):
        raise AssertionError("whole-document dump")
    monkeypatch.setattr(yaml_merge, "_dump", boom)


def _check(base, data):
    out = merge_yaml_text(base, data)
    assert _typed_eq(yaml.safe_load(out), data)
    return out


def test_anchor_changed_for_one_use_detaches_the_others(monkeypatch):  # the issue's reproduction
    _no_dump(monkeypatch)
    data = yaml.safe_load(ANCHORED)
    data["devices"][0]["params"] = {"voltage_v": 240}
    out = _check(ANCHORED, data)
    assert out == ANCHORED.replace("230", "240").replace("params: *p", "params:\n      voltage_v: 230")
    loaded = yaml.safe_load(out)
    assert loaded["devices"][0]["params"]["voltage_v"] == 240 and loaded["devices"][1]["params"]["voltage_v"] == 230


def test_anchor_changed_for_every_use_edits_the_anchor(monkeypatch):
    _no_dump(monkeypatch)
    data = yaml.safe_load(ANCHORED)
    data["devices"][0]["params"]["voltage_v"] = 240  # the shared dict: both uses change
    assert _check(ANCHORED, data) == ANCHORED.replace("230", "240")


def test_alias_use_diverging_is_written_out(monkeypatch):
    _no_dump(monkeypatch)
    data = yaml.safe_load(ANCHORED)
    data["devices"][1]["params"] = {"voltage_v": 240}
    assert _check(ANCHORED, data) == ANCHORED.replace("params: *p", "params:\n      voltage_v: 240")


def test_anchor_owner_removed_or_moved_after_its_alias(monkeypatch):
    _no_dump(monkeypatch)
    data = yaml.safe_load(ANCHORED)
    del data["devices"][0]
    out = _check(ANCHORED, data)
    assert "# top" in out and "# dev B" in out and "*p" not in out and "# a" not in out
    data = yaml.safe_load(ANCHORED)
    data["devices"].reverse()
    out = _check(ANCHORED, data)
    assert "# top" in out and "# dev B" in out and "  - name: A  # a" in out and "*p" not in out


def test_anchored_scalar_keeps_its_anchor(monkeypatch):
    _no_dump(monkeypatch)
    base = "t: &t 5  # t\nu: *t\n"
    assert _check(base, {"t": 6, "u": 5}) == "t: &t 6  # t\nu: 5\n"
    assert _check(base, {"t": 6, "u": 6}) == "t: &t 6  # t\nu: *t\n"
    assert _check(base, {"t": 5, "u": 6}) == "t: &t 5  # t\nu: 6\n"


MERGED = "base: &base\n  a: 1  # a\n  b: 2\ndev:  # d\n  <<: *base\n  b: 3  # bb\nz: 1  # z\n"


def test_merge_key_kept(monkeypatch):
    _no_dump(monkeypatch)
    data = yaml.safe_load(MERGED)
    data["dev"]["b"] = 4  # the override changed
    assert _check(MERGED, data) == MERGED.replace("b: 3", "b: 4")
    data = yaml.safe_load(MERGED)
    data["dev"]["a"] = 7  # an inherited value changed: becomes an explicit entry
    assert _check(MERGED, data) == MERGED.replace("  b: 3  # bb\n", "  b: 3  # bb\n  a: 7\n")
    data = yaml.safe_load(MERGED)
    data["base"]["a"] = data["dev"]["a"] = 5  # the base changed for every use
    assert _check(MERGED, data) == MERGED.replace("a: 1", "a: 5")
    data = yaml.safe_load(MERGED)
    data["base"]["a"] = 5  # the base changed, dev keeps the old values: its source is written out
    out = _check(MERGED, data)
    assert out == MERGED.replace("a: 1", "a: 5").replace("<<: *base", "<<:\n    a: 1\n    b: 2")
    data = yaml.safe_load(MERGED)
    del data["dev"]["a"]  # an inherited key removed
    assert _check(MERGED, data) == MERGED.replace("<<: *base", "<<: {}")


ALIAS_ITEMS = ("base: &b {port: 1}  # base\nc: &c 3\nl:\n  # one\n  - *b  # alias b\n  # two\n  - x: 2\n"
               "  # three\n  - *c\ny: 2  # why\n")


def test_alias_list_items_are_located(monkeypatch):  # sme-sim-common#40: `- *b` items keep their text
    _no_dump(monkeypatch)
    data = yaml.safe_load(ALIAS_ITEMS)
    data["l"].reverse()
    assert _check(ALIAS_ITEMS, data) == ("base: &b {port: 1}  # base\nc: &c 3\nl:\n  # three\n  - *c\n  # two\n"
                                         "  - x: 2\n  # one\n  - *b  # alias b\ny: 2  # why\n")
    data = yaml.safe_load(ALIAS_ITEMS)
    del data["l"][1]
    assert _check(ALIAS_ITEMS, data) == ALIAS_ITEMS.replace("  # two\n  - x: 2\n", "")
    data = yaml.safe_load(ALIAS_ITEMS)
    del data["l"][0]
    assert _check(ALIAS_ITEMS, data) == ALIAS_ITEMS.replace("  # one\n  - *b  # alias b\n", "")
    data = yaml.safe_load(ALIAS_ITEMS)
    data["l"].insert(1, {"x": 9})
    assert _check(ALIAS_ITEMS, data) == ALIAS_ITEMS.replace("  # two\n", "  - x: 9\n  # two\n")
    data = yaml.safe_load(ALIAS_ITEMS)
    data["l"][0] = {"port": 5}  # the alias item diverges
    assert _check(ALIAS_ITEMS, data) == ALIAS_ITEMS.replace("- *b", "- port: 5")
    data = yaml.safe_load(ALIAS_ITEMS)
    data["base"]["port"] = 5  # the anchor changes for every use
    assert _check(ALIAS_ITEMS, data) == ALIAS_ITEMS.replace("port: 1", "port: 5")
    data = yaml.safe_load(ALIAS_ITEMS)
    data["l"] = [data["l"][2], {"x": 2, "z": 1}, data["l"][0]]  # alias items moved around a replaced item
    assert _check(ALIAS_ITEMS, data) == ("base: &b {port: 1}  # base\nc: &c 3\nl:\n  # three\n  - *c\n"
                                         "  - x: 2\n    z: 1\n  # one\n  - *b  # alias b\ny: 2  # why\n")
