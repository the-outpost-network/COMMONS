"""Messages for web forms, shown under the field they are about."""

from __future__ import annotations

from pydantic import ValidationError


def spec_errors(e: ValidationError) -> dict[str, str]:
    """Pydantic errors as {field: readable message} (field "" = whole category)."""
    out: dict[str, str] = {}
    for err in e.errors():
        loc = str(err["loc"][0]) if err["loc"] else ""
        msg = err["msg"].removeprefix("Value error, ")
        if err["type"] == "string_too_short":
            msg = "Required."
        elif err["type"] == "string_too_long":
            msg = f"At most {err['ctx']['max_length']} characters."
        # Shown under the field: always a sentence, like "Required.".
        msg = msg[:1].upper() + msg[1:]
        out.setdefault(loc, msg if msg.endswith((".", "?", "!")) else msg + ".")
    return out
