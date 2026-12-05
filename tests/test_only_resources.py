"""COMMONS with every feature switched off except Resources.

A feature that is off shows no pages, answers no chat requests and sends no
messages; the Base and the ledger work as before.
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from tests.conftest import INTERNAL_TOKEN, MODEL_ENTRY_TYPES, SERVER, sign_in

from app.base import features, members
from app.base.models import ConfigKV
from app.resources import categories
from app.resources.models import ResourceEntry

BASE = "https://commons.example.test"
AUTH = {"Authorization": f"Bearer {INTERNAL_TOKEN}"}
OFF = [name for name in features.INSTALLED if name != "resources"]


@pytest.fixture
def only_resources(db):
    for name in OFF:
        db.merge(ConfigKV(key=features.key(name), value_json=False))
    categories.create(
        db, categories.CategorySpec(slug="water", name="Water", unit="l", kind="stock")
    )
    db.commit()


@pytest.fixture
def admin(app, db, fake_matrix, log_signer, only_resources):
    member = members.add_member(db, f"@ada:{SERVER}", "Ada", ["admin"], signer=log_signer)
    db.commit()
    with TestClient(app, base_url=BASE) as browser:
        fake_matrix.user_id = member.matrix_user_id
        assert sign_in(browser, fake_matrix).status_code == 303
        yield browser


def say(client, text: str) -> str:
    r = client.post(
        "/internal/assistant",
        json={"sender": f"@ada:{SERVER}", "room_id": f"!dm:{SERVER}", "text": text},
        headers=AUTH,
    )
    assert r.status_code == 200, r.text
    return r.json()["reply"]


def test_the_board_and_the_log_are_all_the_menu_has(admin):
    page = admin.get("/").text
    assert 'href="/log"' in page
    for href in ('href="/calendar"', 'href="/proposals"', 'href="/me"'):
        assert href not in page
    settings = admin.get("/admin/resources").text
    assert 'href="/admin/members"' in settings
    assert 'href="/admin/bookable"' not in settings


@pytest.mark.parametrize(
    "path",
    ["/calendar", "/proposals", "/proposals/new", "/me", "/me/export.json", "/admin/bookable"],
)
def test_the_pages_of_features_that_are_off_are_not_there(admin, path):
    assert admin.get(path, follow_redirects=False).status_code == 404


def test_the_board_shows_no_vote_card(admin):
    assert 'id="open-vote"' not in admin.get("/").text


@pytest.mark.parametrize(
    ("method", "path"),
    [("GET", "/internal/notifications"), ("GET", "/internal/events"), ("POST", "/internal/votes")],
)
def test_nothing_goes_out_to_the_chat(admin, method, path):
    assert admin.request(method, path, headers=AUTH).status_code == 404


def test_the_chat_logs_but_offers_no_bookings_or_votes(admin, db, fake_llm):
    fake_llm.picks(
        "log_entry",
        resource="Water",
        entry_type=MODEL_ENTRY_TYPES["reading"],
        amount=900,
        unit="l",
        day="today",
        time=None,
        note=None,
    )
    reply = say(admin, "the water tank is at 900 l")
    assert reply.startswith("Logged: Water reading 900 l")
    assert [e.amount for e in db.query(ResourceEntry)] == [900]
    tools = fake_llm.calls[0][0]["content"]
    assert "- log_entry:" in tools
    for tool in ("book", "vote_on_open_proposal", "create_new_proposal"):
        assert f"- {tool}:" not in tools


def test_the_chat_answers_no_requests_of_features_that_are_off(admin):
    # The model is down, so only fixed phrasings answer; none of them for votes.
    assert "vote" not in say(admin, "which votes are open?").lower()
