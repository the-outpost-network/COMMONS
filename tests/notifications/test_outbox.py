"""Private messages: when they go out, and what a member switched off."""

from __future__ import annotations

from datetime import date, datetime, time, timedelta

import pytest
from tests.conftest import INTERNAL_TOKEN, SERVER, says

from app.base import community, members
from app.base.models import utcnow
from app.notifications import feed, outbox
from app.notifications.models import Notification, NotificationPreference

AUTH = {"Authorization": f"Bearer {INTERNAL_TOKEN}"}


def offered(client) -> list[dict]:
    r = client.get("/internal/notifications", headers=AUTH)
    assert r.status_code == 200, r.text
    return r.json()["items"]


def local(db, day: date, hh: int, mm: int = 0) -> datetime:
    return datetime.combine(day, time(hh, mm), community.timezone(db))


@pytest.mark.quiet_hours
def test_quiet_hours_move_a_message_to_the_morning(db):
    assert outbox.quiet_hours(db) == ("22:00", "08:00")
    day = date(2026, 12, 9)
    morning = local(db, day + timedelta(days=1), 8)
    assert outbox.send_time(db, local(db, day, 23, 30)) == morning
    assert outbox.send_time(db, local(db, day + timedelta(days=1), 6)) == morning
    noon = local(db, day, 12)
    assert outbox.send_time(db, noon) == noon


@pytest.mark.quiet_hours
def test_nothing_goes_out_during_the_quiet_hours(client, db, nora):
    tonight = local(db, utcnow().astimezone(community.timezone(db)).date() + timedelta(days=1), 23)
    welcome = outbox.queue(db, outbox.WELCOME, user=nora, now=tonight)
    line = outbox.queue(db, "log.anchored", details={"summary": "head"}, now=tonight)
    db.commit()
    assert welcome.send_at > tonight
    assert line.send_at > tonight
    assert offered(client) == []
    assert feed.due_ids(db, None) == []
    assert feed.latest_id(db) == 0


def test_a_member_is_welcomed_once(client, db, nora, fake_model):
    outbox.queue_welcome(db, nora)
    outbox.queue_welcome(db, nora)
    db.commit()
    (item,) = offered(client)
    assert item["recipients"] == [nora.matrix_user_id]
    fake_model.take(says("Welcome, Nora!"))
    url = f"/internal/notifications/{item['id']}/text"
    assert client.post(url, json={}, headers=AUTH).json()["text"] == "Welcome, Nora!"
    assert "Nora has just become a member" in fake_model.seen[-1][-1].content
    assert client.post(f"/internal/notifications/{item['id']}/delivered", headers=AUTH).is_success
    assert offered(client) == []


def test_a_kind_a_member_switched_off_is_not_sent(client, db, nora, log_signer):
    ada = members.add_member(db, f"@ada:{SERVER}", "Ada", signer=log_signer)
    db.add(
        NotificationPreference(
            user_id=nora.id, notification_kind=outbox.WELCOME, channel="matrix", enabled=False
        )
    )
    outbox.queue_welcome(db, nora)
    outbox.queue_welcome(db, ada)
    db.commit()
    assert [i["recipients"] for i in offered(client)] == [[ada.matrix_user_id]]
    db.expire_all()
    skipped = db.query(Notification).filter_by(user_id=nora.id).one()
    assert skipped.sent_at is not None  # settled, not asked about again


def test_old_and_orphaned_messages_are_not_sent(client, db, nora):
    outbox.queue(db, outbox.WELCOME, user=nora, now=utcnow() - outbox.MAX_AGE - timedelta(hours=1))
    outbox.queue(db, "no.such.kind", user=nora)
    db.commit()
    assert offered(client) == []


def test_a_left_member_gets_nothing(client, db, nora, log_signer):
    outbox.queue_welcome(db, nora)
    nora.deactivated_at = utcnow()
    db.commit()
    assert offered(client) == []


def test_only_private_messages_can_be_confirmed(client, db):
    line = outbox.queue(db, "log.anchored", details={"summary": "head"})
    db.commit()
    r = client.post(f"/internal/notifications/{line.id}/delivered", headers=AUTH)
    assert r.status_code == 404
