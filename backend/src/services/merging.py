"""双端离线合并的事务编排。

一次合并分两段，保证"已生效的改动不会被并发合并盖掉"，且失败回执可留存：

决策事务（单事务 + 版本链头部行锁）
1. 幂等键命中已有回执 -> 直接回放原回执（含失败回执），不新增底稿；
2. 锁定该底稿版本链的头部行（PostgreSQL FOR UPDATE），串行化并发合并；
3. 核对请求携带的 base_version 与当前头部版本，不一致即整单退回；
4. 双侧各自校验（单侧必须无环），再做边级三方合并与成环检测；
5. 仅在无冲突时于同一事务写入下一版本底稿与成功回执并提交。

冲突/退回时决策事务整体回滚（绝不产生半成品底稿，现用底稿照常可查），
随后在独立事务里只落一条失败回执并提交，因此同一幂等键重试可回放原回执。
"""

from src.constants import Action, MergeStatus
from src.database import engine
from src.domain.inputs import Adjustment, Link, Payload
from src.domain.merge import (
    MergeFailure, three_way_merge, validate_side,
)
from src.encoding import checksum
from src.repositories import merges as repo
from src.repositories.audit import record


class MergeRejected(Exception):
    """前置校验未通过（基准缺失 / 版本过期等），HTTP 409。"""

    def __init__(self, code: str, receipt: dict):
        super().__init__(receipt["result"]["kind"])
        self.code = code
        self.receipt = receipt


class MergeConflictError(Exception):
    """边冲突或成环，整单退回，HTTP 409，回执含具体冲突线。"""

    def __init__(self, receipt: dict):
        super().__init__(receipt["result"]["kind"])
        self.receipt = receipt


def _base_edges(payload: Payload) -> frozenset[tuple[str, str]]:
    return frozenset((link.parent, link.child) for link in payload.baseline)


def _merged_payload(base: Payload, edges) -> dict:
    merged = base.model_copy(update={
        "baseline": [Link(parent=parent, child=child) for parent, child in sorted(edges)],
        "adjustments": [],
    })
    return merged.model_dump(mode="json")


def _receipt(*, key: str, base_id: str, base_version: int, status: MergeStatus,
             result: dict, merged_id=None, replayed: bool) -> dict:
    return {
        "idempotency_key": key,
        "base_id": base_id,
        "base_version": base_version,
        "status": str(status),
        "replayed": replayed,
        "merged_batch_id": merged_id,
        "result": result,
    }


class _Reject(Exception):
    """决策阶段判定整单退回，携带状态与应持久化的回执。"""

    def __init__(self, status: MergeStatus, receipt: dict):
        super().__init__(receipt["result"]["kind"])
        self.status = status
        self.receipt = receipt


def merge_drafts(request, actor: str) -> dict:
    """对外入口：决策事务 + 失败回执独立事务。"""
    try:
        with engine.begin() as connection:
            existing = repo.find_receipt(connection, request.idempotency_key)
            if existing is not None:
                # 幂等命中：回放原回执（含失败回执），不新增底稿，状态语义保持不变
                receipt = dict(existing["receipt"])
                receipt["replayed"] = True
                stored_status = MergeStatus(existing["status"])
                if stored_status == MergeStatus.MERGED:
                    return receipt
                if stored_status == MergeStatus.REJECTED and \
                        receipt["result"]["kind"] == "base_not_found":
                    raise MergeRejected("base_not_found", receipt)
                raise MergeConflictError(receipt)
            # 成功时底稿与回执在同一事务提交；_Reject / 单侧校验异常触发整体回滚
            return _decide(connection, request, actor, str(request.base_id))
    except _Reject as reject:
        receipt = reject.receipt
        # 决策事务已回滚；独立事务只落失败回执，重试可回放且不新增底稿
        with engine.begin() as connection:
            _store_receipt(connection, request, actor, reject.status, receipt)
            record(connection, actor, Action.MERGE_CONFLICT, receipt["base_id"])
        if reject.status == MergeStatus.REJECTED and receipt["result"]["kind"] == "base_not_found":
            raise MergeRejected("base_not_found", receipt)
        raise MergeConflictError(receipt)


def _store_receipt(connection, request, actor, status: MergeStatus, receipt: dict) -> None:
    written = repo.insert_receipt(connection, {
        "idempotency_key": request.idempotency_key,
        "base_id": str(request.base_id),
        "base_version": request.base_version,
        "actor": actor,
        "status": str(status),
        "receipt": receipt,
    })
    if written is None:  # 并发下同一幂等键抢先落库：回放先到者
        existing = repo.find_receipt(connection, request.idempotency_key)
        if existing is not None:
            receipt.clear()
            receipt.update(existing["receipt"])
            receipt["replayed"] = True


def _decide(connection, request, actor: str, base_id: str) -> dict:
    key = request.idempotency_key
    base_row = repo.read_batch(connection, base_id)
    if base_row is None:
        raise _Reject(MergeStatus.REJECTED, _receipt(
            key=key, base_id=base_id, base_version=request.base_version,
            status=MergeStatus.REJECTED, result={"kind": "base_not_found"},
            replayed=False))

    root_id = base_row["root_id"] or base_row["id"]
    head = repo.lock_lineage_head(connection, root_id)
    # 请求基于的版本必须仍是当前头部，否则说明期间已有新版生效
    if head is None or head["id"] != base_id or head["version"] != request.base_version:
        raise _Reject(MergeStatus.REJECTED, _receipt(
            key=key, base_id=base_id, base_version=request.base_version,
            status=MergeStatus.REJECTED, replayed=False,
            result={
                "kind": "version_conflict",
                "current_head_id": head["id"] if head else None,
                "current_version": head["version"] if head else None,
            }))

    base = Payload.model_validate(base_row["payload"])
    nodes = {component.code for component in base.components}
    base_edges = _base_edges(base)

    # 单侧修订自身不合法（含单侧成环）：请求格式问题，回滚且不落回执，转 400
    side_a = validate_side("A", nodes, base_edges,
                           [Adjustment.model_validate(item) for item in request.side_a])
    side_b = validate_side("B", nodes, base_edges,
                           [Adjustment.model_validate(item) for item in request.side_b])

    outcome = three_way_merge(nodes, base_edges, side_a, side_b)
    if isinstance(outcome, MergeFailure):
        if outcome.kind == "edge_conflict":
            result = {
                "kind": "edge_conflict",
                "conflicts": [conflict.as_dict() for conflict in outcome.conflicts],
            }
        else:
            result = {"kind": "cycle", "cycle": outcome.cycle}
        raise _Reject(MergeStatus.CONFLICT, _receipt(
            key=key, base_id=base_id, base_version=request.base_version,
            status=MergeStatus.CONFLICT, result=result, replayed=False))

    next_version = head["version"] + 1
    merged_data = _merged_payload(base, outcome.edges)
    merged_row = repo.insert_batch(connection, {
        "label": f"{base_row['label']} 合并底稿 v{next_version}",
        "owner": actor,
        "checksum": checksum(merged_data),
        "payload": merged_data,
        "is_demo": False,
        "version": next_version,
        "root_id": root_id,
        "base_id": base_id,
    })
    result = {
        "kind": "merged",
        "edges_added": [{"parent": p, "child": c} for p, c in outcome.added],
        "edges_removed": [{"parent": p, "child": c} for p, c in outcome.removed],
        "retained_edge_count": len(outcome.edges),
    }
    receipt = _receipt(key=key, base_id=base_id, base_version=request.base_version,
                       status=MergeStatus.MERGED, result=result,
                       merged_id=merged_row["id"], replayed=False)
    _store_receipt(connection, request, actor, MergeStatus.MERGED, receipt)
    record(connection, actor, Action.MERGE_MERGED, merged_row["id"])
    return receipt
