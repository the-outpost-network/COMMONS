"""Plays a chat with COMMONS the way one happens, for tests/test_conversations.py.

Nothing COMMONS says is made up. A member's message goes to /internal/assistant, as the
bot sends it. When time passes, the clock moves, the app's own checks run (a vote
closes, a reminder is due), and COMMONS writes the messages that causes, which the bot
fetches from /internal/notifications. In a shared room the bot's own code decides
whether COMMONS is addressed and what it reads of the talk before. So what the model
remembers is what the app kept, not what a test says it kept.

Every chat starts empty: what was sent before it began counts as sent, unread.
"""

from __future__ import annotations

from datetime import UTC, datetime, time, timedelta
from zoneinfo import ZoneInfo

import time_machine
from fastapi.testclient import TestClient
from sqlalchemy import text as sql
from sqlalchemy.orm import Session
from tests.conftest import INTERNAL_TOKEN, SERVER

from app.base import decision_log
from app.bookings import arrivals
from app.events import reminders as event_reminders
from app.rentals import end_messages
from app.tasks import messages as task_messages
from app.voting import governance
from bot.history import recent
from bot.rooms import should_answer

AUTH = {"Authorization": f"Bearer {INTERNAL_TOKEN}"}
BOT = f"@commons:{SERVER}"
PRIVATE, SHARED = f"!private:{SERVER}", f"!shared:{SERVER}"
TZ = ZoneInfo("Europe/Stockholm")
DAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")


def user_id(name: str) -> str:
    return f"@{name.lower()}:{SERVER}"


class PlayedChat:
    """Adrian's private chat with COMMONS, and a room he shares with the others."""

    def __init__(self, client: TestClient, db: Session, signer: decision_log.Signer) -> None:
        self.client, self.db, self.signer = client, db, signer
        self.said: list[str] = []  # everything, to read when a test fails
        self._room: list[tuple[str, str, str]] = []  # (event id, sender, text), oldest first
        self._clock: time_machine.travel | None = None
        for waiting in self._waiting():
            self._delivered(waiting["id"])

    def close(self) -> None:
        if self._clock is not None:
            self._clock.stop()

    def writes(self, name: str, text: str, answers: str = "") -> str:
        """`name` writes to COMMONS in private; what it answers. With `answers` it is a
        reply to COMMONS' latest message with that word in it, which the bot sends along."""
        body = {"sender": user_id(name), "room_id": PRIVATE, "text": text, "direct": True}
        if answers:
            body["quoted"] = self._said_about(answers)
        return self._ask(name, body)

    def says_in_room(self, name: str, text: str) -> str | None:
        """`name` says something in the shared room; COMMONS answers only when addressed."""
        event_id = f"${len(self._room)}"
        self._room.append((event_id, user_id(name), text))
        if not should_answer(joined_members=6, mentions=[], body=text, bot_user_id=BOT):
            self.said.append(f"{name}: {text}")
            return None
        history = recent(self._room[::-1], current_event_id=event_id, member=user_id(name), bot=BOT)
        body = {"sender": user_id(name), "room_id": SHARED, "text": text, "history": history}
        reply = self._ask(name, body)
        self._room.append((f"${len(self._room)}", BOT, reply))
        return reply

    def time_passes(self, until: str, *, brings_news: bool = True) -> list[str]:
        """The clock moves to the next `until` ("friday 10:00"); what COMMONS then writes
        to Adrian by itself. With `brings_news` it has to write something."""
        day, clock = until.split()
        now = datetime.now(TZ)
        moment = datetime.combine(now.date(), time.fromisoformat(clock), TZ)
        moment += timedelta(days=(DAYS.index(day) - now.weekday()) % 7)
        assert moment > now, f"{until} is over"
        self._go_to(moment.astimezone(UTC))
        self.said.append(f"({until})")
        return self._news(expected=brings_news)

    def news(self) -> list[str]:
        """What COMMONS writes to Adrian about what has just happened."""
        return self._news(expected=True)

    def _said_about(self, word: str) -> str:
        said = [
            line.removeprefix("COMMONS: ") for line in self.said if line.startswith("COMMONS: ")
        ]
        found = [text for text in said if word in text.lower()]
        assert found, f"COMMONS said nothing about {word}: " + " / ".join(self.said)
        return found[-1]

    def _ask(self, name: str, body: dict) -> str:
        self.said.append(f"{name}: {body['text']}")
        r = self.client.post("/internal/assistant", json=body, headers=AUTH)
        assert r.status_code == 200, r.text
        reply = r.json()["reply"]
        self.said.append(f"COMMONS: {reply}")
        return reply

    def _go_to(self, moment: datetime) -> None:
        self.db.commit()
        self.close()
        shift = moment - time_machine.escape_hatch.datetime.datetime.now(UTC)
        self._clock = time_machine.travel(moment, tick=True)
        self._clock.start()
        self.db.execute(sql("UPDATE commons_clock.shift SET by = :by"), {"by": shift})
        self.db.commit()
        # The checks the app runs in the background, in the order things happen.
        sessions = self.client.app.state.sessionmaker
        governance.close_due(sessions, self.signer)
        governance.queue_reminders(sessions, tz=TZ)
        end_messages._check(sessions)
        arrivals._check(sessions)
        task_messages._check(sessions)
        event_reminders.check(sessions)

    def _waiting(self) -> list[dict]:
        r = self.client.get("/internal/notifications", headers=AUTH)
        assert r.status_code == 200, r.text
        return r.json()["items"]

    def _delivered(self, notification_id: int) -> None:
        r = self.client.post(f"/internal/notifications/{notification_id}/delivered", headers=AUTH)
        assert r.status_code == 200, r.text

    def _news(self, *, expected: bool) -> list[str]:
        written = []
        for n in self._waiting():
            if n["recipients"] == [user_id("Adrian")]:
                r = self.client.post(
                    f"/internal/notifications/{n['id']}/text", json={}, headers=AUTH
                )
                text = r.json()["text"]
                assert text, "the model wrote no message"
                self.said.append(f"COMMONS: {text}")
                written.append(text)
            self._delivered(n["id"])
        self.db.expire_all()
        assert written or not expected, "COMMONS sends no message about this: " + " / ".join(
            self.said
        )
        return written
