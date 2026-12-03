"""検索の索引から M156 の方言の印を外す (docs/WIKI.md §32)

Revision ID: 0143
Revises: 0142
Create Date: 2026-12-03

- canvases_search_idx and wiki_pages_search_idx (0109: the body without the task markers and the
  container lines) now also leave out the signs M156 added to the dialect: a callout opener's
  colour word (`tone=blue`), a toggle heading's #s (`::: toggle ## …`), a `[[toc]]` line and an
  image's fragment after its id (`![…](attachment:<id>#w=60&align=center)`). So "tone", "toc",
  "align" or "center" find no page for those signs, and the content still does. The highlight's
  `==` stays (PGroonga reads the text between as words of its own).
- The expressions must stay equal to app/core/doctext/blocks.py BODY_SQL (search/repository.py
  canvas_document() and page_document(); else the queries do not use the indexes).
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0143"
down_revision: str | None = "0142"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# app/core/doctext/markers.py MARKER_SQL and blocks.py BODY_SQL (written out: a migration does
# not import the app). 0109's pattern is the downgrade's.
MARKER_SQL = " ?<!--task:[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}-->"
BODY_SQL_0109 = MARKER_SQL + r"|^:::[ \t]*(callout|toggle)(?=[ \t]|$)|^:::[ \t]*$"
BODY_SQL = MARKER_SQL + (
    r"|^:::[ \t]*(callout|toggle)(?=[ \t]|$)|^:::[ \t]*$"
    r"|(?<=^:::[ \t]*callout[^\n]*)[ \t]+tone=[a-z]+(?=[ \t]*$)"
    r"|(?<=^:::[ \t]*toggle)[ \t]+#{1,3}(?=[ \t])"
    r"|^\[\[toc\]\][ \t]*$"
    r"|(?<=\(attachment:[0-9a-fA-F-]{36})#[^)\s]*(?=\))"
)


def _create(body_sql: str) -> None:
    op.execute(
        "CREATE INDEX canvases_search_idx ON canvases USING pgroonga "
        f"((ARRAY[title::text, regexp_replace(body, '{body_sql}', '', 'gn')]))"
    )
    op.execute(
        "CREATE INDEX wiki_pages_search_idx ON wiki_pages USING pgroonga "
        f"((ARRAY[title::text, regexp_replace(body, '{body_sql}', '', 'gn'), "
        "coalesce(props_text, '')]))"
    )


def upgrade() -> None:
    op.execute("DROP INDEX IF EXISTS canvases_search_idx")
    op.execute("DROP INDEX IF EXISTS wiki_pages_search_idx")
    _create(BODY_SQL)


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS canvases_search_idx")
    op.execute("DROP INDEX IF EXISTS wiki_pages_search_idx")
    _create(BODY_SQL_0109)
