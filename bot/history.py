"""The chat so far, for the app: the last messages of the room, reminders included.

The bot reads the room's latest messages from Matrix (bot/main.py decrypts
them) and passes the last `LIMIT`, oldest first, so "I returned it" after a
reminder about the saw means the saw. In a shared room that includes what the
others wrote, with who wrote it, so COMMONS knows what people are talking about
when someone asks it something. The app acts only on the words of the member who
asked.
"""

from __future__ import annotations

LIMIT = 10
TEXT_MAX = 4_000


def recent(
    newest_first: list[tuple[str, str, str]],
    *,
    current_event_id: str,
    member: str,
    bot: str,
    limit: int = LIMIT,
) -> list[dict[str, str]]:
    """(event id, sender, text) newest first -> [{"role", "text"}] oldest first."""
    out: list[dict[str, str]] = []
    for event_id, sender, text in newest_first:
        if event_id == current_event_id or not text.strip():
            continue
        role = {bot: "assistant", member: "user"}.get(sender, "other")
        line = {"role": role, "text": text.strip()[:TEXT_MAX]}
        if role == "other":
            line["sender"] = sender
        out.append(line)
        if len(out) >= limit:
            break
    return list(reversed(out))
