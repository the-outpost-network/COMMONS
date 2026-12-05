"""The Base's tables: members, roles, sign-in, settings and the decision log.

Matrix handles authentication, so COMMONS stores no passwords: a member is
identified by their Matrix user id.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Integer,
    String,
    Text,
    TypeDecorator,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship

ROLES = ("member", "board", "admin")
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


class Member(Base):
    __tablename__ = "member"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    matrix_user_id: Mapped[str] = mapped_column(String(255), unique=True)
    display_name: Mapped[str | None] = mapped_column(String(100))
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    deactivated_at: Mapped[datetime | None] = mapped_column(UTCDateTime)

    roles: Mapped[list[MemberRole]] = relationship(
        back_populates="member", foreign_keys="MemberRole.member_id", lazy="selectin"
    )

    @property
    def is_active(self) -> bool:
        return self.deactivated_at is None

    @property
    def role_names(self) -> set[str]:
        return {r.role for r in self.roles}


class MemberRole(Base):
    __tablename__ = "member_role"
    __table_args__ = (
        CheckConstraint("role IN ('member', 'board', 'admin')", name="ck_member_role_role"),
    )

    member_id: Mapped[int] = mapped_column(ForeignKey("member.id"), primary_key=True)
    role: Mapped[str] = mapped_column(String(20), primary_key=True)
    granted_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    # NULL when granted from the command line (e.g. bootstrapping the first admin).
    granted_by: Mapped[int | None] = mapped_column(ForeignKey("member.id"))

    member: Mapped[Member] = relationship(back_populates="roles", foreign_keys=[member_id])


class Session(Base):
    """A dashboard login. Only the SHA-256 of the cookie value is stored."""

    __tablename__ = "session"

    id_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    member_id: Mapped[int] = mapped_column(ForeignKey("member.id"), index=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    last_seen_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    expires_at: Mapped[datetime] = mapped_column(UTCDateTime)
    revoked_at: Mapped[datetime | None] = mapped_column(UTCDateTime)

    member: Mapped[Member] = relationship(lazy="joined")


class AuthEvent(Base):
    """Account history: sign-ins, failures, logouts and profile changes."""

    __tablename__ = "auth_event"
    __table_args__ = (
        CheckConstraint("channel IN ('web', 'matrix')", name="ck_auth_event_channel"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    ts: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, index=True)
    member_id: Mapped[int | None] = mapped_column(ForeignKey("member.id"))
    # login, login_failed, logout, logout_everywhere, display_name_changed
    kind: Mapped[str] = mapped_column(String(40))
    channel: Mapped[str] = mapped_column(String(10), default="web")


class ConfigKV(Base):
    """Community configuration and small installation facts, one JSON value per key.

    Seeded once from community.yaml (app/base/community.py), then managed by admins.
    """

    __tablename__ = "config_kv"

    key: Mapped[str] = mapped_column(String(100), primary_key=True)
    value_json: Mapped[Any] = mapped_column(JSONB)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    updated_by: Mapped[int | None] = mapped_column(ForeignKey("member.id"))


class SigningKey(Base):
    """Public verification keys; the private key stays in the mounted data volume."""

    __tablename__ = "signing_key"

    key_id: Mapped[str] = mapped_column(String(50), primary_key=True)
    public_key: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    retired_at: Mapped[datetime | None] = mapped_column(UTCDateTime)


class DecisionLog(Base):
    """Append-only signed audit chain."""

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
    actor_member_id: Mapped[int | None] = mapped_column(ForeignKey("member.id"))
    kind: Mapped[str] = mapped_column(String(100))
    payload_json: Mapped[dict] = mapped_column(JSONB)
    prev_hash: Mapped[str] = mapped_column(String(64))
    entry_hash: Mapped[str] = mapped_column(String(64), unique=True)
    signature: Mapped[str] = mapped_column(String(128))
    key_id: Mapped[str] = mapped_column(ForeignKey("signing_key.key_id"))


class Invite(Base):
    """A sign-up invite: one MAS registration token, single use, short-lived.

    MAS checks the token at sign-up; COMMONS keeps only its SHA-256 (to recognise
    the /join/<code> link) and MAS' token id (to revoke it or ask whether it was
    used). The code itself is shown to the admin once and never stored.
    """

    __tablename__ = "invite"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    code_hash: Mapped[str] = mapped_column(String(64), unique=True)
    mas_token_id: Mapped[str] = mapped_column(String(64))
    # Optional reminder for admins ("for Nora"); never shown on the join page.
    note: Mapped[str | None] = mapped_column(String(100))
    created_by: Mapped[int] = mapped_column(ForeignKey("member.id"))
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    expires_at: Mapped[datetime] = mapped_column(UTCDateTime)
    revoked_at: Mapped[datetime | None] = mapped_column(UTCDateTime)

    creator: Mapped[Member] = relationship(lazy="joined")

    def is_open(self, now: datetime) -> bool:
        return self.revoked_at is None and self.expires_at > now
