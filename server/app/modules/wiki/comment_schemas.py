"""API shapes of page comments (M226, docs/WIKI.md §34.11, SYNC_PROTOCOL.md §17)."""

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field, field_validator

MAX_COMMENT_LENGTH = 4000
CommentState = Literal["ok", "orphaned"]


class CommentAnchorIn(BaseModel):
    """What a new thread is about: lines of the body as the client shows it (0-based, inclusive,
    split at every line break) and the words selected as a reader sees them (mentions as @names;
    white space is squashed and the first 500 characters kept). `prefix` / `suffix`: up to 64
    characters just before / after them in the same block (they tell apart a quote written twice).
    `rev_id`: the version the lines are of (the page's `head_rev_id` the client shows); an older
    one is moved to the current head, a missing one means the head."""

    line_start: int = Field(ge=0, le=100_000)
    line_end: int = Field(ge=0, le=100_000)
    quote: str = Field(max_length=2000)
    prefix: str = Field(default="", max_length=500)
    suffix: str = Field(default="", max_length=500)
    rev_id: UUID | None = None


class CommentAnchorOut(BaseModel):
    """Where a thread points (kept outside the body; the server moves it on every new head).
    `state` ok: the lines hold the quote (or what replaced them, for a quote the server could
    not read); orphaned: the words are gone (the thread stays; show the quote as 「元の文は変わり
    ました」, no mark in the text). `rev_id`: the version the lines are of: the head for an open
    thread, the head when it was resolved for a resolved one."""

    line_start: int
    line_end: int
    quote: str
    prefix: str
    suffix: str
    state: CommentState
    rev_id: UUID


class CommentCreate(BaseModel):
    """A new thread (no `thread_id`: `anchor` for a range, none for the whole page) or a reply
    (`thread_id`, no anchor). `client_id`: a retry with the same one answers the comment made
    before (200)."""

    thread_id: UUID | None = None
    body: str = Field(min_length=1, max_length=MAX_COMMENT_LENGTH)
    anchor: CommentAnchorIn | None = None
    client_id: UUID

    @field_validator("body")
    @classmethod
    def _not_blank(cls, value: str) -> str:
        value = value.replace("\r\n", "\n").replace("\r", "\n").strip()
        if not value:
            raise ValueError("A comment needs some text")
        return value


class CommentUpdate(BaseModel):
    body: str = Field(min_length=1, max_length=MAX_COMMENT_LENGTH)

    @field_validator("body")
    @classmethod
    def _not_blank(cls, value: str) -> str:
        value = value.replace("\r\n", "\n").replace("\r", "\n").strip()
        if not value:
            raise ValueError("A comment needs some text")
        return value


class CommentOut(BaseModel):
    id: UUID
    thread_id: UUID
    author_id: UUID
    # Written as a message is (DATA_MODEL.md 「本文の形式」: mentions `<@id>`, light Markdown);
    # "" once deleted.
    body: str
    created_at: datetime
    edited_at: datetime | None
    # Deleted while its thread still has live comments (「このコメントは削除されました」).
    deleted: bool


class CommentThreadOut(BaseModel):
    # The thread's id: its first comment's.
    id: UUID
    page_id: UUID
    # null: a comment on the whole page.
    anchor: CommentAnchorOut | None
    resolved_at: datetime | None
    resolved_by: UUID | None
    created_at: datetime
    # The newest comment's time.
    last_at: datetime
    # Live comments by others after my read position (GET …/comments `read_at`).
    unread_count: int
    # Oldest first; deleted ones stay in place while the thread has live ones.
    comments: list[CommentOut]


class CommentsOut(BaseModel):
    page_id: UUID
    # The version the open threads' lines are of (the page's head).
    head_rev_id: UUID
    # Open threads (ranges by their first line, then the whole page's, oldest first), then the
    # resolved ones (the latest 100, latest first), as `resolved` asked.
    threads: list[CommentThreadOut]
    open_count: int
    resolved_count: int
    # How far I have read this page's comments (PUT …/comments/read); null: never.
    read_at: datetime | None
    # Live comments by others after `read_at`, in every thread (the unread dot).
    unread_count: int


class CommentsReadIn(BaseModel):
    # The newest comment read (never moves back; never past now).
    read_at: datetime


class CommentsReadOut(BaseModel):
    read_at: datetime


class WikiCommentsChangedData(BaseModel):
    """wiki.comments.changed (who can read the page when it is sent): a comment was written,
    edited, deleted, resolved or reopened (`thread_id`), or a new head moved the threads' lines
    (`thread_id` null). Read GET /wiki/pages/{id}/comments again when showing them."""

    page_id: UUID
    thread_id: UUID | None
    open_count: int


class WikiCommentedData(BaseModel):
    """wiki.commented (to one person who can read the page when it is sent): a comment mentions
    them (`reason` mention), answers a thread they wrote in (thread) or (M228) is a new comment on
    a page they follow (follow). The activity item page_comment and a push come with it."""

    page_id: UUID
    thread_id: UUID
    comment_id: UUID
    title: str
    by_user_id: UUID
    reason: Literal["mention", "thread", "follow"]
