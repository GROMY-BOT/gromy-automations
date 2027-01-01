
"""
MYAPP-SVR v2 — Thanks Handler

Responds to gratitude messages with a random witty reply.
Triggered by: thanks, thank you, thank u, cheers, thx, ty

Reply pool lives in state/thanks_replies.json — edit freely, no restart needed.

kind: locked — applies to all contacts, no toggle needed.
"""

from __future__ import annotations
import json
import logging
import os
import random
from typing import Optional

from commands.handler_base import HandlerBase

log = logging.getLogger(__name__)

_THANKS_REPLIES_PATH = os.path.join(
    os.path.dirname(__file__), "..", "state", "thanks_replies.json"
)
_FALLBACK = "You're welcome. Happy to help."


def _load_replies() -> list[str]:
    try:
        with open(_THANKS_REPLIES_PATH) as f:
            data = json.load(f)
        pool = data.get("messages", [])
        if pool:
            return pool
        log.warning("thanks_replies.json: 'messages' array is empty — using fallback")
    except Exception as e:
        log.warning(f"thanks_replies.json: could not load: {e} — using fallback")
    return [_FALLBACK]


class ThanksHandler(HandlerBase):
    """
    Returns a random witty reply to a thank-you message.
    Reply pool loaded from state/thanks_replies.json on every call.
    """

    def handle(self, sender_identity: str, params: dict | None = None, **kw) -> str:
        return random.choice(_load_replies())
