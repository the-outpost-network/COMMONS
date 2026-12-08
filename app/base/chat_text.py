"""Numbers as members type them, in any feature."""

from __future__ import annotations

import re


def parse_number(raw: str) -> float:
    """A typed number: "800", "2.5", "2,5" (decimal comma), "1,500" (thousands)."""
    text = raw.strip().replace(" ", "").replace("\u202f", "")
    if re.fullmatch(r"\d{1,3}(?:,\d{3})+(?:\.\d+)?", text):
        text = text.replace(",", "")
    elif re.fullmatch(r"\d+,\d+", text):
        text = text.replace(",", ".")
    return float(text)
