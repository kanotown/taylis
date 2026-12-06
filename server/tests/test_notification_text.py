"""One-line push text (PUSH_NOTIFICATIONS.md): markdown flattened like the clients' previews."""

import json
import uuid
from functools import partial
from pathlib import Path

from app.modules.messages.mentions import notification_text
from tests.conftest import fastest_seconds

VECTORS = Path(__file__).resolve().parents[2] / "apps" / "shared" / "inline-format.json"
MATH = Path(__file__).resolve().parents[2] / "apps" / "shared" / "math.json"


def test_tables_flatten_to_their_cells() -> None:  # M15g
    body = "担当表\n| 項目 | 担当 |\n| :--- | :-: |\n| API | 田中 |\n| a \\| b | **UI** |\n以上"
    assert notification_text(body, {}) == "担当表 項目 担当 API 田中 a | b UI 以上"


def test_other_markdown_still_flattens() -> None:
    assert (
        notification_text("# 見出し\n- **太字** と `code`\n> 引用", {})
        == "見出し 太字 と code 引用"
    )


def test_inline_markup_matches_the_shared_vectors() -> None:  # M107
    """Only real emphasis is stripped: `_` inside a word (snake_case, e-mail addresses), URLs and
    escapes stay (apps/shared/inline-format.json, the cases every client tests against)."""
    cases = json.loads(VECTORS.read_text(encoding="utf-8"))["cases"]
    assert len(cases) > 20
    for case in cases:
        assert notification_text(case["line"], {}) == case["plain"], case["name"]


def test_inline_markup_runs_in_linear_time() -> None:
    """Bodies made of many emphasis openers (apps/shared/inline-format.json `timing`) are read
    in linear time: `_a ` repeated took seconds per notification before 2026-11-16."""
    for case in json.loads(VECTORS.read_text(encoding="utf-8"))["timing"]:
        body = case["unit"] * case["repeat"]
        elapsed, _ = fastest_seconds(partial(notification_text, body, {}))
        assert elapsed * 1000 < case["max_ms"], case["name"]


def test_names_from_mentions_are_not_read_as_emphasis() -> None:  # M107
    body = "<@00000000-0000-7000-8000-0000000000a1> _see_ a_b_c"
    names = {uuid.UUID("00000000-0000-7000-8000-0000000000a1"): "snake_case_user"}
    assert notification_text(body, names) == "@snake_case_user see a_b_c"


def test_math_keeps_its_tex_source() -> None:
    """TeX math stays as written, dollars and all; prices and escapes as the clients read them
    (apps/shared/math.json)."""
    cases = json.loads(MATH.read_text(encoding="utf-8"))["inline"]
    assert len(cases) > 20
    for case in cases:
        assert notification_text(case["line"], {}) == case["plain"], case["name"]
    assert notification_text("$$\na_1 * b_1 = c\n$$", {}) == "$$ a_1 * b_1 = c $$"


def test_h4_headings_lose_their_hashes_too() -> None:
    """2026-10-16: headings have 1 to 4 #s; five stay as written."""
    assert notification_text("#### 四\n本文", {}) == "四 本文"
    assert notification_text("##### 五", {}) == "##### 五"
