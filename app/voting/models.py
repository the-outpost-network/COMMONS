"""Voting's tables: proposals, their options, ballots and votes."""

from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    ForeignKey,
    ForeignKeyConstraint,
    Integer,
    Numeric,
    String,
    UniqueConstraint,
    Uuid,
    false,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.base.chain_verify import Required
from app.base.models import Base, User, UTCDateTime

MIN_OPTIONS, MAX_OPTIONS = 2, 6


class Proposal(Base):
    """A question any member puts to the others, with 2-6 explicit options.

    No discussion: question, options, ballots, votes. The rules (quorum, required
    share) and whether the vote is secret are set when it opens and never change,
    so a later change of the defaults can't alter a live vote. The result is
    counted from ballots and votes; the decision log holds it as signed at the
    close. Never deleted; the database refuses changing the question or rules,
    and a proposal is closed or cancelled only once (trigger `proposal_guard`,
    migration 0028_ballots).
    """

    __tablename__ = "proposal"
    __table_args__ = (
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
        CheckConstraint("length(btrim(question)) > 0", name="ck_proposal_question"),
        CheckConstraint(
            "closed_at IS NULL OR cancelled_at IS NULL", name="ck_proposal_closed_or_cancelled"
        ),
        CheckConstraint(
            "(cancelled_at IS NOT NULL) = (coalesce(length(btrim(cancel_reason)), 0) > 0)",
            name="ck_proposal_cancel_reason",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    question: Mapped[str] = mapped_column(String(140))
    why: Mapped[str] = mapped_column(String(1000), default="")
    created_by: Mapped[int] = mapped_column(ForeignKey("user.id"))
    opens_at: Mapped[datetime] = mapped_column(UTCDateTime)
    closes_at: Mapped[datetime] = mapped_column(UTCDateTime)
    # Share of everyone who may vote that must take part; NULL = no quorum.
    quorum_pct: Mapped[Decimal | None] = mapped_column(Numeric(5, 2))
    # The share of the votes cast an answer needs (chain_verify.REQUIRED_SHARES).
    required_share: Mapped[str | None] = mapped_column(String(20))
    # Only on votes opened before the four rules: an answer needed MORE than this %.
    threshold_pct: Mapped[Decimal | None] = mapped_column(Numeric(5, 2))
    # Secret: votes carry no name and are final. Open: everyone sees who chose what.
    secret: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    # When voting ended: the closing time, or when the last ballot was cast.
    closed_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    cancelled_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    cancel_reason: Mapped[str | None] = mapped_column(String(500))

    @property
    def status(self) -> str:
        """open, closed or cancelled."""
        if self.cancelled_at is not None:
            return "cancelled"
        return "open" if self.closed_at is None else "closed"

    @property
    def ended_at(self) -> datetime | None:
        """When it was closed or cancelled."""
        return self.closed_at or self.cancelled_at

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


class Ballot(Base):
    """One person's right to vote on one proposal: the list of names at the door.

    Made for everyone who may vote when the proposal opens, so who may vote is fixed
    then. `cast_at` is set once, when they first vote or abstain. The database
    refuses anything else (trigger `ballot_guard`, migration 0028_ballots).
    """

    __tablename__ = "ballot"
    __table_args__ = (
        UniqueConstraint("proposal_id", "user_id", name="uq_ballot_proposal_user"),
        UniqueConstraint("id", "proposal_id", name="uq_ballot_id_proposal"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    proposal_id: Mapped[int] = mapped_column(ForeignKey("proposal.id"))
    user_id: Mapped[int] = mapped_column(ForeignKey("user.id"), index=True)
    cast_at: Mapped[datetime | None] = mapped_column(UTCDateTime)

    member: Mapped[User] = relationship(lazy="joined")


class Vote(Base):
    """One choice: a slip in the box. `option_id` NULL is an abstention.

    In an open vote it points at its ballot and its choice can change until the
    close (in place, no history). In a secret vote it points at nothing, has a
    random id and no time, and is final: nothing links it to a person. The
    database checks this and that the option belongs to the proposal (trigger
    `vote_guard`, migration 0028_ballots).
    """

    __tablename__ = "vote"
    __table_args__ = (
        ForeignKeyConstraint(
            ["proposal_id", "option_id"],
            ["proposal_option.proposal_id", "proposal_option.id"],
            name="fk_vote_option_of_proposal",
        ),
        ForeignKeyConstraint(
            ["ballot_id", "proposal_id"],
            ["ballot.id", "ballot.proposal_id"],
            name="fk_vote_ballot_of_proposal",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    proposal_id: Mapped[int] = mapped_column(ForeignKey("proposal.id"))
    option_id: Mapped[int | None] = mapped_column(Integer)
    ballot_id: Mapped[int | None] = mapped_column(Integer, unique=True)
