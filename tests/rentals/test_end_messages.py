"""The message at the end of a rental: when, to whom, once, and as a notification."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select
from tests.conftest import INTERNAL_TOKEN, SERVER, says

from app.base import members
from app.base.models import ConfigKV, utcnow
from app.notifications import outbox
from app.notifications.models import Notification
from app.rentals import end_messages, rentables
from app.rentals import rentals as cal

T = datetime(2026, 11, 10, 9, 0, tzinfo=UTC)  # the tests seed no time zone: UTC
H = timedelta(hours=1)
MIN = timedelta(minutes=1)
AUTH = {"Authorization": f"Bearer {INTERNAL_TOKEN}"}


@pytest.fixture
def things(db):
    for name, type_ in (("Ladder", "tool"), ("Van", "vehicle"), ("Saw", "tool")):
        rentables.create(db, rentables.ThingSpec(name=name, type=type_))
    db.commit()
    return {t.slug: t for t in rentables.list_active(db)}


@pytest.fixture
def ana(db):
    m = members.add_member(db, f"@ana:{SERVER}", "Ana")
    db.commit()
    return m


def take(db, member, thing, hours: float | None = 1, start=T):
    ends_at = None if hours is None else start + hours * H
    b = cal.rent(db, member, thing, start, ends_at, channel="matrix", now=start)
    db.commit()
    return b


def queued(db) -> list[Notification]:
    db.expire_all()
    q = select(Notification).where(Notification.kind == end_messages.KIND)
    return list(db.scalars(q.order_by(Notification.id)))


def ready(db, now) -> list[dict]:
    return outbox.pending(db, now=now, tz=UTC)


# --- when ----------------------------------------------------------------------


def test_at_the_end_of_a_rental_with_an_end_once(db, things, ana):
    b = take(db, ana, things["saw"])  # until 10:00
    assert end_messages.queue_due(db, T + H - MIN) == 0
    assert end_messages.queue_due(db, T + H) == 1
    assert end_messages.queue_due(db, T + H + MIN) == 0  # once per rental
    assert [(n.user_id, n.subject_id) for n in queued(db)] == [(ana.id, b.id)]


def test_a_rental_without_an_end_ends_after_the_rental_length(db, things, ana):
    b = take(db, ana, things["van"], None)
    assert b.ends_at == T + 2 * H
    assert end_messages.queue_due(db, T + 2 * H - MIN) == 0
    assert end_messages.queue_due(db, T + 2 * H) == 1


def test_the_rental_length_is_a_community_setting(db, things, ana):
    db.add(ConfigKV(key=rentables.SETTINGS_KEY, value_json={"open_rental_hours": 4}))
    db.commit()
    b = take(db, ana, things["van"], None)
    assert b.ends_at == T + 4 * H
    assert end_messages.queue_due(db, T + 2 * H) == 0
    assert end_messages.queue_due(db, T + 4 * H) == 1


def test_none_when_given_back_early_or_cancelled(db, things, ana):
    early = take(db, ana, things["saw"])
    cal.return_item(db, ana, early, now=T + 30 * MIN)
    later = take(db, ana, things["van"], 1, start=T + 5 * H)
    cal.cancel(db, ana, later, now=T)
    db.commit()
    assert end_messages.queue_due(db, T + 7 * H) == 0


def test_none_for_a_space_rented_once(db, things, ana):
    hall = things["ladder"]
    take(db, ana, hall)
    hall.type, hall.archived_at = "space", T
    db.commit()
    assert end_messages.queue_due(db, T + H) == 0


def test_none_for_a_rental_that_ended_long_ago(db, things, ana):
    """Old rentals nobody gave back end without a message out of the blue."""
    take(db, ana, things["saw"])
    assert end_messages.queue_due(db, T + H + end_messages.CATCH_UP) == 0


@pytest.mark.parametrize(
    ("hhmm", "quiet"),
    [("21:59", False), ("22:00", True), ("03:00", True), ("07:59", True), ("08:00", False)],
)
def test_quiet_hours_across_midnight(hhmm, quiet):
    h, m = map(int, hhmm.split(":"))
    now = datetime(2026, 11, 10, h, m, tzinfo=UTC)
    settings = rentables.RentalSettings()
    hours = (settings.quiet_hours_start, settings.quiet_hours_end)
    assert outbox.is_quiet(now, hours, UTC) is quiet


# --- what it says, and to whom ------------------------------------------------------


def test_the_message_goes_to_the_member_alone(db, things, ana):
    take(db, ana, things["van"])
    end_messages.queue_due(db, T + H)
    [item] = ready(db, T + H)
    [n] = queued(db)
    facts = end_messages.message(db, n, T + H, UTC)["facts"]
    assert facts == "Their rental of Van ended at 10:00, its end time. It is no longer theirs."
    assert item["recipients"] == [ana.matrix_user_id]
    assert item["keys"] == []


@pytest.mark.quiet_hours
def test_it_waits_during_quiet_hours(db, things, ana):
    late = T.replace(hour=22)
    take(db, ana, things["saw"], 1, start=late)  # ends at 23:00
    end_messages.queue_due(db, late + H)
    morning = T.replace(hour=8) + 24 * H
    assert [n.send_at for n in queued(db)] == [morning]
    assert ready(db, late + H) == []
    assert len(ready(db, morning)) == 1


def test_not_when_cancelled_after_it_was_queued(db, things, ana):
    b = take(db, ana, things["saw"])
    end_messages.queue_due(db, T + H)
    b.cancelled_at, b.cancelled_by = T + H, ana.id
    db.commit()
    assert ready(db, T + H) == []


def test_not_to_a_deactivated_member(db, things, ana, log_signer):
    take(db, ana, things["saw"])
    end_messages.queue_due(db, T + H)
    ana.deactivated_at = T + H
    db.commit()
    assert ready(db, T + H) == []


def test_the_bot_gets_it_written_by_commons(client, db, things, ana, fake_model):
    start = utcnow().replace(second=0, microsecond=0) - 3 * H
    take(db, ana, things["saw"], 2, start=start)
    end_messages.queue_due(db)
    r = client.get("/internal/notifications", headers=AUTH)
    assert r.status_code == 200
    [item] = r.json()["items"]
    fake_model.take(says("Hi Ana, your saw rental just ended. Thanks!"))
    written = client.post(f"/internal/notifications/{item['id']}/text", json={}, headers=AUTH)
    assert written.json()["text"] == "Hi Ana, your saw rental just ended. Thanks!"
    assert "Their rental of Saw ended at" in fake_model.seen[-1][-1].content
    assert item["recipients"] == [ana.matrix_user_id]
    url = f"/internal/notifications/{item['id']}/delivered"
    assert client.post(url, headers=AUTH).status_code == 200
    r = client.get("/internal/notifications", headers=AUTH)
    assert not [i for i in r.json()["items"] if i["id"] == item["id"]]
