"""ページの体裁・ロック・お気に入り (M157, docs/WIKI.md §33)

Revision ID: 0142
Revises: 0141
Create Date: 2026-12-03

- wiki_pages.cover_attachment_id / cover_offset: the page's cover image (an image attached to the
  page, attachments.page_id) and where it is cut (0 = its top, 100 = its bottom, 50 the middle).
- wiki_pages.full_width / small_text / font: the page's look for everyone (Notion's 全幅・小さな
  文字・フォント: default | serif | mono).
- wiki_pages.locked / locked_by / locked_at: a locked page (and a locked database's schema and
  views) is not changed until someone with full access unlocks it (409 wiki_page_locked).
- wiki_favorites: one person's starred pages in their order (a fractional key like the tree's).
  Only the live pages they can read are listed (GET /wiki/favorites filters).

Downgrade drops the table and the columns.
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0142"
down_revision: str | None = "0141"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        "ALTER TABLE wiki_pages "
        "ADD COLUMN cover_attachment_id uuid REFERENCES attachments(id) ON DELETE SET NULL, "
        "ADD COLUMN cover_offset smallint NOT NULL DEFAULT 50, "
        "ADD COLUMN full_width boolean NOT NULL DEFAULT false, "
        "ADD COLUMN small_text boolean NOT NULL DEFAULT false, "
        "ADD COLUMN font varchar(8) NOT NULL DEFAULT 'default', "
        "ADD COLUMN locked boolean NOT NULL DEFAULT false, "
        "ADD COLUMN locked_by uuid REFERENCES users(id) ON DELETE SET NULL, "
        "ADD COLUMN locked_at timestamptz, "
        "ADD CONSTRAINT ck_wiki_pages_cover_offset CHECK (cover_offset BETWEEN 0 AND 100), "
        "ADD CONSTRAINT ck_wiki_pages_font CHECK (font IN ('default', 'serif', 'mono'))"
    )
    op.execute(
        "CREATE INDEX wiki_pages_cover_idx ON wiki_pages (cover_attachment_id) "
        "WHERE cover_attachment_id IS NOT NULL"
    )
    op.execute(
        """
        CREATE TABLE wiki_favorites (
          user_id    uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
          page_id    uuid NOT NULL REFERENCES wiki_pages(id) ON DELETE CASCADE,
          position   text COLLATE "C" NOT NULL,
          created_at timestamptz NOT NULL DEFAULT now(),
          CONSTRAINT pk_wiki_favorites PRIMARY KEY (user_id, page_id)
        )
        """
    )
    op.execute("CREATE INDEX wiki_favorites_order_idx ON wiki_favorites (user_id, position)")
    op.execute("CREATE INDEX wiki_favorites_page_idx ON wiki_favorites (page_id)")


def downgrade() -> None:
    op.execute("DROP TABLE wiki_favorites")
    op.execute("DROP INDEX wiki_pages_cover_idx")
    op.execute(
        "ALTER TABLE wiki_pages "
        "DROP CONSTRAINT ck_wiki_pages_font, "
        "DROP CONSTRAINT ck_wiki_pages_cover_offset, "
        "DROP COLUMN locked_at, DROP COLUMN locked_by, DROP COLUMN locked, "
        "DROP COLUMN font, DROP COLUMN small_text, DROP COLUMN full_width, "
        "DROP COLUMN cover_offset, DROP COLUMN cover_attachment_id"
    )
