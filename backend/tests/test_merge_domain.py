import pytest

from src.domain.inputs import Adjustment
from src.domain.merge import (
    REASON_ADD_BOTH, REASON_KEEP_VS_REMOVE, REASON_REMOVE_VS_KEEP,
    REASON_REMOVE_VS_READD, MergeFailure, MergeInputError, MergeSuccess,
    find_cycle, three_way_merge, validate_side,
)

NODES = {"A", "B", "C", "D"}
BASE = frozenset({("A", "B"), ("B", "C"), ("A", "D")})


def adj(operations):
    return [Adjustment.model_validate(item) for item in operations]


def test_each_side_must_be_acyclic_but_merged_cycle_is_rejected():
    # 环的闭合边被拆到两端：任一端单独都无环，合起来才成环
    nodes = {"A", "B", "C"}
    base = frozenset({("A", "B")})
    side_a = validate_side("A", nodes, base, adj([{"action": "add", "parent": "B", "child": "C"}]))
    side_b = validate_side("B", nodes, base, adj([{"action": "add", "parent": "C", "child": "A"}]))
    assert ("C", "A") in side_b.edges

    outcome = three_way_merge(nodes, base, side_a, side_b)
    assert isinstance(outcome, MergeFailure)
    assert outcome.kind == "cycle"
    # 报出的环边首尾相接
    cycle_pairs = {(edge["parent"], edge["child"]) for edge in outcome.cycle}
    assert cycle_pairs == {("A", "B"), ("B", "C"), ("C", "A")}


def test_side_that_is_itself_cyclic_is_rejected_upfront():
    # B->A 与基线 A->B 在单侧直接成环
    with pytest.raises(MergeInputError) as info:
        validate_side("A", NODES, BASE, adj([{"action": "add", "parent": "B", "child": "A"}]))
    assert info.value.problems[0]["reason"] == "side_cycle"


def test_remove_vs_readd_is_reported_with_edge_identity():
    # A 端拆掉 A->B；B 端把 A->B 拆了又接回（最终仍在）
    side_a = validate_side("A", NODES, BASE, adj([{"action": "remove", "parent": "A", "child": "B"}]))
    side_b = validate_side("B", NODES, BASE, adj([
        {"action": "remove", "parent": "A", "child": "B"},
        {"action": "add", "parent": "A", "child": "B"},
    ]))
    assert side_b.touched[("A", "B")] == "readd"

    outcome = three_way_merge(NODES, BASE, side_a, side_b)
    assert isinstance(outcome, MergeFailure)
    assert outcome.kind == "edge_conflict"
    conflict = outcome.conflicts[0]
    assert (conflict.parent, conflict.child) == ("A", "B")
    assert conflict.reason == REASON_REMOVE_VS_READD
    assert conflict.side_a == "removed" and conflict.side_b == "readd"


def test_plain_remove_vs_untouched_keep_uses_keep_reason():
    side_a = validate_side("A", NODES, BASE, adj([{"action": "remove", "parent": "A", "child": "B"}]))
    side_b = validate_side("B", NODES, BASE, adj([{"action": "remove", "parent": "A", "child": "D"}]))
    outcome = three_way_merge(NODES, BASE, side_a, side_b)
    reasons = {c.reason for c in outcome.conflicts}
    # A 拆 A->B 而 B 未动 => keep_vs_remove；B 拆 A->D 而 A 未动 => remove_vs_keep
    assert reasons == {REASON_KEEP_VS_REMOVE, REASON_REMOVE_VS_KEEP}


def test_both_adding_same_new_edge_conflicts():
    ops = [{"action": "add", "parent": "D", "child": "C"}]
    side_a = validate_side("A", NODES, BASE, adj(ops))
    side_b = validate_side("B", NODES, BASE, adj(ops))
    outcome = three_way_merge(NODES, BASE, side_a, side_b)
    assert outcome.kind == "edge_conflict"
    assert outcome.conflicts[0].reason == REASON_ADD_BOTH


def test_clean_merge_unions_edits_and_reports_diff():
    # 拆线必须两端一致才不冲突：两端都拆 A->B；新增边两端互不重复
    side_a = validate_side("A", NODES, BASE, adj([
        {"action": "remove", "parent": "A", "child": "B"},
    ]))
    side_b = validate_side("B", NODES, BASE, adj([
        {"action": "remove", "parent": "A", "child": "B"},
        {"action": "add", "parent": "D", "child": "C"},
    ]))
    outcome = three_way_merge(NODES, BASE, side_a, side_b)
    assert isinstance(outcome, MergeSuccess)
    assert outcome.edges == frozenset({("B", "C"), ("A", "D"), ("D", "C")})
    assert outcome.added == (("D", "C"),)
    assert outcome.removed == (("A", "B"),)
    assert find_cycle(NODES, outcome.edges) == []


def test_both_removing_same_edge_is_agreement_not_conflict():
    ops = [{"action": "remove", "parent": "B", "child": "C"}]
    side_a = validate_side("A", NODES, BASE, adj(ops))
    side_b = validate_side("B", NODES, BASE, adj(ops))
    outcome = three_way_merge(NODES, BASE, side_a, side_b)
    assert isinstance(outcome, MergeSuccess)
    assert ("B", "C") not in outcome.edges


def test_invalid_side_operations_are_collected():
    with pytest.raises(MergeInputError) as info:
        validate_side("A", NODES, BASE, adj([
            {"action": "add", "parent": "A", "child": "Z"},   # 未知节点
            {"action": "add", "parent": "A", "child": "A"},   # 自环
            {"action": "remove", "parent": "D", "child": "C"},  # 拆空线
            {"action": "add", "parent": "A", "child": "B"},   # 重复加
        ]))
    reasons = {problem["reason"] for problem in info.value.problems}
    assert reasons == {"unknown_node", "self_loop", "remove_missing", "duplicate_add"}
