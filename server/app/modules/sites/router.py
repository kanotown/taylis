"""外部サイトの門番 (M255, docs/SITE_GATE.md §6)."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Request, Response
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from app.core.db import Db
from app.core.errors import rate_limited
from app.modules.auth.deps import CurrentUser, IntegrationsManager
from app.modules.drive.public import client_ip
from app.modules.sites import service
from app.modules.sites.schemas import (
    MySitesOut,
    SiteCreate,
    SiteGateConfigOut,
    SiteGateKeyOut,
    SiteGateSettingsOut,
    SiteGateSettingsUpdate,
    SiteLinkCreate,
    SiteLinkOut,
    SiteOut,
    SiteTicketCreate,
    SiteTicketOut,
    SiteUpdate,
)

router = APIRouter(tags=["sites"])
_bearer = HTTPBearer(auto_error=False)


def _limit(request: Request, name: str, key: str) -> None:
    limiter = request.app.state.limiters[name]
    if not limiter.try_acquire(key):
        raise rate_limited(limiter.retry_after_seconds(key))


def _changed(request: Request) -> None:
    signer = getattr(request.app.state, "site_feed_signer", None)
    if signer is not None:
        signer.forget()


# --- the administrator -----------------------------------------------------------------------


@router.get("/admin/site-gate", response_model=SiteGateSettingsOut)
async def get_settings(_: IntegrationsManager, db: Db) -> SiteGateSettingsOut:
    """The gate's settings (never its key: `has_key` says whether one was made)."""
    return await service.admin_settings(db)


@router.patch("/admin/site-gate", response_model=SiteGateSettingsOut)
async def update_settings(
    body: SiteGateSettingsUpdate, actor: IntegrationsManager, db: Db, request: Request
) -> SiteGateSettingsOut:
    """Changes the address, whether guests may read, how long a sign-in lasts, and the switch.
    `base_url: ""` clears the address (and turns the gate off). 409 site_gate_not_ready to turn
    it on without an address or a key."""
    out = await service.update_settings(db, actor, body)
    _changed(request)
    return out


@router.post("/admin/site-gate/key", response_model=SiteGateKeyOut)
async def make_key(actor: IntegrationsManager, db: Db, request: Request) -> SiteGateKeyOut:
    """A new key for the gate's config.php, shown this once. The previous key stops working at
    once (the gate cannot fetch its configuration or let anyone in until it has the new one)."""
    out = await service.rotate_key(db, actor, request.app.state.settings.secret_key)
    _changed(request)
    return out


@router.get("/admin/sites", response_model=list[SiteOut])
async def list_sites(_: IntegrationsManager, db: Db) -> list[SiteOut]:
    """Every guarded site, by folder."""
    return await service.list_sites(db)


@router.post("/admin/sites", response_model=SiteOut, status_code=201)
async def create_site(body: SiteCreate, actor: IntegrationsManager, db: Db) -> SiteOut:
    """Registers a folder and its owner. 409 site_folder_taken (case is ignored), 404
    user_not_found for a missing person or a bot."""
    return await service.create_site(db, actor, body)


@router.delete("/admin/sites/{site_id}", status_code=204)
async def delete_site(site_id: UUID, actor: IntegrationsManager, db: Db) -> Response:
    """Forgets the site: its folder is closed again (the files on the site stay)."""
    await service.delete_site(db, actor, site_id)
    return Response(status_code=204)


# --- the owner -------------------------------------------------------------------------------


@router.get("/sites/mine", response_model=MySitesOut)
async def my_sites(user: CurrentUser, db: Db) -> MySitesOut:
    """The sites I own (an administrator registers them) and whether the gate is on."""
    return await service.my_sites(db, user)


@router.patch("/sites/{site_id}", response_model=SiteOut)
async def update_site(body: SiteUpdate, site_id: UUID, user: CurrentUser, db: Db) -> SiteOut:
    """The owner opens their site to everyone or closes it (`public`); an administrator may also
    change its folder and owner. 404 site_not_found for someone else's site, 403
    site_owner_only_visibility when an owner sends `folder` or `owner_id`."""
    return await service.update_site(db, user, site_id, body)


@router.get("/sites/{site_id}/links", response_model=list[SiteLinkOut])
async def list_links(
    site_id: UUID, user: CurrentUser, db: Db, request: Request
) -> list[SiteLinkOut]:
    """The site's share links (its owner or an administrator), newest first, with the link to
    send. 404 site_not_found for someone else's site."""
    return await service.list_links(db, user, site_id, request.app.state.settings.secret_key)


@router.post("/sites/{site_id}/links", response_model=SiteLinkOut, status_code=201)
async def create_link(
    body: SiteLinkCreate, site_id: UUID, user: CurrentUser, db: Db, request: Request
) -> SiteLinkOut:
    """A share link: whoever opens it reads this site without an account, until it expires or is
    stopped. 409 site_link_limit (50 per site), 404 site_not_found."""
    return await service.create_link(db, user, site_id, body, request.app.state.settings.secret_key)


@router.delete("/sites/{site_id}/links/{link_id}", status_code=204)
async def delete_link(site_id: UUID, link_id: UUID, user: CurrentUser, db: Db) -> Response:
    """Stops a share link; the gate stops taking it within a minute. 404 site_link_not_found."""
    await service.delete_link(db, user, site_id, link_id)
    return Response(status_code=204)


# --- the gate --------------------------------------------------------------------------------


@router.post("/site-gate/tickets", response_model=SiteTicketOut)
async def issue_ticket(
    body: SiteTicketCreate, user: CurrentUser, db: Db, request: Request
) -> SiteTicketOut:
    """The web page `/site-gate` asks for this when the gate sent a browser to sign in: the
    gate's callback address with a ticket of about a minute. 409 site_gate_off, 403
    site_gate_guests_not_allowed, 400 site_gate_return_invalid."""
    _limit(request, "site_ticket", str(user.id))
    return await service.issue_ticket(db, user, body, request.app.state.settings.secret_key)


@router.get("/site-gate/config", response_model=SiteGateConfigOut)
async def gate_config(
    request: Request,
    db: Db,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
) -> SiteGateConfigOut:
    """For the gate (its key as the bearer token, no account): the folders open to everyone.
    401 for a wrong key or while no key was made."""
    _limit(request, "site_gate_config", client_ip(request))
    presented = credentials.credentials if credentials is not None else None
    return await service.gate_config(db, presented, request.app.state.settings.secret_key)
