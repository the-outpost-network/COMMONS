"""Starting a vote from chat: code keeps what the member said, shows it, and opens it on a yes."""

from __future__ import annotations

from decimal import Decimal

import pytest
from sqlalchemy import select
from tests.conftest import INTERNAL_TOKEN, SERVER, VOTING

from app.base import members
from app.base.assistant_tools import PROPOSE, VOTE
from app.base.models import ConfigKV, DecisionLog, utcnow
from app.i18n import en
from app.notifications.models import ChatNotification
from app.rentals import bookables
from app.voting.chat_proposal import agrees
from app.voting.models import Proposal

AUTH = {"Authorization": f"Bearer {INTERNAL_TOKEN}"}
BEN = f"@ben:{SERVER}"
QUESTION = "Should we buy another theatre?"
ASKED = "I want to create a proposal whether we should buy another theatre"


@pytest.fixture
def ben(db, log_signer):
    db.add(ConfigKV(key="voting", value_json=VOTING))
    member = members.add_member(db, BEN, "Ben", (), signer=log_signer)
    members.add_member(db, f"@anna:{SERVER}", "Anna", (), signer=log_signer)
    bookables.create(db, bookables.ThingSpec(name="Theatre", type="space"))
    db.commit()
    return member


def type_named(*, amount: bool) -> str:
    return next(t["name"] for t in VOTING["types"] if bool(t.get("amount")) is amount)


def say(client, text, history=()):
    body = {"sender": BEN, "room_id": "!dm:x", "text": text, "direct": True,
            "history": [{"role": r, "text": t} for r, t in history]}  # fmt: skip
    r = client.post("/internal/assistant", json=body, headers=AUTH)
    assert r.status_code == 200, r.text
    return r.json()["reply"]


def proposals(db):
    db.expire_all()
    return db.scalars(select(Proposal).order_by(Proposal.id)).all()


def picks(fake_llm, question=QUESTION, *, amount_type=False, **slots):
    fake_llm.picks(PROPOSE, question=question, vote_type=type_named(amount=amount_type), **slots)


def test_the_vote_is_shown_and_opens_only_on_a_yes(client, db, fake_llm, ben):
    picks(fake_llm)
    shown = say(client, ASKED)
    assert QUESTION in shown
    assert "Options: Yes / No" in shown
    assert shown.endswith("Shall I open it? (yes/no)")
    assert proposals(db) == []
    assert say(client, "yes").startswith("Opened vote #")
    (p,) = proposals(db)
    assert (p.question, p.created_by, p.status) == (QUESTION, ben.id, "open")
    assert [o.label for o in p.options] == ["Yes", "No"]
    opened = db.scalars(select(DecisionLog).where(DecisionLog.kind == "proposal.opened")).one()
    assert opened.payload_json["channel"] == "matrix"
    assert db.scalars(select(ChatNotification).where(ChatNotification.kind == "opened")).all()


def test_no_opens_nothing(client, db, fake_llm, ben):
    picks(fake_llm)
    say(client, ASKED)
    assert say(client, "no") == en.CHAT_PROPOSE_DECLINED
    say(client, "yes")
    assert proposals(db) == []


@pytest.mark.parametrize(
    ("text", "opens"),
    [
        ("yes, open it please", True),
        ("looks good", True),
        ("yes but make it 2 theatres", False),
        ("ok, and how long does it run?", False),
        ("hmm, a theatre", False),
        ("good, except the question", False),
    ],
)
def test_only_plain_agreement_opens_a_vote(client, db, fake_llm, ben, text, opens):
    """Whatever the model reads into it: an open vote can't be taken back quietly."""
    assert agrees(text) is opens
    picks(fake_llm)
    say(client, ASKED)
    fake_llm.picks("confirm")
    say(client, text)
    assert len(proposals(db)) == (1 if opens else 0)


def test_the_reason_and_amount_come_from_the_member(client, db, fake_llm, ben):
    picks(fake_llm, "Should we buy a second chainsaw?", amount_type=True, amount=6000,
          reason_the_member_gave="the old one keeps breaking")  # fmt: skip
    say(client, "start a vote: buy a second chainsaw for 6000 because the old one keeps breaking")
    say(client, "yes")
    (p,) = proposals(db)
    assert (p.amount, p.why) == (Decimal(6000), "the old one keeps breaking")


def test_what_the_model_made_up_is_left_out(client, db, fake_llm, ben):
    picks(
        fake_llm,
        amount_type=True,
        amount=90000,
        reason_the_member_gave="More capacity for concerts and guests",
        options=["Yes", "Only if cheap"],
    )
    shown = say(client, ASKED)
    assert "90,000" not in shown
    assert "concerts" not in shown
    assert "Options: Yes / No" in shown
    assert en.VOTES_AMOUNT_UNKNOWN in shown


def test_a_question_nobody_asked_is_not_proposed(client, db, fake_llm, ben):
    picks(fake_llm, "Ban smoking everywhere tomorrow?")
    assert say(client, "let's do another vote") == en.CHAT_PROPOSE_WHAT
    assert proposals(db) == []


def test_own_options_and_staying_anonymous(client, db, fake_llm, ben):
    picks(fake_llm, "Where do we celebrate new year?", options=["Sauna", "Big kitchen"])
    shown = say(client, "ask anonymously where we celebrate new year: sauna or big kitchen")
    assert "Options: Sauna / Big kitchen" in shown
    assert en.CHAT_PROPOSE_ANONYMOUS in shown
    say(client, "yes")
    (p,) = proposals(db)
    assert p.anonymous is True


def test_the_same_question_is_not_opened_twice(client, db, fake_llm, ben):
    for _ in range(2):
        picks(fake_llm)
    say(client, ASKED)
    say(client, "yes")
    assert "already open" in say(client, ASKED)
    assert len(proposals(db)) == 1


def test_a_member_deactivated_meanwhile_opens_nothing(client, db, fake_llm, ben):
    picks(fake_llm)
    say(client, ASKED)
    ben.deactivated_at = utcnow()
    db.commit()
    assert say(client, "yes") == en.ASSISTANT_NOT_A_MEMBER
    assert proposals(db) == []


def test_asking_for_the_same_thing_twice_means_another_look(client, db, fake_llm, ben):
    """Found live: COMMONS asked five times when the member needs the theatre."""
    fake_llm.picks("book", bookable="Theatre")
    when = en.CHAT_BOOK_WHEN.format(name="Theatre")
    assert say(client, "if we should buy another theatre") == when
    fake_llm.picks("book", bookable="Theatre")
    picks(fake_llm)
    assert QUESTION in say(client, "no, a vote on buying another theatre", [("assistant", when)])
    assert fake_llm.calls[-1] != fake_llm.calls[-2]
    assert "- book:" not in fake_llm.calls[-1][0]["content"]


def test_the_question_is_only_the_question(client, db, fake_llm, ben):
    picks(fake_llm, "Should we buy another theatre? (Yes / No) - Ben's proposal for a vote")
    assert "\u201cShould we buy another theatre?\u201d" in say(client, ASKED)


def test_a_vote_on_something_else_is_no_ballot(client, db, fake_llm, log_signer, ben):
    """Found with the real model: "start a vote on a chainsaw" became a yes to the van."""
    picks(fake_llm, "Should we buy another van?")
    say(client, "let's vote on another van")
    say(client, "yes")
    (van,) = proposals(db)
    fake_llm.picks(VOTE, vote_ref=van.id, vote_choice="Yes")
    picks(fake_llm, "Should we buy a second chainsaw?")
    text = "can you start a vote: should we buy a second chainsaw, the old one keeps breaking"
    assert "Should we buy a second chainsaw?" in say(client, text)
    system, chat = fake_llm.calls[-1]
    assert f"- {VOTE}:" not in system["content"]
    assert "another van" not in chat["content"]  # it would copy it into the new question


def test_a_thing_nobody_mentioned_is_not_asked_about(client, db, fake_llm, ben):
    """Found with the real model: "half a cubic metre" of firewood became a wood splitter."""
    bookables.create(db, bookables.ThingSpec(name="Wood splitter", type="tool"))
    db.commit()
    fake_llm.picks("book", bookable="Wood splitter")
    fake_llm.says("Of firewood?")
    assert say(client, "half a cubic metre") == "Of firewood?"


def test_a_price_makes_it_a_vote_about_spending(client, db, fake_llm, ben):
    picks(fake_llm, "Should we buy a second chainsaw?", amount=6000)
    assert "6,000 SEK" in say(client, "vote on buying a second chainsaw for 6000 SEK")
