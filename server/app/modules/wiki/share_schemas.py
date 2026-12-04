"""API shapes of Docs pages' public links 「リンクで公開」 (M236, docs/WIKI.md §34.3-17,
§34.25): the signed-in side (/wiki/pages/{id}/links, /wiki/links/{id}, the administrators') and the
public side (/shares/{token}/wiki…, no sign-in)."""

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

# active; expired; revoked; paused (works again by itself: its creator no longer has full access
# to the page or is no longer a person who may share, the page is in the trash, or the workspace
# turned the links off).
WikiShareLinkState = Literal["active", "expired", "revoked", "paused"]


class WikiShareLinkOut(BaseModel):
    """A link as the page's full-access people and the administrators see it (never its
    address: only its SHA-256 is kept)."""

    id: UUID
    page_id: UUID
    page_title: str
    created_by: UUID
    created_by_name: str
    created_at: datetime
    expires_at: datetime | None
    has_password: bool
    # The pages below the page that its creator has full access to are shown too.
    subtree: bool
    # Who it is for (「誰向けか」), at most 80 characters.
    note: str | None
    last_used_at: datetime | None
    state: WikiShareLinkState
    can_revoke: bool


class WikiShareLinkCreate(BaseModel):
    """POST /wiki/pages/{id}/links. `expires_at` left out: WIKI_SHARE_DEFAULT_DAYS (30, U5) from
    now; null: no expiry (only when the workspace allows it, wiki_link_max_days null)."""

    model_config = ConfigDict(extra="forbid")

    expires_at: datetime | None = None
    password: str | None = Field(default=None, min_length=4, max_length=128)
    subtree: bool = False
    note: str | None = Field(default=None, max_length=80)


class WikiShareLinkCreatedOut(BaseModel):
    """The only time the link's address is shown. `url` is absolute when the server knows its
    address (PUBLIC_BASE_URL), else the same as `path` (the client puts its server's origin in
    front)."""

    link: WikiShareLinkOut
    url: str
    path: str


class WikiLinkPolicyOut(BaseModel):
    """What 「リンクで公開」 may offer: the workspace's switch, whether the reader may make a link
    for this page (full access, not a guest; a page, not a database, a row or a template), the
    longest expiry in days (null: links without one are allowed), the default, and whether a
    password is required."""

    enabled: bool
    can_share: bool
    max_days: int | None
    default_days: int
    password_required: bool


class WikiPageLinksOut(BaseModel):
    """GET /wiki/pages/{id}/links: the page's links that are not revoked (all of them: everyone
    with full access manages them) and the dialog's policy."""

    links: list[WikiShareLinkOut]
    policy: WikiLinkPolicyOut


class WikiShareLinkListOut(BaseModel):
    links: list[WikiShareLinkOut]
    next_cursor: str | None = None


class WikiShareEventOut(BaseModel):
    id: int
    kind: Literal["open", "password_failed", "refused"]
    page_id: UUID | None
    page_title: str | None
    # The page's full-access people see the first two parts only (203.0.x.x); administrators the
    # whole address.
    ip: str | None
    user_agent: str | None
    created_at: datetime


class WikiShareEventListOut(BaseModel):
    events: list[WikiShareEventOut]
    next_cursor: str | None = None


class WikiShareSettingsOut(BaseModel):
    """The workspace's switches for the links (workspace_settings.wiki_*)."""

    links_enabled: bool
    link_max_days: int | None
    link_password_required: bool
    default_days: int


class WikiShareSettingsPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    links_enabled: bool | None = None
    # null: links without an expiry are allowed.
    link_max_days: int | None = Field(default=None, ge=1, le=3650)
    link_password_required: bool | None = None


# --- the public side (/shares/{token}/wiki…, no sign-in) ----------------------------------------


class SharedWikiInfoOut(BaseModel):
    """GET /shares/{token}/wiki. A password link tells nothing about the page (not even its id)
    until it is unlocked."""

    password_required: bool
    unlocked: bool
    expires_at: datetime | None
    workspace_name: str
    # The shared page (null until unlocked).
    root_id: UUID | None
    subtree: bool | None


class SharedPageRef(BaseModel):
    """A page the link shows (a crumb, a subpage, a page linked from the body)."""

    id: UUID
    title: str
    icon: str | None


class SharedFileOut(BaseModel):
    """A picture or a file of the page. `url` is signed and works WIKI_SHARE_FILE_URL_SECONDS
    (an hour): a picture's display size (no metadata) when the server has one, else the file;
    `download_url` the file as an attachment."""

    id: UUID
    filename: str
    content_type: str
    size_bytes: int
    width: int | None
    height: int | None
    url: str
    download_url: str


class SharedPageOut(BaseModel):
    """GET /shares/{token}/wiki/pages/{id}: one page the link shows, read only. The body is the
    page's current head with what the link does not show taken out on the server: an embedded
    database's line goes, a link or an embed of a page the link does not show is its label as
    text. Comments, who made or changed it, its place in the workspace and its sharing are never
    sent."""

    id: UUID
    # null: the shared page itself; else the page above it (within the link).
    parent_id: UUID | None
    title: str
    icon: str | None
    body: str
    updated_at: datetime
    cover_attachment_id: UUID | None
    cover_offset: int
    full_width: bool
    small_text: bool
    font: Literal["default", "serif", "mono"]
    # From the shared page down to the parent (within the link).
    breadcrumbs: list[SharedPageRef]
    # The pages right below it that the link shows, in the tree's order.
    children: list[SharedPageRef]
    # The pages the body links to that the link shows.
    pages: list[SharedPageRef]
    # The page's own pictures and files the body (and the cover) names; any other is not here.
    files: list[SharedFileOut]
    # The names of the people and groups the body mentions.
    users: dict[str, str]
    groups: dict[str, str]
    expires_at: datetime | None


class SharedWikiUnlockIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    password: str = Field(min_length=1, max_length=128)
