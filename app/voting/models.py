"""Voting's tables: proposals, their options, votes and vote messages."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    Numeric,
    String,
    UniqueConstraint,
    false,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.base.chain_verify import Required
from app.base.models import Base, User, UTCDateTime, utcnow

PROPOSAL_STATUSES = ("open", "closed", "cancelled")
VOTE_CHANNELS = ("web", "matrix")
MIN_OPTIONS, MAX_OPTIONS = 2, 6


class Proposal(Base):
    """A question any member puts to the others, with 2-6 explicit options.

    No discussion: question, options, votes, result. The vote type (from the
    voting config) sets the voting period and whether counts show while voting;
    it and the rule set (quorum, required share) are copied when the proposal
    opens (the proposer chooses one of the four required shares),
    so a later config change can't alter a live vote. Never deleted; the
    database refuses changing the question, amount or rules, and status only
    leaves `open` once (trigger `proposal_guard`, migration 0005_governance).
    """

    __tablename__ = "proposal"
    __table_args__ = (
        CheckConstraint("status IN ('open', 'closed', 'cancelled')", name="ck_proposal_status"),
        CheckConstraint("closes_at > opens_at", name="ck_proposal_window"),
        CheckConstraint(
            "quorum_pct IS NULL OR quorum_pct BETWEEN 0 AND 100", name="ck_proposal_quorum"
        ),
        CheckConstraint(
            "threshold_pct >= 50 AND threshold_pct < 100", name="ck_proposal_threshold"
        ),
        CheckConstraint(
            "required_share IN ('more_than_half', 'two_thirds', 'three_quarters', 'unanimous')",
            name="ck_proposal_required_share",
        ),
        CheckConstraint(
            "(required_share IS NULL) <> (threshold_pct IS NULL)",
            name="ck_proposal_one_required_share",
        ),
        CheckConstraint("results IN ('live', 'after_close')", name="ck_proposal_results"),
        CheckConstraint(
            "has_amount OR (amount IS NULL AND currency IS NULL)", name="ck_proposal_no_amount"
        ),
        CheckConstraint(
            "NOT has_amount OR coalesce(currency ~ '^[A-Z]{3}$', false)",
            name="ck_proposal_currency",
        ),
        CheckConstraint("amount IS NULL OR amount >= 0", name="ck_proposal_amount"),
        CheckConstraint("length(btrim(question)) > 0", name="ck_proposal_question"),
        CheckConstraint("(status = 'open') = (ended_at IS NULL)", name="ck_proposal_ended"),
        CheckConstraint("(status = 'closed') = (outcome IS NOT NULL)", name="ck_proposal_outcome"),
        CheckConstraint(
            "outcome IS NULL OR outcome IN "
            "('decided', 'no_votes', 'no_quorum', 'tie', 'below_threshold')",
            name="ck_proposal_outcome_kind",
        ),
        CheckConstraint(
            "coalesce(outcome = 'decided', false) = (outcome_option_id IS NOT NULL)",
            name="ck_proposal_outcome_option",
        ),
        CheckConstraint(
            "(status = 'cancelled') = (coalesce(length(btrim(cancel_reason)), 0) > 0)",
            name="ck_proposal_cancel_reason",
        ),
        ForeignKeyConstraint(
            ["id", "outcome_option_id"],
            ["proposal_option.proposal_id", "proposal_option.id"],
            name="fk_proposal_outcome_option",
            use_alter=True,
        ),
    )

    # Explicit: the outcome FK (id, outcome_option_id) would otherwise hide the sequence.
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    question: Mapped[str] = mapped_column(String(140))
    why: Mapped[str] = mapped_column(String(1000), default="")
    vote_type: Mapped[str] = mapped_column(String(40))  # slug from the voting config
    # live: anonymous counts while voting; after_close: turnout only until it closes.
    results: Mapped[str] = mapped_column(String(12), default="live")
    # The type asks for an amount; amount NULL then means "amount unknown".
    has_amount: Mapped[bool] = mapped_column(Boolean, default=False)
    amount: Mapped[Decimal | None] = mapped_column(Numeric(12, 2))
    currency: Mapped[str | None] = mapped_column(String(3))
    created_by: Mapped[int] = mapped_column(ForeignKey("user.id"))
    # Members and the decision log aren't told who proposed it; `created_by` still is.
    anonymous: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    opens_at: Mapped[datetime] = mapped_column(UTCDateTime)
    closes_at: Mapped[datetime] = mapped_column(UTCDateTime)
    # Share of active members who must vote; NULL = no quorum.
    quorum_pct: Mapped[Decimal | None] = mapped_column(Numeric(5, 2))
    # The share of the votes cast an answer needs (chain_verify.REQUIRED_SHARES).
    required_share: Mapped[str | None] = mapped_column(String(20))
    # Only on votes opened before the four rules: an answer needed MORE than this %.
    threshold_pct: Mapped[Decimal | None] = mapped_column(Numeric(5, 2))
    status: Mapped[str] = mapped_column(String(10), default="open", index=True)
    # When and by whom it was closed or cancelled (NULL by = closed by the scheduler).
    ended_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    ended_by: Mapped[int | None] = mapped_column(ForeignKey("user.id"))
    # On a closed proposal: decided, no_votes, no_quorum, tie or below_threshold.
    outcome: Mapped[str | None] = mapped_column(String(20))
    outcome_option_id: Mapped[int | None] = mapped_column(Integer)
    cancel_reason: Mapped[str | None] = mapped_column(String(500))

    @property
    def voting_ended_at(self) -> datetime | None:
        """When voting ended: when the last member voted, or the closing time. Never
        the later moment COMMONS recorded a close it couldn't make in time."""
        if self.ended_at is None:
            return None
        return min(self.ended_at, self.closes_at)

    @property
    def required(self) -> Required:
        """The rule this vote is decided by: a rule name, or an older vote's number."""
        return self.required_share or Decimal(self.threshold_pct or 0)

    creator: Mapped[User] = relationship(lazy="joined", foreign_keys=[created_by])
    options: Mapped[list[ProposalOption]] = relationship(
        back_populates="proposal",
        lazy="selectin",
        order_by="ProposalOption.position",
        primaryjoin="Proposal.id == ProposalOption.proposal_id",
        foreign_keys="ProposalOption.proposal_id",
    )


class ProposalOption(Base):
    """One answer to a proposal, at position 1-6. Fixed once written."""

    __tablename__ = "proposal_option"
    __table_args__ = (
        CheckConstraint("position BETWEEN 1 AND 6", name="ck_proposal_option_position"),
        CheckConstraint("length(btrim(label)) > 0", name="ck_proposal_option_label"),
        UniqueConstraint("proposal_id", "position", name="uq_proposal_option_position"),
        UniqueConstraint("proposal_id", "id", name="uq_proposal_option_proposal_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    proposal_id: Mapped[int] = mapped_column(ForeignKey("proposal.id"))
    position: Mapped[int] = mapped_column(Integer)
    label: Mapped[str] = mapped_column(String(200))

    proposal: Mapped[Proposal] = relationship(
        back_populates="options",
        primaryjoin="Proposal.id == ProposalOption.proposal_id",
        foreign_keys=[proposal_id],
    )


class Vote(Base):
    """A member's secret ballot: never shown with a name, deleted or rewritten.

    `option_id` NULL is an abstention (turnout, not a vote cast). This row is the
    only link between a member and their choice; the decision log records only
    that they voted.

    Changing a vote sets `superseded_at` on the current row and adds a new one
    (in that order, in one transaction). The database keeps one current vote
    per (proposal, member), lets `superseded_at` be set only once, and checks
    the option belongs to the proposal (migration 0005_governance).
    """

    __tablename__ = "vote"
    __table_args__ = (
        CheckConstraint("channel IN ('web', 'matrix')", name="ck_vote_channel"),
        CheckConstraint(
            "superseded_at IS NULL OR superseded_at >= cast_at", name="ck_vote_superseded"
        ),
        ForeignKeyConstraint(
            ["proposal_id", "option_id"],
            ["proposal_option.proposal_id", "proposal_option.id"],
            name="fk_vote_option_of_proposal",
        ),
        Index(
            "uq_vote_current",
            "proposal_id",
            "user_id",
            unique=True,
            postgresql_where=text("superseded_at IS NULL"),
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    proposal_id: Mapped[int] = mapped_column(ForeignKey("proposal.id"))
    option_id: Mapped[int | None] = mapped_column(Integer)
    user_id: Mapped[int] = mapped_column(ForeignKey("user.id"), index=True)
    channel: Mapped[str] = mapped_column(String(10))
    cast_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    superseded_at: Mapped[datetime | None] = mapped_column(UTCDateTime)

    member: Mapped[User] = relationship(lazy="joined")
    option: Mapped[ProposalOption | None] = relationship(
        primaryjoin="and_(Vote.option_id == ProposalOption.id, "
        "Vote.proposal_id == ProposalOption.proposal_id)",
        foreign_keys=[proposal_id, option_id],
        viewonly=True,
        lazy="joined",
    )
