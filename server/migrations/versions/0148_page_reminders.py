"""日付のメンションとページのリマインダー (M233, docs/WIKI.md §34.3-14, §34.24)

Revision ID: 0148
Revises: 0147
Create Date: 2026-12-04

- reminders: a reminder is about a message (as before: `message_id` and `channel_id`) or about a
  date mention on a Docs page (`page_id`, `mention`: the value of `<@date:…>`, e.g.
  `2026-12-04` or `2026-12-04T15:00+09:00`, and `mention_state`: ok while the page's head holds
  it, orphaned when it went; the reminder still fires). Exactly one of the two (a CHECK). The
  reminder is never written into the body (Markdown cannot say who set it); the server moves it
  with its mention when a new head changes the date (reminders/page_anchors.py). A page deleted
  for good takes its reminders with it (CASCADE).
- canvases_search_idx and wiki_pages_search_idx: the body expression also leaves out a date
  mention's `<@date:`, its offset and its `>` (the date and the time stay, so "2026-12-04" finds
  the page and "date" does not). The expression must stay equal to
  app/core/doctext/blocks.py BODY_SQL (search/repository.py; else the queries do not use the
  indexes). 0143's pattern is the downgrade's.

Downgrade drops the page reminders (rows with `page_id`), the columns and the constraint, and
rebuilds the indexes with 0143's expression.
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0148"
down_revision: str | None = "0147"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# app/core/doctext/markers.py MARKER_SQL and blocks.py BODY_SQL (written out: a migration does
# not import the app). 0143's pattern is the downgrade's.
MARKER_SQL = " ?<!--task:[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}-->"
BODY_SQL_0143 = MARKER_SQL + (
    r"|^:::[ \t]*(callout|toggle)(?=[ \t]|$)|^:::[ \t]*$"
    r"|(?<=^:::[ \t]*callout[^\n]*)[ \t]+tone=[a-z]+(?=[ \t]*$)"
    r"|(?<=^:::[ \t]*toggle)[ \t]+#{1,3}(?=[ \t])"
    r"|^\[\[toc\]\][ \t]*$"
    r"|(?<=\(attachment:[0-9a-fA-F-]{36})#[^)\s]*(?=\))"
)
BODY_SQL = BODY_SQL_0143 + (
    r"|<@date:(?=[0-9]{4}-[0-9]{2}-[0-9]{2}(T[0-9]{2}:[0-9]{2}[+-][0-9]{2}:[0-9]{2})?>)"
    r"|(?<=<@date:[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2})[+-][0-9]{2}:[0-9]{2}(?=>)"
    r"|(?<=<@date:[0-9]{4}-[0-9]{2}-[0-9]{2}(T[0-9]{2}:[0-9]{2}[+-][0-9]{2}:[0-9]{2})?)>"
)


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
    op.execute("ALTER TABLE reminders ALTER COLUMN message_id DROP NOT NULL")
    op.execute("ALTER TABLE reminders ALTER COLUMN channel_id DROP NOT NULL")
    op.execute(
        "ALTER TABLE reminders ADD COLUMN page_id uuid REFERENCES wiki_pages(id) ON DELETE CASCADE"
    )
    op.execute("ALTER TABLE reminders ADD COLUMN mention varchar(32)")
    op.execute("ALTER TABLE reminders ADD COLUMN mention_state varchar(16)")
    op.execute(
        """
        ALTER TABLE reminders ADD CONSTRAINT ck_reminders_target CHECK (
          (page_id IS NULL AND message_id IS NOT NULL AND channel_id IS NOT NULL
             AND mention IS NULL AND mention_state IS NULL)
          OR (page_id IS NOT NULL AND message_id IS NULL AND channel_id IS NULL
             AND mention IS NOT NULL AND mention_state IN ('ok', 'orphaned'))
        )
        """
    )
    op.execute(
        "CREATE INDEX reminders_page_idx ON reminders (page_id, status) WHERE page_id IS NOT NULL"
    )
    _indexes(BODY_SQL)


def downgrade() -> None:
    _indexes(BODY_SQL_0143)
    op.execute("DROP INDEX IF EXISTS reminders_page_idx")
    op.execute("DELETE FROM reminders WHERE page_id IS NOT NULL")
    op.execute("ALTER TABLE reminders DROP CONSTRAINT IF EXISTS ck_reminders_target")
    op.execute("ALTER TABLE reminders DROP COLUMN mention_state")
    op.execute("ALTER TABLE reminders DROP COLUMN mention")
    op.execute("ALTER TABLE reminders DROP COLUMN page_id")
    op.execute("ALTER TABLE reminders ALTER COLUMN channel_id SET NOT NULL")
    op.execute("ALTER TABLE reminders ALTER COLUMN message_id SET NOT NULL")
