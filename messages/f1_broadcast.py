
from .broadcast_base import BroadcastBase, BroadcastMessage
from shared.myapp_logger import get_logger

log = get_logger("f1_broadcast", "handler")


class F1BroadcastBuilder(BroadcastBase):
    """
    Builds F1 results push for all subscribers.
    Subscriber list: contacts whose subscriptions include 6721 (whitelist) or 6722 (greylist).
    Dynamic footer: 'u7801 to unsubscribe' (broadcast unsubscribe ID).
    TODO: implement _build_results() from f1_state.json.
    """

    def build(self, contacts: list[dict]) -> list[BroadcastMessage]:
        log.info("F1 broadcast stub — no data yet")
        return []
