"""M214: personal Google accounts, Sign in with Apple and sign-in methods (docs/SIGN_IN.md §4)

Revision ID: 0144
Revises: 0143
Create Date: 2026-12-03

- user_identities: `kind` (organization | personal; every existing row is an organisation's
  Google account), `hosted_domain` (Google's `hd`, filled from the address's domain for the
  existing rows), `is_private_email` (Apple's hidden address) and `linked_via` (sso | invite |
  recovery | settings).
- sso_requests: `provider` (google | apple), `purpose` (login | claim), `apple_shown` (the iOS app
  that started shows the Apple button, App Store guideline 4.8) and a nullable `code_verifier`
  (Apple has no PKCE with us; its `state` is the request id).
- sso_tickets: a claim ticket proves an external account without naming a person, so `user_id`
  becomes nullable and the ticket carries the account (`subject`, `email`, `kind`, …); a CHECK
  keeps a login ticket bound to a person and a claim ticket to an account.
- invites.target_user_id: an administrator's recovery link for one account (NULL = a join link).
- sessions: `auth_method` (password | google | apple | device; NULL = opened before 0144) and
  `reauth_at` (when the person last proved who they are; the 10-minute window of §5.7).

Downgrade: claim tickets and Apple requests go (an older server could not read them), and
unused recovery links are revoked first (without `target_user_id` they would read as join links
that make new accounts).

Review v0.1.105-main (P2): the downgrade keeps each link's `kind`, `hosted_domain`,
`is_private_email` and `linked_via` in `user_identities_0144_kept` (the older server never reads
it), and the upgrade puts them back on the rows still there before dropping it. Before, a
downgrade and an upgrade again classified every row as an organisation's Google account: a
personal Google account invited to the server came back as `organization` with its address's
domain as `hosted_domain`, so it was judged by the domains allowed for the organisation, and an
Apple link lost its hidden-address flag. Rows the older server made meanwhile are classified as
the first upgrade did (it links organisation accounts only).
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0144"
down_revision: str | None = "0143"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# What a downgrade keeps of the links' attributes for the next upgrade (review v0.1.105-main).
KEPT = "user_identities_0144_kept"


def upgrade() -> None:
    op.add_column(
        "user_identities",
        sa.Column("kind", sa.String(16), nullable=False, server_default="organization"),
    )
    op.add_column("user_identities", sa.Column("hosted_domain", postgresql.CITEXT(), nullable=True))
    op.add_column(
        "user_identities",
        sa.Column("is_private_email", sa.Boolean(), nullable=False, server_default=sa.false()),
    )
    op.add_column(
        "user_identities",
        sa.Column("linked_via", sa.String(16), nullable=False, server_default="sso"),
    )
    # M48 linked only accounts whose `hd` was an allowed domain equal to the address's domain.
    op.execute(
        "UPDATE user_identities SET hosted_domain = lower(split_part(email::text, '@', 2)) "
        "WHERE email IS NOT NULL AND position('@' in email::text) > 0"
    )
    # Back from a downgrade of this revision: the links it kept are what they were.
    if op.get_bind().execute(sa.text(f"SELECT to_regclass('{KEPT}')")).scalar() is not None:
        op.execute(
            "UPDATE user_identities u SET kind = k.kind, hosted_domain = k.hosted_domain, "
            "is_private_email = k.is_private_email, linked_via = k.linked_via "
            f"FROM {KEPT} k WHERE k.identity_id = u.id"
        )
        op.execute(f"DROP TABLE {KEPT}")

    op.add_column(
        "sso_requests",
        sa.Column("provider", sa.String(16), nullable=False, server_default="google"),
    )
    op.add_column(
        "sso_requests",
        sa.Column("purpose", sa.String(16), nullable=False, server_default="login"),
    )
    op.add_column(
        "sso_requests",
        sa.Column("apple_shown", sa.Boolean(), nullable=False, server_default=sa.false()),
    )
    op.alter_column("sso_requests", "code_verifier", existing_type=sa.Text(), nullable=True)

    op.alter_column(
        "sso_tickets", "user_id", existing_type=postgresql.UUID(as_uuid=True), nullable=True
    )
    op.add_column(
        "sso_tickets",
        sa.Column("provider", sa.String(16), nullable=False, server_default="google"),
    )
    op.add_column(
        "sso_tickets",
        sa.Column("purpose", sa.String(16), nullable=False, server_default="login"),
    )
    op.add_column("sso_tickets", sa.Column("subject", sa.String(255), nullable=True))
    op.add_column("sso_tickets", sa.Column("email", postgresql.CITEXT(), nullable=True))
    op.add_column("sso_tickets", sa.Column("kind", sa.String(16), nullable=True))
    op.add_column("sso_tickets", sa.Column("hosted_domain", postgresql.CITEXT(), nullable=True))
    op.add_column("sso_tickets", sa.Column("is_private_email", sa.Boolean(), nullable=True))
    op.add_column("sso_tickets", sa.Column("name", sa.String(80), nullable=True))
    op.create_check_constraint(
        "purpose",
        "sso_tickets",
        "(purpose = 'login' AND user_id IS NOT NULL) "
        "OR (purpose = 'claim' AND subject IS NOT NULL)",
    )

    op.add_column(
        "invites",
        sa.Column(
            "target_user_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=True,
        ),
    )
    op.create_index(
        "invites_target_user_idx",
        "invites",
        ["target_user_id"],
        postgresql_where=sa.text("target_user_id IS NOT NULL"),
    )

    op.add_column("sessions", sa.Column("auth_method", sa.String(16), nullable=True))
    op.add_column("sessions", sa.Column("reauth_at", sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    op.drop_column("sessions", "reauth_at")
    op.drop_column("sessions", "auth_method")

    # Without target_user_id a recovery link would read as a join link (a new account).
    op.execute(
        "UPDATE invites SET revoked_at = now() "
        "WHERE target_user_id IS NOT NULL AND revoked_at IS NULL"
    )
    op.drop_index("invites_target_user_idx", table_name="invites")
    op.drop_column("invites", "target_user_id")  # its foreign key goes with it

    op.execute("DELETE FROM sso_tickets WHERE purpose <> 'login' OR user_id IS NULL")
    op.drop_constraint("purpose", "sso_tickets", type_="check")
    for column in (
        "name",
        "is_private_email",
        "hosted_domain",
        "kind",
        "email",
        "subject",
        "purpose",
        "provider",
    ):
        op.drop_column("sso_tickets", column)
    op.alter_column(
        "sso_tickets", "user_id", existing_type=postgresql.UUID(as_uuid=True), nullable=False
    )

    op.execute("DELETE FROM sso_requests WHERE code_verifier IS NULL")
    op.alter_column("sso_requests", "code_verifier", existing_type=sa.Text(), nullable=False)
    op.drop_column("sso_requests", "apple_shown")
    op.drop_column("sso_requests", "purpose")
    op.drop_column("sso_requests", "provider")

    # Kept for the next upgrade: the older schema cannot say a link is a personal account.
    op.execute(f"DROP TABLE IF EXISTS {KEPT}")
    op.execute(
        f"CREATE TABLE {KEPT} (identity_id uuid PRIMARY KEY, kind varchar(16) NOT NULL, "
        "hosted_domain citext, is_private_email boolean NOT NULL, linked_via varchar(16) NOT NULL)"
    )
    op.execute(
        f"INSERT INTO {KEPT} (identity_id, kind, hosted_domain, is_private_email, linked_via) "
        "SELECT id, kind, hosted_domain, is_private_email, linked_via FROM user_identities"
    )
    op.drop_column("user_identities", "linked_via")
    op.drop_column("user_identities", "is_private_email")
    op.drop_column("user_identities", "hosted_domain")
    op.drop_column("user_identities", "kind")
