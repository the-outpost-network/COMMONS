"""Proposal, ballot and vote invariants enforced by PostgreSQL itself (migration 0028)."""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal

import pytest
from sqlalchemy import delete, select, text, update
from sqlalchemy.exc import DBAPIError, IntegrityError

from app.base.db import make_sessionmaker
from app.base.models import User, utcnow
from app.voting.models import Ballot, Proposal, ProposalOption, Vote


@pytest.fixture
def db(clean_db):
    with make_sessionmaker(clean_db)() as s:
        yield s


@pytest.fixture
def people(db):
    nora, bob = User(matrix_user_id="@nora:x.test"), User(matrix_user_id="@bob:x.test")
    db.add_all([nora, bob])
    db.commit()
    return nora, bob


def make_proposal(db, creator, labels=("Yes", "No"), commit=True, secret=False) -> Proposal:
    now = utcnow()
    p = Proposal(
        question="Should we buy a second 1000 l tank?",
        why="",
        created_by=creator.id,
        opens_at=now,
        closes_at=now + timedelta(days=7),
        quorum_pct=50,
        required_share="more_than_half",
        secret=secret,
    )
    db.add(p)
    db.flush()
    db.add_all(
        ProposalOption(proposal_id=p.id, position=i, label=label)
        for i, label in enumerate(labels, start=1)
    )
    if commit:
        db.commit()
    return p


def ballot(db, proposal, member) -> Ballot:
    b = Ballot(proposal_id=proposal.id, user_id=member.id)
    db.add(b)
    db.commit()
    return b


def cast(db, proposal, member, position=1) -> Vote:
    """Vote as the service does: mark the ballot cast, add the vote."""
    b = db.scalar(
        select(Ballot).where(Ballot.proposal_id == proposal.id, Ballot.user_id == member.id)
    ) or ballot(db, proposal, member)
    b.cast_at = utcnow()
    option = None if position is None else proposal.options[position - 1].id
    v = Vote(
        proposal_id=proposal.id,
        option_id=option,
        ballot_id=None if proposal.secret else b.id,
    )
    db.add(v)
    db.commit()
    return v


def end(db, proposal, how="closed"):
    values = (
        {"closed_at": utcnow()}
        if how == "closed"
        else {"cancelled_at": utcnow(), "cancel_reason": "Wrong question"}
    )
    db.execute(update(Proposal).where(Proposal.id == proposal.id).values(values))
    db.commit()


# --- ballots -------------------------------------------------------------------


def test_one_ballot_per_person_and_proposal(db, people):
    nora, bob = people
    p = make_proposal(db, nora)
    ballot(db, p, nora)
    ballot(db, p, bob)
    db.add(Ballot(proposal_id=p.id, user_id=nora.id))
    with pytest.raises(IntegrityError, match="uq_ballot_proposal_user"):
        db.commit()


def test_a_new_ballot_is_not_cast_yet(db, people):
    nora, _ = people
    p = make_proposal(db, nora)
    db.add(Ballot(proposal_id=p.id, user_id=nora.id, cast_at=utcnow()))
    with pytest.raises(DBAPIError, match="not been cast yet"):
        db.commit()


def test_a_ballot_is_marked_cast_once(db, people):
    nora, bob = people
    p = make_proposal(db, nora)
    b = ballot(db, p, nora)
    b.cast_at = utcnow()
    db.commit()
    for values in ({"cast_at": utcnow()}, {"cast_at": None}, {"user_id": bob.id}):
        with pytest.raises(DBAPIError, match="only ever marked as cast, once"):
            db.execute(update(Ballot).where(Ballot.id == b.id).values(values))
        db.rollback()


def test_ballots_are_never_deleted(db, people):
    nora, _ = people
    p = make_proposal(db, nora)
    b = ballot(db, p, nora)
    with pytest.raises(DBAPIError, match="never deleted"):
        db.execute(delete(Ballot).where(Ballot.id == b.id))
    db.rollback()
    with pytest.raises(DBAPIError):
        db.execute(text("TRUNCATE ballot CASCADE"))
    db.rollback()


@pytest.mark.parametrize("how", ["closed", "cancelled"])
def test_no_ballots_or_votes_once_a_proposal_is_not_open(db, people, how):
    nora, bob = people
    p = make_proposal(db, nora)
    b = ballot(db, p, bob)
    end(db, p, how)
    with pytest.raises(DBAPIError, match="is not open"):
        ballot(db, p, nora)
    db.rollback()
    b = db.get(Ballot, b.id)
    b.cast_at = utcnow()
    with pytest.raises(DBAPIError, match="is not open"):
        db.commit()
    db.rollback()
    db.add(Vote(proposal_id=p.id, option_id=p.options[0].id, ballot_id=b.id))
    with pytest.raises(DBAPIError, match="not open for votes"):
        db.commit()
    db.rollback()


def test_a_deactivated_member_cannot_cast_their_ballot(db, people):
    nora, bob = people
    p = make_proposal(db, nora)
    b = ballot(db, p, bob)
    bob.deactivated_at = utcnow()
    db.commit()
    b.cast_at = utcnow()
    with pytest.raises(DBAPIError, match="not an active member"):
        db.commit()
    db.rollback()


# --- votes -----------------------------------------------------------------------


def test_an_open_vote_points_at_its_ballot(db, people):
    nora, _ = people
    p = make_proposal(db, nora)
    b = ballot(db, p, nora)
    db.add(Vote(proposal_id=p.id, option_id=p.options[0].id))
    with pytest.raises(DBAPIError, match="points at its ballot"):
        db.commit()
    db.rollback()
    v = cast(db, p, nora)
    assert v.ballot_id == b.id


def test_a_secret_vote_points_at_nothing(db, people):
    nora, _ = people
    p = make_proposal(db, nora, secret=True)
    b = ballot(db, p, nora)
    db.add(Vote(proposal_id=p.id, option_id=p.options[0].id, ballot_id=b.id))
    with pytest.raises(DBAPIError, match="at nothing in a secret one"):
        db.commit()
    db.rollback()
    v = cast(db, p, nora)
    assert v.ballot_id is None


def test_a_vote_has_a_random_id_and_no_time(db, people):
    nora, _ = people
    p = make_proposal(db, nora, secret=True)
    db.execute(text("INSERT INTO vote (proposal_id, option_id) VALUES (:p, NULL)"), {"p": p.id})
    db.commit()
    columns = db.execute(
        text(
            "SELECT column_name, data_type FROM information_schema.columns "
            "WHERE table_name = 'vote'"
        )
    ).all()
    assert dict(columns) == {
        "id": "uuid",
        "proposal_id": "integer",
        "option_id": "integer",
        "ballot_id": "integer",
    }
    assert db.scalar(select(Vote.id)).version == 4


def test_one_vote_per_ballot(db, people):
    nora, _ = people
    p = make_proposal(db, nora)
    first = cast(db, p, nora)
    db.add(Vote(proposal_id=p.id, option_id=p.options[1].id, ballot_id=first.ballot_id))
    with pytest.raises(IntegrityError, match="vote_ballot_id_key"):
        db.commit()


def test_a_ballot_of_another_proposal_is_refused(db, people):
    nora, _ = people
    p1, p2 = make_proposal(db, nora), make_proposal(db, nora)
    b = ballot(db, p2, nora)
    db.add(Vote(proposal_id=p1.id, option_id=p1.options[0].id, ballot_id=b.id))
    with pytest.raises(IntegrityError, match="fk_vote_ballot_of_proposal"):
        db.commit()


def test_an_open_vote_changes_its_choice_and_nothing_else(db, people):
    nora, _ = people
    p, other = make_proposal(db, nora), make_proposal(db, nora)
    v = cast(db, p, nora, 1)
    db.execute(update(Vote).where(Vote.id == v.id).values(option_id=p.options[1].id))
    db.commit()
    db.execute(update(Vote).where(Vote.id == v.id).values(option_id=None))
    db.commit()
    for values in ({"proposal_id": other.id}, {"ballot_id": None}):
        with pytest.raises(DBAPIError, match="only the choice of an open vote can change"):
            db.execute(update(Vote).where(Vote.id == v.id).values(values))
        db.rollback()
    end(db, p)
    with pytest.raises(DBAPIError, match="not open for votes"):
        db.execute(update(Vote).where(Vote.id == v.id).values(option_id=p.options[0].id))
    db.rollback()


def test_a_secret_vote_is_final(db, people):
    nora, _ = people
    p = make_proposal(db, nora, secret=True)
    v = cast(db, p, nora, 1)
    with pytest.raises(DBAPIError, match="secret vote is final"):
        db.execute(update(Vote).where(Vote.id == v.id).values(option_id=p.options[1].id))
    db.rollback()


def test_votes_are_never_deleted(db, people):
    nora, _ = people
    p = make_proposal(db, nora)
    v = cast(db, p, nora)
    with pytest.raises(DBAPIError, match="never deleted"):
        db.execute(delete(Vote).where(Vote.id == v.id))
    db.rollback()
    with pytest.raises(DBAPIError):
        db.execute(text("TRUNCATE vote"))
    db.rollback()


def test_abstaining_is_a_vote_without_an_option(db, people):
    nora, _ = people
    p = make_proposal(db, nora)
    assert cast(db, p, nora, None).option_id is None


# --- options belong to their proposal ----------------------------------------


def test_option_from_another_proposal_is_rejected(db, people):
    nora, _ = people
    p1, p2 = make_proposal(db, nora, secret=True), make_proposal(db, nora)
    db.add(Vote(proposal_id=p1.id, option_id=p2.options[0].id))
    with pytest.raises(IntegrityError, match="fk_vote_option_of_proposal"):
        db.commit()


@pytest.mark.parametrize("labels", [("Only one",), tuple("ABCDEFG")])
def test_proposal_needs_two_to_six_options(db, people, labels):
    nora, _ = people
    with pytest.raises((DBAPIError, IntegrityError)):
        make_proposal(db, nora, labels=labels)
    db.rollback()


def test_proposal_without_options_is_rejected_at_commit(db, people):
    nora, _ = people
    make_proposal(db, nora, labels=(), commit=False)
    with pytest.raises(DBAPIError, match="needs 2 to 6"):
        db.commit()
    db.rollback()


def test_six_options_are_fine(db, people):
    nora, _ = people
    assert len(make_proposal(db, nora, labels=tuple("ABCDEF")).options) == 6


def test_duplicate_option_position_is_rejected(db, people):
    nora, _ = people
    p = make_proposal(db, nora, labels=("Yes", "No"), commit=False)
    db.add(ProposalOption(proposal_id=p.id, position=2, label="Maybe"))
    with pytest.raises(IntegrityError, match="uq_proposal_option_position"):
        db.commit()


def test_options_are_fixed_once_written(db, people):
    nora, _ = people
    p = make_proposal(db, nora)
    opt = p.options[0].id
    with pytest.raises(DBAPIError, match="options are fixed"):
        db.execute(update(ProposalOption).where(ProposalOption.id == opt).values(label="No!"))
    db.rollback()
    with pytest.raises(DBAPIError, match="options are fixed"):
        db.execute(delete(ProposalOption).where(ProposalOption.id == opt))
    db.rollback()


# --- proposals ---------------------------------------------------------------


@pytest.mark.parametrize("how", ["closed", "cancelled"])
def test_a_proposal_ends_only_once(db, people, how):
    nora, _ = people
    p = make_proposal(db, nora)
    end(db, p, how)
    changes = [
        {"closed_at": None, "cancelled_at": None, "cancel_reason": None},
        {"closed_at": utcnow()},
        {"cancelled_at": utcnow(), "cancel_reason": "Again"},
    ]
    for values in changes:
        with pytest.raises(DBAPIError, match=f"already {how}"):
            db.execute(update(Proposal).where(Proposal.id == p.id).values(values))
        db.rollback()


@pytest.mark.parametrize(
    ("values", "constraint"),
    [
        ({"closed_at": utcnow(), "cancelled_at": utcnow(), "cancel_reason": "x"},
         "ck_proposal_closed_or_cancelled"),
        ({"cancelled_at": utcnow()}, "ck_proposal_cancel_reason"),
        ({"cancelled_at": utcnow(), "cancel_reason": "  "}, "ck_proposal_cancel_reason"),
        ({"cancel_reason": "Why not"}, "ck_proposal_cancel_reason"),
    ],
)  # fmt: skip
def test_ending_needs_consistent_fields(db, people, values, constraint):
    nora, _ = people
    p = make_proposal(db, nora)
    with pytest.raises(IntegrityError, match=constraint):
        db.execute(update(Proposal).where(Proposal.id == p.id).values(values))
    db.rollback()


@pytest.mark.parametrize(
    "values",
    [
        {"quorum_pct": 10},
        {"required_share": "two_thirds"},
        {"required_share": None, "threshold_pct": 60},
        {"question": "Something else?"},
        {"why": "Because"},
        {"secret": True},
        {"closes_at": utcnow() + timedelta(days=30)},
    ],
)
def test_question_and_rules_are_fixed(db, people, values):
    nora, _ = people
    p = make_proposal(db, nora)
    with pytest.raises(DBAPIError, match="fixed once it is opened"):
        db.execute(update(Proposal).where(Proposal.id == p.id).values(values))
    db.rollback()


def test_proposals_are_never_deleted(db, people):
    nora, _ = people
    p = make_proposal(db, nora)
    with pytest.raises(DBAPIError, match="never deleted"):
        db.execute(delete(Proposal).where(Proposal.id == p.id))
    db.rollback()


@pytest.mark.parametrize(
    ("values", "constraint"),
    [
        # An option needs MORE than an older vote's threshold: 100 % could never be reached.
        ({"required_share": None, "threshold_pct": 100}, "ck_proposal_threshold"),
        # Never below a majority, whoever writes the row.
        ({"required_share": None, "threshold_pct": Decimal("49.99")}, "ck_proposal_threshold"),
        ({"required_share": "most"}, "ck_proposal_required_share"),
        # A vote is decided by one rule: a required share, or an older vote's number.
        ({"threshold_pct": 60}, "ck_proposal_one_required_share"),
        ({"required_share": None}, "ck_proposal_one_required_share"),
        ({"quorum_pct": 101}, "ck_proposal_quorum"),
        ({"question": "  "}, "ck_proposal_question"),
    ],
)
def test_proposal_checks(db, people, values, constraint):
    nora, _ = people
    now = utcnow()
    fields = {
        "question": "Q?",
        "why": "",
        "created_by": nora.id,
        "opens_at": now,
        "closes_at": now + timedelta(days=1),
        "required_share": "more_than_half",
        **values,
    }
    db.add(Proposal(**fields))
    with pytest.raises(IntegrityError, match=constraint):
        db.flush()
    db.rollback()


def test_closing_window_must_be_after_opening(db, people):
    nora, _ = people
    now = utcnow()
    db.add(
        Proposal(
            question="Q?",
            why="",
            created_by=nora.id,
            opens_at=now,
            closes_at=now,
            required_share="more_than_half",
        )
    )
    with pytest.raises(IntegrityError, match="ck_proposal_window"):
        db.flush()
    db.rollback()


# --- migration -----------------------------------------------------------------


def _alembic(engine, fn, revision):
    from pathlib import Path

    from alembic import command
    from alembic.config import Config

    config = Config(str(Path(__file__).resolve().parents[2] / "alembic.ini"))
    with engine.connect() as connection:
        config.attributes["connection"] = connection
        getattr(command, fn)(config, revision)
        connection.commit()


def test_downgrade_refuses_to_drop_votes(clean_db, db, people):
    make_proposal(db, people[0])
    db.close()
    with pytest.raises(DBAPIError, match="can't be turned back"):
        _alembic(clean_db, "downgrade", "0027_required_share")


def test_empty_governance_schema_downgrades_and_upgrades(clean_db):
    _alembic(clean_db, "downgrade", "0003_entry_void")
    with clean_db.connect() as c:
        assert c.execute(text("SELECT to_regclass('vote')")).scalar() is None
    _alembic(clean_db, "upgrade", "head")
    with clean_db.connect() as c:
        assert c.execute(text("SELECT to_regclass('ballot')")).scalar() == "ballot"
