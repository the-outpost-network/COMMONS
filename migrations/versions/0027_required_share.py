"""The proposer chooses one of four required shares instead of typing a number.

`proposal.required_share` holds the rule. Votes opened before keep their
`threshold_pct` and are still decided and recounted by it; every proposal has
exactly one of the two. The guard keeps both fixed once a vote is open.

Revision ID: 0027_required_share
Revises: 0026_chat_messages
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0027_required_share"
down_revision = "0026_chat_messages"
branch_labels = None
depends_on = None

GUARD = """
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
     OR NEW.threshold_pct <> OLD.threshold_pct THEN
    RAISE EXCEPTION 'a proposal''s question and rules are fixed once it is opened';
  END IF;
  IF OLD.status <> 'open' THEN
    RAISE EXCEPTION 'proposal % is already %', OLD.id, OLD.status;
  END IF;
  RETURN NEW;
END $$
"""


def upgrade() -> None:
    op.add_column("proposal", sa.Column("required_share", sa.String(20), nullable=True))
    op.alter_column("proposal", "threshold_pct", nullable=True)
    op.create_check_constraint(
        "ck_proposal_required_share",
        "proposal",
        "required_share IN ('more_than_half', 'two_thirds', 'three_quarters', 'unanimous')",
    )
    op.create_check_constraint(
        "ck_proposal_one_required_share",
        "proposal",
        "(required_share IS NULL) <> (threshold_pct IS NULL)",
    )
    op.execute(GUARD)


def downgrade() -> None:
    # A rule like "at least two thirds" has no exact "more than" number.
    op.execute(
        "DO $$ BEGIN IF EXISTS (SELECT 1 FROM proposal WHERE required_share IS NOT NULL) THEN "
        "RAISE EXCEPTION 'votes with a required share can''t be turned back into a number'; "
        "END IF; END $$"
    )
    op.execute(OLD_GUARD)
    op.drop_constraint("ck_proposal_one_required_share", "proposal", type_="check")
    op.drop_constraint("ck_proposal_required_share", "proposal", type_="check")
    op.alter_column("proposal", "threshold_pct", nullable=False)
    op.drop_column("proposal", "required_share")
