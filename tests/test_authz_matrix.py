"""Authorization matrix: who gets what on every route.

MATRIX has one row per route the app serves and one column per kind of caller.
Each (route, caller) pair is a separate test that really calls the route:

- a number is the exact status the caller must get (401 not signed in,
  403 wrong role), and the request must change nothing;
- OK means the caller gets past the permission check: anything except 401 and
  403 (a POST may still answer 400 or 404 for its data; that is not tested here).

POSTs are sent with a valid CSRF token, so a refusal comes from the permission
check, not from a missing token. The bot only calls /internal/*; everywhere else
its token counts for nothing (it is treated as not signed in).

**Adding a route? Add its row here.** `test_matrix_covers_every_route` fails
until every route the app serves has one, so every new feature has to state who
may use it.
"""

from __future__ import annotations

import re
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from tests.conftest import INTERNAL_TOKEN, SERVER, VOTING, sign_in
from tests.test_route_guards import routes
from tests.test_security_headers import EXPECTED_CSP

from app.base import members
from app.base.models import ConfigKV, DecisionLog, Invite, utcnow
from app.bookings import bookings, checklists, places
from app.events import events
from app.rentals import rentables
from app.rentals import rentals as calendar
from app.rentals.models import Rental
from app.resources import categories
from app.resources.models import ResourceEntry
from app.tasks import tasks
from app.voting import governance
from app.voting.models import Proposal, Vote

OK = "OK"
CALLERS = ("anonymous", "member", "board", "admin", "bot")

#                                             anonymous member board admin bot
MATRIX: dict[tuple[str, str], tuple] = {
    # Public pages
    ("GET", "/"):                                 (OK,  OK,  OK,  OK,  OK),
    ("GET", "/health"):                           (OK,  OK,  OK,  OK,  OK),
    ("GET", "/auth/login"):                       (OK,  OK,  OK,  OK,  OK),
    ("GET", "/auth/callback"):                    (OK,  OK,  OK,  OK,  OK),
    ("GET", "/join/{code}"):                      (OK,  OK,  OK,  OK,  OK),
    # The token in the address is the permission; a wrong one is 404 for everyone.
    ("GET", "/calendar/ics/{token}.ics"):         (OK,  OK,  OK,  OK,  OK),
    # Addresses from before rentals had their name: a redirect, the page itself is guarded.
    ("GET", "/admin/bookable{rest:path}"):        (OK,  OK,  OK,  OK,  OK),
    ("GET", "/calendar/bookings{rest:path}"):     (OK,  OK,  OK,  OK,  OK),
    # Signed-in members
    ("POST", "/auth/logout"):                     (401, OK,  OK,  OK,  401),
    ("POST", "/auth/logout-everywhere"):          (401, OK,  OK,  OK,  401),
    ("POST", "/ledger/entries"):                  (401, OK,  OK,  OK,  401),
    ("GET", "/log"):                              (401, OK,  OK,  OK,  401),
    ("GET", "/api/log/verify"):                   (401, OK,  OK,  OK,  401),
    ("GET", "/api/log/export"):                   (401, OK,  OK,  OK,  401),
    ("GET", "/api/log/keys"):                     (401, OK,  OK,  OK,  401),
    ("GET", "/proposals"):                        (401, OK,  OK,  OK,  401),
    ("GET", "/proposals/{proposal_id}"):          (401, OK,  OK,  OK,  401),
    ("POST", "/proposals/{proposal_id}/vote"):    (401, OK,  OK,  OK,  401),
    # Any member proposes a vote (Votes PRD).
    ("GET", "/proposals/new"):                    (401, OK,  OK,  OK,  401),
    ("POST", "/proposals"):                       (401, OK,  OK,  OK,  401),
    # Board members and admins
    ("POST", "/proposals/{proposal_id}/cancel"):  (401, 403, OK,  OK,  401),
    ("GET", "/calendar"):                         (401, OK,  OK,  OK,  401),
    ("GET", "/calendar/new"):                     (401, OK,  OK,  OK,  401),
    ("POST", "/calendar/rentals"):               (401, OK,  OK,  OK,  401),
    ("GET", "/calendar/rentals/{rental_id}"):   (401, OK,  OK,  OK,  401),
    ("POST", "/calendar/rentals/{rental_id}"):  (401, 403, 403, OK,  401),
    ("POST", "/calendar/rentals/{rental_id}/return"): (401, 403, 403, 403, 401),
    ("POST", "/calendar/rentals/{rental_id}/cancel"): (401, 403, 403, OK,  401),
    ("GET", "/calendar/phone"):                   (401, OK,  OK,  OK,  401),
    # Every member books their own stay, and changes only their own here.
    ("GET", "/bookings"):                         (401, OK,  OK,  OK,  401),
    ("GET", "/bookings/new"):                     (401, OK,  OK,  OK,  401),
    ("POST", "/bookings"):                        (401, OK,  OK,  OK,  401),
    ("POST", "/bookings/own"):                    (401, OK,  OK,  OK,  401),
    ("GET", "/bookings/{booking_id}"):            (401, 403, 403, 403, 401),
    ("POST", "/bookings/{booking_id}"):           (401, 403, 403, 403, 401),
    ("GET", "/bookings/{booking_id}/cancel"):     (401, 403, 403, 403, 401),
    ("POST", "/bookings/{booking_id}/cancel"):    (401, 403, 403, 403, 401),
    ("POST", "/bookings/{booking_id}/arrived"):   (401, 403, 403, 403, 401),
    ("POST", "/bookings/{booking_id}/left"):      (401, 403, 403, 403, 401),
    ("POST", "/bookings/{booking_id}/checklist/{point_id}"): (401, 403, 403, 403, 401),
    ("POST", "/bookings/{booking_id}/who-stays"):  (401, 403, 403, 403, 401),
    # The board's planning: only who may confirm bookings.
    ("GET", "/planning"):                         (401, 403, OK,  OK,  401),
    ("GET", "/planning/{booking_id}"):            (401, 403, OK,  OK,  401),
    ("POST", "/planning/{booking_id}/confirm"):   (401, 403, OK,  OK,  401),
    ("POST", "/planning/{booking_id}/decline"):   (401, 403, OK,  OK,  401),
    ("POST", "/planning/{booking_id}/move"):      (401, 403, OK,  OK,  401),
    ("POST", "/calendar/phone"):                  (401, OK,  OK,  OK,  401),
    ("POST", "/calendar/phone/revoke"):           (401, OK,  OK,  OK,  401),
    # My own contributions and data: no member id in the address, so only ever one's own.
    ("GET", "/me"):                               (401, OK,  OK,  OK,  401),
    ("GET", "/me/export.json"):                   (401, OK,  OK,  OK,  401),
    # Admins
    ("GET", "/admin/members"):                    (401, 403, 403, OK,  401),
    ("POST", "/admin/invites"):                   (401, 403, 403, OK,  401),
    ("POST", "/admin/invites/{invite_id}/revoke"): (401, 403, 403, OK,  401),
    ("POST", "/admin/members/{user_id}/grant"):  (401, 403, 403, OK,  401),
    ("POST", "/admin/members/{user_id}/revoke"): (401, 403, 403, OK,  401),
    ("POST", "/admin/members/{user_id}/deactivate"): (401, 403, 403, OK, 401),
    ("POST", "/admin/members/{user_id}/reactivate"): (401, 403, 403, OK, 401),
    ("GET", "/admin/members/{user_id}/delete"):  (401, 403, 403, OK,  401),
    ("POST", "/admin/members/{user_id}/delete"): (401, 403, 403, OK,  401),
    ("GET", "/admin/resources"):                   (401, 403, 403, OK,  401),
    ("GET", "/admin/resources/new"):               (401, 403, 403, OK,  401),
    ("POST", "/admin/resources"):                  (401, 403, 403, OK,  401),
    ("GET", "/admin/resources/{category_id}/edit"): (401, 403, 403, OK, 401),
    ("POST", "/admin/resources/{category_id}"):    (401, 403, 403, OK,  401),
    ("POST", "/admin/resources/{category_id}/archive"): (401, 403, 403, OK, 401),
    ("POST", "/admin/resources/{category_id}/restore"): (401, 403, 403, OK, 401),
    ("POST", "/admin/resources/{category_id}/move"): (401, 403, 403, OK, 401),
    ("GET", "/admin/resources/{category_id}/delete"): (401, 403, 403, OK, 401),
    ("POST", "/admin/resources/{category_id}/delete"): (401, 403, 403, OK, 401),
    # Usage history: admins only, also the CSV with member names.
    ("GET", "/admin/resources/{category_id}/history"):     (401, 403, 403, OK, 401),
    ("GET", "/admin/resources/{category_id}/history.csv"): (401, 403, 403, OK, 401),
    ("GET", "/admin/rentable"):                           (401, 403, 403, OK,  401),
    ("GET", "/admin/rentable/new"):                       (401, 403, 403, OK,  401),
    ("POST", "/admin/rentable"):                          (401, 403, 403, OK,  401),
    ("GET", "/admin/rentable/{thing_id}/edit"):           (401, 403, 403, OK,  401),
    ("POST", "/admin/rentable/{thing_id}"):               (401, 403, 403, OK,  401),
    ("POST", "/admin/rentable/{thing_id}/archive"):       (401, 403, 403, OK,  401),
    ("POST", "/admin/rentable/{thing_id}/restore"):       (401, 403, 403, OK,  401),
    ("GET", "/admin/rentable/{thing_id}/delete"):         (401, 403, 403, OK,  401),
    ("POST", "/admin/rentable/{thing_id}/delete"):        (401, 403, 403, OK,  401),
    ("GET", "/admin/places"):                            (401, 403, 403, OK,  401),
    ("POST", "/admin/places/bookings"):                  (401, 403, 403, OK,  401),
    ("GET", "/admin/places/spaces/new"):                 (401, 403, 403, OK,  401),
    ("POST", "/admin/places/spaces"):                    (401, 403, 403, OK,  401),
    ("GET", "/admin/places/spaces/{space_id}/edit"):     (401, 403, 403, OK,  401),
    ("POST", "/admin/places/spaces/{space_id}"):         (401, 403, 403, OK,  401),
    ("POST", "/admin/places/spaces/{space_id}/archive"): (401, 403, 403, OK,  401),
    ("POST", "/admin/places/spaces/{space_id}/restore"): (401, 403, 403, OK,  401),
    ("GET", "/admin/places/spaces/{space_id}/beds/new"): (401, 403, 403, OK,  401),
    ("POST", "/admin/places/spaces/{space_id}/beds"):    (401, 403, 403, OK,  401),
    ("GET", "/admin/places/beds/{bed_id}/edit"):         (401, 403, 403, OK,  401),
    ("POST", "/admin/places/beds/{bed_id}"):             (401, 403, 403, OK,  401),
    ("POST", "/admin/places/beds/{bed_id}/archive"):     (401, 403, 403, OK,  401),
    ("POST", "/admin/places/beds/{bed_id}/restore"):     (401, 403, 403, OK,  401),
    ("GET", "/admin/places/beds/{bed_id}/delete"):       (401, 403, 403, OK,  401),
    ("POST", "/admin/places/beds/{bed_id}/delete"):      (401, 403, 403, OK,  401),
    ("GET", "/admin/places/tents/new"):                  (401, 403, 403, OK,  401),
    ("POST", "/admin/places/tents"):                     (401, 403, 403, OK,  401),
    ("GET", "/admin/places/tents/{tent_id}/edit"):       (401, 403, 403, OK,  401),
    ("POST", "/admin/places/tents/{tent_id}"):           (401, 403, 403, OK,  401),
    ("POST", "/admin/places/tents/{tent_id}/archive"):   (401, 403, 403, OK,  401),
    ("POST", "/admin/places/tents/{tent_id}/restore"):   (401, 403, 403, OK,  401),
    ("GET", "/admin/places/tents/{tent_id}/delete"):     (401, 403, 403, OK,  401),
    ("POST", "/admin/places/tents/{tent_id}/delete"):    (401, 403, 403, OK,  401),
    ("GET", "/admin/checklists"):                        (401, 403, 403, OK,  401),
    ("GET", "/admin/checklists/new"):                    (401, 403, 403, OK,  401),
    ("POST", "/admin/checklists"):                       (401, 403, 403, OK,  401),
    ("GET", "/admin/checklists/{point_id}/edit"):        (401, 403, 403, OK,  401),
    ("POST", "/admin/checklists/{point_id}/edit"):       (401, 403, 403, OK,  401),
    ("POST", "/admin/checklists/{point_id}/up"):         (401, 403, 403, OK,  401),
    ("POST", "/admin/checklists/{point_id}/down"):       (401, 403, 403, OK,  401),
    ("GET", "/admin/checklists/{point_id}/delete"):      (401, 403, 403, OK,  401),
    ("POST", "/admin/checklists/{point_id}/delete"):     (401, 403, 403, OK,  401),
    # The bot (internal service token); Caddy also blocks /internal from outside
    ("POST", "/internal/assistant"):              (401, 401, 401, 401, OK),
    ("GET", "/internal/notifications"):           (401, 401, 401, 401, OK),
    # Tasks: anyone signed in sees, creates and takes them. The task here was created
    # and taken by someone else, so only the board and admins may change it.
    ("GET", "/tasks"):                            (401, OK,  OK,  OK,  401),
    ("GET", "/tasks/new"):                        (401, OK,  OK,  OK,  401),
    ("POST", "/tasks"):                           (401, OK,  OK,  OK,  401),
    ("GET", "/tasks/{task_id}"):                  (401, OK,  OK,  OK,  401),
    ("POST", "/tasks/{task_id}"):                 (401, 403, OK,  OK,  401),
    ("POST", "/tasks/{task_id}/take"):            (401, OK,  OK,  OK,  401),
    ("POST", "/tasks/{task_id}/done"):            (401, 403, OK,  OK,  401),
    ("POST", "/tasks/{task_id}/hand-back"):       (401, 403, OK,  OK,  401),
    ("POST", "/tasks/{task_id}/cancel"):          (401, 403, OK,  OK,  401),
    # Only who marked it done, that day; this one isn't done.
    ("POST", "/tasks/{task_id}/reopen"):          (401, 403, 403, 403, 401),
    # Events: anyone signed in sees and creates them. The one here has another host, so
    # only the board and admins may change it, and everyone is invited.
    ("GET", "/events"):                           (401, OK,  OK,  OK,  401),
    ("GET", "/events/new"):                       (401, OK,  OK,  OK,  401),
    ("POST", "/events"):                          (401, OK,  OK,  OK,  401),
    ("GET", "/events/{event_id}"):                (401, OK,  OK,  OK,  401),
    ("POST", "/events/{event_id}"):               (401, 403, OK,  OK,  401),
    ("POST", "/events/{event_id}/cancel"):        (401, 403, OK,  OK,  401),
    ("POST", "/events/{event_id}/answer"):        (401, OK,  OK,  OK,  401),
    ("POST", "/internal/vote-messages"):          (401, 401, 401, 401, OK),
    ("POST", "/internal/taps"):                   (401, 401, 401, 401, OK),
    ("POST", "/internal/notifications/{notification_id}/shown"):     (401, 401, 401, 401, OK),
    ("POST", "/internal/notifications/{notification_id}/delivered"): (401, 401, 401, 401, OK),
    ("POST", "/internal/notifications/{notification_id}/text"):      (401, 401, 401, 401, OK),
    ("GET", "/internal/events"):                  (401, 401, 401, 401, OK),
    ("POST", "/internal/backup-failed"):          (401, 401, 401, 401, OK),
}  # fmt: skip

# Extra request data per route; the CSRF token is added to every form POST.
FORMS: dict[str, dict] = {
    "/planning/{booking_id}/decline": {"reason": "The school is full"},
    "/admin/invites": {"note": "matrix test"},
    "/admin/members/{user_id}/grant": {"role": "board"},
    "/admin/members/{user_id}/revoke": {"role": "board"},
    "/admin/resources": {
        "slug": "gas", "name": "Gas", "unit": "bottles", "kind": "stock",
        "shortage_threshold": "", "capacity": "", "forecast_horizon_days": "30", "aliases": "",
    },
    "/admin/resources/{category_id}": {
        "name": "Changed", "unit": "l", "kind": "stock", "shortage_threshold": "1",
        "capacity": "", "forecast_horizon_days": "30", "aliases": "",
    },
    "/admin/resources/{category_id}/move": {"direction": "down"},
    "/admin/rentable": {"name": "Van", "type": "vehicle", "location": "", "description": ""},
    "/admin/places/spaces": {"name": "Meadow", "description": "", "camping_spots": "4",
                             "parking_spots": "2"},
    "/admin/places/spaces/{space_id}": {"name": "Changed", "description": "",
                                        "camping_spots": "9", "parking_spots": "9"},
    "/admin/places/spaces/{space_id}/beds": {"name": "Bunk 2", "capacity": "1"},
    "/admin/places/beds/{bed_id}": {"name": "Changed", "capacity": "3"},
    "/admin/checklists": {"checklist": "leaving", "text": "Close the gate", "only": ""},
    "/admin/checklists/{point_id}/edit": {"text": "Changed", "only": "last"},
    "/admin/places/tents": {"name": "Dome", "capacity": "2", "spots_needed": "1"},
    "/admin/places/tents/{tent_id}": {"name": "Changed", "capacity": "5", "spots_needed": "3"},
    "/admin/rentable/{thing_id}": {"name": "Changed", "type": "tool", "location": "",
                                 "description": ""},
    "/ledger/entries": {"entry_type": "reading", "amount": "800"},
    "/proposals": {
        "days": "2", "ballots": "open", "question": "Yes or no?", "option_1": "Yes",
        "option_2": "No",
    },
    "/proposals/{proposal_id}/cancel": {"reason": "matrix test"},
    "/calendar/rentals": {"thing": "thing", "note": "matrix test"},
    "/calendar/rentals/{rental_id}": {"end": "", "note": "changed"},
    "/calendar/rentals/{rental_id}/cancel": {"reason": "matrix test"},
    "/tasks": {"title": "Sweep the barn"},
    "/tasks/{task_id}": {"title": "Sweep the barn twice"},
    "/events": {"title": "Film night", "start": "2031-01-15T20:00", "space": "1"},
    "/events/{event_id}": {"title": "Changed", "start": "2031-01-15T20:00", "space": "1"},
    "/events/{event_id}/cancel": {"reason": "matrix test"},
    "/events/{event_id}/answer": {"answer": "yes"},
}  # fmt: skip

ROLES = {"member": (), "board": ("board",), "admin": ("admin",)}
TARGET = f"@target:{SERVER}"


def _cases():
    for (method, path), expected in MATRIX.items():
        for caller, status in zip(CALLERS, expected, strict=True):
            yield pytest.param(method, path, caller, status, id=f"{method} {path} as {caller}")


def test_every_row_has_a_status_for_every_caller():
    for route, expected in MATRIX.items():
        assert len(expected) == len(CALLERS), route
        assert all(s == OK or s in (401, 403) for s in expected), route


def test_matrix_covers_every_route(app):
    served = {(m, r.path) for r in routes(app) for m in r.methods}
    assert served - MATRIX.keys() == set(), "add these routes to MATRIX"
    assert MATRIX.keys() - served == set(), "these MATRIX rows have no route any more"


def _sign_in_as(client: TestClient, fake_matrix, db, signer, caller: str) -> str:
    """Sign `client` in as the caller's member; returns the CSRF token."""
    user_id = f"@{caller}:{SERVER}"
    fake_matrix.user_id = user_id
    assert sign_in(client, fake_matrix).status_code == 303
    page = client.get("/").text
    return re.search(r'name="csrf_token" value="([0-9a-f]+)"', page).group(1)


@pytest.mark.parametrize(("method", "path", "caller", "expected"), list(_cases()))
def test_authorization(client, fake_matrix, db, log_signer, method, path, caller, expected):
    # Something for the routes with an id to act on: a board member and an open invite.
    target = members.add_member(db, TARGET, "Target", ("board",), signer=log_signer)
    db.flush()
    creator = members.add_member(db, f"@creator:{SERVER}", "Creator")
    db.flush()
    invite = Invite(
        code_hash="0" * 64,
        role_id=members.role_by_slug(db, "member").id,
        mas_token_id="RT-0",
        created_by=creator.id,
        expires_at=utcnow() + timedelta(hours=1),
    )
    db.add(invite)
    db.add(ConfigKV(key="voting", value_json=VOTING))
    if caller in ROLES:  # a member before the vote opens, so they have a ballot
        members.add_member(db, f"@{caller}:{SERVER}", caller.title(), ROLES[caller],
                           signer=log_signer)  # fmt: skip
    db.flush()
    proposal = governance.open_proposal(
        db, target, "Buy a tank?", ("Yes", "No"), days=3, signer=log_signer,
        channel="web",
    )  # fmt: skip
    water = categories.create(
        db, categories.CategorySpec(slug="water", name="Water", unit="l", kind="stock")
    )
    thing = rentables.create(db, rentables.ThingSpec(name="Thing", type="tool"))
    meadow = places.create_space(db, places.SpaceSpec(name="Meadow", camping_spots=4))
    bed = places.create_bed(db, meadow, places.BedSpec(name="Bunk 1", capacity=1))
    tent = places.create_community_tent(db, places.TentSpec(name="Bell tent", capacity=4))
    # Someone else's rental, tomorrow: only its member (or an admin) may touch it.
    start = utcnow() + timedelta(days=1)
    rental = calendar.rent(db, target, thing, start, start + timedelta(hours=1), channel="web")
    first = bookings.today(db) + timedelta(days=3)
    stay = bookings.Stay(first, first + timedelta(days=2), (bookings.Place(1, bed=bed),))
    # A member's request: one the board books itself counts at once.
    booking = bookings.book(db, creator, stay)
    point = checklists.create(
        db, checklists.PointSpec(checklist="arriving", text="Say hello", only="")
    )
    task = tasks.create(db, creator, tasks.TaskSpec(title="Collect firewood"))
    tasks.take(db, creator, task)
    event = events.create(
        db, creator, events.EventSpec("Dinner", utcnow() + timedelta(days=2), space_id=meadow.id)
    )
    db.commit()
    thing_before = rentables.values(thing)
    places_before = (places.space_values(meadow), places.bed_values(bed), places.tent_values(tent))
    rental_before = (rental.starts_at, rental.ends_at, rental.note, rental.cancelled_at)

    headers: dict[str, str] = {}
    csrf = ""
    if caller in ROLES:
        csrf = _sign_in_as(client, fake_matrix, db, log_signer, caller)
    elif caller == "bot":
        headers["Authorization"] = f"Bearer {INTERNAL_TOKEN}"
    log_before = db.scalar(select(func.count()).select_from(DecisionLog))

    url = path.replace(":path}", "}").format(
        rest="/1",
        user_id=target.id,
        invite_id=invite.id,
        category_id=water.id,
        proposal_id=proposal.id,
        notification_id=1,
        thing_id=thing.id,
        space_id=meadow.id,
        bed_id=bed.id,
        tent_id=tent.id,
        rental_id=rental.id,
        booking_id=booking.id,
        point_id=point.id,
        task_id=task.id,
        event_id=event.id,
        token="A" * 43,
        code="AAAA-BBBB-CCCC-DDDD-EEEE",
    )
    if method == "GET":
        r = client.get(url, headers=headers, follow_redirects=False)
    elif path.startswith("/internal/"):
        body = {"sender": f"@{caller}:{SERVER}", "room_id": f"!dm:{SERVER}", "text": "help"}
        r = client.post(url, json=body, headers=headers, follow_redirects=False)
    else:
        form = {**FORMS.get(path, {}), "csrf_token": csrf}
        if path == "/ledger/entries":
            form["category_id"] = str(water.id)
        if path == "/proposals/{proposal_id}/vote":
            form["choice"] = str(proposal.options[0].id)
        r = client.post(url, data=form, headers=headers, follow_redirects=False)

    # Every route, for every caller and outcome, carries the strict CSP (no inline scripts).
    assert r.headers["content-security-policy"] == EXPECTED_CSP
    if expected == OK:
        assert r.status_code not in (401, 403), f"{caller} was refused: {r.status_code}"
        return
    assert r.status_code == expected
    # A refused request changes nothing, in COMMONS or in MAS.
    db.expire_all()
    target = members.get_by_matrix_id(db, TARGET)
    assert target is not None
    assert target.role_names == {"member", "board"}
    assert target.is_active
    assert db.get(Invite, invite.id).revoked_at is None
    assert db.scalar(select(func.count()).select_from(Invite)) == 1
    assert fake_matrix.reg_tokens == {}
    assert fake_matrix.locked == set()
    assert fake_matrix.erased == []
    assert db.scalar(select(func.count()).select_from(ResourceEntry)) == 0
    # Refused callers opened nothing (a member's own new vote is allowed above).
    assert db.scalar(select(func.count()).select_from(Proposal)) == 1
    assert db.get(Proposal, proposal.id).status == "open"
    assert db.scalar(select(func.count()).select_from(Vote)) == 0
    (only,) = categories.list_all(db)
    assert (only.slug, only.name, only.is_active) == ("water", "Water", True)
    db.refresh(booking)
    assert booking.cancelled_at is None
    assert booking.confirmed_at is None
    assert booking.declined_at is None
    assert (booking.arrived_at, booking.left_at) == (None, None)
    assert [(p.bed_id, p.people) for p in booking.places] == [(bed.id, 1)]
    db.refresh(thing)
    assert rentables.values(thing) == thing_before
    assert len(rentables.list_all(db)) == 1
    for row in (meadow, bed, tent):
        db.refresh(row)
    after = (places.space_values(meadow), places.bed_values(bed), places.tent_values(tent))
    assert after == places_before
    assert len(places.spaces(db)) == 1
    assert len(places.community_tents(db)) == 1
    db.refresh(event)
    assert (event.title, event.cancelled_at, len(event.answers)) == ("Dinner", None, 1)
    db.refresh(rental)
    assert (rental.starts_at, rental.ends_at, rental.note, rental.cancelled_at) == (rental_before)
    assert db.scalar(select(func.count()).select_from(Rental)) == 1
    assert db.scalar(select(func.count()).select_from(DecisionLog)) == log_before
