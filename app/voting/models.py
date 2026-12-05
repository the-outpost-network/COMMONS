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

from app.base.models import Base, Member, UTCDateTime, utcnow

PROPOSAL_STATUSES = ("open", "closed", "cancelled")
VOTE_CHANNELS = ("web", "matrix")
MIN_OPTIONS, MAX_OPTIONS = 2, 6
# Passing share: the proposer may set it per vote, never below a majority (with
# "more than 50 %" at most one option can pass).
MIN_THRESHOLD_PCT, MAX_THRESHOLD_PCT = 50, 100


class Proposal(Base):
    """A question any member puts to the others, with 2-6 explicit options.

    No discussion: question, options, votes, result. The vote type (from the
    voting config) sets the voting period and whether counts show while voting;
    it and the rule set (quorum, threshold) are copied when the proposal opens
    (the proposer may raise the threshold, never below 50 %),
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
    created_by: Mapped[int] = mapped_column(ForeignKey("member.id"))
    # Members and the decision log aren't told who proposed it; `created_by` still is.
    anonymous: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    opens_at: Mapped[datetime] = mapped_column(UTCDateTime)
    closes_at: Mapped[datetime] = mapped_column(UTCDateTime)
    # Share of active members who must vote; NULL = no quorum.
    quorum_pct: Mapped[Decimal | None] = mapped_column(Numeric(5, 2))
    # The winning option needs MORE than this share of the votes cast.
    threshold_pct: Mapped[Decimal] = mapped_column(Numeric(5, 2))
    status: Mapped[str] = mapped_column(String(10), default="open", index=True)
    # When and by whom it was closed or cancelled (NULL by = closed by the scheduler).
    ended_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    ended_by: Mapped[int | None] = mapped_column(ForeignKey("member.id"))
    # On a closed proposal: decided, no_votes, no_quorum, tie or below_threshold.
    outcome: Mapped[str | None] = mapped_column(String(20))
    outcome_option_id: Mapped[int | None] = mapped_column(Integer)
    cancel_reason: Mapped[str | None] = mapped_column(String(500))

    creator: Mapped[Member] = relationship(lazy="joined", foreign_keys=[created_by])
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


class ProposalMessage(Base):
    """A Matrix message that shows a vote (migration 0015).

    `room`: the announcement in the COMMONS room; results reply to it.
    `direct`: the vote message in one member's direct chat with the bot; a tap
    on an option there is that member's ballot, and only theirs.
    """

    __tablename__ = "proposal_message"
    __table_args__ = (
        CheckConstraint("kind IN ('room', 'direct')", name="ck_proposal_message_kind"),
        CheckConstraint(
            "(kind = 'direct') = (member_id IS NOT NULL)", name="ck_proposal_message_member"
        ),
        UniqueConstraint("event_id", name="uq_proposal_message_event"),
        Index("ix_proposal_message_proposal", "proposal_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    proposal_id: Mapped[int] = mapped_column(ForeignKey("proposal.id"))
    kind: Mapped[str] = mapped_column(String(10))
    member_id: Mapped[int | None] = mapped_column(ForeignKey("member.id"))
    room_id: Mapped[str] = mapped_column(String(255))
    event_id: Mapped[str] = mapped_column(String(255))
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)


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
            "member_id",
            unique=True,
            postgresql_where=text("superseded_at IS NULL"),
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    proposal_id: Mapped[int] = mapped_column(ForeignKey("proposal.id"))
    option_id: Mapped[int | None] = mapped_column(Integer)
    member_id: Mapped[int] = mapped_column(ForeignKey("member.id"), index=True)
    channel: Mapped[str] = mapped_column(String(10))
    cast_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    superseded_at: Mapped[datetime | None] = mapped_column(UTCDateTime)

    member: Mapped[Member] = relationship(lazy="joined")
    option: Mapped[ProposalOption | None] = relationship(
        primaryjoin="and_(Vote.option_id == ProposalOption.id, "
        "Vote.proposal_id == ProposalOption.proposal_id)",
        foreign_keys=[proposal_id, option_id],
        viewonly=True,
        lazy="joined",
    )
