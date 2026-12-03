"""最近開いたページと閲覧の数 (M224, docs/WIKI.md §34.3-6)

Revision ID: 0145
Revises: 0144
Create Date: 2026-12-04

- wiki_page_visits: one row per person and page they opened (GET /wiki/pages/{id}): when last
  (visited_at) and how many times (visits). A visit is written at most once every 10 minutes
  per person and page. GET /wiki/recent lists the person's own rows, only the live pages they
  can read now; the page info counts the people whose last visit is in the last 30 days (never
  who). Kept 90 days; past a person's newest 100 pages, rows older than 30 days go sooner.
- wiki_page_view_days: a page's visits per day (UTC), without anyone's id: 「閲覧 N 回（直近 30
  日）」 in the page info. Kept 90 days.

Downgrade drops both tables.
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0145"
down_revision: str | None = "0144"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE wiki_page_visits (
          user_id    uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
          page_id    uuid NOT NULL REFERENCES wiki_pages(id) ON DELETE CASCADE,
          visited_at timestamptz NOT NULL,
          visits     integer NOT NULL DEFAULT 1,
          CONSTRAINT pk_wiki_page_visits PRIMARY KEY (user_id, page_id)
        )
        """
    )
    op.execute("CREATE INDEX wiki_page_visits_recent_idx ON wiki_page_visits (user_id, visited_at)")
    op.execute("CREATE INDEX wiki_page_visits_page_idx ON wiki_page_visits (page_id, visited_at)")
    op.execute(
        """
        CREATE TABLE wiki_page_view_days (
          page_id uuid NOT NULL REFERENCES wiki_pages(id) ON DELETE CASCADE,
          day     date NOT NULL,
          views   integer NOT NULL,
          CONSTRAINT pk_wiki_page_view_days PRIMARY KEY (page_id, day)
        )
        """
    )
    op.execute("CREATE INDEX wiki_page_view_days_day_idx ON wiki_page_view_days (day)")


def downgrade() -> None:
    op.execute("DROP TABLE wiki_page_view_days")
    op.execute("DROP TABLE wiki_page_visits")
