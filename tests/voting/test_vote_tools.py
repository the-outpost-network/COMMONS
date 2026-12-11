"""The voting tools in the chat: see votes, vote, draft one and open it once the member
has seen the draft, cancel one, as the member."""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal

import pytest
from sqlalchemy import delete, func, select
from tests.conftest import INTERNAL_TOKEN, SERVER, VOTING, calls, says

from app.base import members
from app.base.models import ChatDraft, ConfigKV, DecisionLog, Role, RolePermission, utcnow
from app.i18n import en
from app.voting import governance
from app.voting.models import Proposal, Vote
from app.voting.permissions import PROPOSE

ANNA = f"@anna:{SERVER}"
BEN = f"@ben:{SERVER}"
CARA = f"@cara:{SERVER}"
ROOM = f"!dm:{SERVER}"
AUTH = {"Authorization": f"Bearer {INTERNAL_TOKEN}"}


@pytest.fixture
def people(db, log_signer):
    db.add(ConfigKV(key="voting", value_json=VOTING))
    found = {
        name: members.add_member(db, f"@{name}:{SERVER}", name.title(), (), signer=log_signer)
        for name in ("anna", "ben", "cara")
    }
    db.commit()
    return found


def open_vote(db, signer, member, question="Buy a new pump?", options=("Yes", "No")):
    p = governance.open_proposal(
        db, member, question, options, vote_type_slug="rules", signer=signer, channel="web"
    )
    db.commit()
    return p


def board_member(db, log_signer, member):
    members.grant_role(db, member, "board", None, signer=log_signer, channel="web")
    db.commit()


def post(client, sender=BEN, direct=True, text="…", history=()):
    body = {"sender": sender, "room_id": ROOM, "text": text, "direct": direct,
            "history": list(history)}  # fmt: skip
    r = client.post("/internal/assistant", json=body, headers=AUTH)
    assert r.status_code == 200, r.text
    return r.json()["reply"]


def use(client, fake_model, tool: str, sender=BEN, direct=True, **args) -> str:
    """The model calls `tool` once for `sender`; what the tool told the model."""
    fake_model.steps.clear()
    fake_model.take(calls(tool, **args), says("Done."))
    post(client, sender, direct)
    return fake_model.tool_results()[-1]


def offered(client, fake_model, sender=BEN, direct=True) -> list[str]:
    fake_model.steps.clear()
    fake_model.take(says("Hi."))
    post(client, sender, direct)
    return fake_model.tools[-1]


def ballot(client, fake_model, sender=BEN, **args) -> str:
    """A vote through the tool: its confirmation is the reply, written by code."""
    fake_model.steps.clear()
    fake_model.take(calls("vote", **args))
    return post(client, sender)


def start(client, fake_model, sender=BEN, **args) -> str:
    """The member's draft in one message, opened after their yes in the next."""
    drafted = use(client, fake_model, "draft_vote", sender, **args)
    if not drafted.startswith("Not open yet"):
        return drafted
    return use(client, fake_model, "open_vote", sender)


def ballots(db, member=None):
    query = select(Vote).where(Vote.superseded_at.is_(None))
    if member is not None:
        query = query.where(Vote.user_id == member.id)
    db.expire_all()
    return list(db.scalars(query))


def proposals(db):
    db.expire_all()
    return db.scalars(select(Proposal).order_by(Proposal.id)).all()


def type_named(*, amount: bool) -> str:
    return next(t["name"] for t in VOTING["types"] if bool(t.get("amount")) is amount)


# --- which tools -----------------------------------------------------------------------


def test_who_is_offered_which_voting_tool(client, db, log_signer, people, fake_model):
    direct = offered(client, fake_model)
    assert {"votes", "vote", "draft_vote", "open_vote"} <= set(direct)
    assert "cancel_vote" not in direct
    # In a shared room a ballot would show the choice: there is no vote tool there.
    room = offered(client, fake_model, direct=False)
    assert "votes" in room
    assert "vote" not in room
    board_member(db, log_signer, people["cara"])
    assert "cancel_vote" in offered(client, fake_model, CARA)


def test_draft_vote_names_the_vote_types(client, db, people, fake_model):
    offered(client, fake_model)
    types = ", ".join(t["name"] for t in VOTING["types"])
    assert fake_model.described["draft_vote"].endswith(en.CHAT_PROPOSE_TYPES.format(types=types))


# --- votes ------------------------------------------------------------------------------


def test_votes_show_my_choice_only_in_a_direct_chat(client, db, log_signer, people, fake_model):
    assert use(client, fake_model, "votes") == en.VOTE_CHAT_NONE
    p = open_vote(db, log_signer, people["anna"])
    ballot(client, fake_model, vote_number=p.id, choice="Yes")
    direct = use(client, fake_model, "votes")
    assert f"Vote #{p.id}: Buy a new pump?" in direct
    assert "Your vote: Yes" in direct
    room = use(client, fake_model, "votes", direct=False)
    assert "Buy a new pump?" in room
    assert "Your vote" not in room


# --- vote -------------------------------------------------------------------------------


@pytest.mark.parametrize(("choice", "position"), [("Yes", 1), ("no", 2), ("2", 2), ("“Yes”", 1)])
def test_a_vote_is_recorded_like_on_the_web(
    client, db, log_signer, people, fake_model, choice, position
):
    p = open_vote(db, log_signer, people["anna"])
    label = p.options[position - 1].label
    reply = ballot(client, fake_model, vote_number=p.id, choice=choice)
    assert reply.startswith(f"Recorded your vote: {label} on “Buy a new pump?”.")
    assert len(fake_model.seen) == 1  # the confirmation is code's, not the model's
    (b,) = ballots(db, people["ben"])
    assert (b.channel, b.option_id) == ("matrix", p.options[position - 1].id)
    entry = db.scalar(select(DecisionLog).where(DecisionLog.kind == "vote.cast"))
    assert entry.payload_json["channel"] == "matrix"
    assert label not in str(entry.payload_json)


def test_a_vote_can_be_changed_and_abstained(client, db, log_signer, people, fake_model):
    p = open_vote(db, log_signer, people["anna"])
    ballot(client, fake_model, vote_number=p.id, choice="Yes")
    ballot(client, fake_model, vote_number=p.id, choice="abstain")
    (b,) = ballots(db, people["ben"])
    assert b.option_id is None
    assert db.scalar(select(func.count()).select_from(Vote)) == 2


@pytest.mark.parametrize(
    ("number", "choice", "expected"),
    [(None, "maybe", en.VOTE_CHAT_NO_OPTION), (None, "3", en.VOTE_CHAT_NO_OPTION),
     (999, "Yes", en.VOTE_CHAT_NOT_OPEN.format(id=999))],
)  # fmt: skip
def test_an_unclear_vote_records_nothing(
    client, db, log_signer, people, fake_model, number, choice, expected
):
    p = open_vote(db, log_signer, people["anna"])
    assert expected in ballot(client, fake_model, vote_number=number or p.id, choice=choice)
    assert ballots(db) == []


def test_no_vote_in_a_shared_room_even_if_the_model_tries(
    client, db, log_signer, people, fake_model
):
    p = open_vote(db, log_signer, people["anna"])
    result = use(client, fake_model, "vote", direct=False, vote_number=p.id, choice="Yes")
    assert "vote" in result  # an unknown tool, told to the model
    assert ballots(db) == []


def test_direct_defaults_to_false(client, db, log_signer, people, fake_model):
    p = open_vote(db, log_signer, people["anna"])
    fake_model.take(calls("vote", vote_number=p.id, choice="Yes"), says("Done."))
    body = {"sender": BEN, "room_id": ROOM, "text": "vote yes"}
    assert client.post("/internal/assistant", json=body, headers=AUTH).status_code == 200
    assert ballots(db) == []


def test_the_last_vote_closes_and_says_so(client, db, log_signer, people, fake_model):
    p = open_vote(db, log_signer, people["anna"])
    ballot(client, fake_model, ANNA, vote_number=p.id, choice="Yes")
    ballot(client, fake_model, BEN, vote_number=p.id, choice="Yes")
    assert "now closed" in ballot(client, fake_model, CARA, vote_number=p.id, choice="No")


def test_ballots_never_reach_the_model_but_vote_messages_do(
    client, db, log_signer, people, fake_model
):
    p = open_vote(db, log_signer, people["anna"])
    history = [
        {"role": "user", "text": "I vote yes on the pump"},
        {"role": "assistant", "text": "Recorded your vote: Yes on “Buy a new pump?”. You can …"},
        {"role": "assistant", "text": f"\U0001f5f3️ New vote #{p.id}\nBuy a new pump?"},
        {"role": "user", "text": "hello there"},
    ]
    fake_model.take(says("Hi."))
    post(client, text="how are you?", history=history)
    read = str(fake_model.seen[-1])
    assert "hello there" in read
    assert "Buy a new pump?" in read  # what a vote is about is no secret
    for private in ("I vote yes", "Recorded your vote"):
        assert private not in read


# --- draft_vote and open_vote ---------------------------------------------------------------


def test_a_draft_opens_nothing_and_says_what_it_would_be(client, db, people, fake_model):
    result = use(client, fake_model, "draft_vote", question="Where do we celebrate new year?",
                 options="Sauna, Big kitchen")  # fmt: skip
    assert result.startswith("Not open yet. The draft: “Where do we celebrate new year?”")
    assert "Sauna / Big kitchen" in result
    assert proposals(db) == []
    assert db.scalar(select(func.count()).select_from(DecisionLog).where(
        DecisionLog.kind == "proposal.opened")) == 0  # fmt: skip


def test_open_vote_opens_the_draft_after_the_members_next_message(client, db, people, fake_model):
    use(client, fake_model, "draft_vote", question="Where do we celebrate new year?",
        options="Sauna, Big kitchen", anonymous=True)  # fmt: skip
    result = use(client, fake_model, "open_vote")
    (p,) = proposals(db)
    assert result.startswith(f"Opened vote #{p.id}: “Where do we celebrate new year?”")
    assert "Sauna / Big kitchen" in result
    assert (p.created_by, p.anonymous) == (people["ben"].id, True)
    assert [o.label for o in p.options] == ["Sauna", "Big kitchen"]
    assert use(client, fake_model, "open_vote") == en.CHAT_PROPOSE_NO_DRAFT  # used up


def test_a_draft_never_opens_in_the_message_that_wrote_it(client, db, people, fake_model):
    """However wrong the model reads a message, a vote can't go to everyone before the
    member has seen it."""
    fake_model.steps.clear()
    fake_model.take(
        calls("draft_vote", question="Buy another theater?"), calls("open_vote"), says("Done.")
    )
    post(client)
    assert fake_model.tool_results()[-1] == en.CHAT_PROPOSE_NOT_SEEN
    assert proposals(db) == []


def test_open_vote_without_a_draft_opens_nothing(client, db, people, fake_model):
    assert use(client, fake_model, "open_vote") == en.CHAT_PROPOSE_NO_DRAFT
    assert proposals(db) == []


def test_only_the_members_own_latest_draft_opens(client, db, people, fake_model):
    use(client, fake_model, "draft_vote", question="Buy a new pump?")
    use(client, fake_model, "draft_vote", question="Buy two new pumps?")
    assert use(client, fake_model, "open_vote", ANNA) == en.CHAT_PROPOSE_NO_DRAFT
    use(client, fake_model, "open_vote")
    assert [p.question for p in proposals(db)] == ["Buy two new pumps?"]


def test_a_draft_from_yesterday_does_not_open(client, db, people, fake_model):
    use(client, fake_model, "draft_vote", question="Buy a new pump?")
    draft = db.scalar(select(ChatDraft))
    draft.created_at = utcnow() - timedelta(days=1, minutes=1)
    db.commit()
    assert use(client, fake_model, "open_vote") == en.CHAT_PROPOSE_NO_DRAFT
    assert proposals(db) == []


def test_without_options_it_is_yes_or_no(client, db, people, fake_model):
    start(client, fake_model, question="Buy another theatre?", options="only one")
    (p,) = proposals(db)
    assert [o.label for o in p.options] == list(en.VOTES_DEFAULT_OPTIONS)


def test_the_reason_and_amount_are_kept(client, db, people, fake_model):
    start(client, fake_model, question="Buy a second chainsaw?",
          vote_type=type_named(amount=True), reason="the old one keeps breaking",
          amount=6000)  # fmt: skip
    (p,) = proposals(db)
    assert (p.amount, p.why) == (Decimal(6000), "the old one keeps breaking")


def test_an_amount_only_counts_for_a_vote_type_with_one(client, db, people, fake_model):
    start(client, fake_model, question="Paint the barn?",
          vote_type=type_named(amount=False), amount=500)  # fmt: skip
    assert proposals(db)[0].amount is None


def test_the_same_question_is_not_opened_twice(client, db, people, fake_model):
    start(client, fake_model, question="Buy a new pump?")
    assert "already open" in use(client, fake_model, "draft_vote", question="buy a new pump?")
    assert use(client, fake_model, "draft_vote", question="  ") == en.CHAT_PROPOSE_WHAT
    assert len(proposals(db)) == 1


def test_a_member_without_the_right_cannot_start_a_vote(client, db, log_signer, people, fake_model):
    use(client, fake_model, "draft_vote", question="Buy a new pump?")
    member = db.scalar(select(Role).where(Role.slug == "member"))
    db.execute(
        delete(RolePermission).where(
            RolePermission.role_id == member.id, RolePermission.permission == PROPOSE
        )
    )
    db.commit()
    tools = offered(client, fake_model)
    assert "draft_vote" not in tools
    assert "open_vote" not in tools
    use(client, fake_model, "open_vote")
    assert proposals(db) == []


# --- cancel_vote ---------------------------------------------------------------------------


def test_board_member_cancels_with_a_reason(client, db, log_signer, people, fake_model):
    p = open_vote(db, log_signer, people["anna"])
    board_member(db, log_signer, people["cara"])
    result = use(client, fake_model, "cancel_vote", CARA, vote_number=p.id,
                 reason="It is a duplicate")  # fmt: skip
    assert f"Cancelled vote #{p.id}" in result
    db.expire_all()
    assert (db.get(Proposal, p.id).status, db.get(Proposal, p.id).cancel_reason) == (
        "cancelled", "It is a duplicate"
    )  # fmt: skip
    entry = db.scalar(select(DecisionLog).where(DecisionLog.kind == "proposal.cancelled"))
    assert (entry.actor_user_id, entry.payload_json["channel"]) == (people["cara"].id, "matrix")


def test_cancelling_needs_a_reason_and_a_real_vote(client, db, log_signer, people, fake_model):
    p = open_vote(db, log_signer, people["anna"])
    board_member(db, log_signer, people["cara"])
    assert use(client, fake_model, "cancel_vote", CARA, vote_number=p.id, reason=" ") == (
        en.VOTE_CHAT_CANCEL_NO_REASON
    )
    assert use(client, fake_model, "cancel_vote", CARA, vote_number=999, reason="gone") == (
        en.VOTE_CHAT_CANCEL_UNKNOWN.format(id=999)
    )
    use(client, fake_model, "cancel_vote", CARA, vote_number=p.id, reason="first")
    again = use(client, fake_model, "cancel_vote", CARA, vote_number=p.id, reason="again")
    assert "already cancelled" in again


def test_an_ordinary_member_cannot_cancel_even_their_own_vote(
    client, db, log_signer, people, fake_model
):
    p = open_vote(db, log_signer, people["anna"])
    result = use(client, fake_model, "cancel_vote", ANNA, vote_number=p.id, reason="changed mind")
    assert "cancel_vote" in result  # not offered: an unknown tool, told to the model
    db.expire_all()
    assert db.get(Proposal, p.id).status == "open"


def test_a_deactivated_member_reaches_no_tool(client, db, log_signer, people, fake_model):
    p = open_vote(db, log_signer, people["anna"])
    people["ben"].deactivated_at = utcnow()
    db.commit()
    assert ballot(client, fake_model, vote_number=p.id, choice="Yes") == en.ASSISTANT_NOT_A_MEMBER
    assert ballots(db) == []


def test_look_up_finds_a_vote_by_its_words(client, db, log_signer, people, fake_model):
    p = open_vote(db, log_signer, people["anna"])
    result = use(client, fake_model, "look_up", words="the pump")
    assert result.startswith(f"- Vote #{p.id}: Buy a new pump?")
    assert "Yes / No" in result
