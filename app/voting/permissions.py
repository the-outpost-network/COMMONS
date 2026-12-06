"""What a role may do with votes (app/base/permissions.py)."""

from __future__ import annotations

from app.base.permissions import GOVERNING, MEMBERS, Permission

PROPOSE = "propose"
VOTE = "vote"
CANCEL_VOTES = "cancel_votes"

PERMISSIONS = (
    Permission(PROPOSE, "Start a vote.", MEMBERS),
    Permission(VOTE, "Vote on open proposals.", MEMBERS),
    Permission(CANCEL_VOTES, "Cancel an open vote, with a reason.", GOVERNING),
)
