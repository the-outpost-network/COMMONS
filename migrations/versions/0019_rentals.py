"""What the code called a booking is a rental: `booking` becomes `rental`, `bookable` `rentable`.

The word "booking" is then free for a place to sleep. Columns, constraints, indexes,
sequences, the guard trigger, the stored settings, the badge counter and the event
feed are renamed with the tables. Signed decision-log lines keep their old names
(`booking.changed_by_admin`, `bookable`): they are never rewritten, and the log page
reads both.

Revision ID: 0019_rentals
Revises: 0018_base_tables
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0019_rentals"
down_revision = "0018_base_tables"
branch_labels = None
depends_on = None

TABLES = (("booking", "rental"), ("bookable", "rentable"))
COLUMNS = (("rental", "bookable_id", "rentable_id"),)
CONSTRAINTS = (
    ("rentable", "bookable_pkey", "rentable_pkey"),
    ("rentable", "bookable_slug_key", "rentable_slug_key"),
    ("rentable", "ck_bookable_type", "ck_rentable_type"),
    ("rental", "booking_pkey", "rental_pkey"),
    ("rental", "ck_booking_channel", "ck_rental_channel"),
    ("rental", "ck_booking_times", "ck_rental_times"),
    ("rental", "ck_booking_blocks", "ck_rental_blocks"),
    ("rental", "ck_booking_cancelled_by", "ck_rental_cancelled_by"),
    ("rental", "ck_booking_cancel_or_return", "ck_rental_cancel_or_return"),
    ("rental", "booking_bookable_id_fkey", "rental_rentable_id_fkey"),
    ("rental", "booking_member_id_fkey", "rental_user_id_fkey"),
    ("rental", "fk_booking_updated_by", "fk_rental_updated_by"),
    ("rental", "booking_cancelled_by_fkey", "rental_cancelled_by_fkey"),
    ("rental", "ex_booking_overlap", "ex_rental_overlap"),
)
# Primary keys, unique and exclusion constraints rename their index with them.
INDEXES = (
    ("ix_booking_bookable_id", "ix_rental_rentable_id"),
    ("ix_booking_member_id", "ix_rental_user_id"),
    ("ix_booking_starts_at", "ix_rental_starts_at"),
)
SEQUENCES = (("booking_id_seq", "rental_id_seq"), ("bookable_id_seq", "rentable_id_seq"))
TRIGGERS = (("booking_guard", "rental_guard"), ("booking_no_truncate", "rental_no_truncate"))
CONFIG_KEYS = (
    ("bookings", "rentals"),
    ("community_yaml.bookings_seeded_at", "community_yaml.rentals_seeded_at"),
)
GUARD_WORDS = (
    ("bookable_id", "rentable_id"),
    ("bookings are never deleted", "rentals are never deleted"),
    ("booking % was", "rental % was"),
    (
        "who booked what can''t change; cancel and book again",
        "who rented what can''t change; cancel and rent again",
    ),
    ("FUNCTION public.booking_guard()", "FUNCTION public.rental_guard()"),
)


def _rename(bind, forward: bool) -> None:
    def pick(pair):
        return pair if forward else pair[::-1]

    tables = TABLES if forward else tuple(reversed(TABLES))
    for old, new in map(pick, tables):
        op.rename_table(old, new)
    table = "rental" if forward else "booking"
    for _, old_col, new_col in COLUMNS:
        old, new = pick((old_col, new_col))
        op.alter_column(table, old, new_column_name=new)
    for owner, old_name, new_name in CONSTRAINTS:
        old, new = pick((old_name, new_name))
        on = owner if forward else dict(t[::-1] for t in TABLES)[owner]
        op.execute(f'ALTER TABLE "{on}" RENAME CONSTRAINT "{old}" TO "{new}"')
    for old, new in map(pick, INDEXES):
        op.execute(f'ALTER INDEX "{old}" RENAME TO "{new}"')
    for old, new in map(pick, SEQUENCES):
        op.execute(f'ALTER SEQUENCE "{old}" RENAME TO "{new}"')

    # The guard function gets its new name and wording; each trigger is made again
    # from its own stored definition, pointing at it.
    old_fn, new_fn = pick(("booking_guard", "rental_guard"))
    definition = bind.execute(
        sa.text("SELECT pg_get_functiondef(CAST(:name AS regproc))"), {"name": old_fn}
    ).scalar()
    for words in GUARD_WORDS:
        definition = definition.replace(*pick(words))
    bind.exec_driver_sql(definition.replace("%", "%%"))
    for old, new in map(pick, TRIGGERS):
        trigger = bind.execute(
            sa.text("SELECT pg_get_triggerdef(oid) FROM pg_trigger WHERE tgname = :name"),
            {"name": old},
        ).scalar()
        op.execute(f'DROP TRIGGER "{old}" ON "{table}"')
        bind.exec_driver_sql(trigger.replace(old, new).replace(f"{old_fn}()", f"{new_fn}()"))
    op.execute(f"DROP FUNCTION {old_fn}()")

    for old, new in map(pick, CONFIG_KEYS):
        bind.execute(
            sa.text("UPDATE config_kv SET key = :new WHERE key = :old"), {"old": old, "new": new}
        )
    old_setting, new_setting = pick(("open_booking_hours", "open_rental_hours"))
    bind.execute(
        sa.text(
            "UPDATE config_kv"
            " SET value_json = (value_json - CAST(:old AS text))"
            "   || jsonb_build_object(CAST(:new AS text), value_json -> CAST(:old AS text))"
            " WHERE key = :key AND value_json ? CAST(:old AS text)"
        ),
        {"key": pick(CONFIG_KEYS[0])[1], "old": old_setting, "new": new_setting},
    )
    old_counter, new_counter = pick(("bookings_honoured", "rentals_honoured"))
    bind.execute(
        sa.text(
            "UPDATE badge_rule"
            " SET rule_json = jsonb_set(rule_json, '{count}', to_jsonb(CAST(:new AS text)))"
            " WHERE rule_json->>'count' = :old"
        ),
        {"old": old_counter, "new": new_counter},
    )
    old_kind, new_kind = pick(("booking.", "rental."))
    old_key, new_key = pick(("booking_id", "rental_id"))
    bind.execute(
        sa.text(
            "UPDATE event_feed"
            " SET kind = CAST(:new_kind AS text) || substr(kind, length(CAST(:old_kind AS text)) + 1),"
            " data = CASE WHEN data ? CAST(:old_key AS text)"
            "   THEN (data - CAST(:old_key AS text))"
            "     || jsonb_build_object(CAST(:new_key AS text), data -> CAST(:old_key AS text))"
            "   ELSE data END"
            " WHERE kind LIKE CAST(:old_kind AS text) || '%'"
        ),
        {"old_kind": old_kind, "new_kind": new_kind, "old_key": old_key, "new_key": new_key},
    )


def upgrade() -> None:
    _rename(op.get_bind(), forward=True)


def downgrade() -> None:
    _rename(op.get_bind(), forward=False)
