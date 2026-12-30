"""Roles are rows with rights: what each may do is data, and code asks for the right."""

from __future__ import annotations

import re
from datetime import datetime, timedelta
from importlib import import_module

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, select
from tests.conftest import SERVER, VOTING, sign_in

from app.base import community, members, permissions
from app.base.models import ConfigKV, Role, RolePermission, User, utcnow
from app.rentals import rentables
from app.rentals import rentals as calendar
from app.rentals.rentals import NotAllowed as RentalNotAllowed
from app.resources import categories, ledger
from app.voting import governance
from app.voting.governance import NotAllowed as VoteNotAllowed

# What each built-in role was given: by the migration that made the roles, then by
# the migrations of features that came later.
_BASE = import_module("migrations.versions.0018_base_tables")
STARTING_RIGHTS = {role: set(rights) for role, rights in _BASE.STARTING_RIGHTS.items()}
for _migration in ("0022_bookings", "0031_tasks", "0033_events"):
    for _right, _roles in import_module(f"migrations.versions.{_migration}").RIGHTS.items():
        for _role in _roles:
            STARTING_RIGHTS[_role].add(_right)
ADA, NORA, VERA = (f"@{name}:{SERVER}" for name in ("ada", "nora", "vera"))


@pytest.fixture
def log(log_signer) -> dict:
    return {"signer": log_signer, "channel": "cli"}


@pytest.fixture
def ada(db, log_signer) -> User:
    m = members.add_member(db, ADA, "Ada", ("admin",), signer=log_signer)
    db.commit()
    return m


@pytest.fixture
def vera(db, ada) -> User:
    """A visitor, whose role ends in a week."""
    m = members.add_member(
        db, VERA, "Vera", first_role="visitor", first_role_expires_at=utcnow() + timedelta(days=7)
    )
    db.commit()
    return m


@pytest.fixture
def water(db):
    return categories.create(
        db, categories.CategorySpec(slug="water", name="Water", unit="l", kind="stock")
    )


@pytest.fixture
def saw(db):
    return rentables.create(db, rentables.ThingSpec(name="Saw", type="tool"))


def reload(db, m: User) -> User:
    db.expire_all()
    return db.get(User, m.id)


def open_vote(db, member, log_signer):
    if db.get(ConfigKV, "voting") is None:
        db.add(ConfigKV(key="voting", value_json=VOTING))
        db.flush()
    return governance.open_proposal(
        db, member, "Buy a pump?", ("Yes", "No"), days=3, signer=log_signer,
        channel="web",
    )  # fmt: skip


# -- the catalogue and the starting rights ---------------------------------------------


def test_each_right_starts_with_the_roles_the_migration_gave_it():
    catalogue = permissions.catalogue()
    given = {right for rights in STARTING_RIGHTS.values() for right in rights}
    assert given == set(catalogue)
    for name, right in catalogue.items():
        holders = {role for role, rights in STARTING_RIGHTS.items() if name in rights}
        assert holders == right.starts_with, name
        assert right.does.endswith("."), name


def test_every_right_a_guard_asks_for_is_in_the_catalogue(app):
    from tests.test_route_guards import _permissions, routes

    asked = {p for route in routes(app) for p in _permissions(route)}
    assert asked <= set(permissions.catalogue())


# -- may ----------------------------------------------------------------------------


def test_rights_come_from_every_role_held(db, ada, nora):
    assert nora.permissions == {
        "log", "rent", "propose", "vote", "book", "create_tasks", "take_tasks",
        "create_events", "answer_events",
    }  # fmt: skip
    assert ada.may("manage_members")
    assert ada.may("vote")  # admins hold member too
    assert not nora.may("manage_members")


def test_a_deactivated_user_may_nothing(db, ada, nora, log):
    members.deactivate(db, nora, ada.id, **log)
    assert reload(db, nora).permissions  # the role is still there ...
    assert not reload(db, nora).may("log")  # ... but it gives nothing


def test_an_archived_role_gives_nothing(db, nora):
    member = db.scalar(select(Role).where(Role.slug == "member"))
    member.archived_at = utcnow()
    db.commit()
    assert not reload(db, nora).may("vote")
    assert reload(db, nora).role_names == set()


@pytest.mark.features("voting")
def test_what_a_role_may_do_is_data(db, nora, log_signer):
    """An admin takes "vote" from members: no code changes, and members can't vote."""
    p = open_vote(db, nora, log_signer)
    member = db.scalar(select(Role).where(Role.slug == "member"))
    db.execute(
        delete(RolePermission).where(
            RolePermission.role_id == member.id, RolePermission.permission == "vote"
        )
    )
    db.commit()
    with pytest.raises(VoteNotAllowed, match="may not vote"):
        governance.cast_vote(
            db, reload(db, nora), p.id, p.options[0].id, signer=log_signer, channel="web"
        )
    assert governance.eligible_count(db) == 0


# -- visitors -----------------------------------------------------------------------


@pytest.mark.features("voting", "rentals")
def test_a_visitor_logs_and_rents_but_does_not_vote_or_propose(
    db, ada, vera, water, saw, log_signer
):
    assert vera.role_names == {"visitor"}
    ledger.add_entry(db, vera, water, "reading", 100, channel="web")
    start = utcnow() + timedelta(days=1)
    calendar.rent(db, vera, saw, start, start + timedelta(hours=1), channel="web")
    with pytest.raises(VoteNotAllowed, match="may not start a vote"):
        open_vote(db, vera, log_signer)
    p = open_vote(db, ada, log_signer)
    with pytest.raises(VoteNotAllowed, match="may not vote"):
        governance.cast_vote(db, vera, p.id, p.options[0].id, signer=log_signer, channel="web")
    assert vera not in governance.voters(db)


@pytest.mark.features("voting")
def test_a_visitor_gets_403_on_the_new_vote_form(app, db, fake_matrix, vera):
    with TestClient(app, base_url="https://commons.example.test") as client:
        fake_matrix.user_id = VERA
        assert sign_in(client, fake_matrix).status_code == 303
        assert client.get("/proposals/new").status_code == 403
        assert 'href="/proposals/new"' not in client.get("/proposals").text
        assert client.get("/admin/members").status_code == 403


@pytest.mark.features("rentals")
def test_a_role_ends_by_itself(db, vera, water, saw):
    held = vera.roles[0]
    held.expires_at = utcnow() - timedelta(minutes=1)
    db.commit()
    vera = reload(db, vera)
    assert vera.role_names == set()
    with pytest.raises(ledger.NotAllowed):
        ledger.add_entry(db, vera, water, "reading", 100, channel="web")
    start = utcnow() + timedelta(days=1)
    with pytest.raises(RentalNotAllowed):
        calendar.rent(db, vera, saw, start, start + timedelta(hours=1), channel="web")


def test_a_stay_is_extended_by_giving_the_role_again(db, ada, vera, log_signer):
    later = utcnow() + timedelta(days=30)
    members.grant_role(db, vera, "member", ada.id, signer=log_signer, channel="web")
    members.revoke_role(db, vera, "visitor", ada.id, signer=log_signer, channel="web")
    members.grant_role(
        db, vera, "visitor", ada.id, signer=log_signer, channel="web", expires_at=later
    )
    db.commit()
    (visit,) = [r for r in reload(db, vera).roles if r.role.slug == "visitor"]
    assert visit.expires_at == later


# -- someone always manages members ----------------------------------------------


def test_the_last_manager_cannot_lose_the_right(db, ada, log):
    with pytest.raises(members.LastAdminError):
        members.revoke_role(db, ada, "admin", None, **log)
    with pytest.raises(members.LastAdminError):
        members.deactivate(db, ada, None, **log)


def test_the_rule_follows_the_right_not_the_role_name(db, ada, nora, log):
    """If the board may manage members too, the last admin can step down."""
    board = db.scalar(select(Role).where(Role.slug == "board"))
    db.add(RolePermission(role_id=board.id, permission="manage_members"))
    members.grant_role(db, nora, "board", ada.id, **log)
    db.commit()
    members.revoke_role(db, ada, "admin", nora.id, **log)
    db.commit()
    assert members.admin_names(db) == ["Nora"]


def test_an_expired_manager_does_not_count(db, ada, nora, log):
    members.grant_role(db, nora, "admin", ada.id, expires_at=utcnow() + timedelta(days=1), **log)
    db.commit()
    (held,) = [r for r in reload(db, nora).roles if r.role.slug == "admin"]
    held.expires_at = utcnow() - timedelta(minutes=1)
    db.commit()
    with pytest.raises(members.LastAdminError):
        members.revoke_role(db, reload(db, ada), "admin", None, **log)


def test_nobody_loses_their_last_role(db, ada, nora, log):
    with pytest.raises(members.MemberRoleFixed):
        members.revoke_role(db, nora, "member", ada.id, **log)
    members.grant_role(db, nora, "visitor", ada.id, **log)
    members.revoke_role(db, nora, "member", ada.id, **log)
    assert reload(db, nora).role_names == {"visitor"}


# -- the role an invite gives ------------------------------------------------------


def _invite(admin: TestClient, **form) -> str:
    page = admin.get("/admin/members").text
    token = re.search(r'name="csrf_token" value="([0-9a-f]+)"', page).group(1)
    r = admin.post("/admin/invites", data={"note": "", "csrf_token": token, **form})
    assert r.status_code == 200, r.text
    return re.search(r'id="invite-link"[^>]*>https://[^<]+/join/([A-Z0-9-]+)</code>', r.text)[1]


def test_a_new_account_gets_the_role_of_its_invite(app, db, fake_matrix, ada):
    with TestClient(app, base_url="https://commons.example.test") as admin:
        fake_matrix.user_id = ADA
        assert sign_in(admin, fake_matrix).status_code == 303
        code = _invite(admin, role="visitor", until="2027-01-31")
    with TestClient(app, base_url="https://commons.example.test") as newcomer:
        newcomer.get(f"/join/{code}", follow_redirects=False)
        assert newcomer.cookies.get("commons_joined", path="/auth") == code
        fake_matrix.user_id = VERA
        assert sign_in(newcomer, fake_matrix).status_code == 303
        assert "commons_joined" not in newcomer.cookies
    vera = members.get_by_matrix_id(db, VERA)
    assert vera.role_names == {"visitor"}
    (held,) = vera.roles
    assert held.granted_by == ada.id
    tz = community.timezone(db)
    assert held.expires_at.astimezone(tz) == datetime(2027, 2, 1, tzinfo=tz)


def test_without_an_invite_a_new_account_is_a_member(db):
    m = members.ensure_member(db, NORA, SERVER)
    assert m.role_names == {"member"}


def test_an_unknown_role_on_an_invite_is_refused(app, db, fake_matrix, ada):
    with TestClient(app, base_url="https://commons.example.test") as admin:
        fake_matrix.user_id = ADA
        assert sign_in(admin, fake_matrix).status_code == 303
        page = admin.get("/admin/members").text
        token = re.search(r'name="csrf_token" value="([0-9a-f]+)"', page).group(1)
        r = admin.post("/admin/invites", data={"role": "superuser", "csrf_token": token})
    assert r.status_code == 400
    assert fake_matrix.reg_tokens == {}
