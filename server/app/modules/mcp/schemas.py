"""The REST side of the MCP server (M195-1, docs/MCP.md §4): what the app's settings show and how a
person makes and revokes their tokens. The MCP endpoint itself (/mcp) speaks JSON-RPC and is not
part of the OpenAPI document."""

import re
from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator

McpScope = Literal["read", "read_write"]
# The expiries the settings offer; 90 days unless chosen otherwise.
McpExpiryDays = Literal[30, 90, 365]
TOKEN_NAME_MAX = 80
_CONTROL = re.compile(r"[\x00-\x1f\x7f]")


class McpStatusOut(BaseModel):
    """GET /mcp: whether this server's MCP is on, and the address to give the AI client."""

    # The administrator's switch (workspace_settings.mcp_enabled). Off: /mcp refuses every call
    # and POST /mcp/tokens answers 403 mcp_disabled.
    enabled: bool
    # Private channels, DMs and group DMs are visible to the AI (mcp_allow_private).
    allow_private: bool
    # The MCP endpoint (PUBLIC_BASE_URL, else the address this request came to, + "/mcp").
    endpoint_url: str
    # The caller may make tokens: MCP is on and they are a person (not a guest or a bot).
    can_create: bool
    # Live (not revoked, not expired) tokens a person may hold at once.
    max_tokens: int


class McpTokenCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # A name to recognise it by (「Claude」, 「ノート PC の Claude Desktop」).
    name: str = Field(min_length=1, max_length=TOKEN_NAME_MAX)
    # read: the read tools only. read_write: also post_message, add_reaction and
    # set_my_attendance.
    scope: McpScope = "read"
    expires_in_days: McpExpiryDays = 90

    @field_validator("name")
    @classmethod
    def _clean_name(cls, value: str) -> str:
        cleaned = " ".join(_CONTROL.sub(" ", value).split())
        if not cleaned:
            raise ValueError("name must not be empty")
        return cleaned


class McpTokenOut(BaseModel):
    id: UUID
    name: str
    scope: McpScope
    created_at: datetime
    expires_at: datetime
    # The last call made with it (to the minute); null: never used.
    last_used_at: datetime | None
    # Past expires_at: it no longer works (listed until removed).
    expired: bool


class McpTokenCreated(McpTokenOut):
    """POST /mcp/tokens: the token itself, shown this once (only its hash is kept)."""

    token: str
