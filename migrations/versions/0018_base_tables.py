"""The Base's tables as the data model describes them: the place, the people, the record.

- `member` becomes `user`, `member_role` becomes `user_role`, and every `member_id`
  becomes `user_id` (`decision_log.actor_member_id` becomes `actor_user_id`). The
  signed lines are not touched: their envelope names the actor `actor`, so the
  record still verifies.
- Roles are rows (`role`) with rights (`role_permission`); member, board, admin and
  visitor start with what each could do before. `user_role` points at a role and
  can end by itself (`expires_at`); an invite carries the role the new user gets.
- `community`, `property` and `space` hold the place; the community's name and time
  zone move out of `config_kv`, and today's rentable spaces become spaces.
- `external` holds contacts without an account.
- `config_kv` loses `updated_at` and `updated_by`: every change is in the record.

Revision ID: 0018_base_tables
Revises: 0017_merge_forecast_and_welcome
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0018_base_tables"
down_revision = "0017_merge_forecast_and_welcome"
branch_labels = None
depends_on = None

ROLE_NAMES = {"member": "Member", "board": "Board", "admin": "Admin", "visitor": "Visitor"}
ROLE_DESCRIPTIONS = {
    "member": "Everyone who belongs to the community.",
    "board": "Members who run the community between votes.",
    "admin": "Members who set COMMONS up and manage accounts.",
    "visitor": "Guests for a while. The role ends by itself on its date.",
}
# What each role could do before roles had rights of their own. Admins and the board
# also held `member`, so they get everything a member had as well.
MEMBER_RIGHTS = ("log", "rent", "propose", "vote")
STARTING_RIGHTS = {
    "member": MEMBER_RIGHTS,
    "board": (*MEMBER_RIGHTS, "cancel_votes"),
    "admin": (
        *MEMBER_RIGHTS,
        "cancel_votes",
        "manage_members",
        "manage_settings",
        "fix_others_entries",
        "manage_resources",
        "change_others_rentals",
        "manage_rentables",
    ),
    "visitor": ("log", "rent"),
}
# Columns that name a member, by table, as they were before this migration.
MEMBER_COLUMNS = {
    "auth_event": "member_id",
    "booking": "member_id",
    "calendar_token": "member_id",
    "chat_notification": "member_id",
    "decision_log": "actor_member_id",
    "event_feed": "member_id",
    "member_badge": "member_id",
    "proposal_message": "member_id",
    "resource_entry": "member_id",
    "session": "member_id",
    "vote": "member_id",
}
MOVED_KEYS = ("community.name", "community.timezone", "roles")
# Guard functions whose bodies name the member table or its columns.
GUARDS = ("resource_entry_guard", "booking_guard", "vote_guard")
RENAMED_IN_GUARDS = (("FROM member WHERE", 'FROM "user" WHERE'), ("member_id", "user_id"))


def _config(bind, key: str):
    return bind.execute(sa.text("SELECT value_json FROM config_kv WHERE key = :k"), {"k": key}).scalar()


def _rewrite_guards(bind, replacements) -> None:
    """Recreate each guard with its own stored definition, renamed."""
    for guard in GUARDS:
        definition = bind.execute(
            sa.text("SELECT pg_get_functiondef(CAST(:name AS regproc))"), {"name": guard}
        ).scalar()
        for old, new in replacements:
            definition = definition.replace(old, new)
        bind.exec_driver_sql(definition.replace("%", "%%"))


def upgrade() -> None:
    bind = op.get_bind()

    # -- people ---------------------------------------------------------------------
    op.create_table(
        "role",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("slug", sa.String(40), nullable=False, unique=True),
        sa.Column("name", sa.String(60), nullable=False),
        sa.Column("description", sa.String(500), nullable=False, server_default=""),
        sa.Column("archived_at", sa.DateTime(timezone=True)),
    )
    op.create_table(
        "role_permission",
        sa.Column("role_id", sa.Integer(), sa.ForeignKey("role.id"), primary_key=True),
        sa.Column("permission", sa.String(40), primary_key=True),
    )
    names = dict(ROLE_NAMES)
    for role in _config(bind, "roles") or []:
        names[role["slug"]] = role["name"]
    for slug, name in names.items():
        role_id = bind.execute(
            sa.text("INSERT INTO role (slug, name, description) VALUES (:s, :n, :d) RETURNING id"),
            {"s": slug, "n": name, "d": ROLE_DESCRIPTIONS.get(slug, "")},
        ).scalar()
        for right in STARTING_RIGHTS.get(slug, ()):
            bind.execute(
                sa.text("INSERT INTO role_permission (role_id, permission) VALUES (:r, :p)"),
                {"r": role_id, "p": right},
            )

    op.rename_table("member", "user")
    for table, column in MEMBER_COLUMNS.items():
        op.alter_column(table, column, new_column_name=column.replace("member_id", "user_id"))
    op.execute('ALTER INDEX IF EXISTS ix_session_member_id RENAME TO ix_session_user_id')
    _rewrite_guards(bind, RENAMED_IN_GUARDS)

    op.rename_table("member_role", "user_role")
    op.alter_column("user_role", "member_id", new_column_name="user_id")
    op.add_column("user_role", sa.Column("role_id", sa.Integer(), sa.ForeignKey("role.id")))
    op.add_column("user_role", sa.Column("expires_at", sa.DateTime(timezone=True)))
    op.execute("UPDATE user_role SET role_id = role.id FROM role WHERE role.slug = user_role.role")
    op.alter_column("user_role", "role_id", nullable=False)
    op.drop_constraint("ck_member_role_role", "user_role", type_="check")
    op.execute("ALTER TABLE user_role DROP CONSTRAINT member_role_pkey")
    op.drop_column("user_role", "role")
    op.create_primary_key("user_role_pkey", "user_role", ["user_id", "role_id"])

    op.add_column("invite", sa.Column("role_id", sa.Integer(), sa.ForeignKey("role.id")))
    op.add_column("invite", sa.Column("role_expires_at", sa.DateTime(timezone=True)))
    op.execute("UPDATE invite SET role_id = (SELECT id FROM role WHERE slug = 'member')")
    op.alter_column("invite", "role_id", nullable=False)

    op.create_table(
        "external",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("name", sa.String(100), nullable=False),
        sa.Column("email", sa.String(254)),
        sa.Column("phone", sa.String(40)),
        sa.Column("archived_at", sa.DateTime(timezone=True)),
    )

    # -- place ----------------------------------------------------------------------
    op.create_table(
        "community",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("name", sa.String(100)),
        sa.Column("description", sa.String(500), nullable=False, server_default=""),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_table(
        "property",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("slug", sa.String(40), nullable=False, unique=True),
        sa.Column("name", sa.String(100), nullable=False),
        sa.Column("address", sa.String(300)),
        sa.Column("latitude", sa.Float()),
        sa.Column("longitude", sa.Float()),
        sa.Column("timezone", sa.String(64), nullable=False),
        sa.Column("archived_at", sa.DateTime(timezone=True)),
    )
    op.create_table(
        "space",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("property_id", sa.Integer(), sa.ForeignKey("property.id"), nullable=False),
        sa.Column("slug", sa.String(40), nullable=False, unique=True),
        sa.Column("name", sa.String(60), nullable=False),
        sa.Column("description", sa.String(500), nullable=False, server_default=""),
        sa.Column("capacity_people", sa.Integer()),
        sa.Column("camping_spots", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("parking_spots", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("indoor", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("rentable", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("position", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("archived_at", sa.DateTime(timezone=True)),
    )
    op.create_index("ix_space_property_id", "space", ["property_id"])

    # A box that was already set up keeps its name and time zone; a new one gets
    # both when community.yaml is first read (app/base/community.py).
    name, timezone = _config(bind, "community.name"), _config(bind, "community.timezone")
    has_spaces = bind.execute(sa.text("SELECT 1 FROM bookable WHERE type = 'space' LIMIT 1")).scalar()
    if name is not None or timezone is not None or has_spaces:
        bind.execute(
            sa.text("INSERT INTO community (name, created_at) VALUES (:n, now())"), {"n": name}
        )
        property_id = bind.execute(
            sa.text(
                "INSERT INTO property (slug, name, timezone) VALUES ('main', :n, :tz) RETURNING id"
            ),
            {"n": name or "Main", "tz": timezone or "UTC"},
        ).scalar()
        bind.execute(
            sa.text(
                "INSERT INTO space (property_id, slug, name, description, rentable, position,"
                " archived_at)"
                " SELECT :p, slug, name, description, true, position, archived_at"
                " FROM bookable WHERE type = 'space' ORDER BY id"
            ),
            {"p": property_id},
        )

    # -- record ---------------------------------------------------------------------
    bind.execute(sa.text("DELETE FROM config_kv WHERE key = ANY(:k)"), {"k": list(MOVED_KEYS)})
    op.drop_column("config_kv", "updated_by")
    op.drop_column("config_kv", "updated_at")


def downgrade() -> None:
    bind = op.get_bind()
    op.add_column(
        "config_kv",
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
    )
    op.add_column("config_kv", sa.Column("updated_by", sa.Integer(), sa.ForeignKey("user.id")))
    name = bind.execute(sa.text("SELECT name FROM community ORDER BY id LIMIT 1")).scalar()
    timezone = bind.execute(sa.text("SELECT timezone FROM property ORDER BY id LIMIT 1")).scalar()
    for key, value in (("community.name", name), ("community.timezone", timezone)):
        if value is not None:
            bind.execute(
                sa.text("INSERT INTO config_kv (key, value_json) VALUES (:k, to_jsonb(CAST(:v AS text)))"),
                {"k": key, "v": value},
            )
    op.drop_table("space")
    op.drop_table("property")
    op.drop_table("community")
    op.drop_table("external")

    op.drop_column("invite", "role_expires_at")
    op.drop_column("invite", "role_id")

    op.add_column("user_role", sa.Column("role", sa.String(20)))
    op.execute("UPDATE user_role SET role = role.slug FROM role WHERE role.id = user_role.role_id")
    op.execute(
        "DELETE FROM user_role WHERE role NOT IN ('member', 'board', 'admin') OR role IS NULL"
    )
    op.execute("ALTER TABLE user_role DROP CONSTRAINT user_role_pkey")
    op.drop_column("user_role", "expires_at")
    op.drop_column("user_role", "role_id")
    op.alter_column("user_role", "role", nullable=False)
    op.alter_column("user_role", "user_id", new_column_name="member_id")
    op.create_primary_key("member_role_pkey", "user_role", ["member_id", "role"])
    op.create_check_constraint(
        "ck_member_role_role", "user_role", "role IN ('member', 'board', 'admin')"
    )
    op.rename_table("user_role", "member_role")

    op.execute('ALTER INDEX IF EXISTS ix_session_user_id RENAME TO ix_session_member_id')
    for table, column in MEMBER_COLUMNS.items():
        op.alter_column(table, column.replace("member_id", "user_id"), new_column_name=column)
    op.rename_table("user", "member")
    _rewrite_guards(bind, [(new, old) for old, new in RENAMED_IN_GUARDS])

    op.drop_table("role_permission")
    op.drop_table("role")
