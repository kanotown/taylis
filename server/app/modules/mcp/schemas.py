"""The REST side of the MCP server (M195-1, docs/MCP.md §4): what the app's settings show and how a
person makes and revokes their tokens; and (M195-2, §11) the consent page's API, which answers an
AI app's OAuth sign-in. The MCP endpoint itself (/mcp) and the OAuth protocol endpoints (/oauth/*,
/.well-known/*) are not part of the OpenAPI document."""

import re
from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator

McpScope = Literal["read", "read_write"]
# personal: a token made in the settings (M195-1). oauth: a connection an AI app made by OAuth.
McpTokenKind = Literal["personal", "oauth"]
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
    # M195-2: AI apps can connect by signing in (OAuth: claude.ai's custom connector, Claude Code)
    # without a token. False / missing on an older server.
    oauth: bool = False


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
    # M195-2: oauth rows are connections an AI app made by signing in; their name is the app's.
    kind: McpTokenKind = "personal"
    name: str
    scope: McpScope
    # When it was made (oauth: when the person approved the connection).
    created_at: datetime
    # oauth: when the connection ends unless the app renews it (each refresh moves it on).
    expires_at: datetime
    # The last call made with it (to the minute); null: never used.
    last_used_at: datetime | None
    # Past expires_at: it no longer works (listed until removed).
    expired: bool
    # oauth: the host the app's sign-in belongs to (its metadata document's, else where the
    # person was sent back: claude.ai, localhost); null for a personal token.
    client_host: str | None = None


class McpTokenCreated(McpTokenOut):
    """POST /mcp/tokens: the token itself, shown this once (only its hash is kept)."""

    token: str


# --- M195-2: the consent page (docs/MCP.md §11.5) ----------------------------------------------


class McpOAuthClientOut(BaseModel):
    """The AI app asking. Its name is what it says about itself: the page also names the hosts."""

    name: str
    # cimd: it described itself in a document at an https address (metadata_host); dcr: it
    # registered itself here (/oauth/register).
    kind: Literal["cimd", "dcr"]
    metadata_host: str | None
    # Where the person is sent back after answering.
    redirect_host: str
    # The way back is an app on the person's own computer (http://localhost…, 127.0.0.1): any
    # program there could have asked, so the page warns.
    loopback: bool


class McpOAuthRequestOut(BaseModel):
    """GET /mcp/oauth/requests/{id}: what the consent page shows."""

    id: UUID
    client: McpOAuthClientOut
    # What the app asked for: read, or read_write (the person may still allow read only).
    scope: McpScope
    expires_at: datetime
    # ready: approve or deny. expired: too late to approve (deny sends the person back).
    # mcp_disabled: the administrator turned MCP off. not_allowed: guests and bots.
    state: Literal["ready", "expired", "mcp_disabled", "not_allowed"]
    # Private channels, DMs and group DMs are visible through MCP on this server.
    allow_private: bool


class McpOAuthApprove(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # read: allow reading only, even if the app asked for more. read_write: what it asked for
    # (read when it asked for read only).
    scope: McpScope = "read_write"


class McpOAuthRedirectOut(BaseModel):
    """Where the page sends the browser: the app's redirect URI with the code (or the error)."""

    redirect_to: str
