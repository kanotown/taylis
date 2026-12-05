"""文字の色と背景の色を検索の索引から外す (M230, docs/WIKI.md §34.26)

Revision ID: 0151
Revises: 0150
Create Date: 2026-12-06

- canvases_search_idx and wiki_pages_search_idx: the body expression also leaves out a colour's
  `{name}` (a text colour's opener `{red}`, a background's name in `=={red}text==`) and a text
  colour's closer `{/}` (apps/shared/inline-format.json `color`), so "red" does not find a page for
  its red text. The expression must stay equal to app/core/doctext/blocks.py BODY_SQL
  (search/repository.py; else the queries do not use the indexes). 0148's pattern is the
  downgrade's.
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0151"
down_revision: str | None = "0150"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# app/core/doctext/markers.py MARKER_SQL and blocks.py BODY_SQL (written out: a migration does
# not import the app). 0148's pattern is the downgrade's.
MARKER_SQL = " ?<!--task:[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}-->"
BODY_SQL_0148 = MARKER_SQL + (
    r"|^:::[ \t]*(callout|toggle)(?=[ \t]|$)|^:::[ \t]*$"
    r"|(?<=^:::[ \t]*callout[^\n]*)[ \t]+tone=[a-z]+(?=[ \t]*$)"
    r"|(?<=^:::[ \t]*toggle)[ \t]+#{1,3}(?=[ \t])"
    r"|^\[\[toc\]\][ \t]*$"
    r"|(?<=\(attachment:[0-9a-fA-F-]{36})#[^)\s]*(?=\))"
    r"|<@date:(?=[0-9]{4}-[0-9]{2}-[0-9]{2}(T[0-9]{2}:[0-9]{2}[+-][0-9]{2}:[0-9]{2})?>)"
    r"|(?<=<@date:[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2})[+-][0-9]{2}:[0-9]{2}(?=>)"
    r"|(?<=<@date:[0-9]{4}-[0-9]{2}-[0-9]{2}(T[0-9]{2}:[0-9]{2}[+-][0-9]{2}:[0-9]{2})?)>"
)
BODY_SQL = BODY_SQL_0148 + r"|\{(gray|brown|orange|yellow|green|blue|purple|pink|red)\}|\{/\}"


def _indexes(body_sql: str) -> None:
    op.execute("DROP INDEX IF EXISTS canvases_search_idx")
    op.execute("DROP INDEX IF EXISTS wiki_pages_search_idx")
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
    _indexes(BODY_SQL)


def downgrade() -> None:
    _indexes(BODY_SQL_0148)
