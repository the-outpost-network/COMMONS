"""The member hears when an admin changed or cancelled their rental; nobody hears
of their own change."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select
from tests.conftest import SERVER

from app.base import members
from app.notifications.models import Notification
from app.notifications.outbox import DROP
from app.rentals import admin_messages, rentables
from app.rentals import rentals as cal

T = datetime(2026, 11, 10, 9, 0, tzinfo=UTC)  # the tests seed no time zone: UTC
H = timedelta(hours=1)


@pytest.fixture
def van(db):
    made = rentables.create(db, rentables.ThingSpec(name="Van", type="vehicle"))
    db.commit()
    return made


@pytest.fixture
def people(db, log_signer):
    made = {
        "ana": members.add_member(db, f"@ana:{SERVER}", "Ana", signer=log_signer),
        "ada": members.add_member(db, f"@ada:{SERVER}", "Ada", ("admin",), signer=log_signer),
    }
    db.commit()
    return made


def rented(db, member, van):
    rental = cal.rent(db, member, van, T + H, T + 3 * H, channel="web", note="to town", now=T)
    db.commit()
    return rental


def told(db) -> list[tuple[str, int]]:
    rows = db.scalars(select(Notification).order_by(Notification.id))
    return [(n.kind, n.user_id) for n in rows if n.kind in admin_messages.MESSAGES]


def facts(db, kind):
    n = db.scalars(select(Notification).where(Notification.kind == kind)).one()
    made = admin_messages.MESSAGES[kind](db, n, T, UTC)
    return made if made is DROP else made["facts"]


def test_the_member_hears_when_an_admin_changes_their_rental(db, people, van, log_signer):
    rental = rented(db, people["ana"], van)
    cal.change(db, people["ada"], rental, ends_at=T + 5 * H, signer=log_signer, now=T)
    db.commit()
    assert told(db) == [(cal.CHANGED_BY_ADMIN, people["ana"].id)]
    said = facts(db, cal.CHANGED_BY_ADMIN)
    assert said.startswith("Ada, an admin, changed their rental of Van.")
    assert "12:00" in said  # the end before
    assert "14:00" in said  # the end now


def test_the_member_hears_when_an_admin_cancels_their_rental(db, people, van, log_signer):
    rental = rented(db, people["ana"], van)
    cal.admin_cancel(db, people["ada"], rental, "the van is broken", log_signer, now=T)
    db.commit()
    assert told(db) == [(cal.CANCELLED_BY_ADMIN, people["ana"].id)]
    assert "The reason: the van is broken" in facts(db, cal.CANCELLED_BY_ADMIN)


def test_nobody_hears_of_a_change_to_their_own_rental(db, people, van, log_signer):
    own = rented(db, people["ada"], van)
    cal.change(db, people["ada"], own, ends_at=T + 5 * H, signer=log_signer, now=T)
    cal.admin_cancel(db, people["ada"], own, "not needed", log_signer, now=T)
    db.commit()
    assert told(db) == []


def test_a_change_to_a_rental_cancelled_meanwhile_says_nothing(db, people, van, log_signer):
    rental = rented(db, people["ana"], van)
    cal.change(db, people["ada"], rental, ends_at=T + 5 * H, signer=log_signer, now=T)
    cal.cancel(db, people["ana"], rental, now=T)
    db.commit()
    assert facts(db, cal.CHANGED_BY_ADMIN) is DROP
