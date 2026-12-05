"""What the model gets to read: the chat, and what COMMONS knows right now.

A small model is good at using what is in front of it and bad at knowing what to look
up. So code puts the current state in front of it: levels, things and who has them,
the member's bookings, open votes and the weather. Every fact comes from the database.

All of this holds text that members wrote (questions of votes, names, messages), so it
goes into user turns only, never into the system prompt.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy.orm import Session

from app.base import members
from app.base.assistant_tools import VOTE, Choices
from app.base.models import Member
from app.base.textfmt import when_range
from app.i18n import en
from app.rentals import bookables, chat_booking
from app.rentals import rentals as cal
from app.resources import categories, chat_levels
from app.voting import chat_proposal, governance, vote_chat
from app.voting.models import Proposal

CHAT_CHARS = 5000
STATE_CHARS = 4500
QUOTE_CHARS = 1500
BOOKINGS_AHEAD = timedelta(days=14)
BOOKINGS_PER_THING = 4


def short_name(member: Member) -> str:
    """The name used for the member in the chat: one plain word the grammar can hold."""
    words = (member.display_name or "").split()
    return words[0] if words and words[0].isascii() and words[0].isalnum() else en.ASSISTANT_MEMBER


@dataclass(frozen=True)
class Chat:
    """The chat so far and the member's last message, as the model reads them."""

    member_name: str
    earlier: list[dict[str, str]]  # role user / assistant / other, content, name (other)
    text: str
    quoted: str = ""

    @property
    def message(self) -> str:
        if not self.quoted:
            return self.text
        return en.ASSISTANT_REPLYING_TO.format(quoted=self.quoted[:QUOTE_CHARS], text=self.text)

    def _speaker(self, turn: dict[str, str]) -> str:
        if turn["role"] == "assistant":
            return "COMMONS"
        return self.member_name if turn["role"] == "user" else turn.get("name", "")

    def _recent(self) -> list[dict[str, str]]:
        kept: list[dict[str, str]] = []
        room = CHAT_CHARS - len(self.message)
        for turn in reversed(self.earlier):
            room -= len(turn["content"])
            if room < 0:
                break
            kept.append(turn)
        return kept[::-1]

    def transcript(self) -> str:
        lines = [f"{self._speaker(t)}: {t['content']}" for t in self._recent()]
        return "\n\n".join([*lines, f"{self.member_name}: {self.message}"])

    def turns(self) -> list[dict[str, str]]:
        """The same chat as model turns; other people's messages carry their name."""
        out = []
        for t in self._recent():
            content = t["content"]
            if t["role"] == "other":
                content = f"{self._speaker(t)}: {content}"
            role = "assistant" if t["role"] == "assistant" else "user"
            out.append({"role": role, "content": content})
        return out


def choices(
    db: Session,
    now: datetime,
    *,
    has_offer: bool,
    must_act: bool = False,
    without: frozenset[str] = frozenset(),
) -> Choices:
    votes = vote_chat.open_votes(db, now)
    labels = dict.fromkeys(o.label for p in votes for o in p.options)
    voting = chat_proposal.rules(db)
    return Choices(
        resources=[c.name for c in categories.list_active(db)],
        things=[t.name for t in bookables.list_active(db)],
        vote_ids=[p.id for p in votes],
        vote_options=[*labels, en.VOTES_ABSTAIN],
        has_offer=has_offer,
        must_act=must_act,
        without=without,
        vote_types=[t.name for t in voting.types] if voting is not None else [],
    )


def names_in_use(db: Session, now: datetime, without: frozenset[str] = frozenset()) -> str:
    """The words the community uses, so "the tank" is Water and "the van vote" is #13.

    Not those of tools in `without`: a small model copies what it reads.
    """
    lines = []
    for c in categories.list_active(db):
        also = f" ({', '.join(c.alias_names)})" if c.alias_names else ""
        lines.append(f"- {c.name}{also}, in {c.unit}")
    if "book" not in without:
        lines += [f"- {t.name} ({t.type})" for t in bookables.list_active(db)]
    if VOTE not in without:
        for p in vote_chat.open_votes(db, now):
            options = " / ".join(o.label for o in p.options)
            lines.append(f"- Vote #{p.id}, open: {p.question} ({options})")
        lines += [f"- Vote #{p.id}, ended: {p.question}" for p in vote_chat.recent_votes(db, now)]
    return "\n".join(lines)


def _things(db: Session, now: datetime, tz: ZoneInfo) -> str:
    """Who has what and what is booked; everything else on one line."""
    lines, free = [], []
    for thing in bookables.list_active(db):
        where = f", kept in {thing.location}" if thing.location else ""
        about = f"{thing.name} ({thing.type}{where})"
        holders = cal.who_has(db, thing, now)
        ahead = [
            b for b in cal.overlapping(db, thing, now, now + BOOKINGS_AHEAD) if b.starts_at > now
        ]
        if not holders and not ahead:
            free.append(about)
            continue
        has = "; ".join(
            f"{members.member_name(b.member)} has it, {when_range(b.starts_at, b.ends_at, tz)}"
            for b in holders
        )
        line = f"- {about}: {has or 'free now'}"
        if ahead:
            line += ". Coming up: " + "; ".join(
                f"{when_range(b.starts_at, b.ends_at, tz)} by {members.member_name(b.member)}"
                for b in ahead[:BOOKINGS_PER_THING]
            )
        lines.append(line)
    if free:
        lines.append(en.STATE_FREE.format(names=", ".join(free)))
    return "\n".join(lines) or en.CHAT_BOOK_NOTHING_CONFIGURED


def _own_votes(db: Session, member: Member, votes: list[Proposal]) -> list[str]:
    """Whether the member voted on what is open, never how."""
    voted = [p for p in votes if governance.current_vote(db, p, member) is not None]
    lines = []
    for template, found in (
        (en.VOTE_STATE_VOTED, voted),
        (en.VOTE_STATE_NOT_VOTED, [p for p in votes if p not in voted]),
    ):
        if found:
            lines.append(template.format(votes=", ".join(f"#{p.id}" for p in found)))
    return lines


def state(
    db: Session,
    member: Member,
    *,
    now: datetime,
    tz: ZoneInfo,
    weather: str,
    contributions: str,
    direct: bool,
) -> str:
    """What COMMONS knows right now, as plain text. How anyone voted is never in it.

    What rarely changes and is the same for everyone comes first: the model server
    keeps what it has read up to the first difference, and reading is slow on a CPU.
    """
    votes = vote_chat.open_votes(db, now)[: vote_chat.MAX_LISTED]
    ended = vote_chat.recent_votes(db, now)
    about = [f"{members.member_name(member)} ({', '.join(sorted(member.role_names))})"]
    if direct:
        about += _own_votes(db, member, votes)
    own = chat_booking.own_lines(db, member, now, tz)
    parts = [
        (en.STATE_THINGS, _things(db, now, tz)),
        (en.STATE_VOTES, "\n".join(vote_chat.for_model(p, tz) for p in votes) or en.VOTE_CHAT_NONE),
        (en.STATE_RECENT_VOTES, "\n".join(vote_chat.for_model(p, tz) for p in ended)),
        (en.STATE_LEVELS, chat_levels.levels_reply(db, None, now)),
        (en.STATE_WEATHER, weather),
        (en.STATE_MEMBER, "; ".join(about)),
        (en.STATE_BOOKINGS, "\n".join(own) or en.STATE_NO_BOOKINGS),
        (en.STATE_CONTRIBUTIONS, contributions),
    ]
    return "\n\n".join(f"{head}\n{body}" for head, body in parts if body)[:STATE_CHARS]
