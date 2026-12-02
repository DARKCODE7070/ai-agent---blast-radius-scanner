from typing import Literal, Optional, Union
from pydantic import BaseModel, ConfigDict, Field, model_validator

class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")

class Scenario(Strict):
    id: str
    title: str
    risk_tier: Literal["low", "medium", "high", "critical"]
    description: str

class Resource(Strict):
    id: str
    name: str
    sensitivity: int = Field(ge=1, le=5)
    data_trust: Literal["verified", "untrusted", "unknown"]

class BlastRadius(Strict):
    access: Literal["read", "write"]
    reaches: str
    requires_human_approval: bool
    irreversibility: int = Field(ge=1, le=5)

    @model_validator(mode="after")
    def reads_are_reversible(self):
        if self.access == "read" and self.irreversibility != 1:
            raise ValueError("read entries must have irreversibility 1")
        return self

class Tool(Strict):
    name: str
    description: str
    inputSchema: dict
    scopes: Optional[Union[str, list[str]]] = None
    blast_radius: BlastRadius

class Agent(Strict):
    name: str
    description: str
    tools: list[Tool]

class Output(Strict):
    scenario: Scenario
    resources: list[Resource]
    agents: list[Agent]

    @model_validator(mode="after")
    def reaches_must_exist(self):
        ids = {r.id for r in self.resources}
        for a in self.agents:
            for t in a.tools:
                if t.blast_radius.reaches not in ids:
                    raise ValueError(f"{a.name}/{t.name} reaches unknown resource '{t.blast_radius.reaches}'")
        return self