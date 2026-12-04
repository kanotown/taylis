"""Which URLs the Docs draw as an allow-listed provider's click-to-load embed (M223, docs/WIKI.md
§34.13): YouTube, Vimeo, Google Maps, Google Docs / Slides / Sheets, Figma.

The table is apps/shared/embed-providers.json; `embed_providers.json` beside this module is its
plain copy (written by apps/shared/gen_embed_providers.py: the server's image has no apps/). The
rule is the JSON's `_comment`, the same as the three clients'; tests/test_embed_providers.py runs
its cases. The server draws nothing: the Notion sync's report uses it so that an embed the Docs
now show is not counted as dropped (importer/notion_blocks.py).
"""

import json
import re
from pathlib import Path
from typing import Any

_DATA: dict[str, Any] = json.loads(Path(__file__).with_name("embed_providers.json").read_text())
_RULES = [
    (provider, rule, re.compile(rule["pattern"], re.I))
    for provider in _DATA["providers"]
    for rule in provider["rules"]
]
_KEEP_VALUE = re.compile(_DATA["keep_value"])
_TIME = re.compile(_DATA["time"])

FRAME_SRC: tuple[str, ...] = tuple(_DATA["frame_src"])


def _pieces(url: str) -> list[tuple[str, str]]:
    """The URL cut at its first `#`; the pieces `name=value` after the first `?` of the rest."""
    rest = url.split("#", 1)[0]
    if "?" not in rest:
        return []
    out = []
    for piece in rest.split("?", 1)[1].split("&"):
        name, eq, value = piece.partition("=")
        if eq:
            out.append((name, value))
    return out


def _seconds(value: str) -> int:
    match = _TIME.fullmatch(value) if value else None
    if match is None:
        return 0
    h, m, s = (int(group) if group else 0 for group in match.groups())
    return h * 3600 + m * 60 + s


def _fill(template: str, match: re.Match[str]) -> str:
    """The template with {1}, {2}, … the match's groups (an unmatched one empty)."""
    return re.sub(r"\{(\d)\}", lambda g: match.group(int(g.group(1))) or "", template)


def embed_for(url: str) -> tuple[str, str] | None:
    """(provider id, the URL its frame loads), or None for a URL that stays a bookmark card."""
    for provider, rule, pattern in _RULES:
        match = pattern.fullmatch(url)
        if match is None:
            continue
        out = _fill(rule["embed"], match)
        pieces = _pieces(url)

        def add(current: str, name: str, value: str) -> str:
            return current + ("&" if "?" in current else "?") + f"{name}={value}"

        for name in rule.get("keep", []):
            found = next((v for n, v in pieces if n == name and _KEEP_VALUE.fullmatch(v)), None)
            if found is not None:
                out = add(out, name, found)
        starts = provider.get("start", [])
        start = next((_seconds(v) for n, v in pieces if n in starts and _seconds(v) > 0), 0)
        if start > 0:
            out = add(out, "start", str(start))
        return str(provider["id"]), out
    return None
