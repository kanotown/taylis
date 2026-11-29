"""Pages outside the API: the permalink landing pages for messages (M12b), canvases (M42), wiki
pages (M120), drive items (M165), equipment items (M173) and tasks (M198), and the invite page
(M12h).

A permalink is `<server>/m/<message_id>`, `<server>/c/<canvas_id>`, `<server>/p/<page_id>`
(a wiki page: GET /api/v1/wiki/pages/{id}, 404 for whoever cannot read it),
`<server>/d/<item_id>` (a drive file or folder: GET /api/v1/drive/items/{id}, 404 likewise),
`<server>/eq/<item_id>` (an equipment item, the QR code on its label: GET
/api/v1/lending/items/{id}) or `<server>/t/<task_id>` (a task, the link the MCP tools give:
GET /api/v1/tasks/{id}, 404 for whoever cannot see it).
The apps recognise it in message bodies and open the message or canvas in place, reading it
through the API, which checks the membership (a canvas: GET /api/v1/canvases/{id}, 403 / 404
for others). A browser lands here and learns nothing about the target (no auth, no lookup, not
even whether it exists), so a link that leaks tells nothing on its own. Behind Caddy these paths
load the web client instead, which does the same as the apps.

An invite link is `<server>/invite/<token>`. The apps take the link on their login screen; a
browser gets a small page that calls the public invite API (preview, accept) and then tells the
new member to log in from an app. The page itself is static: the token stays in the URL.
"""

import re
import uuid
from pathlib import Path

from fastapi import APIRouter
from fastapi.responses import HTMLResponse

from app.core.errors import not_found

router = APIRouter(tags=["pages"])

_PAGE = """<!doctype html>
<html lang="ja">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="robots" content="noindex">
<title>Taylis</title>
<link rel="icon" href="/favicon.ico">
<style>
body {{ font-family: system-ui, sans-serif; margin: 0; display: grid; place-items: center;
       min-height: 100vh; background: #f6f7fb; color: #1f2333; }}
main {{ max-width: 28rem; padding: 2rem; text-align: center; }}
h1 {{ font-size: 1.25rem; margin: 0 0 .75rem; }}
p {{ margin: .25rem 0; color: #5b6172; }}
</style>
</head>
<body>
<main>
<h1>Taylis の{kind}</h1>
<p>このリンクは Taylis の{kind}を指しています。</p>
<p>デスクトップ / iPhone / Android のアプリでこのリンクを開くと、
該当の{kind}が表示されます ({who})。</p>
</main>
</body>
</html>
"""


def _landing(
    raw_id: str, kind: str, who: str = "見られるのは、その会話のメンバーだけです"
) -> HTMLResponse:
    """The id is only validated, never looked up."""
    try:
        uuid.UUID(raw_id)
    except ValueError as exc:
        raise not_found("not_found", "No such page") from exc
    return HTMLResponse(
        _PAGE.format(kind=kind, who=who),
        headers={"X-Robots-Tag": "noindex", "Cache-Control": "no-store"},
    )


@router.get("/m/{message_id}", response_class=HTMLResponse, include_in_schema=False)
async def message_permalink(message_id: str) -> HTMLResponse:
    """The landing page for a message permalink (M12b)."""
    return _landing(message_id, "メッセージ")


@router.get("/c/{canvas_id}", response_class=HTMLResponse, include_in_schema=False)
async def canvas_permalink(canvas_id: str) -> HTMLResponse:
    """The landing page for a canvas permalink (M42, CANVAS.md §4.13)."""
    return _landing(canvas_id, "キャンバス")


@router.get("/p/{page_id}", response_class=HTMLResponse, include_in_schema=False)
async def page_permalink(page_id: str) -> HTMLResponse:
    """The landing page for a wiki page's permalink (M120, docs/WIKI.md §9.3): nothing about the
    page, not even whether it exists."""
    return _landing(page_id, "ドキュメント", "見られるのは、そのページを共有されている人だけです")


@router.get("/d/{item_id}", response_class=HTMLResponse, include_in_schema=False)
async def drive_permalink(item_id: str) -> HTMLResponse:
    """The landing page for a drive item's permalink (M165, docs/DRIVE.md §13.1): nothing about
    the file or folder, not even whether it exists."""
    return _landing(item_id, "ドライブのファイル", "見られるのは、そのドライブを使える人だけです")


@router.get("/t/{task_id}", response_class=HTMLResponse, include_in_schema=False)
async def task_link(task_id: str) -> HTMLResponse:
    """The landing page of a task's link (M198, docs/MCP.md §12): the MCP tools hand it to the AI,
    and the web client opens the task over its board. Nothing about the task, not even whether
    it exists."""
    return _landing(
        task_id, "タスク", "見られるのは、そのボードのメンバーだけです（自分用のタスクは本人だけ）"
    )


@router.get("/eq/{item_id}", response_class=HTMLResponse, include_in_schema=False)
async def lending_item_link(item_id: str) -> HTMLResponse:
    """The landing page of an equipment item's link (M173, docs/LENDING.md §13.5), printed as a
    QR code on its label: nothing about the item, not even whether it exists. (`/e/` is a
    calendar event's link, CALENDAR.md §11.)"""
    return _landing(item_id, "備品", "見られるのは、そのワークスペースのメンバーだけです")


_INVITE_TOKEN = re.compile(r"^[A-Za-z0-9_-]{20,128}$")

_INVITE_PAGE = (Path(__file__).parent / "templates" / "invite.html").read_text(encoding="utf-8")


@router.get("/invite/{token}", response_class=HTMLResponse, include_in_schema=False)
async def invite_page(token: str) -> HTMLResponse:
    """The browser side of an invite link (M12h); the token is only checked for shape here."""
    if not _INVITE_TOKEN.match(token):
        raise not_found("not_found", "No such page")
    return HTMLResponse(
        _INVITE_PAGE, headers={"X-Robots-Tag": "noindex", "Cache-Control": "no-store"}
    )


_ACCOUNT_DELETION_PAGE = (Path(__file__).parent / "templates" / "account_deletion.html").read_text(
    encoding="utf-8"
)


@router.get("/account-deletion", response_class=HTMLResponse, include_in_schema=False)
async def account_deletion_page() -> HTMLResponse:
    """M104 (docs/MODERATION.md §2): the public page store listings link to as the "delete account
    URL". Static: it tells how to delete an account from the apps or the web client and what is
    kept; the deletion itself needs a sign-in (POST /api/v1/users/me/delete-account)."""
    return HTMLResponse(_ACCOUNT_DELETION_PAGE, headers={"Cache-Control": "no-cache"})
