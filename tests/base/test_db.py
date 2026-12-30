"""Database settings and table invariants."""

from datetime import datetime
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import select, text
from sqlalchemy.exc import DBAPIError, IntegrityError, StatementError

from app.base import community, members
from app.base.db import make_engine, make_sessionmaker, upgrade_database
from app.base.models import Community, ConfigKV, Role, User, UserRole, utcnow
from app.rentals.models import Rentable, Rental

# The identity tables as they were before Alembic and before `member` became `user`.
LEGACY_IDENTITY = """
CREATE TABLE member (
    id serial PRIMARY KEY, matrix_user_id varchar(255) NOT NULL UNIQUE,
    display_name varchar(100), created_at timestamptz NOT NULL, deactivated_at timestamptz);
CREATE TABLE member_role (
    member_id integer NOT NULL REFERENCES member (id), role varchar(20) NOT NULL,
    granted_at timestamptz NOT NULL, granted_by integer REFERENCES member (id),
    PRIMARY KEY (member_id, role),
    CONSTRAINT ck_member_role_role CHECK (role IN ('member', 'board', 'admin')));
CREATE TABLE session (
    id_hash varchar(64) PRIMARY KEY, member_id integer NOT NULL REFERENCES member (id),
    created_at timestamptz NOT NULL, last_seen_at timestamptz NOT NULL,
    expires_at timestamptz NOT NULL, revoked_at timestamptz);
CREATE INDEX ix_session_member_id ON session (member_id);
CREATE TABLE auth_event (
    id serial PRIMARY KEY, ts timestamptz NOT NULL, member_id integer REFERENCES member (id),
    kind varchar(40) NOT NULL, channel varchar(10) NOT NULL,
    CONSTRAINT ck_auth_event_channel CHECK (channel IN ('web', 'matrix')));
CREATE INDEX ix_auth_event_ts ON auth_event (ts);
"""


def _alembic(engine, step, revision: str) -> None:
    config = Config(str(Path(__file__).resolve().parents[2] / "alembic.ini"))
    with engine.connect() as connection:
        config.attributes["connection"] = connection
        step(config, revision)
        connection.commit()


def _upgrade_to(engine, revision: str) -> None:
    _alembic(engine, command.upgrade, revision)


def _downgrade_to(engine, revision: str) -> None:
    _alembic(engine, command.downgrade, revision)


@pytest.fixture
def file_db(clean_db):
    with make_sessionmaker(clean_db)() as s:
        yield s


def test_only_postgresql_is_accepted():
    with pytest.raises(ValueError, match="PostgreSQL"):
        make_engine("sqlite:///commons.db")


def test_timestamps_are_timestamptz(file_db):
    rows = file_db.execute(
        text(
            "SELECT column_name, data_type FROM information_schema.columns "
            "WHERE table_name = 'user' AND column_name IN ('created_at', 'deactivated_at')"
        )
    ).all()
    assert {r.data_type for r in rows} == {"timestamp with time zone"}


def test_no_password_columns(file_db):
    cols = set(
        file_db.execute(
            text("SELECT column_name FROM information_schema.columns WHERE table_name = 'user'")
        ).scalars()
    )
    assert cols == {"id", "matrix_user_id", "display_name", "created_at", "deactivated_at"}


def test_matrix_user_id_unique(file_db):
    file_db.add_all([User(matrix_user_id="@a:x.test"), User(matrix_user_id="@a:x.test")])
    with pytest.raises(IntegrityError):
        file_db.commit()


def test_a_role_must_exist(file_db):
    m = User(matrix_user_id="@a:x.test")
    file_db.add(m)
    file_db.flush()
    file_db.add(UserRole(user_id=m.id, role_id=999))
    with pytest.raises(IntegrityError):
        file_db.commit()


def test_foreign_keys_enforced(file_db):
    member = file_db.query(Role).filter_by(slug="member").one()
    file_db.add(UserRole(user_id=999, role_id=member.id))
    with pytest.raises(IntegrityError):
        file_db.commit()


def test_the_built_in_roles_start_with_what_they_could_do_before(file_db):
    rights = {r.slug: {p.permission for p in r.permissions} for r in file_db.query(Role)}
    assert rights["member"] == {
        "log", "rent", "propose", "vote", "book", "create_tasks", "take_tasks",
        "create_events", "answer_events",
    }  # fmt: skip
    assert rights["board"] == rights["member"] | {
        "cancel_votes", "confirm_bookings", "book_for_others", "assign_tasks", "manage_tasks",
        "manage_events",
    }  # fmt: skip
    assert rights["visitor"] == {"log", "rent", "book"}
    assert rights["admin"] > rights["board"]
    assert {"manage_members", "manage_settings"} <= rights["admin"]


def test_naive_datetime_rejected(file_db):
    file_db.add(User(matrix_user_id="@a:x.test", created_at=datetime(2026, 1, 1)))  # noqa: DTZ001
    with pytest.raises(StatementError):
        file_db.commit()


def test_add_member_gets_member_role_first(file_db, log_signer):
    m = members.add_member(file_db, "@a:x.test", roles=("admin",), signer=log_signer)
    assert m.role_names == {"member", "admin"}


@pytest.mark.parametrize("bad", ["nora", "@Nora:x.test", "@nora", "nora:x.test", "@a b:x.test"])
def test_add_member_rejects_bad_matrix_ids(file_db, bad):
    with pytest.raises(members.MemberError):
        members.add_member(file_db, bad)


def test_add_member_rejects_duplicates_and_unknown_roles(file_db, log_signer):
    members.add_member(file_db, "@a:x.test")
    with pytest.raises(members.MemberError):
        members.add_member(file_db, "@a:x.test")
    with pytest.raises(members.MemberError):
        members.add_member(file_db, "@b:x.test", roles=("superuser",), signer=log_signer)


def test_initial_migration_is_idempotent(clean_db):
    upgrade_database(clean_db)
    with make_sessionmaker(clean_db)() as session:
        tables = session.execute(
            text(
                "SELECT tablename FROM pg_tables "
                "WHERE schemaname = 'public' AND tablename IN "
                "('user', 'user_role', 'session', 'auth_event', 'config_kv', "
                "'signing_key', 'decision_log')"
            )
        ).scalars()
    assert set(tables) == {
        "user",
        "user_role",
        "session",
        "auth_event",
        "config_kv",
        "signing_key",
        "decision_log",
    }


def test_initial_migration_adopts_existing_identity_tables(pg_engine):
    with pg_engine.begin() as connection:
        connection.exec_driver_sql("DROP SCHEMA public CASCADE")
        connection.exec_driver_sql("CREATE SCHEMA public")
        connection.exec_driver_sql(LEGACY_IDENTITY)
        connection.exec_driver_sql(
            "INSERT INTO member (id, matrix_user_id, created_at) "
            "VALUES (7, '@existing:example.test', CURRENT_TIMESTAMP)"
        )

    upgrade_database(pg_engine)

    with pg_engine.connect() as connection:
        assert (
            connection.execute(text('SELECT matrix_user_id FROM "user" WHERE id = 7')).scalar_one()
            == "@existing:example.test"
        )
        assert set(
            connection.execute(
                text("SELECT preexisting_core FROM _commons_migration_0001_state")
            ).scalar_one()
        ) == {"member", "member_role", "session", "auth_event"}


def test_initial_migration_rejects_partial_identity_schema(pg_engine):
    with pg_engine.begin() as connection:
        connection.exec_driver_sql("DROP SCHEMA public CASCADE")
        connection.exec_driver_sql("CREATE SCHEMA public")
        connection.exec_driver_sql(LEGACY_IDENTITY.split(";")[0])

    with pytest.raises(RuntimeError, match="partial pre-migration identity schema"):
        upgrade_database(pg_engine)


def test_decision_log_rejects_update_delete_and_truncate(clean_db):
    with clean_db.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO signing_key (key_id, public_key, created_at) "
                "VALUES ('k1', 'public-key', CURRENT_TIMESTAMP)"
            )
        )
        connection.execute(
            text(
                "INSERT INTO decision_log "
                "(seq, ts, kind, payload_json, prev_hash, entry_hash, signature, key_id) "
                "VALUES (1, CURRENT_TIMESTAMP, 'test', '{}'::jsonb, :prev, :hash, :sig, 'k1')"
            ),
            {"prev": "0" * 64, "hash": "a" * 64, "sig": "b" * 128},
        )

    for statement in (
        "UPDATE decision_log SET kind = 'changed' WHERE seq = 1",
        "DELETE FROM decision_log WHERE seq = 1",
        "TRUNCATE decision_log",
    ):
        with (
            pytest.raises(DBAPIError, match="decision_log is append-only"),
            clean_db.begin() as connection,
        ):
            connection.exec_driver_sql(statement)


def test_migrations_adopt_a_database_built_before_alembic(pg_engine):
    """A box that ran main (create_all, no Alembic) keeps its members, categories and ledger."""
    from importlib import import_module

    resources = import_module("migrations.versions.0002_resources")
    # The tables main had then are the ones the first two migrations make; take away
    # what Alembic itself and the decision log added, and it looks like that box.
    with pg_engine.begin() as connection:
        connection.exec_driver_sql("DROP SCHEMA public CASCADE")
        connection.exec_driver_sql("CREATE SCHEMA public")
    _upgrade_to(pg_engine, "0002_resources")
    with pg_engine.begin() as connection:
        for table in ("alembic_version", "_commons_migration_0001_state", "config_kv"):
            connection.exec_driver_sql(f"DROP TABLE IF EXISTS {table}")
        connection.exec_driver_sql("DROP TABLE decision_log, signing_key")
        connection.exec_driver_sql("DROP FUNCTION commons_reject_decision_log_mutation() CASCADE")
        connection.exec_driver_sql("DROP FUNCTION resource_entry_guard() CASCADE")
        connection.execute(text(resources.GUARD_FUNCTION))
        connection.execute(text(resources.GUARD_TRIGGER))
        connection.exec_driver_sql(
            "CREATE TABLE config_kv (key varchar(100) PRIMARY KEY, value varchar(1000) NOT NULL, "
            "updated_at timestamptz NOT NULL)"
        )
        connection.exec_driver_sql(
            "INSERT INTO config_kv VALUES ('community.name', 'The Outpost', now()), "
            "('community_yaml.seeded_at', '2026-11-09T08:00:00+00:00', now())"
        )
        connection.exec_driver_sql(
            "INSERT INTO member (id, matrix_user_id, created_at) VALUES (1, '@a:x.test', now())"
        )
        connection.exec_driver_sql(
            "INSERT INTO resource_category (id, slug, name, unit, kind, forecast_horizon_days, "
            "position, created_at) VALUES (1, 'water', 'Water', 'l', 'stock', 30, 0, now())"
        )
        connection.exec_driver_sql(
            "INSERT INTO resource_entry (id, category_id, member_id, channel, entry_type, amount, "
            "occurred_at, created_at) VALUES (1, 1, 1, 'matrix', 'reading', 2400, now(), now())"
        )

    upgrade_database(pg_engine)

    with pg_engine.connect() as connection:
        version = connection.execute(text("SELECT version_num FROM alembic_version")).scalar_one()
        assert version == ScriptDirectory.from_config(Config("alembic.ini")).get_current_head()
        assert connection.execute(text("SELECT name FROM community")).scalar_one() == "The Outpost"
        assert connection.execute(text("SELECT amount FROM resource_entry")).scalar_one() == 2400
    with make_sessionmaker(pg_engine)() as db:
        assert community.is_seeded(db)
    with pytest.raises(DBAPIError, match="never deleted"), pg_engine.begin() as connection:
        connection.exec_driver_sql("DELETE FROM resource_entry")


def test_resource_migration_rejects_partial_schema(pg_engine):
    with pg_engine.begin() as connection:
        connection.exec_driver_sql("DROP SCHEMA public CASCADE")
        connection.exec_driver_sql("CREATE SCHEMA public")
    upgrade_database(pg_engine)
    with pg_engine.begin() as connection:
        connection.exec_driver_sql("DROP TABLE resource_alias")
        connection.exec_driver_sql(
            "UPDATE alembic_version SET version_num = '0001_postgresql_core'"
        )
    with pytest.raises(RuntimeError, match="partial resource schema"):
        upgrade_database(pg_engine)


def test_the_base_tables_migration_keeps_people_roles_place_and_record(clean_db, log_signer):
    """Down to the member tables and up again: same people, roles, place; the record verifies."""
    from app.base import decision_log

    with make_sessionmaker(clean_db)() as db:
        ada = members.add_member(db, "@ada:x.test", "Ada", ("admin",), signer=log_signer)
        nora = members.add_member(db, "@nora:x.test", "Nora", signer=log_signer)
        members.grant_role(db, nora, "board", ada.id, signer=log_signer, channel="web")
        db.add(Community(name="The Outpost"))
        community.main_property(db).timezone = "Europe/Stockholm"
        # A space rented before spaces were no longer rented.
        db.add(Rentable(slug="hall", name="Hall", type="space", archived_at=utcnow()))
        db.commit()
        head = decision_log.verify_db(db)
    assert head.ok

    _downgrade_to(clean_db, "0017_merge_forecast_and_welcome")
    with clean_db.connect() as connection:
        roles = connection.execute(
            text(
                "SELECT m.matrix_user_id, r.role FROM member_role r "
                "JOIN member m ON m.id = r.member_id ORDER BY 1, 2"
            )
        ).all()
        config = dict(connection.execute(text("SELECT key, value_json FROM config_kv")).all())
    assert roles == [
        ("@ada:x.test", "admin"),
        ("@ada:x.test", "member"),
        ("@nora:x.test", "board"),
        ("@nora:x.test", "member"),
    ]
    assert config["community.name"] == "The Outpost"
    assert config["community.timezone"] == "Europe/Stockholm"

    _upgrade_to(clean_db, "head")
    with make_sessionmaker(clean_db)() as db:
        assert {m.matrix_user_id: m.role_names for m in members.list_members(db)} == {
            "@ada:x.test": {"member", "admin"},
            "@nora:x.test": {"member", "board"},
        }
        assert db.scalar(text("SELECT name FROM community")) == "The Outpost"
        assert str(community.timezone(db)) == "Europe/Stockholm"
        assert db.scalars(text("SELECT slug FROM space")).all() == ["hall"]
        assert db.get(ConfigKV, "community.name") is None
        after = decision_log.verify_db(db)
    assert (after.ok, after.head_seq, after.head_hash) == (True, head.head_seq, head.head_hash)


def test_the_rentals_migration_renames_and_keeps_everything(clean_db, log_signer):
    """Down to "booking" and up again: same rentals, settings, badge, feed; the record verifies."""
    from datetime import timedelta

    from app.badges.models import BadgeRule
    from app.base import decision_log
    from app.notifications import outbox
    from app.rentals import rentables, rentals

    with make_sessionmaker(clean_db)() as db:
        ada = members.add_member(db, "@ada:x.test", "Ada", ("admin",), signer=log_signer)
        nora = members.add_member(db, "@nora:x.test", "Nora", signer=log_signer)
        hall = rentables.create(db, rentables.ThingSpec(name="Hall", type="tool"))
        db.add(ConfigKV(key="rentals", value_json={"open_rental_hours": 5}))
        db.add(
            BadgeRule(slug="kept", name="Kept", rule_json={"count": "rentals_honoured", "min": 1})
        )
        start = utcnow() + timedelta(days=1)
        kept = rentals.rent(db, nora, hall, start, start + timedelta(hours=1), channel="web")
        dropped = rentals.rent(db, nora, hall, start + timedelta(hours=2), channel="web")
        rentals.admin_cancel(db, ada, dropped, "double", log_signer)
        outbox.queue(db, "rental.created", subject=("rental", kept.id))
        db.commit()
        head = decision_log.verify_db(db)
    assert head.ok

    _downgrade_to(clean_db, "0018_base_tables")
    with clean_db.connect() as connection:
        assert connection.execute(text("SELECT count(*) FROM booking")).scalar_one() == 2
        assert connection.execute(
            text("SELECT value_json FROM config_kv WHERE key = 'bookings'")
        ).scalar_one() == {"open_booking_hours": 5}
        counter = connection.execute(text("SELECT rule_json->>'count' FROM badge_rule"))
        assert counter.scalar_one() == "bookings_honoured"
        feed = connection.execute(text("SELECT kind, data FROM event_feed")).all()
        assert all(kind.startswith("booking.") for kind, _ in feed)
        assert ("booking.created", {"booking_id": kept.id}) in feed

    _upgrade_to(clean_db, "head")
    with make_sessionmaker(clean_db)() as db:
        kept_and_dropped = db.scalars(select(Rental).order_by(Rental.id))
        assert [(r.id, r.rentable.slug) for r in kept_and_dropped] == [
            (kept.id, "hall"),
            (dropped.id, "hall"),
        ]
        assert rentables.settings(db).open_rental_hours == 5
        assert db.scalar(select(BadgeRule.rule_json)) == {"count": "rentals_honoured", "min": 1}
        feed = [
            tuple(r)
            for r in db.execute(text("SELECT kind, subject_kind, subject_id FROM notification"))
        ]
        assert all(kind.startswith("rental.") for kind, _, _ in feed)
        assert ("rental.created", "rental", kept.id) in feed
        with pytest.raises(DBAPIError, match="rentals are never deleted"), db.begin_nested():
            db.execute(text("DELETE FROM rental"))
        after = decision_log.verify_db(db)
    assert (after.ok, after.head_seq, after.head_hash) == (True, head.head_seq, head.head_hash)


def test_the_places_migration_adds_and_removes_only_its_tables(clean_db):
    def tables() -> set[str]:
        with clean_db.connect() as connection:
            found = connection.execute(
                text("SELECT tablename FROM pg_tables WHERE tablename IN ('bed', 'tent', 'van')")
            )
            return set(found.scalars())

    assert tables() == {"bed", "tent", "van"}
    _downgrade_to(clean_db, "0019_rentals")
    assert tables() == set()
    _upgrade_to(clean_db, "head")
    assert tables() == {"bed", "tent", "van"}


def test_the_bookings_migration_adds_its_tables_and_rights_and_takes_them_away(clean_db):
    def state() -> tuple[set[str], set[tuple[str, str]]]:
        with clean_db.connect() as connection:
            tables = connection.execute(
                text(
                    "SELECT tablename FROM pg_tables"
                    " WHERE tablename IN ('booking', 'booking_place')"
                )
            )
            rights = connection.execute(
                text(
                    "SELECT role.slug, permission FROM role_permission JOIN role"
                    " ON role.id = role_id WHERE permission LIKE '%book%'"
                )
            )
            return set(tables.scalars()), {tuple(r) for r in rights}

    after = state()
    assert after[0] == {"booking", "booking_place"}
    assert ("visitor", "book") in after[1]
    assert ("board", "confirm_bookings") in after[1]
    assert ("member", "confirm_bookings") not in after[1]
    _downgrade_to(clean_db, "0021_rental_ends_at_end_time")
    assert state() == (set(), set())
    _upgrade_to(clean_db, "head")
    assert state() == after


def test_rented_spaces_are_archived_and_outside_contacts_go(clean_db):
    """Up from 0022: a rented space is archived with its rental, a car stays."""
    _downgrade_to(clean_db, "0022_bookings")
    with clean_db.begin() as connection:
        connection.exec_driver_sql(
            "INSERT INTO \"user\" (id, matrix_user_id, created_at) VALUES (1, '@ana:x.test', now())"
        )
        connection.exec_driver_sql(
            "INSERT INTO rentable (id, slug, name, type, description, position, created_at)"
            " VALUES (1, 'hall', 'Hall', 'space', '', 1, now()),"
            " (2, 'car', 'Car', 'vehicle', '', 2, now())"
        )
        connection.exec_driver_sql(
            "INSERT INTO rental (rentable_id, user_id, starts_at, ends_at, blocks_until,"
            " channel, created_at) VALUES (1, 1, now(), now() + interval '1 hour',"
            " now() + interval '1 hour', 'web', now())"
        )
    _upgrade_to(clean_db, "head")
    with clean_db.connect() as connection:
        archived = connection.execute(
            text("SELECT slug, archived_at IS NOT NULL FROM rentable ORDER BY id")
        ).all()
        rentals = connection.execute(text("SELECT count(*) FROM rental")).scalar_one()
        external = connection.execute(text("SELECT to_regclass('external')")).scalar_one()
    assert archived == [("hall", True), ("car", False)]
    assert (rentals, external) == (1, None)
    with pytest.raises(IntegrityError, match="ck_rentable_type"), clean_db.begin() as connection:
        connection.exec_driver_sql("UPDATE rentable SET archived_at = NULL WHERE slug = 'hall'")


def test_the_guards_name_the_user_table_after_the_migration(clean_db):
    with clean_db.connect() as connection:
        bodies = connection.execute(
            text(
                "SELECT prosrc FROM pg_proc WHERE proname IN "
                "('resource_entry_guard', 'rental_guard', 'vote_guard', 'ballot_guard')"
            )
        ).scalars()
        joined = "\n".join(bodies)
    assert "member_id" not in joined
    assert 'FROM "user" WHERE' in joined
