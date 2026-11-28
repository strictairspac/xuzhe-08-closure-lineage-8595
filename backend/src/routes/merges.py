from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Response
from sqlalchemy import or_, select

from src.database import engine
from src.domain.merge import MergeInputError
from src.models import inputs
from src.repositories import merges as repo
from src.schemas.merge import MergeRequest
from src.security.access import Actor, actor, can_write
from src.services.merging import MergeConflictError, MergeRejected, merge_drafts


router = APIRouter(prefix="/api", tags=["merges"])


@router.post("/merges", status_code=200)
def merge(body: MergeRequest, response: Response, current: Actor = Depends(can_write)):
    try:
        receipt = merge_drafts(body, current.email)
    except MergeInputError as error:
        # 单侧修订自身不合法：请求被拒，不产生底稿也不占幂等键
        raise HTTPException(400, {"code": "invalid_revision", "problems": error.problems})
    except MergeRejected as error:
        raise HTTPException(409, {"code": error.code, "receipt": error.receipt})
    except MergeConflictError as error:
        raise HTTPException(409, {"code": "merge_conflict", "receipt": error.receipt})

    # 成功重试走幂等回放：不新增底稿，仍返回原回执
    response.headers["Idempotent-Replay"] = "true" if receipt.get("replayed") else "false"
    return receipt


@router.get("/merges/{key}", dependencies=[Depends(actor)])
def receipt(key: str):
    with engine.connect() as connection:
        row = repo.find_receipt(connection, key)
    if row is None:
        raise HTTPException(404, "Merge receipt not found")
    return row["receipt"]


@router.get("/batches/{batch_id}/lineage", dependencies=[Depends(actor)])
def lineage(batch_id: UUID):
    """返回同一版本链上的全部底稿版本（供核查现用底稿与历史合并）。"""
    with engine.connect() as connection:
        target = connection.execute(
            select(inputs.c.root_id, inputs.c.id).where(inputs.c.id == str(batch_id))
        ).first()
        if target is None:
            raise HTTPException(404, "Input batch not found")
        root_id = target[0] or target[1]
        rows = connection.execute(
            select(inputs.c.id, inputs.c.label, inputs.c.version, inputs.c.base_id,
                   inputs.c.checksum, inputs.c.created_at_ms)
            .where(or_(
                inputs.c.root_id == root_id,
                (inputs.c.id == root_id) & inputs.c.root_id.is_(None),
            ))
            .order_by(inputs.c.version, inputs.c.created_at_ms)
        ).mappings().all()
    return {"root_id": root_id, "versions": [dict(row) for row in rows]}
