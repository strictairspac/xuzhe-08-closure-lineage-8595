from typing import Annotated
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from src.domain.inputs import Adjustment

IdempotencyKey = Annotated[str, Field(min_length=8, max_length=80, pattern=r"^[A-Za-z0-9][A-Za-z0-9_.:-]*$")]


class MergeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    base_id: UUID
    base_version: int = Field(ge=0)
    idempotency_key: IdempotencyKey
    side_a: Annotated[list[Adjustment], Field(min_length=1, max_length=72)]
    side_b: Annotated[list[Adjustment], Field(min_length=1, max_length=72)]
