from typing import Annotated

from fastapi import APIRouter, Depends, Request

from app.core.db import Db
from app.modules.auth.deps import require_capability
from app.modules.importer import notion_sync_service as service
from app.modules.importer.notion_sync_schemas import (
    NotionOverwriteIn,
    NotionSyncIn,
    NotionSyncItemOut,
    NotionSyncOut,
    NotionSyncRunOut,
)
from app.modules.provider_keys.service import ProviderKeys
from app.modules.users.models import User

router = APIRouter(tags=["wiki"])

# docs/NOTION_SYNC.md §2: administrators only (docs.admin; others 403 admin_required). The token
# itself is entered, checked and deleted through /admin/ai/keys/notion (docs/AI.md §16).
DocsAdmin = Annotated[User, Depends(require_capability("docs.admin"))]


def _keys(request: Request) -> ProviderKeys:
    keys: ProviderKeys = request.app.state.provider_keys
    return keys


def _runtime(request: Request) -> service.NotionSyncRuntime:
    runtime: service.NotionSyncRuntime = request.app.state.notion_sync
    return runtime


@router.get("/admin/wiki/notion-sync", response_model=NotionSyncOut)
async def get_notion_sync(_: DocsAdmin, db: Db, request: Request) -> NotionSyncOut:
    """The sync's settings, whether a token is set (never the token: its last 4 characters), what
    its last check said (the workspace's name, the pages shared), the next time and the last run."""
    return await service.status(db, _keys(request))


@router.put("/admin/wiki/notion-sync", response_model=NotionSyncOut)
async def put_notion_sync(
    body: NotionSyncIn, actor: DocsAdmin, db: Db, request: Request
) -> NotionSyncOut:
    """Where new top pages go (a page the administrator can edit; 400
    notion_sync_invalid_parent), their sharing, the schedule. Only what is sent changes."""
    return await service.update_settings(db, _keys(request), actor, body)


@router.post("/admin/wiki/notion-sync/run", response_model=NotionSyncRunOut, status_code=202)
async def run_notion_sync(actor: DocsAdmin, db: Db, request: Request) -> NotionSyncRunOut:
    """「今すぐ同期」: a run the server starts within seconds (409 notion_sync_running, 409
    notion_sync_not_configured)."""
    return await service.request_run(
        request.app.state.db, db, _keys(request), _runtime(request), actor
    )


@router.get("/admin/wiki/notion-sync/runs", response_model=list[NotionSyncRunOut])
async def list_notion_sync_runs(_: DocsAdmin, db: Db) -> list[NotionSyncRunOut]:
    """The last 20 runs, newest first, with their counts and items."""
    return await service.list_runs(db)


@router.post("/admin/wiki/notion-sync/overwrite", response_model=NotionSyncItemOut)
async def overwrite_from_notion(
    body: NotionOverwriteIn, actor: DocsAdmin, request: Request
) -> NotionSyncItemOut:
    """N14 「Notion の内容で上書き」: a page or row the sync left (edited in Taylis) is read from
    Notion now and written as a new version of kind import (the Taylis edits stay in its history;
    its place and sharing do not change). 404 notion_ref_not_found, 409 notion_overwrite_in_trash,
    notion_sync_not_configured, notion_unauthorized, notion_page_gone, notion_sync_running."""
    app = request.app
    return await service.overwrite(
        app.state.db,
        _keys(request),
        app.state.blobs,
        app.state.settings,
        _runtime(request),
        actor,
        body.page_id,
    )
