"""What a member wrote in chat: greetings, questions and numbers, in any feature."""

from __future__ import annotations

import re
from typing import Any

_GREETING = re.compile(
    r"^(?:hi|hey|hello|hallo|hola|ola|moin|servus|good\s+(?:morning|evening))"
    r"(?:\s+(?:there|commons|bot))?\s*[,!.:-]*\s+",
    re.IGNORECASE,
)


def without_greeting(text: str) -> str:
    """ "ola, how much water do we have?" -> "how much water do we have?" """
    text = " ".join(text.split())
    return _GREETING.sub("", text, count=1)


_NUMBER_WORDS = {
    "zero": 0, "half": 0.5, "one": 1, "a": 1, "an": 1, "two": 2, "three": 3, "four": 4,
    "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10, "eleven": 11,
    "twelve": 12, "fifteen": 15, "twenty": 20, "thirty": 30, "fifty": 50, "hundred": 100,
}  # fmt: skip
_DIGITS = re.compile(r"\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:[.,]\d+)?")
_QUESTION = re.compile(
    r"\?\s*$|^(?:how|what|when|where|which|who|is|are|do|does|did|can|could|will|should)\b",
    re.IGNORECASE,
)


def parse_number(raw: str) -> float:
    """A typed number: "800", "2.5", "2,5" (decimal comma), "1,500" (thousands)."""
    text = raw.strip().replace(" ", "").replace("\u202f", "")
    if re.fullmatch(r"\d{1,3}(?:,\d{3})+(?:\.\d+)?", text):
        text = text.replace(",", "")
    elif re.fullmatch(r"\d+,\d+", text):
        text = text.replace(",", ".")
    return float(text)


def numbers_in(text: str) -> set[float]:
    found = {parse_number(n) for n in _DIGITS.findall(text)}
    words = re.findall(r"[a-z]+", text.lower())
    # "a"/"an" only count before a unit-like word ("a cubic metre"), not "a bit".
    for i, w in enumerate(words):
        if w in ("a", "an"):
            nxt = words[i + 1] if i + 1 < len(words) else ""
            if nxt in ("cubic", "litre", "liter", "metre", "meter", "basket", "bottle", "load"):
                found.add(1.0)
        elif w in _NUMBER_WORDS:
            found.add(float(_NUMBER_WORDS[w]))
    return found


# "can you log 2 m³ of wood?" asks COMMONS to do it; it isn't a question about the wood.
_REQUEST = re.compile(r"^(?:please\s+)?(?:can|could|would|will)\s+you\b", re.IGNORECASE)


def is_question(text: str) -> bool:
    text = without_greeting(text)
    return bool(_QUESTION.search(text)) and not _REQUEST.match(text)


def clipped(value: Any, limit: int) -> str | None:
    """What the model filled in, as text of at most `limit` characters, or None."""
    return value.strip()[:limit] or None if isinstance(value, str) else None
