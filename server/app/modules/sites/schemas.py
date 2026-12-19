"""外部サイトの門番 (M255) API shapes (docs/SITE_GATE.md §6)."""

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, Field, field_validator

from app.modules.sites.gate import NONCE_PATTERN, RETURN_URL_MAX, normalize_base_url
from app.modules.sites.models import MAX_SESSION_HOURS

# The first part of the address under the gate: letters, digits, ".", "_", "-", starting with a
# letter or digit (so the gate's own "__taylis" and hidden names are never a site).
FOLDER_PATTERN = r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$"


class SiteGateSettingsOut(BaseModel):
    enabled: bool
    base_url: str | None
    has_key: bool
    key_created_at: datetime | None
    allow_guests: bool
    session_hours: int


class SiteGateSettingsUpdate(BaseModel):
    enabled: bool | None = None
    # "" clears it (and turns the gate off).
    base_url: str | None = Field(default=None, max_length=200)
    allow_guests: bool | None = None
    session_hours: int | None = Field(default=None, ge=1, le=MAX_SESSION_HOURS)

    @field_validator("base_url")
    @classmethod
    def _base_url(cls, value: str | None) -> str | None:
        if value is None or not value.strip():
            return value
        return normalize_base_url(value)


class SiteGateKeyOut(BaseModel):
    """The new key, shown this once: it goes into the gate's config.php."""

    secret: str
    key_created_at: datetime


class SiteOut(BaseModel):
    id: UUID
    folder: str
    owner_id: UUID
    public: bool
    # The site's address (the gate's address and the folder), null while the gate has none.
    url: str | None
    updated_at: datetime


class SiteCreate(BaseModel):
    folder: str = Field(pattern=FOLDER_PATTERN)
    owner_id: UUID
    public: bool = False


class SiteUpdate(BaseModel):
    """An administrator may change all three; the owner only `public`."""

    folder: str | None = Field(default=None, pattern=FOLDER_PATTERN)
    owner_id: UUID | None = None
    public: bool | None = None


class MySitesOut(BaseModel):
    # Whether the gate is on: off, every site stays as it is but nobody can sign in through it.
    enabled: bool
    sites: list[SiteOut]


class SiteTicketCreate(BaseModel):
    return_url: str = Field(min_length=1, max_length=RETURN_URL_MAX)
    nonce: str = Field(pattern=NONCE_PATTERN)


class SiteTicketOut(BaseModel):
    """Where the browser goes next: the gate's callback with the ticket."""

    redirect_url: str


class SiteGateConfigOut(BaseModel):
    """What the gate asks for (with its key): the folders open to everyone."""

    enabled: bool
    public_folders: list[str]
    session_hours: int
