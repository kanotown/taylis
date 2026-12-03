from fastapi import APIRouter, Request

from app.core.db import Db
from app.core.errors import rate_limited
from app.modules.auth.deps import AiManager
from app.modules.provider_keys import service
from app.modules.provider_keys.checks import Checker
from app.modules.provider_keys.schemas import (
    KeyProvider,
    ProviderKeyIn,
    ProviderKeyOut,
    ProviderKeysOut,
)

router = APIRouter(tags=["ai"])

# docs/AI.md §16.4: administrators only (ai.manage; others 403 admin_required). No answer, log
# line or audit row carries a key: the hint is its last 4 characters.


def _keys(request: Request) -> service.ProviderKeys:
    keys: service.ProviderKeys = request.app.state.provider_keys
    return keys


@router.get("/admin/ai/keys", response_model=ProviderKeysOut)
async def list_keys(_: AiManager, db: Db, request: Request) -> ProviderKeysOut:
    """The services' keys (anthropic, openai, openalex, ncbi, notion): where each comes from (file /
    admin / none / unreadable), its last 4 characters, who set it and the last check. Never the
    key. `can_store` false: the server has no SECRET_KEY of its own, nothing can be entered."""
    return await service.list_status(db, _keys(request))


@router.put("/admin/ai/keys/{provider}", response_model=ProviderKeyOut)
async def set_key(
    provider: KeyProvider, body: ProviderKeyIn, actor: AiManager, db: Db, request: Request
) -> ProviderKeyOut:
    """Store a key (write-only; encrypted with a key derived from SECRET_KEY). White space around
    it is dropped. 400 provider_key_invalid (length, characters, the provider's prefix), 409
    provider_key_file_managed (the server's file sets it), 409 provider_key_storage_unavailable."""
    return await service.set_key(db, _keys(request), actor, provider, body.key)


@router.delete("/admin/ai/keys/{provider}", response_model=ProviderKeyOut)
async def delete_key(
    provider: KeyProvider, actor: AiManager, db: Db, request: Request
) -> ProviderKeyOut:
    """Remove the entered key (a file's key stays in use); idempotent. The service's new status."""
    return await service.delete_key(db, _keys(request), actor, provider)


@router.post("/admin/ai/keys/{provider}/check", response_model=ProviderKeyOut)
async def check_key(
    provider: KeyProvider, actor: AiManager, db: Db, request: Request
) -> ProviderKeyOut:
    """確かめる: one free authenticated request to the service with the key in use (6 a minute per
    administrator). The result is kept (last_check_ok / last_check_error). 409
    provider_key_not_set, 409 provider_key_unreadable."""
    limiter = request.app.state.limiters["provider_key_check"]
    bucket = str(actor.id)
    if not limiter.try_acquire(bucket):
        raise rate_limited(limiter.retry_after_seconds(bucket))
    checker: Checker = request.app.state.provider_key_checker
    return await service.check_key(db, _keys(request), checker, actor, provider)
