"""Ballots and votes kept apart, like a list of names at the door and slips in a box.

`ballot`: one per person who may vote, made when the proposal opens; `cast_at`
says whether they voted. `vote`: one choice. In an open vote it points at its
ballot and can be changed (in place, no history). In a secret vote it points at
nothing, has a random id and no time, and is final.

The proposal keeps only its question, window and rules; the result is counted
from ballots and votes, and the decision log holds it as it was signed.
`status`, `ended_at` and `ended_by` become `closed_at` and `cancelled_at`.
Vote types, amounts, the "propose anonymously" flag and the stored outcome go.

Votes from before were promised that nobody sees their choice, so they become
secret votes: a ballot for each member who voted, their current choice kept
without a name, in random order. Earlier, changed choices are deleted. An open
vote also gets a ballot for everyone who may vote now.

Revision ID: 0028_ballots
Revises: 0027_required_share
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0028_ballots"
down_revision = "0027_required_share"
branch_labels = None
depends_on = None

GUARD = """
CREATE OR REPLACE FUNCTION proposal_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF TG_OP = 'DELETE' THEN
    RAISE EXCEPTION 'proposals are never deleted; cancel them';
  END IF;
  IF NEW.id <> OLD.id OR NEW.question <> OLD.question OR NEW.why <> OLD.why
     OR NEW.created_by <> OLD.created_by
     OR NEW.opens_at <> OLD.opens_at OR NEW.closes_at <> OLD.closes_at
     OR NEW.quorum_pct IS DISTINCT FROM OLD.quorum_pct
     OR NEW.required_share IS DISTINCT FROM OLD.required_share
     OR NEW.threshold_pct IS DISTINCT FROM OLD.threshold_pct
     OR NEW.secret <> OLD.secret THEN
    RAISE EXCEPTION 'a proposal''s question and rules are fixed once it is opened';
  END IF;
  IF OLD.closed_at IS NOT NULL THEN
    RAISE EXCEPTION 'proposal % is already closed', OLD.id;
  END IF;
  IF OLD.cancelled_at IS NOT NULL THEN
    RAISE EXCEPTION 'proposal % is already cancelled', OLD.id;
  END IF;
  RETURN NEW;
END $$
"""

BALLOT_GUARD = """
CREATE FUNCTION ballot_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF TG_OP = 'DELETE' THEN
    RAISE EXCEPTION 'ballots are never deleted';
  END IF;
  IF NOT EXISTS (SELECT 1 FROM proposal WHERE id = NEW.proposal_id
                 AND closed_at IS NULL AND cancelled_at IS NULL) THEN
    RAISE EXCEPTION 'proposal % is not open', NEW.proposal_id;
  END IF;
  IF TG_OP = 'INSERT' THEN
    IF NEW.cast_at IS NOT NULL THEN
      RAISE EXCEPTION 'a new ballot has not been cast yet';
    END IF;
    RETURN NEW;
  END IF;
  IF NEW.id <> OLD.id OR NEW.proposal_id <> OLD.proposal_id OR NEW.user_id <> OLD.user_id
     OR OLD.cast_at IS NOT NULL OR NEW.cast_at IS NULL THEN
    RAISE EXCEPTION 'a ballot is only ever marked as cast, once';
  END IF;
  IF NOT EXISTS (SELECT 1 FROM "user" WHERE id = NEW.user_id AND deactivated_at IS NULL) THEN
    RAISE EXCEPTION 'user % is not an active member', NEW.user_id;
  END IF;
  RETURN NEW;
END $$
"""

VOTE_GUARD = """
CREATE OR REPLACE FUNCTION vote_guard() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
  is_secret boolean;
BEGIN
  IF TG_OP = 'DELETE' THEN
    RAISE EXCEPTION 'votes are never deleted';
  END IF;
  SELECT secret INTO is_secret FROM proposal
   WHERE id = NEW.proposal_id AND closed_at IS NULL AND cancelled_at IS NULL;
  IF NOT FOUND THEN
    RAISE EXCEPTION 'proposal % is not open for votes', NEW.proposal_id;
  END IF;
  IF TG_OP = 'INSERT' THEN
    IF is_secret <> (NEW.ballot_id IS NULL) THEN
      RAISE EXCEPTION 'a vote points at its ballot in an open vote, and at nothing in a secret one';
    END IF;
    RETURN NEW;
  END IF;
  IF OLD.ballot_id IS NULL THEN
    RAISE EXCEPTION 'a secret vote is final';
  END IF;
  IF NEW.id <> OLD.id OR NEW.proposal_id <> OLD.proposal_id
     OR NEW.ballot_id IS DISTINCT FROM OLD.ballot_id THEN
    RAISE EXCEPTION 'only the choice of an open vote can change';
  END IF;
  RETURN NEW;
END $$
"""

# Who may vote now: active, holding a current role with the right to vote.
VOTERS = """
SELECT u.id FROM "user" u
 WHERE u.deactivated_at IS NULL AND EXISTS (
   SELECT 1 FROM user_role ur
     JOIN role r ON r.id = ur.role_id AND r.archived_at IS NULL
     JOIN role_permission rp ON rp.role_id = r.id AND rp.permission = 'vote'
    WHERE ur.user_id = u.id AND (ur.expires_at IS NULL OR ur.expires_at > now()))
"""

OLD_PROPOSAL_CHECKS = (
    "ck_proposal_status",
    "ck_proposal_results",
    "ck_proposal_no_amount",
    "ck_proposal_currency",
    "ck_proposal_amount",
    "ck_proposal_ended",
    "ck_proposal_outcome",
    "ck_proposal_outcome_kind",
    "ck_proposal_outcome_option",
    "ck_proposal_cancel_reason",
)
OLD_PROPOSAL_COLUMNS = (
    "vote_type",
    "results",
    "has_amount",
    "amount",
    "currency",
    "anonymous",
    "created_at",
    "status",
    "ended_at",
    "ended_by",
    "outcome",
    "outcome_option_id",
)


def upgrade() -> None:
    op.drop_constraint("fk_proposal_outcome_option", "proposal", type_="foreignkey")
    for check in OLD_PROPOSAL_CHECKS:
        op.drop_constraint(check, "proposal", type_="check")
    op.add_column(
        "proposal",
        sa.Column("secret", sa.Boolean(), nullable=False, server_default=sa.false()),
    )
    op.add_column("proposal", sa.Column("closed_at", sa.DateTime(timezone=True)))
    op.add_column("proposal", sa.Column("cancelled_at", sa.DateTime(timezone=True)))
    op.execute("ALTER TABLE proposal DISABLE TRIGGER proposal_guard")
    # Voting ended at the closing time at the latest, even if the close was recorded later.
    op.execute(
        "UPDATE proposal SET secret = true, "
        "closed_at = CASE WHEN status = 'closed' THEN least(ended_at, closes_at) END, "
        "cancelled_at = CASE WHEN status = 'cancelled' THEN ended_at END"
    )
    op.execute("ALTER TABLE proposal ENABLE TRIGGER proposal_guard")

    op.create_table(
        "ballot",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("proposal_id", sa.Integer(), sa.ForeignKey("proposal.id"), nullable=False),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("user.id"), nullable=False),
        sa.Column("cast_at", sa.DateTime(timezone=True)),
        sa.UniqueConstraint("proposal_id", "user_id", name="uq_ballot_proposal_user"),
        sa.UniqueConstraint("id", "proposal_id", name="uq_ballot_id_proposal"),
    )
    op.create_index("ix_ballot_user_id", "ballot", ["user_id"])
    op.execute(
        "INSERT INTO ballot (proposal_id, user_id, cast_at) "
        "SELECT proposal_id, user_id, min(cast_at) FROM vote "
        "GROUP BY proposal_id, user_id ORDER BY proposal_id, user_id"
    )
    op.execute(
        "INSERT INTO ballot (proposal_id, user_id) "
        f"SELECT p.id, v.id FROM proposal p CROSS JOIN ({VOTERS}) v "
        "WHERE p.closed_at IS NULL AND p.cancelled_at IS NULL "
        "AND NOT EXISTS (SELECT 1 FROM ballot b WHERE b.proposal_id = p.id AND b.user_id = v.id) "
        "ORDER BY p.id, v.id"
    )

    op.rename_table("vote", "vote_before_ballots")
    op.create_table(
        "vote",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            primary_key=True,
            server_default=sa.text("gen_random_uuid()"),
        ),
        sa.Column("proposal_id", sa.Integer(), sa.ForeignKey("proposal.id"), nullable=False),
        sa.Column("option_id", sa.Integer()),
        sa.Column("ballot_id", sa.Integer(), unique=True),
        sa.ForeignKeyConstraint(
            ["proposal_id", "option_id"],
            ["proposal_option.proposal_id", "proposal_option.id"],
            name="fk_vote_option_of_proposal",
        ),
        sa.ForeignKeyConstraint(
            ["ballot_id", "proposal_id"],
            ["ballot.id", "ballot.proposal_id"],
            name="fk_vote_ballot_of_proposal",
        ),
    )
    # The current choices, without names, in an order that says nothing about who.
    op.execute(
        "INSERT INTO vote (proposal_id, option_id) "
        "SELECT proposal_id, option_id FROM vote_before_ballots "
        "WHERE superseded_at IS NULL ORDER BY random()"
    )
    op.drop_table("vote_before_ballots")
    for column in OLD_PROPOSAL_COLUMNS:
        op.drop_column("proposal", column)
    op.create_check_constraint(
        "ck_proposal_closed_or_cancelled",
        "proposal",
        "closed_at IS NULL OR cancelled_at IS NULL",
    )
    op.create_check_constraint(
        "ck_proposal_cancel_reason",
        "proposal",
        "(cancelled_at IS NOT NULL) = (coalesce(length(btrim(cancel_reason)), 0) > 0)",
    )

    op.execute(GUARD)
    op.execute(BALLOT_GUARD)
    op.execute(VOTE_GUARD)
    for table in ("ballot", "vote"):
        op.execute(
            f"CREATE TRIGGER {table}_guard BEFORE INSERT OR UPDATE OR DELETE ON {table} "
            f"FOR EACH ROW EXECUTE FUNCTION {table}_guard()"
        )
        op.execute(
            f"CREATE TRIGGER {table}_no_truncate BEFORE TRUNCATE ON {table} "
            "FOR EACH STATEMENT EXECUTE FUNCTION governance_no_truncate()"
        )


def downgrade() -> None:
    # A secret vote has no name to give back, and the old outcome columns were
    # filled from rules that are gone: only a community without votes goes back.
    op.execute(
        "DO $$ BEGIN IF EXISTS (SELECT 1 FROM proposal) THEN "
        "RAISE EXCEPTION 'votes can''t be turned back into the older tables'; "
        "END IF; END $$"
    )
    op.drop_table("vote")
    op.drop_table("ballot")
    op.execute("DROP FUNCTION ballot_guard()")
    op.drop_constraint("ck_proposal_closed_or_cancelled", "proposal", type_="check")
    op.drop_constraint("ck_proposal_cancel_reason", "proposal", type_="check")
    for column in ("secret", "closed_at", "cancelled_at"):
        op.drop_column("proposal", column)
    op.add_column("proposal", sa.Column("vote_type", sa.String(40), nullable=False))
    op.add_column("proposal", sa.Column("results", sa.String(12), nullable=False))
    op.add_column("proposal", sa.Column("has_amount", sa.Boolean(), nullable=False))
    op.add_column("proposal", sa.Column("amount", sa.Numeric(12, 2)))
    op.add_column("proposal", sa.Column("currency", sa.String(3)))
    op.add_column(
        "proposal",
        sa.Column("anonymous", sa.Boolean(), nullable=False, server_default=sa.false()),
    )
    op.add_column(
        "proposal", sa.Column("created_at", sa.DateTime(timezone=True), nullable=False)
    )
    op.add_column("proposal", sa.Column("status", sa.String(10), nullable=False))
    op.add_column("proposal", sa.Column("ended_at", sa.DateTime(timezone=True)))
    op.add_column("proposal", sa.Column("ended_by", sa.Integer(), sa.ForeignKey("user.id")))
    op.add_column("proposal", sa.Column("outcome", sa.String(20)))
    op.add_column("proposal", sa.Column("outcome_option_id", sa.Integer()))
    op.create_index("ix_proposal_status", "proposal", ["status"])
    for name, check in OLD_CHECK_RULES:
        op.create_check_constraint(name, "proposal", check)
    op.create_foreign_key(
        "fk_proposal_outcome_option",
        "proposal",
        "proposal_option",
        ["id", "outcome_option_id"],
        ["proposal_id", "id"],
    )
    op.create_table(
        "vote",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("proposal_id", sa.Integer(), sa.ForeignKey("proposal.id"), nullable=False),
        sa.Column("option_id", sa.Integer()),
        sa.Column(
            "user_id",
            sa.Integer(),
            sa.ForeignKey("user.id", name="vote_member_id_fkey"),
            nullable=False,
        ),
        sa.Column("channel", sa.String(10), nullable=False),
        sa.Column("cast_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("superseded_at", sa.DateTime(timezone=True)),
        sa.CheckConstraint("channel IN ('web', 'matrix')", name="ck_vote_channel"),
        sa.CheckConstraint(
            "superseded_at IS NULL OR superseded_at >= cast_at", name="ck_vote_superseded"
        ),
        sa.ForeignKeyConstraint(
            ["proposal_id", "option_id"],
            ["proposal_option.proposal_id", "proposal_option.id"],
            name="fk_vote_option_of_proposal",
        ),
    )
    op.create_index("ix_vote_member_id", "vote", ["user_id"])
    op.create_index(
        "uq_vote_current",
        "vote",
        ["proposal_id", "user_id"],
        unique=True,
        postgresql_where=sa.text("superseded_at IS NULL"),
    )
    op.execute(OLD_GUARD)
    op.execute(OLD_VOTE_GUARD)
    op.execute(
        "CREATE TRIGGER vote_guard BEFORE INSERT OR UPDATE OR DELETE ON vote "
        "FOR EACH ROW EXECUTE FUNCTION vote_guard()"
    )
    op.execute(
        "CREATE TRIGGER vote_no_truncate BEFORE TRUNCATE ON vote "
        "FOR EACH STATEMENT EXECUTE FUNCTION governance_no_truncate()"
    )


OLD_CHECK_RULES = (
    ("ck_proposal_status", "status IN ('open', 'closed', 'cancelled')"),
    ("ck_proposal_results", "results IN ('live', 'after_close')"),
    ("ck_proposal_no_amount", "has_amount OR (amount IS NULL AND currency IS NULL)"),
    ("ck_proposal_currency", "NOT has_amount OR coalesce(currency ~ '^[A-Z]{3}$', false)"),
    ("ck_proposal_amount", "amount IS NULL OR amount >= 0"),
    ("ck_proposal_ended", "(status = 'open') = (ended_at IS NULL)"),
    ("ck_proposal_outcome", "(status = 'closed') = (outcome IS NOT NULL)"),
    (
        "ck_proposal_outcome_kind",
        "outcome IS NULL OR outcome IN "
        "('decided', 'no_votes', 'no_quorum', 'tie', 'below_threshold')",
    ),
    (
        "ck_proposal_outcome_option",
        "coalesce(outcome = 'decided', false) = (outcome_option_id IS NOT NULL)",
    ),
    (
        "ck_proposal_cancel_reason",
        "(status = 'cancelled') = (coalesce(length(btrim(cancel_reason)), 0) > 0)",
    ),
)

OLD_GUARD = """
CREATE OR REPLACE FUNCTION proposal_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF TG_OP = 'DELETE' THEN
    RAISE EXCEPTION 'proposals are never deleted; cancel them';
  END IF;
  IF NEW.id <> OLD.id OR NEW.question <> OLD.question OR NEW.why <> OLD.why
     OR NEW.vote_type <> OLD.vote_type OR NEW.results <> OLD.results
     OR NEW.has_amount <> OLD.has_amount OR NEW.amount IS DISTINCT FROM OLD.amount
     OR NEW.currency IS DISTINCT FROM OLD.currency
     OR NEW.created_by <> OLD.created_by OR NEW.created_at <> OLD.created_at
     OR NEW.opens_at <> OLD.opens_at OR NEW.closes_at <> OLD.closes_at
     OR NEW.quorum_pct IS DISTINCT FROM OLD.quorum_pct
     OR NEW.anonymous <> OLD.anonymous
     OR NEW.required_share IS DISTINCT FROM OLD.required_share
     OR NEW.threshold_pct IS DISTINCT FROM OLD.threshold_pct THEN
    RAISE EXCEPTION 'a proposal''s question and rules are fixed once it is opened';
  END IF;
  IF OLD.status <> 'open' THEN
    RAISE EXCEPTION 'proposal % is already %', OLD.id, OLD.status;
  END IF;
  RETURN NEW;
END $$
"""

OLD_VOTE_GUARD = """
CREATE OR REPLACE FUNCTION vote_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF TG_OP = 'DELETE' THEN
    RAISE EXCEPTION 'votes are never deleted; a changed vote supersedes the old one';
  END IF;
  IF TG_OP = 'INSERT' THEN
    IF NOT EXISTS (SELECT 1 FROM proposal WHERE id = NEW.proposal_id AND status = 'open') THEN
      RAISE EXCEPTION 'proposal % is not open for votes', NEW.proposal_id;
    END IF;
    IF NOT EXISTS (SELECT 1 FROM "user" WHERE id = NEW.user_id AND deactivated_at IS NULL) THEN
      RAISE EXCEPTION 'member % is not an active member', NEW.user_id;
    END IF;
    RETURN NEW;
  END IF;
  IF OLD.superseded_at IS NOT NULL THEN
    RAISE EXCEPTION 'vote % is superseded and can no longer change', OLD.id;
  END IF;
  IF NEW.id <> OLD.id OR NEW.proposal_id <> OLD.proposal_id
     OR NEW.option_id IS DISTINCT FROM OLD.option_id OR NEW.user_id <> OLD.user_id
     OR NEW.channel <> OLD.channel OR NEW.cast_at <> OLD.cast_at THEN
    RAISE EXCEPTION 'a vote is never rewritten; cast a new one';
  END IF;
  RETURN NEW;
END $$
"""
