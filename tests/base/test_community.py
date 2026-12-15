"""community.yaml: the strict non-category sections and the signed seed.

Category rules, seeding once and the startup error live in test_categories.py.
"""

from __future__ import annotations

import dataclasses
import logging
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.badges.models import BadgeRule
from app.base import community
from app.base import decision_log as dl
from app.base.main import create_app
from app.base.models import ConfigKV, DecisionLog, Space
from app.rentals import community_file as rental_file
from app.rentals import rentables
from app.resources import categories

EXAMPLE = Path(__file__).parents[2] / "community.yaml.example"
LOG = logging.getLogger("test")


LINE = "required_share: more_than_half"


def example() -> str:
    return EXAMPLE.read_text(encoding="utf-8")


def problems(source: str) -> str:
    with pytest.raises(community.CommunityConfigError) as e:
        community.parse(source)
    return str(e.value)


# --- schema -----------------------------------------------------------------


def test_example_is_valid():
    config = community.parse(example())
    assert config.community.name == "The Outpost"
    assert {r.slug for r in config.roles} == {"member", "board", "admin", "visitor"}
    assert [(t.name, t.type) for t in rental_file.things(config)] == [
        ("Car", "vehicle"),
        ("Saw", "tool"),
    ]
    assert config.rentals.open_rental_hours == 2
    assert config.voting.quorum_pct is None
    assert config.voting.required_share == "more_than_half"
    assert config.voting.duration_days == 2


def test_example_guide_fits_the_model_context():
    config = community.parse(example())
    titles = [t.title for t in config.guide]
    assert "Dishwasher" in titles
    assert "Pant (deposit bottles and cans)" in titles
    assert sum(len(t.title) + len(t.text) for t in config.guide) <= community.GUIDE_MAX_CHARS


def test_guide_is_checked():
    base = "resource_categories:\n  - {slug: water, name: Water, unit: l, kind: stock}\nguide:\n"
    assert "there twice" in problems(
        base + "  - {title: Sauna, text: a}\n  - {title: sauna, text: b}\n"
    )
    too_long = "x" * community.GUIDE_TOPIC_MAX_CHARS
    many = "".join(f"  - {{title: T{n}, text: {too_long}}}\n" for n in range(6))
    assert "fits the model's context" in problems(base + many)
    assert "guide[0].text" in problems(base + "  - {title: Sauna, text: ''}\n")
    assert "guide[0].when" in problems(base + "  - {title: Sauna, text: a, when: now}\n")


def test_sections_other_than_categories_are_optional():
    config = community.parse(
        "resource_categories:\n  - {slug: water, name: Water, unit: l, kind: stock}\n"
    )
    assert config.roles is None
    assert config.voting is None
    assert config.config_values() == {}
    assert rental_file.things(config) == []
    assert config.guide == []
    assert config.rentals == rentables.RentalSettings()


def test_typo_is_an_error_not_ignored():
    msg = problems(example().replace("quorum_pct:", "quorom_pct:"))
    assert "voting.quorom_pct: unknown setting (typo?)" in msg


def test_all_problems_reported_with_location():
    source = (
        example()
        .replace("Europe/Stockholm", "Mars/Base")
        .replace(LINE, "required_share: most")
        .replace("type: tool", "type: gadget")
        .replace("count: votes", "count: water_used")
    )
    msg = problems(source)
    for expected in (
        "community.timezone: unknown time zone 'Mars/Base'",
        "rentable[1].type: must be vehicle, tool or space",
        "voting.required_share: must be",
        "badges[4] (voter).rule.count: must be",
    ):
        assert expected in msg


def test_duplicate_slugs_and_names_rejected():
    source = example().replace("name: Saw", "name: car")
    assert "the name 'car' is used twice" in problems(source)
    assert "spaces: slug 'theatre' is used twice" in problems(
        LEGACY.replace("slug: workshop", "slug: theatre")
    )


def test_roles_are_the_built_in_ones():
    source = example().replace("slug: board", "slug: council")
    assert "roles: only member, board, admin, visitor; you can rename them" in problems(source)


def test_roles_can_be_renamed():
    config = community.parse(example().replace("name: Board", "name: Council"))
    assert {r.name for r in config.roles} == {"Member", "Council", "Admin", "Visitor"}


def test_settings_from_before_open_and_secret_votes_keep_working():
    """Vote types and a currency are gone; the first type's length is the default."""
    older = {
        "quorum_pct": 50,
        "required_share": "more_than_half",
        "currency": "SEK",
        "types": [{"slug": "spending", "name": "Spending", "duration_days": 5, "amount": True},
                  {"slug": "events", "name": "Events", "duration_days": 1}],
    }  # fmt: skip
    voting = community.Voting.model_validate(older)
    assert (voting.duration_days, voting.quorum_pct) == (5, 50)
    assert "types" not in voting.model_dump()


@pytest.mark.parametrize("days", ["0", "31"])
def test_the_voting_length_is_checked(days):
    source = example().replace("duration_days: 2", f"duration_days: {days}")
    assert "duration_days" in problems(source)


@pytest.mark.parametrize(("number", "rule"), [
    ("50", "more_than_half"), ("60", "two_thirds"), ("66.67", "two_thirds"),
    ("75", "three_quarters"), ("80", "unanimous"),
])  # fmt: skip
def test_an_older_number_becomes_the_first_rule_as_strict(number, rule):
    older = example().replace(LINE, f"threshold_pct: {number}")
    assert community.parse(older).voting.required_share == rule


@pytest.mark.parametrize("number", ["40", "100", "most"])
def test_an_older_number_still_has_to_make_sense(number):
    older = example().replace(LINE, f"threshold_pct: {number}")
    assert "threshold_pct must be at least 50 and less than 100" in problems(older)


def test_yaml_syntax_error_has_line():
    msg = problems("community:\n  name: [unclosed\n")
    assert msg.startswith("community.yaml (line 3")
    assert "not valid YAML" in msg


def test_directory_instead_of_file(tmp_path):
    (tmp_path / "community.yaml").mkdir()  # what Docker creates for a missing bind-mount source
    with pytest.raises(community.CommunityConfigError, match="a directory"):
        community.load(tmp_path / "community.yaml")


# --- signed seed ------------------------------------------------------------


@pytest.fixture
def signer(clean_db, tmp_path):
    with Session(clean_db) as db, db.begin():
        return dl.init_signer(db, tmp_path / "keys")


def test_seed_writes_config_and_signed_log(clean_db, signer):
    community.seed_once(clean_db, EXAMPLE, LOG, signer)
    with Session(clean_db) as db:
        assert [c.slug for c in categories.list_all(db)] == ["water", "firewood"]
        assert community.get(db, "voting")["required_share"] == "more_than_half"
        assert str(community.timezone(db)) == "Europe/Stockholm"
        assert community.get(db, "badges") is None  # badge rules have their own table
        rules = db.scalars(select(BadgeRule).order_by(BadgeRule.position)).all()
        assert [(r.slug, r.rule_json) for r in rules] == [
            ("first-log", {"count": "ledger_entries", "min": 1}),
            ("regular", {"count": "ledger_entries", "min": 10}),
            ("week-of-logs", {"count": "ledger_days_in_a_row", "min": 7}),
            ("good-borrower", {"count": "rentals_honoured", "min": 1}),
            ("voter", {"count": "votes", "min": 5}),
        ]
        entries = dl.load_entries(db)
        assert {e["kind"] for e in entries} == {"config.changed"}
        keys = [e["payload"]["key"] for e in entries]
        assert keys[0] == "resource_categories"
        assert set(keys) >= {community.NAME_KEY, "roles", "voting", "badges"}
        assert set(keys) >= {"rentable", "rentals", community.GUIDE_KEY}
        assert community.guide_seeded(db)
        prompt = community.guide_for_prompt(db)
        assert prompt.startswith("## About the Outpost\n")
        assert "\n\n## Dishwasher\n" in prompt
        first = entries[0]
        assert (first["payload"]["old"], first["payload"]["source"]) == (None, "community.yaml")
        assert first["actor"] is None
        assert [c["slug"] for c in first["payload"]["new"]] == ["water", "firewood"]
        assert dl.verify_db(db).ok
    assert community.community_name(clean_db) == "The Outpost"


def test_seed_logs_only_once(clean_db, signer, tmp_path):
    community.seed_once(clean_db, EXAMPLE, LOG, signer)
    with Session(clean_db) as db:
        before = db.scalar(select(func.count()).select_from(DecisionLog))
    changed = tmp_path / "community.yaml"
    changed.write_text(example().replace(LINE, "required_share: unanimous"), "utf-8")
    community.seed_once(clean_db, changed, LOG, signer)
    with Session(clean_db) as db:
        assert community.get(db, "voting")["required_share"] == "more_than_half"
        assert db.scalar(select(func.count()).select_from(DecisionLog)) == before


def test_invalid_seed_writes_nothing(clean_db, signer, tmp_path):
    bad = tmp_path / "community.yaml"
    bad.write_text(example().replace(LINE, "required_share: most"), encoding="utf-8")
    with pytest.raises(community.CommunityConfigError, match="required_share"):
        community.seed_once(clean_db, bad, LOG, signer)
    with Session(clean_db) as db:
        assert not community.is_seeded(db)
        assert categories.list_all(db) == []
        assert dl.load_entries(db) == []


OLD_VOTING = {"default_duration_days": 7, "quorum_pct": 50, "threshold_pct": 50}


def _store_old_voting(clean_db):
    with Session(clean_db) as db, db.begin():
        row = db.get(ConfigKV, "voting")
        row.value_json = OLD_VOTING


def test_outdated_voting_rules_are_replaced_once_and_signed(clean_db, signer):
    community.seed_once(clean_db, EXAMPLE, LOG, signer)
    _store_old_voting(clean_db)  # what a box seeded before vote types holds
    community.seed_once(clean_db, EXAMPLE, LOG, signer)
    with Session(clean_db) as db:
        voting = community.get(db, "voting")
        assert voting["duration_days"] == 2
        last = dl.load_entries(db)[-1]
        assert last["kind"] == "config.changed"
        assert last["payload"]["key"] == "voting"
        assert last["payload"]["old"] == OLD_VOTING
        assert last["payload"]["new"] == voting
        assert dl.verify_db(db).ok
        count = db.scalar(select(func.count()).select_from(DecisionLog))
    community.seed_once(clean_db, EXAMPLE, LOG, signer)  # current rules: left alone
    with Session(clean_db) as db:
        assert db.scalar(select(func.count()).select_from(DecisionLog)) == count


def _delete_voting(clean_db):
    with Session(clean_db) as db, db.begin():
        db.delete(db.get(ConfigKV, "voting"))


def test_missing_voting_rules_are_added_once_and_signed(clean_db, signer):
    community.seed_once(clean_db, EXAMPLE, LOG, signer)
    _delete_voting(clean_db)  # a box seeded before voting rules were copied
    community.seed_once(clean_db, EXAMPLE, LOG, signer)
    with Session(clean_db) as db:
        voting = community.get(db, "voting")
        assert voting["duration_days"] == 2
        last = dl.load_entries(db)[-1]
        assert last["kind"] == "config.changed"
        assert last["payload"]["key"] == "voting"
        assert last["payload"]["old"] is None
        assert last["payload"]["new"] == voting
        assert dl.verify_db(db).ok
        count = db.scalar(select(func.count()).select_from(DecisionLog))
    community.seed_once(clean_db, EXAMPLE, LOG, signer)  # now current: left alone
    with Session(clean_db) as db:
        assert db.scalar(select(func.count()).select_from(DecisionLog)) == count


def test_missing_rules_and_a_file_without_voting_do_not_stop_the_box(clean_db, signer, tmp_path):
    community.seed_once(clean_db, EXAMPLE, LOG, signer)
    _delete_voting(clean_db)
    no_voting = tmp_path / "community.yaml"
    no_voting.write_text(example().split("\nvoting:")[0] + "\n", encoding="utf-8")
    community.seed_once(clean_db, no_voting, LOG, signer)  # logs a warning, raises nothing
    with Session(clean_db) as db:
        assert community.get(db, "voting") is None


def test_current_voting_rules_are_never_overwritten_from_the_file(clean_db, signer, tmp_path):
    community.seed_once(clean_db, EXAMPLE, LOG, signer)
    changed = tmp_path / "community.yaml"
    changed.write_text(example().replace(LINE, "required_share: unanimous"), "utf-8")
    community.seed_once(clean_db, changed, LOG, signer)
    with Session(clean_db) as db:
        assert community.get(db, "voting")["required_share"] == "more_than_half"


def test_stored_rules_with_an_older_number_are_kept(clean_db, signer):
    community.seed_once(clean_db, EXAMPLE, LOG, signer)
    with Session(clean_db) as db, db.begin():
        row = db.get(ConfigKV, "voting")
        stored = {k: v for k, v in row.value_json.items() if k != "required_share"}
        row.value_json = {**stored, "threshold_pct": 50}
        count = db.scalar(select(func.count()).select_from(DecisionLog))
    community.seed_once(clean_db, EXAMPLE, LOG, signer)
    with Session(clean_db) as db:
        assert community.get(db, "voting")["threshold_pct"] == 50
        assert db.scalar(select(func.count()).select_from(DecisionLog)) == count
        rules = community.Voting.model_validate(community.get(db, "voting"))
        assert rules.required_share == "more_than_half"


def test_outdated_rules_and_a_broken_file_do_not_stop_the_box(clean_db, signer, tmp_path):
    community.seed_once(clean_db, EXAMPLE, LOG, signer)
    _store_old_voting(clean_db)
    bad = tmp_path / "community.yaml"
    bad.write_text("voting: [", encoding="utf-8")
    community.seed_once(clean_db, bad, LOG, signer)  # logs a warning, raises nothing
    with Session(clean_db) as db:
        assert community.get(db, "voting") == OLD_VOTING


# --- app startup ------------------------------------------------------------


def test_app_start_creates_key_seeds_and_keeps_both(settings, fake_model):
    seeded = dataclasses.replace(settings, community_file=EXAMPLE)
    first = create_app(seeded, require_secrets=False, agent_model=fake_model)
    with TestClient(first, base_url="https://commons.example.test"):
        key_id = first.state.log_signer.key_id
    assert (settings.key_dir / dl.KEY_FILE).exists()
    with first.state.sessionmaker() as db:
        entries = len(dl.load_entries(db))
        assert set(dl.public_keys(db)) == {key_id}
    first.state.engine.dispose()

    again = create_app(seeded, require_secrets=False, agent_model=fake_model)
    with TestClient(again, base_url="https://commons.example.test"):
        assert again.state.log_signer.key_id == key_id
    with again.state.sessionmaker() as db:
        assert len(dl.load_entries(db)) == entries
        assert dl.verify_db(db).ok
    again.state.engine.dispose()


# --- rentable things and rental settings ----------------------------------------

LEGACY = """\
resource_categories:
  - {slug: water, name: Water, unit: l, kind: stock}
spaces:
  - {slug: theatre, name: Theatre}
  - {slug: workshop, name: Workshop, description: Tools and benches}
"""


def test_a_file_with_the_names_from_before_rentals_still_reads_the_same():
    older = (
        example()
        .replace("rentable:", "bookable:")
        .replace("rentals:\n  open_rental_hours: 2", "bookings:\n  open_booking_hours: 3")
        .replace("count: rentals_honoured", "count: bookings_honoured")
    )
    assert older != example()
    old, new = community.parse(older), community.parse(example())
    assert old.rentable == new.rentable
    assert old.rentals.open_rental_hours == 3
    assert [b.rule.count for b in old.badges] == [b.rule.count for b in new.badges]


def test_rentals_sections_are_checked():
    assert "must be less than or equal to 24" in problems(
        example().replace("open_rental_hours: 2", "open_rental_hours: 48")
    )
    # Unquoted 22:00 is a number in YAML; the message says to quote it.
    assert 'use a time like "22:00", in quotes' in problems(
        example().replace('quiet_hours_start: "22:00"', "quiet_hours_start: 22:00")
    )
    clash = LEGACY + "rentable:\n  - {name: THEATRE, type: space}\n"
    assert "the name 'Theatre' is used twice" in problems(clash)


def test_seed_creates_rentable_and_settings(clean_db, signer):
    community.seed_once(clean_db, EXAMPLE, LOG, signer)
    with Session(clean_db) as db:
        things = {t.slug: (t.type, t.location) for t in rentables.list_active(db)}
        assert things == {
            "car": ("vehicle", "the barn"),
            "saw": ("tool", "the workshop"),
        }
        assert rentables.settings(db).quiet_hours_start == "22:00"
        assert community.late_seeded(db, rental_file.SECTION)
        assert community.get(db, "spaces") is None


def test_spaces_in_an_older_file_become_spaces_not_things_to_rent(clean_db, signer, tmp_path):
    legacy = tmp_path / "community.yaml"
    legacy.write_text(LEGACY + "rentable:\n  - {name: Sauna, type: space}\n", encoding="utf-8")
    community.seed_once(clean_db, legacy, LOG, signer)
    with Session(clean_db) as db:
        assert rentables.list_all(db) == []
        spaces = db.scalars(select(Space).order_by(Space.position)).all()
        assert [(s.slug, s.description, s.archived_at) for s in spaces] == [
            ("sauna", "", None),
            ("theatre", "", None),
            ("workshop", "Tools and benches", None),
        ]


def test_box_seeded_before_rentals_gets_only_the_rentals(clean_db, signer, monkeypatch):
    from app.rentals import rentables

    with monkeypatch.context() as m:  # what a box seeded before G1 looks like
        m.setattr(community, "seed_late", lambda *a: None)
        community.seed_once(clean_db, EXAMPLE, LOG, signer)
    with Session(clean_db) as db:
        assert not community.late_seeded(db, rental_file.SECTION)
        before = len(dl.load_entries(db))

    community.seed_once(clean_db, EXAMPLE, LOG, signer)
    with Session(clean_db) as db:
        assert [c.slug for c in categories.list_all(db)] == ["water", "firewood"]
        assert len(rentables.list_active(db)) == 2
        added = dl.load_entries(db)[before:]
        assert [e["payload"]["key"] for e in added] == ["rentable", "rentals"]
        assert dl.verify_db(db).ok

    community.seed_once(clean_db, EXAMPLE, LOG, signer)  # and only once
    with Session(clean_db) as db:
        assert len(dl.load_entries(db)) == before + 2


def test_box_seeded_before_the_guide_gets_only_the_guide(clean_db, signer, monkeypatch):
    with monkeypatch.context() as m:  # what a box seeded before the guide looks like
        m.setattr(community, "seed_guide", lambda *a: None)
        community.seed_once(clean_db, EXAMPLE, LOG, signer)
    with Session(clean_db) as db:
        assert not community.guide_seeded(db)
        assert community.guide_for_prompt(db) == ""
        before = len(dl.load_entries(db))

    community.seed_once(clean_db, EXAMPLE, LOG, signer)
    with Session(clean_db) as db:
        added = dl.load_entries(db)[before:]
        assert [e["payload"]["key"] for e in added] == [community.GUIDE_KEY]
        assert "## Sauna\n" in community.guide_for_prompt(db)
        assert len(rentables.list_active(db)) == 2  # rentals not seeded twice
        assert dl.verify_db(db).ok

    community.seed_once(clean_db, EXAMPLE, LOG, signer)  # and only once
    with Session(clean_db) as db:
        assert len(dl.load_entries(db)) == before + 1
