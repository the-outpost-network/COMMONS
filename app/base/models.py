"""The Base's tables: the place, the people and the record.

Matrix handles authentication, so COMMONS stores no passwords: a user is
identified by their Matrix user id. What a user may do comes from their roles
(`role_permission`), never from a role's name.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    String,
    Text,
    TypeDecorator,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship

# The roles every community starts with. Their rights are rows in role_permission,
# which admins can change; these slugs only name them.
MEMBER, BOARD, ADMIN, VISITOR = "member", "board", "admin", "visitor"
BUILT_IN_ROLES = (MEMBER, BOARD, ADMIN, VISITOR)
CHANNELS = ("web", "matrix")


def utcnow() -> datetime:
    return datetime.now(UTC)


class UTCDateTime(TypeDecorator):
    """``timestamptz`` that refuses naive datetimes and returns UTC."""

    impl = DateTime(timezone=True)
    cache_ok = True

    def process_bind_param(self, value, dialect):
        if value is not None and value.tzinfo is None:
            raise ValueError("naive datetime; use timezone-aware UTC")
        return value

    def process_result_value(self, value, dialect):
        return None if value is None else value.astimezone(UTC)


class Base(DeclarativeBase):
    pass


# -- the place ----------------------------------------------------------------------


class Community(Base):
    """The community itself. There is one row."""

    __tablename__ = "community"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str | None] = mapped_column(String(100))
    description: Mapped[str] = mapped_column(String(500), default="")
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)


class Property(Base):
    """A piece of land or a house. Days and times are shown in its time zone."""

    __tablename__ = "property"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    slug: Mapped[str] = mapped_column(String(40), unique=True)
    name: Mapped[str] = mapped_column(String(100))
    address: Mapped[str | None] = mapped_column(String(300))
    latitude: Mapped[float | None] = mapped_column(Float)
    longitude: Mapped[float | None] = mapped_column(Float)
    timezone: Mapped[str] = mapped_column(String(64))
    archived_at: Mapped[datetime | None] = mapped_column(UTCDateTime)


class Space(Base):
    """A place on a property: a room, a workshop, a field. Archived, never deleted."""

    __tablename__ = "space"
    __table_args__ = (
        CheckConstraint("camping_spots >= 0 AND parking_spots >= 0", name="ck_space_spots"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    property_id: Mapped[int] = mapped_column(ForeignKey("property.id"), index=True)
    slug: Mapped[str] = mapped_column(String(40), unique=True)
    name: Mapped[str] = mapped_column(String(60))
    description: Mapped[str] = mapped_column(String(500), default="")
    capacity_people: Mapped[int | None] = mapped_column(Integer)
    camping_spots: Mapped[int] = mapped_column(Integer, default=0)
    parking_spots: Mapped[int] = mapped_column(Integer, default=0)
    indoor: Mapped[bool] = mapped_column(Boolean, default=True)
    rentable: Mapped[bool] = mapped_column(Boolean, default=False)
    position: Mapped[int] = mapped_column(Integer, default=0)
    archived_at: Mapped[datetime | None] = mapped_column(UTCDateTime)


# -- the people ---------------------------------------------------------------------


class User(Base):
    """A person with an account. Deactivated, never deleted while the record names them."""

    __tablename__ = "user"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    matrix_user_id: Mapped[str] = mapped_column(String(255), unique=True)
    display_name: Mapped[str | None] = mapped_column(String(100))
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    deactivated_at: Mapped[datetime | None] = mapped_column(UTCDateTime)

    roles: Mapped[list[UserRole]] = relationship(
        back_populates="member", foreign_keys="UserRole.user_id", lazy="selectin"
    )

    @property
    def is_active(self) -> bool:
        return self.deactivated_at is None

    def current_roles(self, now: datetime | None = None) -> list[Role]:
        now = now or utcnow()
        return [
            r.role
            for r in self.roles
            if r.role.archived_at is None and (r.expires_at is None or r.expires_at > now)
        ]

    @property
    def role_names(self) -> set[str]:
        """Slugs of the roles held right now (an expired role is not held)."""
        return {r.slug for r in self.current_roles()}

    @property
    def permissions(self) -> set[str]:
        """Everything this user may do right now, from all roles they hold."""
        return {p.permission for r in self.current_roles() for p in r.permissions}

    def may(self, permission: str) -> bool:
        return self.is_active and permission in self.permissions


class Role(Base):
    """A named set of rights, e.g. "board". Archived, never deleted."""

    __tablename__ = "role"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    slug: Mapped[str] = mapped_column(String(40), unique=True)
    name: Mapped[str] = mapped_column(String(60))
    description: Mapped[str] = mapped_column(String(500), default="")
    archived_at: Mapped[datetime | None] = mapped_column(UTCDateTime)

    permissions: Mapped[list[RolePermission]] = relationship(
        lazy="selectin", cascade="all, delete-orphan"
    )


class RolePermission(Base):
    """One thing a role may do, e.g. "vote" (app/base/permissions.py lists them)."""

    __tablename__ = "role_permission"

    role_id: Mapped[int] = mapped_column(ForeignKey("role.id"), primary_key=True)
    permission: Mapped[str] = mapped_column(String(40), primary_key=True)


class UserRole(Base):
    """A user holding a role. `expires_at` ends it by itself (a visitor's stay)."""

    __tablename__ = "user_role"

    user_id: Mapped[int] = mapped_column(ForeignKey("user.id"), primary_key=True)
    role_id: Mapped[int] = mapped_column(ForeignKey("role.id"), primary_key=True)
    granted_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    # NULL when granted from the command line (e.g. bootstrapping the first admin).
    granted_by: Mapped[int | None] = mapped_column(ForeignKey("user.id"))
    expires_at: Mapped[datetime | None] = mapped_column(UTCDateTime)

    member: Mapped[User] = relationship(back_populates="roles", foreign_keys=[user_id])
    role: Mapped[Role] = relationship(lazy="joined")


class Session(Base):
    """A dashboard login. Only the SHA-256 of the cookie value is stored."""

    __tablename__ = "session"

    id_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("user.id"), index=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    last_seen_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    expires_at: Mapped[datetime] = mapped_column(UTCDateTime)
    revoked_at: Mapped[datetime | None] = mapped_column(UTCDateTime)

    member: Mapped[User] = relationship(lazy="joined")


class AuthEvent(Base):
    """Account history: sign-ins, failures, logouts and profile changes."""

    __tablename__ = "auth_event"
    __table_args__ = (
        CheckConstraint("channel IN ('web', 'matrix')", name="ck_auth_event_channel"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    ts: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, index=True)
    user_id: Mapped[int | None] = mapped_column(ForeignKey("user.id"))
    # login, login_failed, logout, logout_everywhere, display_name_changed
    kind: Mapped[str] = mapped_column(String(40))
    channel: Mapped[str] = mapped_column(String(10), default="web")


class Invite(Base):
    """A sign-up invite: one MAS registration token, single use, short-lived.

    MAS checks the token at sign-up; COMMONS keeps only its SHA-256 (to recognise
    the /join/<code> link) and MAS' token id (to revoke it or ask whether it was
    used). The code itself is shown to the admin once and never stored. The new
    user gets `role_id` (until `role_expires_at`, if set).
    """

    __tablename__ = "invite"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    code_hash: Mapped[str] = mapped_column(String(64), unique=True)
    mas_token_id: Mapped[str] = mapped_column(String(64))
    # Optional reminder for admins ("for Nora"); never shown on the join page.
    note: Mapped[str | None] = mapped_column(String(100))
    role_id: Mapped[int] = mapped_column(ForeignKey("role.id"))
    role_expires_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    created_by: Mapped[int] = mapped_column(ForeignKey("user.id"))
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    expires_at: Mapped[datetime] = mapped_column(UTCDateTime)
    revoked_at: Mapped[datetime | None] = mapped_column(UTCDateTime)

    creator: Mapped[User] = relationship(lazy="joined")
    role: Mapped[Role] = relationship(lazy="joined")

    def is_open(self, now: datetime) -> bool:
        return self.revoked_at is None and self.expires_at > now


# -- the record ---------------------------------------------------------------------


class ConfigKV(Base):
    """Community configuration and small installation facts, one JSON value per key.

    Seeded once from community.yaml (app/base/community.py), then managed by admins.
    Old values are not kept here: every change is signed into the decision record.
    """

    __tablename__ = "config_kv"

    key: Mapped[str] = mapped_column(String(100), primary_key=True)
    value_json: Mapped[Any] = mapped_column(JSONB)


class SigningKey(Base):
    """Public verification keys; the private key stays in the mounted data volume."""

    __tablename__ = "signing_key"

    key_id: Mapped[str] = mapped_column(String(50), primary_key=True)
    public_key: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    retired_at: Mapped[datetime | None] = mapped_column(UTCDateTime)


class DecisionLog(Base):
    """Append-only signed audit chain.

    The signed envelope names the actor `actor`, not after this column, so renaming
    the column leaves every stored line verifiable.
    """

    __tablename__ = "decision_log"
    __table_args__ = (
        CheckConstraint(
            "payload_json IS NOT NULL AND jsonb_typeof(payload_json) = 'object'",
            name="ck_decision_log_payload_object",
        ),
        CheckConstraint(
            "prev_hash ~ '^[0-9a-f]{64}$'",
            name="ck_decision_log_prev_hash_hex",
        ),
        CheckConstraint(
            "entry_hash ~ '^[0-9a-f]{64}$'",
            name="ck_decision_log_entry_hash_hex",
        ),
        CheckConstraint(
            "signature ~ '^[0-9a-f]{128}$'",
            name="ck_decision_log_signature_hex",
        ),
    )

    seq: Mapped[int] = mapped_column(Integer, primary_key=True)
    ts: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, index=True)
    actor_user_id: Mapped[int | None] = mapped_column(ForeignKey("user.id"))
    kind: Mapped[str] = mapped_column(String(100))
    payload_json: Mapped[dict] = mapped_column(JSONB)
    prev_hash: Mapped[str] = mapped_column(String(64))
    entry_hash: Mapped[str] = mapped_column(String(64), unique=True)
    signature: Mapped[str] = mapped_column(String(128))
    key_id: Mapped[str] = mapped_column(ForeignKey("signing_key.key_id"))


class ChatDraft(Base):
    """Something the assistant wrote down for a member and that waits for their yes in
    a later message: a vote to open, a stay to book (app/base/drafts.py). Deleted
    once it is used, replaced or a day old."""

    __tablename__ = "chat_draft"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("user.id"), index=True)
    kind: Mapped[str] = mapped_column(String(40))
    details: Mapped[dict] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)


class ChatMessage(Base):
    """One message of a chat with COMMONS as the model saw it, tool calls and what
    the tools answered included, so the next message continues the same chat
    (app/base/chat_memory.py). Kept for the chat setting's `kept_days`."""

    __tablename__ = "chat_message"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    # "member:<id>" for a member's private chat, "room:<Matrix room id>" for a room.
    thread: Mapped[str] = mapped_column(String(300), index=True)
    # Who wrote it, for a member's message; whose data it is when they leave.
    author_id: Mapped[int | None] = mapped_column(ForeignKey("user.id"), index=True)
    # The message in LangChain's own format (messages_to_dict).
    message: Mapped[dict] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, index=True)
