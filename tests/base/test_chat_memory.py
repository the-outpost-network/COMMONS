"""The chats kept for the model: what is read back, for how long, and whose data it is.

A turn is kept as it was, tool calls included, and read back as the model's own
earlier turns; only the latest part fits, and it always starts with a person's
message. Chats older than the setting go, and a member's own chat goes with them and
is in their data export.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from sqlalchemy import func, select
from tests.conftest import SERVER

from app.base import chat_memory, members
from app.base.models import ChatMessage, ConfigKV

NOW = datetime(2026, 12, 13, 20, 0, tzinfo=UTC)


def turn(n: int) -> list:
    return [
        HumanMessage(f"question {n}"),
        AIMessage("", tool_calls=[{"name": "look_up", "args": {"words": "saw"}, "id": f"c{n}"}]),
        ToolMessage("The saw is in the shed.", tool_call_id=f"c{n}", name="look_up"),
        AIMessage(f"answer {n}"),
    ]


def test_a_turn_is_read_back_as_it_was(db, log_signer):
    nora = members.add_member(db, f"@nora:{SERVER}", "Nora", signer=log_signer)
    thread = chat_memory.private_thread(nora)
    chat_memory.remember(db, thread, nora, turn(1), NOW)
    (asked, called, answered, said) = chat_memory.earlier(db, thread, NOW)
    assert asked.content == "question 1"
    assert called.tool_calls[0]["name"] == "look_up"
    assert (answered.content, answered.tool_call_id) == ("The saw is in the shed.", "c1")
    assert said.content == "answer 1"
    assert chat_memory.earlier(db, chat_memory.room_thread("!other"), NOW) == []


def test_only_the_latest_fits_and_it_starts_with_a_person(db, log_signer):
    nora = members.add_member(db, f"@nora:{SERVER}", "Nora", signer=log_signer)
    thread = chat_memory.private_thread(nora)
    for n in range(60):
        chat_memory.remember(db, thread, nora, turn(n), NOW)
    read = chat_memory.earlier(db, thread, NOW)
    assert read[0].type == "human"
    assert read[-1].content == "answer 59"
    assert "question 0" not in str(read)


def test_old_chats_go(db, log_signer):
    nora = members.add_member(db, f"@nora:{SERVER}", "Nora", signer=log_signer)
    db.add(ConfigKV(key=chat_memory.SETTINGS_KEY, value_json={"kept_days": 2}))
    thread = chat_memory.private_thread(nora)
    chat_memory.remember(db, thread, nora, turn(1), NOW - timedelta(days=3))
    assert chat_memory.earlier(db, thread, NOW) == []
    chat_memory.remember(db, thread, nora, turn(2), NOW)
    assert db.scalar(select(func.count()).select_from(ChatMessage)) == 4


def test_a_members_chat_goes_with_them_and_is_in_their_export(db, log_signer):
    nora = members.add_member(db, f"@nora:{SERVER}", "Nora", signer=log_signer)
    ada = members.add_member(db, f"@ada:{SERVER}", "Ada", ("admin",), signer=log_signer)
    chat_memory.remember(db, chat_memory.private_thread(nora), nora, turn(1), NOW)
    chat_memory.remember(db, chat_memory.room_thread("!room"), nora, turn(2), NOW)
    chat_memory.remember(db, chat_memory.room_thread("!room"), ada, turn(3), NOW)
    exported = chat_memory.export(db, nora)
    assert [m["data"]["content"] for m in exported][:2] == ["question 1", ""]
    assert "question 2" in str(exported)
    assert "question 3" not in str(exported)
    members.delete_member(db, nora, ada)
    left = db.scalars(select(ChatMessage.message)).all()
    assert "question 1" not in str(left)
    assert "question 2" not in str(left)
    assert "question 3" in str(left)


def test_a_nul_character_is_left_out(db, log_signer):
    nora = members.add_member(db, f"@nora:{SERVER}", "Nora", signer=log_signer)
    thread = chat_memory.private_thread(nora)
    chat_memory.remember(db, thread, nora, [HumanMessage("a\x00b")], NOW)
    assert chat_memory.earlier(db, thread, NOW)[0].content == "ab"
