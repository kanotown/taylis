"""ページのフォローと「更新」 (M228, docs/WIKI.md §34.3-9, §34.19)

Revision ID: 0147
Revises: 0146
Create Date: 2026-12-04

- wiki_follows: the pages one person follows. `reason` auto (they made the page or commented on
  it, U8; never for an edit only) | manual (「フォロー」 in ⋯). Unfollowing deletes the row. A
  follower who can no longer read the page keeps the row and gets nothing while so.
  Backfilled: the makers of the pages made in Taylis (a version of kind `create`, not an import)
  and those who commented, among the active people who are not bots.
- wiki_notices kind `update` (the activity item page_update, no push): someone else saved a page I
  follow. One per page while unread and on the same day (the follower's zone): `actor_ids` (who
  edited, the newest first), `lines_added` / `lines_removed` (summed over the saves),
  `from_rev_id` (the head before the first of them: the diff's left side) and `rev_id` (the
  newest).

Downgrade drops the table, the columns and the kind (and the update items).
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0147"
down_revision: str | None = "0146"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE wiki_follows (
          user_id    uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
          page_id    uuid NOT NULL REFERENCES wiki_pages(id) ON DELETE CASCADE,
          reason     varchar(8) NOT NULL,
          created_at timestamptz NOT NULL DEFAULT now(),
          CONSTRAINT pk_wiki_follows PRIMARY KEY (user_id, page_id),
          CONSTRAINT ck_wiki_follows_reason CHECK (reason IN ('auto', 'manual'))
        )
        """
    )
    op.execute("CREATE INDEX wiki_follows_page_idx ON wiki_follows (page_id)")
    op.execute(
        """
        INSERT INTO wiki_follows (user_id, page_id, reason, created_at)
        SELECT p.created_by, p.id, 'auto', p.created_at
        FROM wiki_pages p JOIN users u ON u.id = p.created_by
        WHERE u.deactivated_at IS NULL AND u.role <> 'bot'
          AND EXISTS (
            SELECT 1 FROM wiki_page_revisions r WHERE r.page_id = p.id AND r.kind = 'create')
        ON CONFLICT DO NOTHING
        """
    )
    op.execute(
        """
        INSERT INTO wiki_follows (user_id, page_id, reason, created_at)
        SELECT c.author_id, c.page_id, 'auto', min(c.created_at)
        FROM wiki_comments c JOIN users u ON u.id = c.author_id
        WHERE c.deleted_at IS NULL AND u.deactivated_at IS NULL AND u.role <> 'bot'
        GROUP BY c.author_id, c.page_id
        ON CONFLICT DO NOTHING
        """
    )
    op.execute(
        "ALTER TABLE wiki_notices ADD COLUMN actor_ids uuid[], ADD COLUMN lines_added integer, "
        "ADD COLUMN lines_removed integer, ADD COLUMN from_rev_id uuid"
    )
    # The follower's unread update item of a page (the save looks for it), and the purge.
    op.execute(
        "CREATE INDEX wiki_notices_update_idx ON wiki_notices (page_id, user_id, at DESC) "
        "WHERE kind = 'update'"
    )
    op.execute("ALTER TABLE wiki_notices DROP CONSTRAINT ck_wiki_notices_kind_values")
    op.execute(
        "ALTER TABLE wiki_notices ADD CONSTRAINT ck_wiki_notices_kind_values "
        "CHECK (kind IN ('mention', 'shared', 'comment', 'update'))"
    )


def downgrade() -> None:
    op.execute("DELETE FROM wiki_notices WHERE kind = 'update'")
    op.execute("ALTER TABLE wiki_notices DROP CONSTRAINT ck_wiki_notices_kind_values")
    op.execute(
        "ALTER TABLE wiki_notices ADD CONSTRAINT ck_wiki_notices_kind_values "
        "CHECK (kind IN ('mention', 'shared', 'comment'))"
    )
    op.execute("DROP INDEX wiki_notices_update_idx")
    op.execute(
        "ALTER TABLE wiki_notices DROP COLUMN from_rev_id, DROP COLUMN lines_removed, "
        "DROP COLUMN lines_added, DROP COLUMN actor_ids"
    )
    op.execute("DROP TABLE wiki_follows")
