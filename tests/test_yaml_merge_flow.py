"""In-place edits inside flow mappings and flow sequences (sme-sim-common#50)."""

import pytest
import yaml

from sme_sim_common.yaml_merge import merge_yaml_text


def _merge(base: str, new: dict) -> str:
    out = merge_yaml_text(base, new)
    assert yaml.safe_load(out) == new
    return out


def test_issue_50_delete_key_from_flow_list_item():
    base = ("items:\n"
            "- {id: 'TRF-01', a: 1,  b: \"x\", session: {ev_model: pool}}  # c\n"
            "- {id: 'TRF-02', a: 2}\n")
    new = yaml.safe_load(base)
    del new["items"][0]["b"]
    assert _merge(base, new) == ("items:\n"
                                 "- {id: 'TRF-01', a: 1,  session: {ev_model: pool}}  # c\n"
                                 "- {id: 'TRF-02', a: 2}\n")


def test_issue_50_set_then_delete_is_byte_identical():
    base = "items:\n- {id: 'TRF-01',  session: {ev_model: pool}}  # c\n"
    new = yaml.safe_load(base)
    new["items"][0]["behavior"] = {"kind": "x"}
    mid = _merge(base, new)
    assert mid == "items:\n- {id: 'TRF-01',  session: {ev_model: pool}, behavior: {kind: x}}  # c\n"
    del new["items"][0]["behavior"]
    assert _merge(mid, new) == base


@pytest.mark.parametrize("base,new,expected", [
    ("x: {a: 1, b: 2, c: 3}\n", {"x": {"b": 2, "c": 3}}, "x: {b: 2, c: 3}\n"),
    ("x: {a: 1, b: 2, c: 3,}\n", {"x": {"a": 1, "b": 2}}, "x: {a: 1, b: 2,}\n"),
    ("x: {a: 1, b: 2,}\n", {"x": {"a": 1, "b": 2, "d": 4}}, "x: {a: 1, b: 2, d: 4,}\n"),
    ("x: {a: 1}\n", {"x": {"b": 2}}, "x: {b: 2}\n"),
    ("x: {a: 1, b: x}\n", {"x": {"a": 1, "b": {"q": 1}}}, "x: {a: 1, b: {q: 1}}\n"),
    ("x: {? a : 1, b: 2}\n", {"x": {"b": 2}}, "x: {b: 2}\n"),
    ("x: [1, 2, 3]  # c\n", {"x": [1, 3]}, "x: [1, 3]  # c\n"),
    ("x: [1, 2, 3]\n", {"x": [1, 2]}, "x: [1, 2]\n"),
    ("x: [1, 2, 3]\n", {"x": [0, 1, 2, 3, 4]}, "x: [0, 1, 2, 3, 4]\n"),
    ("x: ['1', \"2\", 3]\n", {"x": [3, "1", "2"]}, "x: [3, '1', \"2\"]\n"),
    ("x: [ a,  b ]\n", {"x": ["z"]}, "x: [ z ]\n"),
    ("x: [{id: a, v: 1}, {id: 'b',  v: 2}]\n", {"x": [{"id": "b", "v": 2}]}, "x: [{id: 'b',  v: 2}]\n"),
    ("x: [{id: a, v: 1}]\n", {"x": [{"id": "a", "v": 1, "w": [1]}]}, "x: [{id: a, v: 1, w: [1]}]\n"),
])
def test_flow_edit_in_place(base, new, expected):
    assert _merge(base, new) == expected


def test_multi_line_flow_mapping_keeps_comments():
    base = "x: {\n  a: 1,  # A\n  # about b\n  b: 2,  # B\n  c: 3\n}  # x\n"
    assert _merge(base, {"x": {"a": 1, "c": 3}}) == "x: {\n  a: 1,  # A\n  c: 3\n}  # x\n"
    base = "x: {\n  a: 1,  # A\n  b: 2\n}\n"
    assert _merge(base, {"x": {"a": 1}}) == "x: {\n  a: 1  # A\n}\n"
    assert _merge(base, {"x": {"a": 1, "b": 2, "z": [1, 2]}}) == "x: {\n  a: 1,  # A\n  b: 2,\n  z: [1, 2]\n}\n"


def test_multi_line_flow_sequence():
    base = "x: [\n  'a',  # A\n  'b',  # B\n  'c'\n]\n"
    assert _merge(base, {"x": ["a", "c"]}) == "x: [\n  'a',  # A\n  'c'\n]\n"
    assert _merge(base, {"x": ["a", "b", "c", "d"]}) == "x: [\n  'a',  # A\n  'b',  # B\n  'c',\n  d\n]\n"


def test_anchor_on_flow_node_and_aliases_stay():
    base = "x: &A {a: 1, b: 2, c: 3}  # c\ny: *A\n"
    assert _merge(base, {"x": {"a": 1, "c": 3}, "y": {"a": 1, "c": 3}}) == "x: &A {a: 1, c: 3}  # c\ny: *A\n"
    base = "x: [&k 1, *k, 2]\n"
    assert _merge(base, {"x": [1, 2]}) == "x: [&k 1, 2]\n"
    assert _merge(base, {"x": [1, 1, 2, 3]}) == "x: [&k 1, *k, 2, 3]\n"


def test_alias_key_in_flow_mapping():
    base = "k: &k a\nx: {*k : 1, b: 2}\n"
    assert _merge(base, {"k": "a", "x": {"b": 2}}) == "k: &k a\nx: {b: 2}\n"


def test_merge_key_in_flow_mapping_stays():
    base = "base: &b {u: 1, v: 2}\nx: {<<: *b,  w: 3, z: 'q'}\n"
    new = yaml.safe_load(base)
    del new["x"]["z"]
    assert _merge(base, new) == "base: &b {u: 1, v: 2}\nx: {<<: *b,  w: 3}\n"
    new["x"]["n"] = 5
    assert _merge(base, new) == "base: &b {u: 1, v: 2}\nx: {<<: *b,  w: 3, n: 5}\n"
