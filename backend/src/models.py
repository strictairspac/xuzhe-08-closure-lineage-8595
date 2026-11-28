from sqlalchemy import (
    JSON, BigInteger, Boolean, Column, ForeignKey, Index, Integer, MetaData,
    String, Table, Text, UniqueConstraint,
)


metadata = MetaData()
users = Table(
    "users", metadata,
    Column("email", String(160), primary_key=True),
    Column("role", String(16), nullable=False),
    Column("password_hash", String(256), nullable=False),
)
inputs = Table(
    "input_batches", metadata,
    Column("id", String(36), primary_key=True),
    Column("label", String(100), nullable=False),
    Column("owner", String(160), ForeignKey("users.email"), nullable=False),
    Column("checksum", String(64), nullable=False),
    Column("payload", JSON, nullable=False),
    Column("is_demo", Boolean, nullable=False),
    Column("created_at_ms", BigInteger, nullable=False),
    # 合并版本链：同一根底稿每次成功合并产生一个新版本，version 从 0 起单调递增
    Column("version", Integer, nullable=False, server_default="0"),
    Column("root_id", String(36), ForeignKey("input_batches.id")),
    Column("base_id", String(36), ForeignKey("input_batches.id")),
    UniqueConstraint("root_id", "version", name="uq_batch_lineage_version"),
)
# 合并回执：以幂等键为唯一约束，重试只回放原回执，不新增底稿
merge_receipts = Table(
    "merge_receipts", metadata,
    Column("id", String(36), primary_key=True),
    Column("idempotency_key", String(80), nullable=False, unique=True),
    Column("base_id", String(36), ForeignKey("input_batches.id"), nullable=False),
    Column("base_version", Integer, nullable=False),
    Column("actor", String(160), ForeignKey("users.email"), nullable=False),
    Column("status", String(24), nullable=False),  # merged / conflict / rejected
    Column("receipt", JSON, nullable=False),
    Column("created_at_ms", BigInteger, nullable=False),
    Index("merge_receipts_base", "base_id", "created_at_ms"),
)
runs = Table(
    "runs", metadata,
    Column("id", String(36), primary_key=True),
    Column("input_id", String(36), ForeignKey("input_batches.id"), nullable=False),
    Column("actor", String(160), ForeignKey("users.email"), nullable=False),
    Column("status", String(16), nullable=False),
    Column("created_at_ms", BigInteger, nullable=False),
    Column("finished_at_ms", BigInteger),
    Column("attempts", Integer, nullable=False),
    Column("claim", String(36)),
    Column("lease_at_ms", BigInteger),
    Column("error", Text),
    Index("runs_claim_order", "status", "created_at_ms"),
)
results = Table(
    "run_evidence", metadata,
    Column("run_id", String(36), ForeignKey("runs.id"), primary_key=True),
    Column("checksum", String(64), nullable=False),
    Column("evidence", JSON, nullable=False),
)
audits = Table(
    "audit_events", metadata,
    Column("id", String(36), primary_key=True),
    Column("actor", String(160), ForeignKey("users.email"), nullable=False),
    Column("action", String(24), nullable=False),
    Column("subject", String(36), nullable=False),
    Column("created_at_ms", BigInteger, nullable=False),
    Index("audit_created", "created_at_ms"),
)
