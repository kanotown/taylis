import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

KeyProvider = Literal["anthropic", "openai", "openalex", "ncbi", "notion"]
# file: the server's secret file (wins, not editable here); admin: entered in the admin screen;
# none: neither; unreadable: an entered key that does not decrypt with this server's SECRET_KEY.
KeySource = Literal["file", "admin", "none", "unreadable"]


class ProviderKeyOut(BaseModel):
    """One service's key, without the key (docs/AI.md §16.4)."""

    provider: KeyProvider
    source: KeySource
    # The last 4 characters of the key in use (the file's or the entered one), else null.
    hint: str | None
    # An administrator-entered key is stored (also when the file shadows it or it is unreadable).
    stored: bool
    set_at: datetime | None
    set_by: uuid.UUID | None
    # The last 確かめる of the key in use (of a file's key: since the server started).
    last_checked_at: datetime | None
    last_check_ok: bool | None
    # invalid_key / forbidden / rate_limited / server_error / timeout / network / http_<status>.
    last_check_error: str | None


class ProviderKeysOut(BaseModel):
    # False when the server has no SECRET_KEY of its own (development's throw-away key): nothing
    # can be stored, only the files count.
    can_store: bool
    providers: list[ProviderKeyOut]


class ProviderKeyIn(BaseModel):
    """PUT: the key (write-only). Checked by the service (length, characters, the provider's
    prefix), not here, so that a refusal never echoes it back."""

    model_config = ConfigDict(hide_input_in_errors=True)

    key: str = Field(repr=False, json_schema_extra={"format": "password", "writeOnly": True})
