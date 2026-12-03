import re
from typing import Any, Literal, Optional, Union

from pydantic import AnyHttpUrl, BaseModel, ConfigDict, Field, field_validator, model_validator

class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class MCPServerConnection(Strict):
    transport: Literal["http", "streamable_http", "sse"]
    url: AnyHttpUrl
    auth: dict[str, Any] | None = None


class MCPServersConfig(Strict):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    mcp_servers: dict[str, MCPServerConnection] = Field(alias="mcpServers", min_length=1)

    @field_validator("mcp_servers")
    @classmethod
    def validate_server_names(
        cls, servers: dict[str, MCPServerConnection]
    ) -> dict[str, MCPServerConnection]:
        invalid_names = [
            name for name in servers
            if re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", name) is None
        ]
        if invalid_names:
            raise ValueError(
                "server names must start with a letter or digit and contain only "
                "letters, digits, '.', '_' or '-': " + ", ".join(invalid_names)
            )
        return servers


class ToolTypeHints(Strict):
    readOnlyHint: bool | None = None
    destructiveHint: bool | None = None
    idempotentHint: bool | None = None
    openWorldHint: bool | None = None


class CatalogTool(Strict):
    name: str
    description: str | None = None
    inputSchema: dict[str, Any] | None = None
    annotations: dict[str, Any] | None = None
    type_hints: ToolTypeHints | None = None


class CatalogResource(Strict):
    uri: str
    name: str
    description: str | None = None


class ServerToolCatalog(Strict):
    tools: list[CatalogTool]
    resources: list[CatalogResource]


class ToolCatalog(Strict):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    mcp_servers: dict[str, ServerToolCatalog] = Field(alias="mcpServers")


class ScenarioResource(Strict):
    id: str
    name: str


class ToolSelection(Strict):
    name: str
    description: str | None = None
    inputSchema: dict[str, Any] | None = None
    type_hints: ToolTypeHints | None = None
    scopes: Optional[Union[str, list[str]]] = None
    reaches: str
    requires_human_approval: bool = False
    protected: bool = False
    server_id: str | None = Field(default=None, exclude=True)


class InputAgent(Strict):
    name: str
    description: str
    tools: list[ToolSelection]


class ScenarioInput(Strict):
    id: str
    title: str | None = None
    description: str | None = None
    resources: list[ScenarioResource]
    agents: list[InputAgent]


class IntermediateInput(Strict):
    scenario: ScenarioInput

    @model_validator(mode="after")
    def reaches_must_exist(self):
        resource_ids = [resource.id for resource in self.scenario.resources]
        if len(resource_ids) != len(set(resource_ids)):
            raise ValueError("scenario resource ids must be unique")
        known_ids = set(resource_ids)
        for agent in self.scenario.agents:
            for tool in agent.tools:
                if tool.reaches not in known_ids:
                    raise ValueError(
                        f"{agent.name}/{tool.name} reaches unknown resource '{tool.reaches}'"
                    )
        return self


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
    protected: bool = False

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