from collections import deque
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

Code = Annotated[str, Field(min_length=1, max_length=22, pattern=r"^[A-Z0-9][A-Z0-9-]*$")]


class Component(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    code: Code
    label: Annotated[str, Field(min_length=1, max_length=60)]
    category: Literal["receiver", "module", "part"]


class Link(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    parent: Code
    child: Code


class Adjustment(Link):
    action: Literal["add", "remove"]


class Payload(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    repair_ticket: Code
    components: Annotated[list[Component], Field(min_length=2, max_length=36)]
    baseline: Annotated[list[Link], Field(max_length=144)]
    adjustments: Annotated[list[Adjustment], Field(min_length=1, max_length=36)]
    suspect: Code

    @model_validator(mode="after")
    def validate_graph(self):
        codes = {component.code for component in self.components}
        if len(codes) != len(self.components):
            raise ValueError("component codes must be unique")
        if self.suspect not in codes:
            raise ValueError("unknown suspect component")
        if any(link.parent not in codes or link.child not in codes for link in self.baseline + self.adjustments):
            raise ValueError("unknown component in link")
        pairs = {(link.parent, link.child) for link in self.baseline}
        if len(pairs) != len(self.baseline):
            raise ValueError("baseline links must be unique")

        incoming = {code: 0 for code in codes}
        outgoing = {code: [] for code in codes}
        for parent, child in pairs:
            outgoing[parent].append(child)
            incoming[child] += 1
        frontier = deque(code for code in codes if incoming[code] == 0)
        visited = 0
        while frontier:
            visited += 1
            for child in outgoing[frontier.popleft()]:
                incoming[child] -= 1
                if incoming[child] == 0:
                    frontier.append(child)
        if visited != len(codes):
            raise ValueError("baseline contains a cycle")
        return self
