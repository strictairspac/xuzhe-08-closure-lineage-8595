"""双端离线修订的三方合并（纯领域逻辑，不依赖数据库）。

共同祖先是同一份返修底稿（base）的边集；两名技师各自离线产生一串
add/remove 操作。合并时按"边"做三方分类：

* 两端对同一条边的最终意图互斥（一端最终删除、另一端最终保留或接回）
  -> 边冲突，整单退回，并报出具体是哪条线；
* 合并后的图若成环 -> 环冲突，整单退回，现用底稿保持不变；
* 否则产出合并后的边集，作为一份可直接核查的新底稿。

单侧"拆了又接回"由操作序自然表达（remove 后再 add），最终边集保留接回
状态，同时在轨迹里记为 readd，供冲突原因区分"未动保留"与"拆后接回"。
"""

from dataclasses import dataclass, field

from .inputs import Adjustment

# 边冲突原因（稳定字符串，进入回执与审计，不随文案调整而变化）
REASON_ADD_BOTH = "added_by_both"            # 两端各自新增同一条原本不存在的线
REASON_REMOVE_VS_READD = "remove_vs_readd"   # 一端拆线，另一端拆了又接回（最终保留）
REASON_REMOVE_VS_KEEP = "remove_vs_keep"     # 一端拆线，另一端未改动而保留
REASON_KEEP_VS_REMOVE = "keep_vs_remove"     # 与上镜像，固定按 A/B 顺序输出


class MergeInputError(ValueError):
    """单侧修订本身不合法（未知节点、自环、重复加、拆空线、单侧成环）。"""

    def __init__(self, problems: list[dict]):
        super().__init__("offline revision is invalid")
        self.problems = problems


@dataclass(frozen=True)
class MergeConflict:
    parent: str
    child: str
    reason: str
    side_a: str
    side_b: str

    def as_dict(self) -> dict:
        return {
            "parent": self.parent,
            "child": self.child,
            "reason": self.reason,
            "side_a": self.side_a,
            "side_b": self.side_b,
        }


@dataclass(frozen=True)
class MergeFailure:
    kind: str  # "edge_conflict" | "cycle"
    conflicts: list[MergeConflict] = field(default_factory=list)
    cycle: list[dict] = field(default_factory=list)


@dataclass(frozen=True)
class MergeSuccess:
    edges: frozenset[tuple[str, str]]
    added: tuple[tuple[str, str], ...]
    removed: tuple[tuple[str, str], ...]


@dataclass(frozen=True)
class SideResult:
    edges: frozenset[tuple[str, str]]
    # 每条被操作过的边的最终动作：added / removed / readd
    touched: dict[tuple[str, str], str]


def _adjacency(nodes, edges):
    outgoing = {code: [] for code in nodes}
    for parent, child in edges:
        outgoing[parent].append(child)
    return outgoing


def find_cycle(nodes, edges) -> list[dict]:
    """返回一条环上的边（parent/child）；无环返回空列表。"""
    outgoing = _adjacency(nodes, edges)
    color = {code: 0 for code in nodes}  # 0=未访问 1=在栈中 2=已完成
    stack_edges: list[tuple[str, str]] = []

    def visit(node: str):
        color[node] = 1
        for child in outgoing[node]:
            edge = (node, child)
            if color[child] == 0:
                stack_edges.append(edge)
                found = visit(child)
                if found:
                    return found
                stack_edges.pop()
            elif color[child] == 1:
                cycle_edges = [item for item in stack_edges if color[item[0]] == 1]
                cycle_edges.append(edge)
                return cycle_edges
        color[node] = 2
        return None

    for code in nodes:
        if color[code] == 0:
            found = visit(code)
            if found:
                return [{"parent": parent, "child": child} for parent, child in found]
    return []


def validate_side(side: str, nodes: set[str], base_edges: frozenset,
                  operations: list[Adjustment]) -> SideResult:
    """应用一名技师的操作序，校验其离线结果自身合法且无环。"""
    present = set(base_edges)
    ever_removed: set[tuple[str, str]] = set()
    touched: dict[tuple[str, str], str] = {}
    problems: list[dict] = []
    for index, operation in enumerate(operations):
        pair = (operation.parent, operation.child)
        problem = {"side": side, "index": index, "action": operation.action,
                   "parent": operation.parent, "child": operation.child}
        if operation.parent not in nodes or operation.child not in nodes:
            problem["reason"] = "unknown_node"
            problems.append(problem)
            continue
        if operation.parent == operation.child:
            problem["reason"] = "self_loop"
            problems.append(problem)
            continue
        if operation.action == "add":
            if pair in present:
                problem["reason"] = "duplicate_add"
                problems.append(problem)
            else:
                present.add(pair)
                touched[pair] = "added"
        else:  # remove
            if pair not in present:
                problem["reason"] = "remove_missing"
                problems.append(problem)
            else:
                present.discard(pair)
                ever_removed.add(pair)
                touched[pair] = "removed"
    if problems:
        raise MergeInputError(problems)

    # 终态仍在图中、但过程中被拆过的，标记为 readd（拆了又接回）；
    # 其余被操作过的边，新增即 added、终态缺失即 removed。
    for edge in ever_removed:
        if edge in present:
            touched[edge] = "readd"
    cycle = find_cycle(nodes, frozenset(present))
    if cycle:
        raise MergeInputError([{"side": side, "reason": "side_cycle", "cycle": cycle}])
    return SideResult(edges=frozenset(present), touched=touched)


def _intent(result: SideResult, edge: tuple[str, str]) -> str:
    """该端对一条边的最终意图标签。"""
    if edge in result.edges:
        return result.touched.get(edge, "kept")  # 未操作过即 kept
    return "removed"


def three_way_merge(nodes: set[str], base_edges: frozenset,
                    side_a: SideResult, side_b: SideResult):
    """对最终边集做三方合并。成功返回 MergeSuccess，否则 MergeFailure。"""
    edges_a, edges_b = side_a.edges, side_b.edges
    conflicts: list[MergeConflict] = []
    merged: set[tuple[str, str]] = set()
    for edge in sorted(base_edges | edges_a | edges_b):
        in_base = edge in base_edges
        in_a = edge in edges_a
        in_b = edge in edges_b
        if in_base:
            if in_a and in_b:
                merged.add(edge)  # 两端都保留（含一端拆后接回）
                continue
            if not in_a and not in_b:
                continue  # 两端都拆线
            intent_a, intent_b = _intent(side_a, edge), _intent(side_b, edge)
            if in_a and not in_b:
                reason = REASON_REMOVE_VS_READD if intent_a == "readd" else REASON_KEEP_VS_REMOVE
            else:
                reason = REASON_REMOVE_VS_READD if intent_b == "readd" else REASON_REMOVE_VS_KEEP
            conflicts.append(MergeConflict(edge[0], edge[1], reason, intent_a, intent_b))
        else:
            if in_a and in_b:
                # 两端各自新增同一条线：意图撞车，需人工对线
                conflicts.append(MergeConflict(edge[0], edge[1],
                                               REASON_ADD_BOTH, "added", "added"))
            elif in_a or in_b:
                merged.add(edge)  # 只有一端新增，直接采纳
    if conflicts:
        return MergeFailure(kind="edge_conflict", conflicts=conflicts)

    cycle = find_cycle(nodes, frozenset(merged))
    if cycle:
        return MergeFailure(kind="cycle", cycle=cycle)

    return MergeSuccess(
        edges=frozenset(merged),
        added=tuple(sorted(merged - base_edges)),
        removed=tuple(sorted(base_edges - merged)),
    )
