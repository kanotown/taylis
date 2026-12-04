"""M223 (docs/WIKI.md §34.13, apps/shared/embed-providers.json): the outside embeds on the server.

- the server's copy of the table (app/core/embed_providers.json) is the shared JSON;
- app/core/embeds.py gives every shared case's provider and frame URL (the clients' rule);
- the web client's CSP (infra/Caddyfile, the app's handle) and the desktop app's
  (tauri.conf.json) frame exactly the table's origins, the share page none;
- the Notion sync's report no longer counts an allowed provider's embed or video as dropped
  (the Docs show it), while any other embed, or an allowed URL that cannot be its own line, still
  is.
"""

import json
import re
from pathlib import Path
from typing import Any

import pytest

from app.core.embeds import FRAME_SRC, embed_for
from app.modules.importer.notion_blocks import render
from tests.test_notion_blocks import Hooks, tree

ROOT = Path(__file__).resolve().parents[2]
SHARED: dict[str, Any] = json.loads((ROOT / "apps" / "shared" / "embed-providers.json").read_text())
COPY: dict[str, Any] = json.loads(
    (Path(__file__).resolve().parents[1] / "app" / "core" / "embed_providers.json").read_text()
)
FRAME = "frame-src 'self' " + " ".join(SHARED["frame_src"])


def _directives(csp: str) -> list[str]:
    return [part.strip() for part in csp.split(";") if part.strip()]


def test_the_servers_copy_is_the_shared_table() -> None:
    assert {k: v for k, v in COPY.items() if k != "_comment"} == {
        k: v for k, v in SHARED.items() if k != "_comment"
    }
    assert list(FRAME_SRC) == SHARED["frame_src"]


@pytest.mark.parametrize("case", SHARED["cases"], ids=[c["name"] for c in SHARED["cases"]])
def test_the_shared_cases(case: dict[str, Any]) -> None:
    want = (case["provider"], case["embed"]) if case["provider"] else None
    assert embed_for(case["url"]) == want


def test_the_web_clients_csp_frames_only_the_providers() -> None:
    caddyfile = (ROOT / "infra" / "Caddyfile").read_text()
    csps = re.findall(r'header Content-Security-Policy "([^"]+)"', caddyfile)
    framing = [[d for d in _directives(csp) if d.startswith("frame-src")] for csp in csps]
    # The share page (/s/*) first: no frame; the browser client's handle: the table's origins.
    assert framing == [[], [FRAME]]


def test_the_desktop_apps_csp_frames_only_the_providers() -> None:
    conf = json.loads((ROOT / "apps" / "desktop" / "src-tauri" / "tauri.conf.json").read_text())
    framing = [d for d in _directives(conf["app"]["security"]["csp"]) if d.startswith("frame-src")]
    assert framing == [FRAME]


def _block(kind: str, **value: Any) -> dict[str, Any]:
    return {"object": "block", "id": f"{kind}-{len(value)}", "type": kind, kind: value}


def test_the_notion_report_counts_only_embeds_the_docs_cannot_show() -> None:
    raw = [
        _block("embed", url="https://www.youtube.com/watch?v=dQw4w9WgXcQ", caption=[]),
        _block("embed", url="https://www.figma.com/design/AbCdEfGhIjKlMnOpQrStUv/UI", caption=[]),
        _block("embed", url="https://maps.example/p", caption=[]),
        _block("embed", url="https://youtu.be/dQw4w9WgXcQ.", caption=[]),
        _block("video", type="external", external={"url": "https://vimeo.com/76979871"}),
        _block("video", type="external", external={"url": "https://videos.example/a.mp4"}),
    ]
    rendered = render(tree(raw), Hooks())
    assert rendered.body.split("\n\n") == [
        "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
        "https://www.figma.com/design/AbCdEfGhIjKlMnOpQrStUv/UI",
        "https://maps.example/p",
        "[https://youtu.be/dQw4w9WgXcQ.](https://youtu.be/dQw4w9WgXcQ.)",
        "https://vimeo.com/76979871",
        "https://videos.example/a.mp4\n",
    ]
    # The allowed ones on their own lines are the Docs' embeds now; a URL that cannot stand alone
    # (a closing mark) is a link, and another host is still an embed the Docs do not show.
    assert dict(rendered.dropped) == {
        "embed:maps.example": 1,
        "embed:youtu.be": 1,
        "embed:videos.example": 1,
    }
