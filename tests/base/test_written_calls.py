"""Tool calls SmolLM3 writes as text instead of marking them with <tool_call>."""

from __future__ import annotations

import pytest
from tests.conftest import INTERNAL_TOKEN, SERVER, says

from app.base.written_calls import written_calls

NAMES = {"vote", "log_entry", "look_up"}


@pytest.mark.parametrize(
    "text",
    [
        '{"name": "vote", "arguments": {"vote_number": 1, "choice": "Yes"}}',
        '\n{"name": "vote", "arguments": {"vote_number": 1, "choice": "Yes"}}}',
        '<tools>\n{"name": "vote", "arguments": {"vote_number": 1, "choice": "Yes"}}\n</tools>',
        "Sure, here it is:\n\n{'name': 'vote', 'arguments': {'vote_number': 1, 'choice': 'Yes'}}",
        '{"name": "vote", "arguments": "{\\"vote_number\\": 1, \\"choice\\": \\"Yes\\"}"}',
    ],
)
def test_a_written_call_is_read(text):
    [call] = written_calls(text, NAMES)
    assert (call["name"], call["args"]) == ("vote", {"vote_number": 1, "choice": "Yes"})
    assert call["id"]


def test_several_calls_are_read_in_order():
    text = (
        '{"name": "look_up", "arguments": {"words": "logs"}}\n'
        '{"name": "log_entry", "arguments": {}}'
    )
    assert [c["name"] for c in written_calls(text, NAMES)] == ["look_up", "log_entry"]


@pytest.mark.parametrize(
    "text",
    [
        "The water tank is at 650 litres.",
        '{"name": "delete_everything", "arguments": {}}',  # not a tool it was given
        '{"name": "vote", "arguments": [1, "Yes"]}',
        '{"resource": "water", "amount": 650}',
        "{unbalanced",
        '{"name": "vote", "arguments": "not json"}',
    ],
)
def test_anything_else_stays_text(text):
    assert written_calls(text, NAMES) == []


def test_the_agent_runs_a_call_written_as_text(client, nora, fake_model):
    fake_model.take(
        says('{"name": "my_profile", "arguments": {}}'),
        says("You are Nora."),
    )
    r = client.post(
        "/internal/assistant",
        json={"sender": f"@nora:{SERVER}", "room_id": f"!dm:{SERVER}", "text": "who am I?"},
        headers={"Authorization": f"Bearer {INTERNAL_TOKEN}"},
    )
    assert r.json()["reply"] == "You are Nora."
    assert "Nora" in fake_model.tool_results()[0]
