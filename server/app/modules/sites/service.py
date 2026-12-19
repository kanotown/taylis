"""外部サイトの門番 (M255, docs/SITE_GATE.md): the settings, the guarded sites, the tickets the
gate lets a signed-in person in with, and the configuration the gate fetches."""

import hmac
import uuid
from typing import Final

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import bad_request, conflict, forbidden, not_found, unauthorized
from app.core.roles import Capability, has_capability
from app.core.time import utcnow
from app.modules.audit import service as audit
from app.modules.sites import gate
from app.modules.sites.models import DEFAULT_SESSION_HOURS, Site, SiteGateSettings
from app.modules.sites.schemas import (
    MySitesOut,
    SiteCreate,
    SiteGateConfigOut,
    SiteGateKeyOut,
    SiteGateSettingsOut,
    SiteGateSettingsUpdate,
    SiteOut,
    SiteTicketCreate,
    SiteTicketOut,
    SiteUpdate,
)
from app.modules.users.models import User

MANAGE: Final[Capability] = "integrations.manage"


async def _settings_row(db: AsyncSession, *, for_update: bool = False) -> SiteGateSettings | None:
    stmt = select(SiteGateSettings)
    if for_update:
        stmt = stmt.with_for_update()
    return (await db.execute(stmt)).scalar_one_or_none()


def _settings_out(row: SiteGateSettings | None) -> SiteGateSettingsOut:
    return SiteGateSettingsOut(
        enabled=row is not None and row.enabled,
        base_url=row.base_url if row is not None else None,
        has_key=row is not None and row.key_id is not None,
        key_created_at=row.key_created_at if row is not None else None,
        allow_guests=row.allow_guests if row is not None else True,
        session_hours=row.session_hours if row is not None else DEFAULT_SESSION_HOURS,
    )


async def _settings_for_update(db: AsyncSession) -> SiteGateSettings:
    row = await _settings_row(db, for_update=True)
    if row is None:
        row = SiteGateSettings(
            singleton=True,
            enabled=False,
            allow_guests=True,
            session_hours=DEFAULT_SESSION_HOURS,
        )
        db.add(row)
        await db.flush()
    return row


async def admin_settings(db: AsyncSession) -> SiteGateSettingsOut:
    return _settings_out(await _settings_row(db))


async def update_settings(
    db: AsyncSession, actor: User, data: SiteGateSettingsUpdate
) -> SiteGateSettingsOut:
    row = await _settings_for_update(db)
    changes: dict[str, object] = {}
    if data.base_url is not None:
        base_url = data.base_url.strip() or None
        if base_url != row.base_url:
            changes["base_url"] = base_url
            row.base_url = base_url
    for field in ("allow_guests", "session_hours", "enabled"):
        value = getattr(data, field)
        if value is not None and value != getattr(row, field):
            changes[field] = value
            setattr(row, field, value)
    if row.base_url is None and row.enabled:
        if data.enabled:
            raise conflict("site_gate_not_ready", "Set the gate's address and make its key first")
        row.enabled = False  # clearing the address turns the gate off
        changes["enabled"] = False
    if row.enabled and row.key_id is None:
        raise conflict("site_gate_not_ready", "Set the gate's address and make its key first")
    if changes:
        row.updated_at = utcnow()
        row.updated_by = actor.id
        await audit.record_in_tx(
            db,
            actor_id=actor.id,
            action="site_gate.settings_updated",
            target_type="site_gate",
            target_id=None,
            details=changes,
        )
    await db.commit()
    return _settings_out(row)


async def rotate_key(db: AsyncSession, actor: User, secret_key: str) -> SiteGateKeyOut:
    """A new key (the old one stops working at once); shown this once, never logged."""
    row = await _settings_for_update(db)
    row.key_id = gate.new_key_id()
    row.key_created_at = utcnow()
    row.updated_at = row.key_created_at
    row.updated_by = actor.id
    await audit.record_in_tx(
        db,
        actor_id=actor.id,
        action="site_gate.key_created",
        target_type="site_gate",
        target_id=None,
    )
    await db.commit()
    return SiteGateKeyOut(
        secret=gate.secret_for(secret_key, row.key_id), key_created_at=row.key_created_at
    )


def _site_out(site: Site, base_url: str | None) -> SiteOut:
    return SiteOut(
        id=site.id,
        folder=site.folder,
        owner_id=site.owner_id,
        public=site.public,
        url=f"{base_url}/{site.folder}/" if base_url else None,
        updated_at=site.updated_at,
    )


async def _base_url(db: AsyncSession) -> str | None:
    row = await _settings_row(db)
    return row.base_url if row is not None else None


async def list_sites(db: AsyncSession) -> list[SiteOut]:
    base_url = await _base_url(db)
    rows = (await db.execute(select(Site).order_by(Site.folder))).scalars().all()
    return [_site_out(site, base_url) for site in rows]


async def _owner(db: AsyncSession, owner_id: uuid.UUID) -> User:
    owner = await db.get(User, owner_id)
    if owner is None or owner.role == "bot":
        raise not_found("user_not_found", "User not found")
    return owner


async def _folder_free(db: AsyncSession, folder: str, site_id: uuid.UUID | None = None) -> None:
    # Folders are told apart without case too: a server that ignores case would serve one for both.
    stmt = select(Site.id).where(Site.folder.ilike(folder.replace("_", r"\_")))
    if site_id is not None:
        stmt = stmt.where(Site.id != site_id)
    if (await db.execute(stmt.limit(1))).scalar_one_or_none() is not None:
        raise conflict("site_folder_taken", "Another site already has this folder")


async def create_site(db: AsyncSession, actor: User, data: SiteCreate) -> SiteOut:
    await _owner(db, data.owner_id)
    await _folder_free(db, data.folder)
    site = Site(folder=data.folder, owner_id=data.owner_id, public=data.public, updated_by=actor.id)
    db.add(site)
    try:
        await db.flush()
    except IntegrityError as exc:
        await db.rollback()
        raise conflict("site_folder_taken", "Another site already has this folder") from exc
    await audit.record_in_tx(
        db,
        actor_id=actor.id,
        action="site.created",
        target_type="site",
        target_id=site.id,
        details={"folder": site.folder, "owner_id": str(site.owner_id), "public": site.public},
    )
    await db.commit()
    return _site_out(site, await _base_url(db))


async def _site(db: AsyncSession, site_id: uuid.UUID, *, for_update: bool = False) -> Site:
    stmt = select(Site).where(Site.id == site_id)
    if for_update:
        stmt = stmt.with_for_update()
    site = (await db.execute(stmt)).scalar_one_or_none()
    if site is None:
        raise not_found("site_not_found", "Site not found")
    return site


async def update_site(
    db: AsyncSession, actor: User, site_id: uuid.UUID, data: SiteUpdate
) -> SiteOut:
    """The owner may open or close their site; an administrator may also change its folder and
    owner. Anyone else: 404 (the site is not theirs to see here)."""
    site = await _site(db, site_id, for_update=True)
    manager = has_capability(actor, MANAGE)
    if not manager and site.owner_id != actor.id:
        raise not_found("site_not_found", "Site not found")
    if not manager and (data.folder is not None or data.owner_id is not None):
        raise forbidden(
            "site_owner_only_visibility", "Only an admin can change the folder or owner"
        )
    changes: dict[str, object] = {}
    if data.folder is not None and data.folder != site.folder:
        await _folder_free(db, data.folder, site.id)
        changes["folder"] = data.folder
        site.folder = data.folder
    if data.owner_id is not None and data.owner_id != site.owner_id:
        await _owner(db, data.owner_id)
        changes["owner_id"] = str(data.owner_id)
        site.owner_id = data.owner_id
    if data.public is not None and data.public != site.public:
        changes["public"] = data.public
        site.public = data.public
    if changes:
        site.updated_at = utcnow()
        site.updated_by = actor.id
        try:
            await db.flush()
        except IntegrityError as exc:
            await db.rollback()
            raise conflict("site_folder_taken", "Another site already has this folder") from exc
        await audit.record_in_tx(
            db,
            actor_id=actor.id,
            action="site.updated",
            target_type="site",
            target_id=site.id,
            details={"folder": site.folder, **changes},
        )
    await db.commit()
    return _site_out(site, await _base_url(db))


async def delete_site(db: AsyncSession, actor: User, site_id: uuid.UUID) -> None:
    site = await _site(db, site_id, for_update=True)
    await audit.record_in_tx(
        db,
        actor_id=actor.id,
        action="site.deleted",
        target_type="site",
        target_id=site.id,
        details={"folder": site.folder, "owner_id": str(site.owner_id)},
    )
    await db.delete(site)
    await db.commit()


async def my_sites(db: AsyncSession, user: User) -> MySitesOut:
    row = await _settings_row(db)
    base_url = row.base_url if row is not None else None
    rows = (
        (await db.execute(select(Site).where(Site.owner_id == user.id).order_by(Site.folder)))
        .scalars()
        .all()
    )
    return MySitesOut(
        enabled=row is not None and row.enabled,
        sites=[_site_out(site, base_url) for site in rows],
    )


async def issue_ticket(
    db: AsyncSession, user: User, data: SiteTicketCreate, secret_key: str
) -> SiteTicketOut:
    """The way back to the gate, signed: 409 site_gate_off while the gate is off or not set up,
    403 site_gate_guests_not_allowed for a guest when guests may not read, 400
    site_gate_return_invalid for an address that is not on the gate."""
    row = await _settings_row(db)
    if row is None or not row.enabled or row.base_url is None or row.key_id is None:
        raise conflict("site_gate_off", "The site gate is not on")
    if user.role == "guest" and not row.allow_guests:
        raise forbidden("site_gate_guests_not_allowed", "Guests cannot open these sites")
    if not gate.is_under(row.base_url, data.return_url):
        raise bad_request("site_gate_return_invalid", "The address is not on the gated site")
    token = gate.ticket(
        gate.secret_for(secret_key, row.key_id),
        user_id=user.id,
        nonce=data.nonce,
        return_url=data.return_url,
        session_hours=row.session_hours,
    )
    return SiteTicketOut(redirect_url=f"{row.base_url}{gate.CALLBACK_PATH}?ticket={token}")


async def gate_config(
    db: AsyncSession, presented: str | None, secret_key: str
) -> SiteGateConfigOut:
    """For the gate, with its key as the bearer token: 401 for any other token or while there is
    no key. Answers even while the gate is off (`enabled: false`): the open sites stay open."""
    row = await _settings_row(db)
    if row is None or row.key_id is None or not presented:
        raise unauthorized()
    if not hmac.compare_digest(presented, gate.secret_for(secret_key, row.key_id)):
        raise unauthorized()
    folders = (
        (await db.execute(select(Site.folder).where(Site.public).order_by(Site.folder)))
        .scalars()
        .all()
    )
    return SiteGateConfigOut(
        enabled=row.enabled, public_folders=list(folders), session_hours=row.session_hours
    )
