"""Votes through the service layer (app/voting/governance.py)."""

from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import select
from tests.conftest import VOTING

from app.base import decision_log, events, members
from app.base.db import make_sessionmaker
from app.base.models import ConfigKV, DecisionLog, utcnow
from app.voting import governance
from app.voting.governance import ABSTAIN, GovernanceError, NotAllowed
from app.voting.models import Ballot, Proposal, Vote

STOCKHOLM = ZoneInfo("Europe/Stockholm")


@pytest.fixture
def make_session(clean_db):
    return make_sessionmaker(clean_db)


@pytest.fixture
def db(make_session, log_signer):
    with make_session() as s:
        s.add(ConfigKV(key="voting", value_json=VOTING))
        s.commit()
        yield s


@pytest.fixture
def people(db, log_signer):
    """An admin, a board member and two plain members: four eligible voters."""

    def add(name, *roles):
        return members.add_member(db, f"@{name}:x.test", name.title(), roles, signer=log_signer)

    p = {
        "admin": add("ada", "admin"),
        "board": add("bo", "board"),
        "anna": add("anna"),
        "ben": add("ben"),
    }
    db.commit()
    return p


@pytest.fixture
def received():
    seen: list[events.Event] = []
    unsubscribe = events.subscribe(seen.append)
    yield seen
    unsubscribe()


def open_(db, signer, member, options=("Yes", "No"), days=3, **kw):
    p = governance.open_proposal(
        db,
        member,
        "Raise the firewood alert to 8 baskets?",
        options,
        days=days,
        signer=signer,
        channel="web",
        **kw,
    )
    db.commit()
    return p


def vote(db, signer, member, proposal, position, channel="matrix", **kw):
    """Vote for option `position` (1-based), or abstain with position=ABSTAIN."""
    choice = ABSTAIN if position == ABSTAIN else proposal.options[position - 1].id
    v = governance.cast_vote(db, member, proposal.id, choice, signer=signer, channel=channel, **kw)
    db.commit()
    return v


def outcome(db, p) -> str:
    """The outcome as signed at the close."""
    return log_of(db, "proposal.closed")[-1]["outcome"] if p.status == "closed" else ""


def log_kinds(db) -> list[str]:
    return list(db.scalars(select(DecisionLog.kind).order_by(DecisionLog.seq)))


def log_of(db, kind: str) -> list[dict]:
    return [
        r.payload_json
        for r in db.scalars(select(DecisionLog).where(DecisionLog.kind == kind).order_by("seq"))
    ]


# --- opening -------------------------------------------------------------------


@pytest.mark.parametrize("who", ["anna", "board", "admin"])
def test_any_member_opens_a_vote(db, log_signer, people, who):
    p = open_(db, log_signer, people[who], options=("Yes", "No", "Later"))
    assert p.status == "open"
    assert [o.label for o in p.options] == ["Yes", "No", "Later"]
    assert p.created_by == people[who].id
    entry = log_of(db, "proposal.opened")[-1]
    assert entry["proposal_id"] == p.id
    assert (entry["ballots"], entry["secret"]) == ("open", False)
    assert entry["voters"] == sorted(m.id for m in people.values())
    assert [o["label"] for o in entry["options"]] == ["Yes", "No", "Later"]
    assert (entry["quorum_pct"], entry["required_share"]) == (None, "more_than_half")


def test_deactivated_member_cannot_open(db, log_signer, people):
    people["anna"].deactivated_at = utcnow()
    db.commit()
    with pytest.raises(NotAllowed, match="deactivated"):
        open_(db, log_signer, people["anna"])
    db.rollback()
    assert db.scalar(select(Proposal.id)) is None


@pytest.mark.parametrize(
    ("options", "message"),
    [
        (("Yes",), "2 to 4 options"),
        (("Yes", "No", "Later", "Never", "Maybe"), "2 to 4 options"),
        (("Yes", " yes "), "different"),
        (("Yes", "  "), "option can't be empty"),
        (("Yes", "x" * 201), "at most 200"),
        (("Yes", "Abstain"), "always offered"),
    ],
)
def test_options_are_checked(db, log_signer, people, options, message):
    with pytest.raises(GovernanceError, match=message):
        open_(db, log_signer, people["anna"], options=options)


def test_extra_options_come_from_the_config(db, log_signer, people):
    db.get(ConfigKV, "voting").value_json = {**VOTING, "extra_options": 0}
    db.commit()
    with pytest.raises(GovernanceError, match="2 to 2 options"):
        open_(db, log_signer, people["anna"], options=("Yes", "No", "Later"))


def test_question_and_why_are_checked(db, log_signer, people):
    for question, why, message in [
        ("   ", "", "question can't be empty"),
        ("x" * 141, "", "at most 140"),
        ("Q?", "x" * 1001, "at most 1000"),
    ]:
        with pytest.raises(GovernanceError, match=message):
            governance.open_proposal(
                db, people["anna"], question, ("A", "B"), days=3, why=why,
                signer=log_signer, channel="web",
            )  # fmt: skip
    p = governance.open_proposal(
        db, people["anna"], "Q?", ("A", "B"), days=3, why="  Because\n it's cold ",
        signer=log_signer, channel="web",
    )  # fmt: skip
    assert p.why == "Because it's cold"


@pytest.mark.parametrize("days", [1, 3, 30])
def test_the_proposer_sets_how_many_days_it_runs(db, log_signer, people, days):
    now = utcnow()
    p = open_(db, log_signer, people["anna"], days=days, now=now)
    assert p.opens_at == now
    assert p.closes_at == governance.closing_time(now, days, STOCKHOLM)
    assert p.closes_at - now >= timedelta(days=days)
    assert p.closes_at.astimezone(STOCKHOLM).strftime("%H:%M:%S") == "23:59:00"


def test_without_days_the_community_default_applies(db, log_signer, people):
    now = utcnow()
    p = open_(db, log_signer, people["anna"], days=None, now=now)
    assert p.closes_at == governance.closing_time(now, VOTING["duration_days"], STOCKHOLM)


@pytest.mark.parametrize("days", [0, 31, -1, True, 2.5])
def test_days_are_checked(db, log_signer, people, days):
    with pytest.raises(GovernanceError, match="1 to 30 days"):
        open_(db, log_signer, people["anna"], days=days)


def test_ballots_are_made_for_everyone_who_may_vote_when_it_opens(db, log_signer, people):
    p = open_(db, log_signer, people["anna"])
    holders = db.scalars(select(Ballot.user_id).where(Ballot.proposal_id == p.id)).all()
    assert sorted(holders) == sorted(m.id for m in people.values())
    assert all(b.cast_at is None for b in db.scalars(select(Ballot)))
    late = members.add_member(db, "@lou:x.test", "Lou", (), signer=log_signer)
    db.commit()
    with pytest.raises(NotAllowed, match="no ballot"):
        vote(db, log_signer, late, p, 1)


@pytest.mark.parametrize("rule", governance.REQUIRED_SHARES)
def test_the_proposer_chooses_the_required_share(db, log_signer, people, rule):
    p = open_(db, log_signer, people["anna"], required_share=rule)
    assert (p.required_share, p.threshold_pct) == (rule, None)
    entry = log_of(db, "proposal.opened")[-1]
    assert entry["required_share"] == rule
    assert "threshold_pct" not in entry


@pytest.mark.parametrize("rule", ["66.67", "two thirds", "majority", "most"])
def test_only_the_four_rules_can_be_chosen(db, log_signer, people, rule):
    with pytest.raises(GovernanceError, match="required share"):
        open_(db, log_signer, people["anna"], required_share=rule)
    db.rollback()
    assert log_of(db, "proposal.opened") == []


# Four members may vote; abstentions are not votes for an answer, so the last
# choice below, an abstention, leaves 2 of 3 or 3 of 3 votes cast.
@pytest.mark.parametrize(("rule", "choices", "outcome"), [
    ("two_thirds", (1, 1, 2, ABSTAIN), "decided"),  # 2 of 3 is two thirds
    ("unanimous", (1, 1, 1, ABSTAIN), "decided"),  # 3 of 3
    ("unanimous", (1, 1, 2, ABSTAIN), "below_threshold"),  # 2 of 3 is not everyone
    ("three_quarters", (1, 1, 2, ABSTAIN), "below_threshold"),  # 2 of 3 is under 3/4
    ("three_quarters", (1, 1, 1, 2), "decided"),  # 3 of 4 is three quarters
    ("more_than_half", (1, 1, 2, 2), "tie"),
    ("more_than_half", (1, 1, 2, ABSTAIN), "decided"),
])  # fmt: skip
def test_the_required_share_is_compared_exactly(db, log_signer, people, rule, choices, outcome):
    p = open_(db, log_signer, people["anna"], required_share=rule)
    for who, choice in zip(("admin", "board", "anna", "ben"), choices, strict=True):
        vote(db, log_signer, people[who], p, choice)
    db.refresh(p)
    assert (p.status, governance.result(db, p).outcome) == ("closed", outcome)
    closed = log_of(db, "proposal.closed")[-1]
    assert (closed["outcome"], closed["required_share"]) == (outcome, rule)
    assert "threshold_pct" not in closed
    assert decision_log.verify_db(db).ok


def test_without_a_choice_the_community_default_applies(db, log_signer, people):
    db.get(ConfigKV, "voting").value_json = {**VOTING, "required_share": "three_quarters"}
    db.commit()
    assert open_(db, log_signer, people["anna"]).required_share == "three_quarters"


def test_rules_are_copied_at_opening(db, log_signer, people):
    p = open_(db, log_signer, people["anna"])
    closes = p.closes_at
    changed = {**VOTING, "quorum_pct": 90, "required_share": "three_quarters", "duration_days": 9}
    db.get(ConfigKV, "voting").value_json = changed
    db.commit()
    db.refresh(p)
    assert (p.quorum_pct, p.required_share, p.closes_at) == (None, "more_than_half", closes)
    later = open_(db, log_signer, people["anna"], days=None)
    assert (later.quorum_pct, later.required_share) == (Decimal(90), "three_quarters")
    assert later.closes_at - later.opens_at >= timedelta(days=9)


def test_missing_or_outdated_voting_rules_are_reported(db, log_signer, people):
    db.get(ConfigKV, "voting").value_json = {
        "default_duration_days": 7, "quorum_pct": 50, "threshold_pct": 50
    }  # fmt: skip
    db.commit()
    with pytest.raises(GovernanceError, match="outdated"):
        open_(db, log_signer, people["anna"])
    db.rollback()
    db.delete(db.get(ConfigKV, "voting"))
    db.commit()
    with pytest.raises(GovernanceError, match="not configured"):
        open_(db, log_signer, people["anna"])


# --- voting ------------------------------------------------------------------


def test_an_open_vote_names_its_ballot_and_the_log_names_the_choice(
    db, log_signer, people, received
):
    p = open_(db, log_signer, people["board"])
    v = vote(db, log_signer, people["anna"], p, 1, channel="matrix")
    ballot = governance.ballot_of(db, p, people["anna"])
    assert (v.ballot_id, v.option_id) == (ballot.id, p.options[0].id)
    assert ballot.cast_at is not None
    entry = db.scalars(select(DecisionLog).where(DecisionLog.kind == "vote.cast")).one()
    assert entry.actor_user_id == people["anna"].id
    assert entry.payload_json == {
        "proposal_id": p.id,
        "question": p.question,
        "member_id": people["anna"].id,
        "matrix_user_id": "@anna:x.test",
        "channel": "matrix",
        "option_id": p.options[0].id,
    }
    assert governance.choices(db, p) == {people["anna"].id: p.options[0].id}
    # The event says who voted, never the choice.
    assert received[-1].data == {
        "proposal_id": p.id, "member_id": people["anna"].id, "channel": "matrix"
    }  # fmt: skip


def test_a_secret_vote_names_nobody_and_the_log_no_choice(db, log_signer, people):
    p = open_(db, log_signer, people["board"], secret=True)
    v = vote(db, log_signer, people["anna"], p, 1)
    assert (v.ballot_id, v.option_id) == (None, p.options[0].id)
    assert governance.has_voted(db, p, people["anna"])
    assert governance.current_vote(db, p, people["anna"]) is None
    assert governance.choices(db, p) == {}
    entry = log_of(db, "vote.cast")[-1]
    assert set(entry) == {"proposal_id", "question", "member_id", "matrix_user_id", "channel"}
    assert log_of(db, "proposal.opened")[-1]["ballots"] == "secret"


def test_a_secret_vote_leaves_nothing_that_links_a_person_to_a_choice(db, log_signer, people):
    p = open_(db, log_signer, people["board"], secret=True)
    for who, choice in (("anna", 1), ("ben", 2), ("admin", ABSTAIN)):
        vote(db, log_signer, people[who], p, choice)
    columns = {c.name for c in Vote.__table__.columns}
    assert columns == {"id", "proposal_id", "option_id", "ballot_id"}  # no name, no time
    rows = db.scalars(select(Vote).where(Vote.proposal_id == p.id)).all()
    assert len(rows) == 3
    assert {r.ballot_id for r in rows} == {None}
    assert len({r.id for r in rows}) == 3
    assert all(r.id.version == 4 for r in rows)


def test_a_secret_vote_is_final(db, log_signer, people):
    p = open_(db, log_signer, people["board"], secret=True)
    vote(db, log_signer, people["anna"], p, 1)
    for choice in (2, 1, ABSTAIN):
        with pytest.raises(GovernanceError, match="final"):
            vote(db, log_signer, people["anna"], p, choice)
        db.rollback()
    assert governance.standing(db, p).counts == {p.options[0].id: 1, p.options[1].id: 0}
    assert "vote.changed" not in log_kinds(db)


def test_an_open_vote_changes_in_place_without_history(db, log_signer, people):
    p = open_(db, log_signer, people["board"])
    first = vote(db, log_signer, people["anna"], p, 1)
    second = vote(db, log_signer, people["anna"], p, 2, channel="web")
    assert first.id == second.id
    assert db.scalars(select(Vote).where(Vote.proposal_id == p.id)).all() == [second]
    assert governance.standing(db, p).counts == {p.options[0].id: 0, p.options[1].id: 1}
    changed = log_of(db, "vote.changed")[-1]
    assert changed["option_id"] == p.options[1].id


def test_abstaining_counts_for_turnout_not_as_a_vote_cast(db, log_signer, people):
    p = open_(db, log_signer, people["board"])
    v = vote(db, log_signer, people["anna"], p, ABSTAIN)
    assert v.option_id is None
    assert log_of(db, "vote.cast")[-1]["option_id"] is None
    vote(db, log_signer, people["ben"], p, 1)
    s = governance.standing(db, p)
    assert (s.abstained, s.cast, s.turnout) == (1, 1, 2)
    # Abstaining, then choosing: an ordinary change.
    vote(db, log_signer, people["anna"], p, 2)
    assert governance.standing(db, p).abstained == 0
    assert log_kinds(db)[-1] == "vote.changed"


def test_same_vote_again_changes_nothing(db, log_signer, people):
    p = open_(db, log_signer, people["board"])
    first = vote(db, log_signer, people["anna"], p, 1)
    before = log_kinds(db)
    assert vote(db, log_signer, people["anna"], p, 1).id == first.id
    abstained = vote(db, log_signer, people["ben"], p, ABSTAIN)
    assert vote(db, log_signer, people["ben"], p, ABSTAIN).id == abstained.id
    assert log_kinds(db) == [*before, "vote.cast"]
    assert db.query(Vote).count() == 2


def test_vote_on_unknown_option_is_rejected(db, log_signer, people):
    p = open_(db, log_signer, people["board"])
    other = open_(db, log_signer, people["board"])
    for choice in (other.options[0].id, 999_999, True, "yes", None):
        with pytest.raises(GovernanceError, match="not one of this proposal's options"):
            governance.cast_vote(db, people["anna"], p.id, choice, signer=log_signer, channel="web")
        db.rollback()


def test_vote_on_unknown_proposal_is_rejected(db, log_signer, people):
    with pytest.raises(GovernanceError, match="no such proposal"):
        governance.cast_vote(db, people["anna"], 999_999, 1, signer=log_signer, channel="web")


def test_vote_after_close_is_rejected(db, log_signer, people):
    p = open_(db, log_signer, people["board"], now=utcnow() - timedelta(days=4))
    with pytest.raises(GovernanceError, match="has ended"):
        vote(db, log_signer, people["anna"], p, 1)
    db.rollback()
    governance.close_if_due(db, p.id, signer=log_signer)
    db.commit()
    with pytest.raises(GovernanceError, match="is closed"):
        vote(db, log_signer, people["anna"], p, 1)


def test_vote_on_cancelled_proposal_is_rejected(db, log_signer, people):
    p = open_(db, log_signer, people["board"])
    governance.cancel_proposal(
        db, people["board"], p.id, "Asked the wrong question", signer=log_signer, channel="web"
    )
    db.commit()
    with pytest.raises(GovernanceError, match="is cancelled"):
        vote(db, log_signer, people["anna"], p, 1)


def test_deactivated_member_cannot_vote(db, log_signer, people):
    p = open_(db, log_signer, people["board"])
    people["ben"].deactivated_at = utcnow()
    db.commit()
    with pytest.raises(NotAllowed, match="deactivated"):
        vote(db, log_signer, people["ben"], p, 1)


def test_unknown_channel_is_rejected(db, log_signer, people):
    p = open_(db, log_signer, people["board"])
    with pytest.raises(GovernanceError, match="unknown channel"):
        vote(db, log_signer, people["anna"], p, 1, channel="sms")


# --- closing -----------------------------------------------------------------


def test_closes_early_when_everyone_voted_or_abstained(db, log_signer, people, received):
    p = open_(db, log_signer, people["board"])
    vote(db, log_signer, people["admin"], p, 1)
    vote(db, log_signer, people["board"], p, 1)
    vote(db, log_signer, people["anna"], p, ABSTAIN)
    assert db.get(Proposal, p.id).status == "open"
    vote(db, log_signer, people["ben"], p, 2)
    db.refresh(p)
    assert p.status == "closed"
    assert p.closed_at is not None
    assert p.closed_at <= p.closes_at
    closed = log_of(db, "proposal.closed")[-1]
    assert (closed["outcome"], closed["outcome_option_id"]) == ("decided", p.options[0].id)
    assert closed["trigger"] == "all_voted"
    assert (closed["cast"], closed["abstained"], closed["turnout"], closed["eligible"]) == (
        3, 1, 4, 4
    )  # fmt: skip
    assert [t["votes"] for t in closed["tally"]] == [2, 1]
    assert (closed["result"], closed["outcome_label"]) == ("passed", "Yes")
    assert [e.kind for e in received][-2:] == ["vote.cast", "proposal.closed"]


def test_exactly_half_is_rejected(db, log_signer, people):
    """More than 50 % of the votes cast wins; 2 of 4 is not more than half."""
    p = open_(db, log_signer, people["board"], options=("Yes", "No", "Later"))
    vote(db, log_signer, people["admin"], p, 1)
    vote(db, log_signer, people["board"], p, 1)
    vote(db, log_signer, people["anna"], p, 2)
    vote(db, log_signer, people["ben"], p, 3)
    db.refresh(p)
    closed = log_of(db, "proposal.closed")[-1]
    assert (closed["outcome"], closed["outcome_option_id"]) == ("below_threshold", None)
    assert closed["result"] == "rejected"


def test_everyone_abstaining_decides_nothing(db, log_signer, people):
    p = open_(db, log_signer, people["board"])
    for who in people:
        vote(db, log_signer, people[who], p, ABSTAIN)
    db.refresh(p)
    assert (p.status, outcome(db, p)) == ("closed", "no_votes")


def test_who_may_vote_is_fixed_when_the_vote_opens(db, log_signer, people):
    """A ballot cast still counts after its member leaves; one never cast keeps the
    vote open until its window ends."""
    p = open_(db, log_signer, people["board"])
    vote(db, log_signer, people["ben"], p, 2)
    people["ben"].deactivated_at = utcnow()
    db.commit()
    for who in ("admin", "board", "anna"):
        vote(db, log_signer, people[who], p, 1)
    db.refresh(p)
    closed = log_of(db, "proposal.closed")[-1]
    assert (closed["cast"], closed["eligible"]) == (4, 4)
    assert [t["votes"] for t in closed["tally"]] == [3, 1]

    q = open_(db, log_signer, people["board"])
    people["admin"].deactivated_at = utcnow()
    db.commit()
    for who in ("board", "anna"):
        vote(db, log_signer, people[who], q, 1)
    db.refresh(q)
    assert q.status == "open"  # the admin's ballot was never cast


def test_closes_at_the_end_of_the_window(db, log_signer, people, make_session):
    due = open_(db, log_signer, people["board"], now=utcnow() - timedelta(days=4))
    running = open_(db, log_signer, people["board"])
    assert governance.close_due(make_session, log_signer) == 1
    db.expire_all()
    closed = db.get(Proposal, due.id)
    assert closed.status == "closed"
    assert closed.closed_at == closed.closes_at  # when voting ended, not when it was noticed
    assert outcome(db, closed) == "no_votes"
    assert db.get(Proposal, running.id).status == "open"
    assert log_of(db, "proposal.closed")[-1]["trigger"] == "window_ended"


def test_one_vote_is_enough_without_a_quorum(db, log_signer, people):
    p = open_(db, log_signer, people["board"], now=utcnow() - timedelta(days=3, minutes=-1))
    vote(db, log_signer, people["anna"], p, 2)
    governance.close_if_due(db, p.id, signer=log_signer, now=p.closes_at)
    db.commit()
    db.refresh(p)
    closed = log_of(db, "proposal.closed")[-1]
    assert (closed["outcome"], closed["outcome_option_id"]) == ("decided", p.options[1].id)
    assert closed["quorum_met"] is True


def test_closing_is_idempotent(db, log_signer, people, make_session):
    p = open_(db, log_signer, people["board"], now=utcnow() - timedelta(days=4))
    assert governance.close_if_due(db, p.id, signer=log_signer) is not None
    db.commit()
    assert governance.close_if_due(db, p.id, signer=log_signer) is None
    assert governance.close_due(make_session, log_signer) == 0
    assert log_kinds(db).count("proposal.closed") == 1


def test_not_due_is_not_closed(db, log_signer, people):
    p = open_(db, log_signer, people["board"])
    assert governance.close_if_due(db, p.id, signer=log_signer) is None
    assert db.get(Proposal, p.id).status == "open"


def test_closer_loop_closes_due_proposals(db, log_signer, people, make_session):
    p = open_(db, log_signer, people["board"], now=utcnow() - timedelta(days=4))

    async def run_briefly():
        task = asyncio.create_task(governance.run_closer(make_session, log_signer, interval=0.01))
        for _ in range(500):
            await asyncio.sleep(0.01)
            with make_session() as s:
                if s.get(Proposal, p.id).status == "closed":
                    break
        task.cancel()

    asyncio.run(run_briefly())
    db.expire_all()
    assert db.get(Proposal, p.id).status == "closed"


# --- cancelling --------------------------------------------------------------


def test_board_cancels_with_a_reason(db, log_signer, people, received):
    p = open_(db, log_signer, people["anna"])
    governance.cancel_proposal(
        db, people["admin"], p.id, "  Duplicate of an earlier proposal ", signer=log_signer,
        channel="web",
    )  # fmt: skip
    db.commit()
    db.refresh(p)
    assert (p.status, p.cancel_reason) == ("cancelled", "Duplicate of an earlier proposal")
    assert p.cancelled_at is not None
    assert p.closed_at is None
    entry = db.scalars(select(DecisionLog).where(DecisionLog.kind == "proposal.cancelled")).one()
    assert entry.actor_user_id == people["admin"].id
    assert entry.payload_json["reason"] == "Duplicate of an earlier proposal"
    assert received[-1].kind == "proposal.cancelled"


def test_cancel_rules(db, log_signer, people):
    p = open_(db, log_signer, people["anna"])
    with pytest.raises(NotAllowed, match="may not cancel votes"):
        governance.cancel_proposal(db, people["anna"], p.id, "No", signer=log_signer, channel="web")
    with pytest.raises(GovernanceError, match="reason can't be empty"):
        governance.cancel_proposal(db, people["board"], p.id, " ", signer=log_signer, channel="web")
    with pytest.raises(GovernanceError, match="at most 500"):
        governance.cancel_proposal(
            db, people["board"], p.id, "x" * 501, signer=log_signer, channel="web"
        )
    governance.cancel_proposal(db, people["board"], p.id, "Oops", signer=log_signer, channel="web")
    db.commit()
    with pytest.raises(GovernanceError, match="already cancelled"):
        governance.cancel_proposal(
            db, people["board"], p.id, "Again", signer=log_signer, channel="web"
        )


# --- tally -------------------------------------------------------------------


@pytest.mark.parametrize(
    ("counts", "abstained", "eligible", "quorum", "threshold", "outcome", "winner"),
    [
        ({1: 0, 2: 0}, 0, 4, None, 50, "no_votes", None),
        ({1: 0, 2: 0}, 3, 4, None, 50, "no_votes", None),
        # More than 50 %: 1 of 1 passes, 2 of 4 doesn't, 3 of 5 does.
        ({1: 1, 2: 0}, 0, 9, None, 50, "decided", 1),
        ({1: 2, 2: 1, 3: 1}, 0, 4, None, 50, "below_threshold", None),
        ({1: 3, 2: 1, 3: 1}, 0, 5, None, 50, "decided", 1),
        # Abstentions are not votes cast: 1 Yes + 3 abstain passes.
        ({1: 1, 2: 0}, 3, 4, None, 50, "decided", 1),
        # Ties are never a decision, whatever the threshold.
        ({1: 2, 2: 2}, 0, 4, None, 50, "tie", None),
        ({1: 1, 2: 1, 3: 1}, 0, 3, None, 0, "tie", None),
        # Quorum, if a community sets one: abstentions count as voters.
        ({1: 2, 2: 0}, 0, 4, 50, 50, "decided", 1),
        ({1: 1, 2: 0}, 0, 4, 50, 50, "no_quorum", None),
        ({1: 1, 2: 0}, 1, 4, 50, 50, "decided", 1),
        ({1: 2, 2: 0}, 0, 5, 50, 50, "no_quorum", None),
        # Exact decimals: 2 of 3 is 66.666… %, more than 66.66 but not 66.67.
        ({1: 2, 2: 1}, 0, 3, None, Decimal("66.67"), "below_threshold", None),
        ({1: 2, 2: 1}, 0, 3, None, Decimal("66.66"), "decided", 1),
        ({1: 3, 2: 2}, 0, 5, None, 60, "below_threshold", None),
        ({1: 3, 2: 2}, 0, 5, None, Decimal("59.99"), "decided", 1),
        ({1: 4, 2: 0}, 0, 4, None, Decimal("99.99"), "decided", 1),
    ],
)
def test_tally(counts, abstained, eligible, quorum, threshold, outcome, winner):
    q = None if quorum is None else Decimal(quorum)
    result = governance.tally(counts, eligible, q, Decimal(threshold), abstained)
    assert (result.outcome, result.option_id) == (outcome, winner)
    assert result.decided is (outcome == "decided")
    assert result.cast == sum(counts.values())
    assert result.turnout == result.cast + abstained


@pytest.mark.parametrize(("counts", "rule", "outcome"), [
    ({1: 2, 2: 1}, "two_thirds", "decided"),  # 2 of 3 is exactly two thirds
    ({1: 3, 2: 2}, "two_thirds", "below_threshold"),
    ({1: 200, 2: 100}, "two_thirds", "decided"),
    ({1: 3, 2: 0}, "unanimous", "decided"),
    ({1: 2, 2: 1}, "unanimous", "below_threshold"),
    ({1: 3, 2: 1}, "three_quarters", "decided"),
    ({1: 2, 2: 1}, "three_quarters", "below_threshold"),
    ({1: 2, 2: 2}, "more_than_half", "tie"),
    ({1: 2, 2: 1, 3: 1}, "more_than_half", "below_threshold"),  # 2 of 4 is half
    ({1: 3, 2: 2}, "more_than_half", "decided"),
])  # fmt: skip
def test_tally_by_rule(counts, rule, outcome):
    assert governance.tally(counts, 9, None, rule, 1).outcome == outcome


# --- the log tells the same story as the tables -----------------------------


def test_a_secret_vote_logs_turnout_and_counts_but_no_choices(db, log_signer, people):
    p = open_(db, log_signer, people["board"], options=("Buy", "Rent", "Wait"), secret=True)
    vote(db, log_signer, people["anna"], p, 1)
    vote(db, log_signer, people["ben"], p, 3)
    vote(db, log_signer, people["admin"], p, 2)
    vote(db, log_signer, people["board"], p, ABSTAIN)  # everyone voted: closes

    assert [k for k in log_kinds(db) if k.startswith(("proposal.", "vote."))] == [
        "proposal.opened", "vote.cast", "vote.cast", "vote.cast", "vote.cast", "proposal.closed",
    ]  # fmt: skip
    option_ids = {o.id for o in p.options}
    for e in log_of(db, "vote.cast"):
        assert not {"option_id", "label", "vote_id"} & set(e)
        text = json.dumps(e)
        assert not any(label in text for label in ("Buy", "Rent", "Wait"))
        assert not option_ids & {v for v in e.values() if isinstance(v, int)} - {
            e["proposal_id"], e["member_id"]
        }  # fmt: skip
    closed = log_of(db, "proposal.closed")[0]
    assert (closed["turnout"], closed["eligible"]) == (4, 4)
    assert closed["outcome"] == governance.result(db, p).outcome == "tie"
    assert decision_log.verify_db(db).ok


def test_an_open_vote_is_recounted_vote_by_vote_from_the_log(db, log_signer, people):
    p = open_(db, log_signer, people["board"], options=("Buy", "Rent", "Wait"))
    vote(db, log_signer, people["anna"], p, 1)
    vote(db, log_signer, people["ben"], p, 3)
    vote(db, log_signer, people["anna"], p, 2)
    vote(db, log_signer, people["admin"], p, 2)
    vote(db, log_signer, people["board"], p, ABSTAIN)  # everyone voted: closes

    assert [k for k in log_kinds(db) if k.startswith(("proposal.", "vote."))] == [
        "proposal.opened", "vote.cast", "vote.cast", "vote.changed", "vote.cast", "vote.cast",
        "proposal.closed",
    ]  # fmt: skip
    last = {}
    for e in log_of(db, "vote.cast") + log_of(db, "vote.changed"):
        last[e["member_id"]] = e["option_id"]
    closed = log_of(db, "proposal.closed")[0]
    counts = {t["option_id"]: t["votes"] for t in closed["tally"]}
    assert counts == {o.id: list(last.values()).count(o.id) for o in p.options}
    assert closed["abstained"] == list(last.values()).count(None) == 1
    assert (closed["outcome"], closed["outcome_option_id"]) == ("decided", p.options[1].id)
    assert decision_log.verify_db(db).ok


def test_failed_step_leaves_no_log_entry(db, log_signer, people):
    p = open_(db, log_signer, people["board"])
    before = log_kinds(db)
    with pytest.raises(GovernanceError):
        governance.cast_vote(db, people["anna"], p.id, 999_999, signer=log_signer, channel="web")
    db.rollback()
    assert log_kinds(db) == before


# --- events ------------------------------------------------------------------


def test_events_go_out_after_commit_only(db, log_signer, people, received):
    governance.open_proposal(
        db, people["anna"], "Q?", ("A", "B"), days=3, signer=log_signer,
        channel="web",
    )  # fmt: skip
    assert received == []
    db.rollback()
    assert received == []
    p = open_(db, log_signer, people["anna"])
    assert [e.kind for e in received] == ["proposal.opened"]
    assert received[0].data["proposal_id"] == p.id
    assert received[0].data["options"] == ["Yes", "No"]
    assert received[0].data["secret"] is False


@pytest.mark.parametrize(
    ("opened", "days", "closes"),
    [
        ("2026-11-16 10:00:00", 1, "2026-11-17 23:59:00"),
        ("2026-11-16 10:00:00", 2, "2026-11-18 23:59:00"),
        ("2026-11-16 00:00:00", 1, "2026-11-17 23:59:00"),
        ("2026-11-16 23:59:00", 1, "2026-11-17 23:59:00"),  # exactly 24 hours
        ("2026-11-16 23:59:30", 1, "2026-11-18 23:59:00"),  # 23:59 next day is too soon
        ("2026-03-28 12:00:00", 1, "2026-03-29 23:59:00"),  # clocks change that night
    ],
)
def test_votes_close_at_the_end_of_the_day(opened, days, closes):
    start = datetime.fromisoformat(opened).replace(tzinfo=STOCKHOLM)
    end = governance.closing_time(start.astimezone(UTC), days, STOCKHOLM)
    assert end.tzinfo == UTC
    assert end.astimezone(STOCKHOLM).strftime("%Y-%m-%d %H:%M:%S") == closes
    assert end - start >= timedelta(days=days)
