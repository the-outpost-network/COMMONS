"""Member service: adding members, roles and deactivation.

The web admin page and the command line both go through these functions.
Callers check permissions; these functions enforce the invariants:

- every user holds at least one role (deactivate instead of taking the last away);
- there is always at least one active user who may manage members, so nobody can
  lock the community out of its own COMMONS (``LastAdminError``);
- a Matrix account on this homeserver *is* a COMMONS account: the first time an
  account signs in or writes to the bot, it becomes a user (`ensure_member`), with
  the role of the invite it signed up with, else ``member``. Accounts only exist
  through admin invites (MAS sign-up needs a registration token, federation is off).

Granting and revoking roles and deactivating a member append ``role.granted``,
``role.revoked`` and ``member.deactivated`` to the decision log in the same
transaction, so they need the log ``signer``. The first role a user gets comes
with the account and is not logged (its invite is logged instead). Reactivation
is not logged yet (there is no decision-log kind for it).
"""

from __future__ import annotations

import re
import unicodedata
from datetime import datetime
from typing import Literal

from sqlalchemy import Select, delete, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.base import decision_log, features
from app.base.matrix_oauth import USER_ID_RE
from app.base.models import MEMBER, AuthEvent, Invite, Role, RolePermission, User, UserRole, utcnow
from app.base.models import Session as WebSession
from app.base.permissions import MANAGE_MEMBERS

# Where an admin action came from; recorded in the decision-log payload.
Channel = Literal["web", "cli"]


class MemberError(ValueError):
    pass


class InvalidUserId(MemberError):
    pass


class AlreadyMember(MemberError):
    pass


class UnknownRole(MemberError):
    pass


class MemberRoleFixed(MemberError):
    pass


class LastAdminError(MemberError):
    pass


class HasHistory(MemberError):
    pass


class CannotDeleteSelf(MemberError):
    pass


def normalize_user_id(raw: str, server_name: str) -> str:
    """Turn "nora" or "@nora:<server>" into a Matrix id on our own homeserver."""
    raw = raw.strip()
    user_id = raw if raw.startswith("@") else f"@{raw.lower()}:{server_name}"
    if not USER_ID_RE.match(user_id):
        raise InvalidUserId(f"not a Matrix user id: {raw!r}")
    if user_id.split(":", 1)[1] != server_name:
        raise InvalidUserId(f"{user_id} is not an account on this homeserver ({server_name})")
    return user_id


def get(db: Session, user_id: int) -> User | None:
    return db.get(User, user_id)


def get_by_matrix_id(db: Session, matrix_user_id: str) -> User | None:
    return db.scalar(select(User).where(User.matrix_user_id == matrix_user_id))


def ensure_member(
    db: Session, matrix_user_id: str, server_name: str, invite: Invite | None = None
) -> User | None:
    """The user for a Matrix account on this homeserver, created on first contact.

    A new user gets the role of `invite`, the one they signed up with, if the
    caller knows it (the web sign-in right after sign-up does); otherwise ``member``.
    Returns None for accounts on other servers. A deactivated user is returned
    as it is (still deactivated): the caller refuses it. Two first sign-ins at
    the same moment are safe: the unique Matrix id lets one insert win.
    """
    member = get_by_matrix_id(db, matrix_user_id)
    if member is not None:
        return member
    if not USER_ID_RE.match(matrix_user_id) or matrix_user_id.split(":", 1)[1] != server_name:
        return None
    try:
        with db.begin_nested():
            if invite is None:
                member = add_member(db, matrix_user_id)
            else:
                member = add_member(
                    db,
                    matrix_user_id,
                    first_role=invite.role.slug,
                    first_role_expires_at=invite.role_expires_at,
                    granted_by=invite.created_by,
                )
            queue_welcome(db, member)
    except IntegrityError:
        member = get_by_matrix_id(db, matrix_user_id)
    return member


def queue_welcome(db: Session, member: User) -> None:
    """Have the features that greet new members do so (once)."""
    for welcome in features.parts(db, "welcome"):
        welcome(db, member)


def add_member(
    db: Session,
    matrix_user_id: str,
    display_name: str | None = None,
    roles: tuple[str, ...] = (),
    granted_by: int | None = None,
    *,
    signer: decision_log.Signer | None = None,
    channel: Channel = "cli",
    first_role: str = MEMBER,
    first_role_expires_at: datetime | None = None,
) -> User:
    """Create a user with `first_role` (``member`` unless an invite says otherwise),
    plus ``roles``.

    The further ``roles`` are logged (``role.granted``), so they need ``signer``.
    """
    if not USER_ID_RE.match(matrix_user_id):
        raise InvalidUserId(f"not a Matrix user id: {matrix_user_id!r}")
    if display_name is not None and not (1 <= len(display_name) <= 100):
        raise MemberError("display name must be 1 to 100 characters")
    first = role_by_slug(db, first_role)
    extra = [r for r in dict.fromkeys(roles) if r != first_role]
    for role in extra:
        role_by_slug(db, role)
    if extra and signer is None:
        raise decision_log.DecisionLogError("granting roles needs the decision-log signer")
    if get_by_matrix_id(db, matrix_user_id):
        raise AlreadyMember(f"{matrix_user_id} is already a member")
    member = User(matrix_user_id=matrix_user_id, display_name=display_name)
    db.add(member)
    db.flush()
    _add_role(db, member, first, granted_by, first_role_expires_at)
    for role in extra:
        grant_role(db, member, role, granted_by, signer=signer, channel=channel)
    return member


def roles(db: Session) -> list[Role]:
    """The roles an admin can give, in the order they were made."""
    return list(db.scalars(select(Role).where(Role.archived_at.is_(None)).order_by(Role.id)))


def role_by_slug(db: Session, slug: str) -> Role:
    role = db.scalar(select(Role).where(Role.slug == slug, Role.archived_at.is_(None)))
    if role is None:
        known = ", ".join(r.slug for r in roles(db))
        raise UnknownRole(f"unknown role {slug!r}; use one of {known}")
    return role


def _add_role(
    db: Session,
    member: User,
    role: Role,
    granted_by: int | None,
    expires_at: datetime | None = None,
) -> None:
    # An expired grant of the same role is replaced by the new one.
    db.execute(delete(UserRole).where(UserRole.user_id == member.id, UserRole.role_id == role.id))
    db.add(
        UserRole(
            user_id=member.id,
            role_id=role.id,
            granted_at=utcnow(),
            granted_by=granted_by,
            expires_at=expires_at,
        )
    )
    db.flush()
    db.refresh(member)


def _subject(member: User, channel: Channel) -> dict[str, object]:
    """Who a membership entry is about: id plus Matrix id, so the log reads on its own."""
    return {"member_id": member.id, "matrix_user_id": member.matrix_user_id, "channel": channel}


def grant_role(
    db: Session,
    member: User,
    role: str,
    granted_by: int | None = None,
    *,
    signer: decision_log.Signer,
    channel: Channel,
    expires_at: datetime | None = None,
) -> None:
    """Give ``member`` a role, until `expires_at` if set, and log ``role.granted``
    (nothing if they already hold it).

    ``granted_by`` is the acting admin (None from the command line).
    """
    found = role_by_slug(db, role)
    if role in member.role_names:
        return
    _add_role(db, member, found, granted_by, expires_at)
    payload: dict[str, object] = {**_subject(member, channel), "role": role}
    if expires_at is not None:
        payload["expires_at"] = expires_at.isoformat()
    decision_log.append(db, signer, "role.granted", payload, granted_by)


def _holders(permission: str) -> Select:
    """Active users who may do `permission` right now, through a role that hasn't ended."""
    now = utcnow()
    return (
        select(UserRole.user_id)
        .join(User, User.id == UserRole.user_id)
        .join(Role, Role.id == UserRole.role_id)
        .join(RolePermission, RolePermission.role_id == Role.id)
        .where(
            RolePermission.permission == permission,
            Role.archived_at.is_(None),
            User.deactivated_at.is_(None),
            (UserRole.expires_at.is_(None)) | (UserRole.expires_at > now),
        )
    )


def _ensure_someone_else_manages(db: Session, member: User, without: str | None = None) -> None:
    """Refuse a change that would leave nobody who may manage members.

    `without`: the role being taken from ``member`` (None: all of them, as when they
    are deactivated or deleted). ``FOR UPDATE`` makes two admins who remove each
    other at the same moment queue up: the second one sees the first change.
    """
    rows = db.execute(
        _holders(MANAGE_MEMBERS).add_columns(Role.slug).with_for_update(of=UserRole)
    ).all()

    def loses(user_id: int, slug: str) -> bool:
        return user_id == member.id and (without is None or slug == without)

    if any(loses(*row) for row in rows) and all(loses(*row) for row in rows):
        raise LastAdminError(
            f"{member.matrix_user_id} is the last one who may manage members; "
            "give someone else that right first"
        )


def revoke_role(
    db: Session,
    member: User,
    role: str,
    revoked_by: int | None = None,
    *,
    signer: decision_log.Signer,
    channel: Channel,
) -> None:
    """Take a role away and log ``role.revoked`` (nothing if they don't hold it)."""
    found = role_by_slug(db, role)
    if role not in member.role_names:
        return
    if member.role_names == {role}:
        raise MemberRoleFixed(f"{role!r} is their only role; deactivate them instead")
    _ensure_someone_else_manages(db, member, without=role)
    db.execute(delete(UserRole).where(UserRole.user_id == member.id, UserRole.role_id == found.id))
    db.flush()
    db.refresh(member)
    decision_log.append(
        db, signer, "role.revoked", {**_subject(member, channel), "role": role}, revoked_by
    )


def deactivate(
    db: Session,
    member: User,
    deactivated_by: int | None = None,
    *,
    signer: decision_log.Signer,
    channel: Channel,
) -> None:
    """End membership: no sign-in, no chat commands. History stays attributed.

    Logs ``member.deactivated`` (nothing if the member is already deactivated).
    """
    if not member.is_active:
        return
    _ensure_someone_else_manages(db, member)
    now = utcnow()
    member.deactivated_at = now
    db.execute(
        update(WebSession)
        .where(WebSession.user_id == member.id, WebSession.revoked_at.is_(None))
        .values(revoked_at=now)
    )
    db.flush()
    decision_log.append(db, signer, "member.deactivated", _subject(member, channel), deactivated_by)


def delete_member(db: Session, member: User, acting: User) -> None:
    """Remove a member from COMMONS completely (for test accounts and mistakes).

    Only possible while nothing else in COMMONS points at the member: every table
    that records an action refers to `member.id`, so the database refuses the
    delete (``HasHistory``) once they have done anything, e.g. created an invite
    or granted a role. Members with history are deactivated instead, so the
    record stays attributed. Their own roles, sessions and sign-in history go
    with them. Never the last admin, never yourself. The caller commits.
    """
    if member.id == acting.id:
        raise CannotDeleteSelf("you can't delete your own membership")
    _ensure_someone_else_manages(db, member)
    try:
        with db.begin_nested():
            db.execute(delete(WebSession).where(WebSession.user_id == member.id))
            db.execute(delete(AuthEvent).where(AuthEvent.user_id == member.id))
            db.execute(delete(UserRole).where(UserRole.user_id == member.id))
            db.execute(delete(User).where(User.id == member.id))
    except IntegrityError as e:
        raise HasHistory(f"{member.matrix_user_id} has records in COMMONS") from e
    db.expunge(member)


def reactivate(db: Session, member: User) -> None:
    member.deactivated_at = None
    db.flush()


def has_active_admin(db: Session) -> bool:
    """Whether some active user may manage members (and so can invite and give roles)."""
    return db.scalar(_holders(MANAGE_MEMBERS).limit(1)) is not None


def admin_names(db: Session) -> list[str]:
    """The names of those who may manage members, for "ask Ada or Frida" on pages
    with nothing set up yet."""
    return [member_name(m) for m in who_may(db, MANAGE_MEMBERS)]


def who_may(db: Session, permission: str) -> list[User]:
    """The active users who may do `permission` now, oldest account first."""
    ids = set(db.scalars(_holders(permission)))
    return list(db.scalars(select(User).where(User.id.in_(ids)).order_by(User.id)))


def list_members(db: Session) -> list[User]:
    return list(db.scalars(select(User).order_by(User.id)))


DISPLAY_NAME_MAX = 64
_QUOTES = "\"'\u201c\u201d\u2018\u2019\u00ab\u00bb"


def clean_display_name(raw: str) -> str:
    """Normalize a requested display name, or raise MemberError.

    One line, 1 to DISPLAY_NAME_MAX characters, no control or format characters
    (e.g. right-to-left overrides), and not starting with "@" so nobody can look
    like a Matrix user id in a room.
    """
    name = " ".join(raw.split()).strip(_QUOTES + " .!")
    if not name or len(name) > DISPLAY_NAME_MAX or name.startswith("@"):
        raise MemberError("invalid display name")
    if any(unicodedata.category(ch).startswith("C") for ch in name):
        raise MemberError("invalid display name")
    return name


def store_display_name(db: Session, member: User, name: str | None) -> bool:
    """Update COMMONS' copy of the Matrix display name. Returns True if it changed."""
    if name is not None:
        name = name[:100]
    if member.display_name == name:
        return False
    member.display_name = name
    db.flush()
    return True


def name_for(db: Session, matrix_user_id: str | None) -> str:
    """What to call the person behind a Matrix id, member or not."""
    if not matrix_user_id:
        return ""
    member = get_by_matrix_id(db, matrix_user_id)
    if member is not None and member.display_name:
        return member.display_name
    return matrix_user_id.removeprefix("@").split(":", 1)[0]


def member_name(member: User) -> str:
    """How a member is named on the calendar and in chat: display name, or "ana" from @ana:…"""
    return member.display_name or member.matrix_user_id.removeprefix("@").split(":", 1)[0]


def other_member_named(db: Session, member: User, text: str, action: str = "book") -> bool:
    """ "book the car for Frida", "as @nora", "on behalf of Ana": booking is only for the sender.

    "for him" / "for her" is someone else too. For cancelling, changing and giving
    back, "Ana's" anywhere means Ana's booking ("for Ana's birthday" stays a note
    when booking).
    """
    if re.search(r"\bfor\s+(?:him|her)\b", text, re.IGNORECASE):
        return True
    names: set[str] = set()
    for other in db.scalars(select(User).where(User.id != member.id)):
        names.add(other.matrix_user_id.removeprefix("@").split(":", 1)[0].casefold())
        if other.display_name:
            names.add(other.display_name.split()[0].casefold())
    own = {member.matrix_user_id.removeprefix("@").split(":", 1)[0].casefold()}
    if member.display_name:
        own.add(member.display_name.split()[0].casefold())
    for m in re.finditer(
        r"\b(?:for|on\s+behalf\s+of|as|put)\s+(?:@(?P<mx>[\w.=-]+)|(?P<w>[^\W\d_][\w-]*)(?P<poss>['\u2019]s)?)",
        text,
        re.IGNORECASE,
    ):
        if m.group("mx"):
            if m.group("mx").casefold() not in own:
                return True
        elif not m.group("poss") and m.group("w").casefold() in names - own:
            return True
    if action != "book":
        for m in re.finditer(r"(?:@(?P<mx>[\w.=-]+)|\b(?P<w>[^\W\d_][\w-]*))'s\b", text):
            word = (m.group("mx") or m.group("w")).casefold()
            if word in names - own:
                return True
        # "Ana is done with the saw", "Frida brought the car back": another member
        # is the one giving back, cancelling or changing, so it isn't the sender's
        # booking to touch. ("Ana, ..." addresses her and doesn't count.)
        for m in _SUBJECT.finditer(text):
            word = (m.group("mx") or m.group("w")).casefold()
            if word in names - own:
                return True
    return False


# A name or Matrix id opening the message or a sentence, not followed by a comma.
_SUBJECT = re.compile(
    r"(?:^|[.!?;]\s+)(?:@(?P<mx>[\w.=-]+)|(?P<w>[^\W\d_][\w-]*))(?:\s*:[^\s]+)?\b(?!\s*[,:])"
)
