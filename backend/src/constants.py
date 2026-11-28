from enum import StrEnum


class Role(StrEnum):
    ADMIN = "admin"
    OPERATOR = "operator"
    VIEWER = "viewer"


class Status(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"


class Action(StrEnum):
    NEW_INPUT = "input.created"
    QUEUE = "run.queued"
    COMPLETE = "run.finished"
    MERGE_REQUEST = "merge.requested"
    MERGE_MERGED = "merge.merged"
    MERGE_CONFLICT = "merge.conflict"


class MergeStatus(StrEnum):
    MERGED = "merged"        # 合并成功，已生成新版本底稿
    CONFLICT = "conflict"    # 边冲突或成环，整单退回，未写底稿
    REJECTED = "rejected"    # 基准版本已过期等前置校验失败，未写底稿


WRITERS = frozenset({Role.ADMIN, Role.OPERATOR})
LEASE_MS = 60_000
MAX_ATTEMPTS = 3
