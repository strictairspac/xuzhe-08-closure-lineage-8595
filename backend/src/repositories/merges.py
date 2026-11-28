from sqlalchemy import or_, select
from sqlalchemy.exc import IntegrityError

from src.encoding import new_id, now_ms
from src.models import inputs, merge_receipts


def read_batch(connection, batch_id: str):
    row = connection.execute(
        select(inputs).where(inputs.c.id == batch_id)
    ).mappings().first()
    return dict(row) if row else None


def lock_lineage_head(connection, root_id: str):
    """锁定版本链头部，事务内串行化对同一底稿的并发合并。

    原始底稿的 root_id 为空，按"自根"处理：root_id 命中或自身 id 命中都算
    同一条链。PostgreSQL 用 FOR UPDATE 行锁；SQLite（测试库）不支持该子句，
    驱动会直接忽略，依靠写事务串行化同样能保证一致性。
    """
    statement = (
        select(inputs).where(or_(
            inputs.c.root_id == root_id,
            (inputs.c.id == root_id) & inputs.c.root_id.is_(None),
        ))
        .order_by(inputs.c.version.desc(), inputs.c.created_at_ms.desc())
        .limit(1)
    )
    if connection.dialect.name == "postgresql":
        statement = statement.with_for_update()
    row = connection.execute(statement).mappings().first()
    return dict(row) if row else None


def find_receipt(connection, idempotency_key: str):
    row = connection.execute(
        select(merge_receipts).where(merge_receipts.c.idempotency_key == idempotency_key)
    ).mappings().first()
    return dict(row) if row else None


def insert_receipt(connection, values: dict):
    """写入回执；幂等键撞车（并发重试）返回 None，由调用方改走回放。"""
    row = {"id": new_id(), "created_at_ms": now_ms(), **values}
    try:
        connection.execute(merge_receipts.insert().values(**row))
    except IntegrityError:
        return None
    return row


def insert_batch(connection, values: dict):
    row = {"id": new_id(), "created_at_ms": now_ms(), **values}
    connection.execute(inputs.insert().values(**row))
    return row
