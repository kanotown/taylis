"""ページのコメント (M226, docs/WIKI.md §34.3-8, §34.11)

Revision ID: 0146
Revises: 0145
Create Date: 2026-12-04

- wiki_comments: the comments of a page, by thread. A thread's first comment (id = thread_id)
  holds what the thread is about: `anchor` (jsonb, NULL for a comment on the whole page:
  {line_start, line_end, quote, prefix, suffix, state ok | orphaned, by text | lines, rev_id}),
  kept outside the body, which never changes because of a comment; the server moves it in the
  transaction of every new head (app/core/doctext/anchors.py) and `resolved_at` / `resolved_by`.
  `client_id` makes a retried POST answer the comment made before (per author).
- wiki_comment_reads: how far one person has read a page's comments (the unread dot), the same
  on every device.
- wiki_notices.thread_id / comment_id and the kind `comment`: the activity item page_comment (one
  per page while unread, like a mention), the thread it opens and the comment its excerpt is of
  (emptied when that comment is deleted).

Downgrade drops the tables, the columns and the kind.
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0146"
down_revision: str | None = "0144"  # TEMP: 0145 in the final commit
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE wiki_comments (
          id          uuid PRIMARY KEY,
          page_id     uuid NOT NULL REFERENCES wiki_pages(id) ON DELETE CASCADE,
          thread_id   uuid NOT NULL,
          author_id   uuid NOT NULL REFERENCES users(id),
          body        text NOT NULL,
          anchor      jsonb,
          resolved_at timestamptz,
          resolved_by uuid REFERENCES users(id) ON DELETE SET NULL,
          client_id   uuid NOT NULL,
          created_at  timestamptz NOT NULL DEFAULT now(),
          edited_at   timestamptz,
          deleted_at  timestamptz,
          CONSTRAINT uq_wiki_comments_client UNIQUE (author_id, client_id),
          CONSTRAINT ck_wiki_comments_body_length CHECK (char_length(body) <= 4000),
          CONSTRAINT ck_wiki_comments_thread_only CHECK (
            id = thread_id OR (anchor IS NULL AND resolved_at IS NULL AND resolved_by IS NULL)
          )
        )
        """
    )
    op.execute(
        "CREATE INDEX wiki_comments_thread_idx ON wiki_comments (page_id, thread_id, created_at)"
    )
    # The open threads of a page: what a new head moves (at most 200 per page).
    op.execute(
        "CREATE INDEX wiki_comments_open_idx ON wiki_comments (page_id) "
        "WHERE id = thread_id AND resolved_at IS NULL"
    )
    op.execute("CREATE INDEX wiki_comments_author_idx ON wiki_comments (author_id)")
    op.execute(
        """
        CREATE TABLE wiki_comment_reads (
          user_id uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
          page_id uuid NOT NULL REFERENCES wiki_pages(id) ON DELETE CASCADE,
          read_at timestamptz NOT NULL,
          CONSTRAINT pk_wiki_comment_reads PRIMARY KEY (user_id, page_id)
        )
        """
    )
    op.execute("CREATE INDEX wiki_comment_reads_page_idx ON wiki_comment_reads (page_id)")
    op.execute("ALTER TABLE wiki_notices ADD COLUMN thread_id uuid, ADD COLUMN comment_id uuid")
    op.execute(
        "CREATE INDEX wiki_notices_comment_idx ON wiki_notices (comment_id) "
        "WHERE comment_id IS NOT NULL"
    )
    op.execute("ALTER TABLE wiki_notices DROP CONSTRAINT ck_wiki_notices_kind_values")
    op.execute(
        "ALTER TABLE wiki_notices ADD CONSTRAINT ck_wiki_notices_kind_values "
        "CHECK (kind IN ('mention', 'shared', 'comment'))"
    )


def downgrade() -> None:
    op.execute("DELETE FROM wiki_notices WHERE kind = 'comment'")
    op.execute("ALTER TABLE wiki_notices DROP CONSTRAINT ck_wiki_notices_kind_values")
    op.execute(
        "ALTER TABLE wiki_notices ADD CONSTRAINT ck_wiki_notices_kind_values "
        "CHECK (kind IN ('mention', 'shared'))"
    )
    op.execute("DROP INDEX wiki_notices_comment_idx")
    op.execute("ALTER TABLE wiki_notices DROP COLUMN comment_id, DROP COLUMN thread_id")
    op.execute("DROP TABLE wiki_comment_reads")
    op.execute("DROP TABLE wiki_comments")
