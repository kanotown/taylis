"""A small Notion workspace served over httpx.MockTransport (M212 tests: nothing reaches Notion).

It answers the requests the sync makes (Notion-Version 2026-03-11): users/me, users, search,
pages, databases, data sources and their query, block children, a block, a page property's items,
(M220) a database's views and a page's comments, and the signed links of files (on another host,
without the token) and of Notion's cover gallery (www.notion.so/images/page-cover/…). Every
request is recorded.

M222: views as the API has them (GET /v1/views?data_source_id= or ?database_id= lists
references, GET /v1/views/{id} the view): a database without views of its own has one unnamed
table; `add_view` adds one (a linked view on a page: `linked_from` is the linked database that
page holds, a `child_database` block of its own).

M227: comments as the API has them (GET /v1/comments?block_id= lists the open comments on that
page or block, oldest first; 403 without the Read comments capability): `add_comment` starts a
discussion on a page, a block or a page's property, or replies in one, by a person of the
workspace or anyone else (`display_name` carries the name); `resolve` drops a discussion from the
listing. Whether a page's id lists its blocks' comments too is `page_lists_block_comments` (what
the real API does is to be checked, NOTION_SYNC.md §4.8).
"""

import copy
import itertools
import json
import uuid
from dataclasses import dataclass, field
from typing import Any

import httpx

from app.modules.importer.notion_api import NOTION_VERSION

TOKEN = "ntn_" + "FakeNotionToken0" * 3 + "a1b2"
FILES = "https://files.notion-test.example"
_counter = itertools.count(1)


def nid() -> str:
    """A Notion id as the API writes it (with hyphens)."""
    return str(uuid.UUID(int=next(_counter) * 7919 + (1 << 120)))


def compact(value: str) -> str:
    return value.replace("-", "")


def rt(text: str, *, href: str | None = None, **notes: bool | str) -> dict[str, Any]:
    annotations: dict[str, bool | str] = {
        "bold": False,
        "italic": False,
        "strikethrough": False,
        "underline": False,
        "code": False,
        "color": "default",
    }
    annotations.update(notes)
    return {
        "type": "text",
        "text": {"content": text, "link": {"url": href} if href else None},
        "annotations": annotations,
        "plain_text": text,
        "href": href,
    }


def mention_user(user_id: str, name: str) -> dict[str, Any]:
    return {
        "type": "mention",
        "mention": {"type": "user", "user": {"object": "user", "id": user_id}},
        "annotations": {},
        "plain_text": f"@{name}",
        "href": None,
    }


def mention_page(page_id: str, title: str) -> dict[str, Any]:
    return {
        "type": "mention",
        "mention": {"type": "page", "page": {"id": page_id}},
        "annotations": {},
        "plain_text": title,
        "href": f"https://www.notion.so/{compact(page_id)}",
    }


def block(kind: str, children: list[dict[str, Any]] | None = None, **value: Any) -> dict[str, Any]:
    out: dict[str, Any] = {
        "object": "block",
        "id": value.pop("id", None) or nid(),
        "type": kind,
        "has_children": bool(children),
        "in_trash": False,
        kind: value,
    }
    if children:
        out["_children"] = children
    return out


def para(*items: dict[str, Any] | str) -> dict[str, Any]:
    return block("paragraph", rich_text=[rt(i) if isinstance(i, str) else i for i in items])


def file_block(kind: str, url: str, *, name: str = "", caption: str = "") -> dict[str, Any]:
    value: dict[str, Any] = {
        "type": "file",
        "file": {"url": url, "expiry_time": "2026-12-03T10:00:00.000Z"},
        "caption": [rt(caption)] if caption else [],
    }
    if name:
        value["name"] = name
    return block(kind, **value)


def title_prop(title: str) -> dict[str, Any]:
    return {"id": "title", "type": "title", "title": [rt(title)] if title else []}


@dataclass
class FakeNotion:
    me: dict[str, Any] = field(
        default_factory=lambda: {
            "object": "user",
            "id": nid(),
            "type": "bot",
            "bot": {
                "owner": {"type": "workspace", "workspace": True},
                "workspace_name": "Kano Lab",
            },
        }
    )
    users: list[dict[str, Any]] = field(default_factory=list)
    pages: dict[str, dict[str, Any]] = field(default_factory=dict)
    databases: dict[str, dict[str, Any]] = field(default_factory=dict)
    sources: dict[str, dict[str, Any]] = field(default_factory=dict)
    children: dict[str, list[dict[str, Any]]] = field(default_factory=dict)
    blocks: dict[str, dict[str, Any]] = field(default_factory=dict)
    files: dict[str, bytes] = field(default_factory=dict)
    requests: list[httpx.Request] = field(default_factory=list)
    # path → statuses to answer first (then the real answer), e.g. {"/v1/search": [429]}
    fail: dict[str, list[int]] = field(default_factory=dict)
    retry_after: str = "2"
    unauthorized: bool = False
    users_forbidden: bool = False
    # M220: views by database id (a database not in it has one), and whether the integration
    # lacks Read comments (403). M222: a view is its id (an unnamed table) or the whole view
    # object (add_view). M227: the open comments (add_comment), oldest first.
    views: dict[str, list[Any]] = field(default_factory=dict)
    comments: list[dict[str, Any]] = field(default_factory=list)
    comments_forbidden: bool = False
    page_lists_block_comments: bool = False
    page_size: int = 100
    clock: str = "2026-11-01T00:00:00.000Z"
    _tick: int = 0

    # ---- building the workspace --------------------------------------------------------------

    def edited(self) -> str:
        self._tick += 1
        tick = self._tick
        return f"2026-11-{1 + tick // 1440:02d}T{(tick // 60) % 24:02d}:{tick % 60:02d}:00.000Z"

    def add_user(self, name: str, email: str | None) -> str:
        user_id = nid()
        user: dict[str, Any] = {"object": "user", "id": user_id, "type": "person", "name": name}
        user["person"] = {"email": email} if email else {}
        self.users.append(user)
        return user_id

    def _set_blocks(self, parent: str, blocks: list[dict[str, Any]]) -> None:
        kept: list[dict[str, Any]] = []
        for b in blocks:
            b = dict(b)
            kids = b.pop("_children", None)
            b["parent"] = (
                {"type": "page_id", "page_id": parent}
                if parent in self.pages
                else {"type": "block_id", "block_id": parent}
            )
            self.blocks[b["id"]] = b
            if kids:
                b["has_children"] = True
                self._set_blocks(b["id"], kids)
            kept.append(b)
        self.children[parent] = kept

    def add_page(
        self,
        title: str,
        *,
        parent: dict[str, Any] | None = None,
        blocks: list[dict[str, Any]] | None = None,
        page_id: str | None = None,
        props: dict[str, Any] | None = None,
        icon: dict[str, Any] | None = None,
        cover: dict[str, Any] | None = None,
    ) -> str:
        pid = page_id or nid()
        self.pages[pid] = {
            "object": "page",
            "id": pid,
            "parent": parent or {"type": "workspace", "workspace": True},
            "last_edited_time": self.edited(),
            "in_trash": False,
            "is_archived": False,
            "icon": icon,
            "cover": cover,
            "properties": props
            if props and any(v.get("type") == "title" for v in props.values())
            else {"title": title_prop(title), **(props or {})},
        }
        self._set_blocks(pid, blocks or [])
        return pid

    def child_page_block(self, page_id: str, title: str) -> dict[str, Any]:
        return block("child_page", id=page_id, title=title)

    def add_database(
        self,
        title: str,
        properties: dict[str, dict[str, Any]],
        *,
        parent: dict[str, Any] | None = None,
        database_id: str | None = None,
        is_inline: bool = False,
        icon: dict[str, Any] | None = None,
    ) -> tuple[str, str]:
        dbid = database_id or nid()
        dsid = nid()
        schema = {"Name": {"id": "title", "name": "Name", "type": "title", "title": {}}}
        for name, prop in properties.items():
            schema[name] = {"name": name, **prop}
        edited = self.edited()
        self.databases[dbid] = {
            "object": "database",
            "id": dbid,
            "title": [rt(title)],
            "parent": parent or {"type": "workspace", "workspace": True},
            "data_sources": [{"id": dsid, "name": title}],
            "last_edited_time": edited,
            "in_trash": False,
            "is_inline": is_inline,
            "icon": icon,
            "cover": None,
        }
        self.sources[dsid] = {
            "object": "data_source",
            "id": dsid,
            "title": [rt(title)],
            "parent": {"type": "database_id", "database_id": dbid},
            "database_parent": parent or {"type": "workspace", "workspace": True},
            "properties": schema,
            "last_edited_time": edited,
            "in_trash": False,
        }
        return dbid, dsid

    def add_row(
        self,
        database_id: str,
        title: str,
        values: dict[str, Any],
        blocks: list[dict[str, Any]] | None = None,
        *,
        row_id: str | None = None,
    ) -> str:
        dsid = self.databases[database_id]["data_sources"][0]["id"]
        schema = self.sources[dsid]["properties"]
        props: dict[str, Any] = {"Name": {"id": "title", "type": "title", "title": [rt(title)]}}
        for name, value in values.items():
            kind = schema[name]["type"]
            props[name] = {"id": schema[name]["id"], "type": kind, kind: value}
        return self.add_page(
            title,
            parent={"type": "data_source_id", "data_source_id": dsid, "database_id": database_id},
            blocks=blocks,
            page_id=row_id,
            props=props,
        )

    def add_view(
        self,
        database_id: str,
        kind: str = "table",
        name: str = "",
        *,
        filter: dict[str, Any] | None = None,
        sorts: list[dict[str, Any]] | None = None,
        configuration: dict[str, Any] | None = None,
        linked_from: str | None = None,
        view_id: str | None = None,
    ) -> str:
        """M222: a view of the database (or, `linked_from`, of a linked database on a page)."""
        vid = view_id or nid()
        dsid = self.databases[database_id]["data_sources"][0]["id"]
        config = {"type": kind, **(configuration or {})} if kind != "dashboard" else None
        view = {
            "object": "view",
            "id": vid,
            "parent": {"type": "database_id", "database_id": linked_from or database_id},
            "data_source_id": dsid if kind != "dashboard" else None,
            "name": name,
            "type": kind,
            "filter": filter,
            "sorts": sorts,
            "configuration": config,
            "created_time": self.clock,
            "last_edited_time": self.edited(),
            "url": f"https://www.notion.so/{compact(database_id)}?v={compact(vid)}",
        }
        listed = self.views.setdefault(database_id, [])
        listed.append(view)
        return vid

    def _views_of(self, database_id: str) -> list[dict[str, Any]]:
        """A database's views as objects (a plain id: an unnamed table; none: one)."""
        key = next(k for k in self.databases if compact(k) == compact(database_id))
        listed = self.views.get(key)
        if listed is None:
            listed = self.views[key] = [str(uuid.UUID(int=int(compact(key), 16) ^ 1))]
        out: list[dict[str, Any]] = []
        for n, item in enumerate(listed):
            if isinstance(item, dict):
                out.append(item)
                continue
            dsid = self.databases[key]["data_sources"][0]["id"]
            vid = (
                item
                if len(compact(item)) == 32
                else str(uuid.UUID(int=int(compact(key), 16) ^ (n + 2)))
            )
            listed[n] = {
                "object": "view",
                "id": vid,
                "parent": {"type": "database_id", "database_id": key},
                "data_source_id": dsid,
                "name": "",
                "type": "table",
                "filter": None,
                "sorts": None,
                "configuration": {"type": "table", "properties": []},
                "last_edited_time": self.clock,
            }
            out.append(listed[n])
        return out

    def add_comment(
        self,
        on: str,
        *text: dict[str, Any] | str,
        discussion: str | None = None,
        user: str | None = None,
        name: str = "",
        property_id: str | None = None,
        attachments: int = 0,
    ) -> tuple[str, str]:
        """M227: a comment on a page or block (`on`), a new discussion or a reply in
        `discussion`; by `user` (a workspace person's id, or any id: someone the integration
        does not know), shown as `name`. Returns (the comment's id, its discussion's id)."""
        comment_id = nid()
        did = discussion or nid()
        if discussion is not None:
            first = next(c for c in self.comments if c["discussion_id"] == discussion)
            parent = dict(first["parent"])
        elif on in self.pages:
            parent = {"type": "page_id", "page_id": on}
        else:
            assert on in self.blocks, on
            parent = {"type": "block_id", "block_id": on}
        user_id = user or self.users[0]["id"]
        known = next((u for u in self.users if u["id"] == user_id), None)
        shown = name or (known["name"] if known else "Someone")
        at = self.edited()
        comment: dict[str, Any] = {
            "object": "comment",
            "id": comment_id,
            "parent": parent,
            "discussion_id": did,
            "created_time": at,
            "last_edited_time": at,
            "created_by": {"object": "user", "id": user_id},
            "rich_text": [rt(t) if isinstance(t, str) else t for t in text],
            "display_name": {"type": "user", "resolved_name": shown},
            "attachments": [
                {
                    "category": "image",
                    "file": {"url": f"{FILES}/c/{n}.png", "expiry_time": self.clock},
                }
                for n in range(attachments)
            ],
            "original_content_deleted": False,
            "has_pending_attachments": False,
        }
        if property_id is not None:
            comment["property_id"] = property_id
        self.comments.append(comment)
        return comment_id, did

    def edit_comment(self, comment_id: str, *text: dict[str, Any] | str) -> None:
        comment = next(c for c in self.comments if c["id"] == comment_id)
        comment["rich_text"] = [rt(t) if isinstance(t, str) else t for t in text]
        comment["last_edited_time"] = self.edited()

    def resolve(self, discussion: str) -> None:
        """Resolved (or deleted) in Notion: the API no longer lists it."""
        self.comments = [c for c in self.comments if c["discussion_id"] != discussion]

    def _page_of_block(self, block_id: str) -> str | None:
        seen = 0
        current = self.blocks.get(block_id)
        while current is not None and seen < 50:
            parent = current["parent"]
            if parent["type"] == "page_id":
                return str(parent["page_id"])
            current = self.blocks.get(parent["block_id"])
            seen += 1
        return None

    def touch(self, page_id: str) -> None:
        self.pages[page_id]["last_edited_time"] = self.edited()

    def set_blocks(self, page_id: str, blocks: list[dict[str, Any]]) -> None:
        self._set_blocks(page_id, blocks)
        self.touch(page_id)

    # ---- answering ---------------------------------------------------------------------------

    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self.handler)

    def _page_of(
        self, items: list[dict[str, Any]], cursor: str | None, size: int
    ) -> dict[str, Any]:
        start = int(cursor or 0)
        size = min(size, self.page_size)
        chunk = items[start : start + size]
        more = start + size < len(items)
        return {
            "object": "list",
            "results": copy.deepcopy(chunk),
            "next_cursor": str(start + size) if more else None,
            "has_more": more,
        }

    def _error(self, status: int, code: str) -> httpx.Response:
        headers = {"Retry-After": self.retry_after} if status == 429 else {}
        return httpx.Response(
            status,
            json={"object": "error", "status": status, "code": code, "message": f"x {TOKEN[:4]}"},
            headers=headers,
        )

    def _find(self, kind: str, raw: str) -> dict[str, Any] | None:
        table = {"pages": self.pages, "databases": self.databases, "data_sources": self.sources}[
            kind
        ]
        for key, value in table.items():
            if compact(key) == compact(raw):
                return value
        return None

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        url = request.url
        if url.host in ("files.notion-test.example", "www.notion.so"):
            assert "authorization" not in request.headers  # the token never goes to the files
            data = self.files.get(str(url).split("?")[0])
            return httpx.Response(200, content=data) if data is not None else httpx.Response(403)
        assert url.host == "api.notion.com"
        assert request.headers["notion-version"] == NOTION_VERSION
        if self.unauthorized or request.headers.get("authorization") != f"Bearer {TOKEN}":
            return self._error(401, "unauthorized")
        path = url.path
        failing = self.fail.get(path)
        if failing:
            return self._error(
                failing.pop(0), "rate_limited" if failing else "internal_server_error"
            )
        body = json.loads(request.content) if request.content else {}
        size = int(body.get("page_size") or url.params.get("page_size") or 100)
        cursor = body.get("start_cursor") or url.params.get("start_cursor")
        parts = path.split("/")[2:]  # after /v1/
        if path == "/v1/users/me":
            return httpx.Response(200, json=self.me)
        if path == "/v1/users":
            if self.users_forbidden:
                return self._error(403, "restricted_resource")
            return httpx.Response(200, json=self._page_of(self.users, cursor, size))
        if path == "/v1/search":
            items = [p for p in self.pages.values() if not p["in_trash"]]
            items += [s for s in self.sources.values() if not s["in_trash"]]
            items.sort(key=lambda o: o["last_edited_time"], reverse=True)
            return httpx.Response(200, json=self._page_of(items, cursor, size))
        if parts[0] in ("pages", "databases", "data_sources") and len(parts) == 2:
            found = self._find(parts[0], parts[1])
            if found is None:
                return self._error(404, "object_not_found")
            return httpx.Response(200, json=copy.deepcopy(found))
        if parts[0] == "data_sources" and parts[2:] == ["query"]:
            source = self._find("data_sources", parts[1])
            if source is None:
                return self._error(404, "object_not_found")
            rows = [
                p
                for p in self.pages.values()
                if compact(str(p["parent"].get("data_source_id", ""))) == compact(source["id"])
                and not p["in_trash"]
            ]
            return httpx.Response(200, json=self._page_of(rows, cursor, size))
        if parts[0] == "blocks" and parts[2:] == ["children"]:
            key = next((k for k in self.children if compact(k) == compact(parts[1])), None)
            if key is None:
                return self._error(404, "object_not_found")
            return httpx.Response(200, json=self._page_of(self.children[key], cursor, size))
        if parts[0] == "blocks" and len(parts) == 2:
            found_block = next(
                (b for k, b in self.blocks.items() if compact(k) == compact(parts[1])), None
            )
            if found_block is None:
                return self._error(404, "object_not_found")
            return httpx.Response(200, json=copy.deepcopy(found_block))
        if path == "/v1/views":
            source_id = url.params.get("data_source_id")
            if source_id is not None:
                source = self._find("data_sources", source_id)
                if source is None:
                    return self._error(404, "object_not_found")
                views = self._views_of(source["parent"]["database_id"])
            else:
                database = self._find("databases", url.params.get("database_id", ""))
                if database is None:
                    return self._error(404, "object_not_found")
                views = [
                    v
                    for v in self._views_of(database["id"])
                    if compact(v["parent"]["database_id"]) == compact(database["id"])
                ]
            refs = [{"object": "view", "id": v["id"]} for v in views]
            return httpx.Response(200, json=self._page_of(refs, cursor, size))
        if parts[0] == "views" and len(parts) == 2:
            for key in list(self.databases):
                for view in self._views_of(key):
                    if compact(view["id"]) == compact(parts[1]):
                        return httpx.Response(200, json=copy.deepcopy(view))
            return self._error(404, "object_not_found")
        if path == "/v1/comments":
            if self.comments_forbidden:
                return self._error(403, "restricted_resource")
            raw = compact(url.params.get("block_id", ""))
            on_page = next((k for k in self.pages if compact(k) == raw), None)
            known = on_page or next((k for k in self.blocks if compact(k) == raw), None)
            if known is None:
                return self._error(404, "object_not_found")

            def on_it(comment: dict[str, Any]) -> bool:
                parent = comment["parent"]
                where = parent.get("page_id") or parent.get("block_id")
                if compact(str(where)) == raw:
                    return True
                if on_page is None or not self.page_lists_block_comments:
                    return False
                if parent["type"] != "block_id":
                    return False
                return compact(str(self._page_of_block(parent["block_id"]))) == raw

            comments = [c for c in self.comments if on_it(c)]
            return httpx.Response(200, json=self._page_of(comments, cursor, size))
        if parts[0] == "pages" and len(parts) == 4 and parts[2] == "properties":
            page = self._find("pages", parts[1])
            if page is None:
                return self._error(404, "object_not_found")
            prop = next(p for p in page["properties"].values() if p["id"] == parts[3])
            kind = prop["type"]
            items = [{"object": "property_item", "type": kind, kind: v} for v in prop["_all"]]
            return httpx.Response(200, json=self._page_of(items, cursor, size))
        return self._error(400, "invalid_request_url")

    def count(self, path_part: str, method: str | None = None) -> int:
        return sum(
            1
            for r in self.requests
            if path_part in r.url.path and (method is None or r.method == method)
        )
