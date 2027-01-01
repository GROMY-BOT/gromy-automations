
from __future__ import annotations
from collections import defaultdict

from .handler_base import HandlerBase
from .message_utils import fmt_time, fmt_weekday
from shared.myapp_logger import get_logger

log = get_logger("tesco_handler", "handler")


def _fmt_last_updated(state: dict) -> str:
    """'Thu 24 Sep, 6am' from meta.last_updated ISO string."""
    raw = state.get("meta", {}).get("last_updated") or ""
    if not raw:
        return "unknown"
    try:
        from .message_utils import _to_london_dt
        dt = _to_london_dt(raw)
        return f"{dt.strftime('%a %-d %b')}, {fmt_time(dt)}"
    except Exception:
        return raw[:10]


def _is_deal(item: dict) -> bool:
    """True if item is a Clubcard special deal."""
    if item.get("is_deal"):
        return True
    deals = item.get("tags", {}).get("deal", [])
    return "special" in deals


def _has_clubcard(item: dict) -> bool:
    """True if item has a Clubcard price (deal or regular Clubcard price)."""
    return bool(item.get("clubcard_price"))


def _unit_str(item: dict) -> str:
    """' (£1.33/100g)' or ''"""
    u = item.get("unit_price") or ""
    return f" ({u})" if u else ""



class TescoHandler(HandlerBase):

    def handle(self, sender_identity: str, params: dict | None = None) -> str:
        try:
            if self.resolve_sender(sender_identity) is None:
                return self.error_response()

            state = self.load_state("tesco_state.json")
            if state is None:
                return self.no_data_response("Tesco prices")

            items = state.get("shopping") or []
            if not items:
                return self.no_data_response("Tesco prices")

            updated = _fmt_last_updated(state)
            lines = [f"🛒 Tesco — {updated}", ""]

            groups: dict[str, list] = defaultdict(list)
            for item in items:
                key = item.get("search_term") or item.get("description", "?")
                groups[key].append(item)

            for desc, group in groups.items():
                multi = len(group) > 1
                if multi:
                    lines.append(desc)

                for item in group:
                    pack     = item.get("pack_size") or item.get("packSize") or item.get("pack") or ""
                    regular  = item.get("regular_price") or item.get("regular")
                    clubcard = item.get("clubcard_price") or item.get("clubcard")
                    unit     = item.get("price_per_unit") or item.get("unit") or ""

                    if not regular:
                        continue

                    reg_str  = f"£{regular:.2f}"  if isinstance(regular,  (int, float)) else str(regular)
                    club_str = f"£{clubcard:.2f}" if isinstance(clubcard, (int, float)) else (str(clubcard) if clubcard else None)

                    unit_str = f" ({unit})" if unit and not str(unit).endswith("/each") else ""
                    pack_s   = str(pack) if pack else ""

                    if multi:
                        prefix = f"({pack_s}) " if pack_s else ""
                        if club_str:
                            lines.append(f"  {prefix}💳 {club_str} / {reg_str}")
                        else:
                            lines.append(f"  {prefix}{reg_str}")
                    else:
                        label = f"{desc} ({pack_s})" if pack_s else desc
                        lines.append(label)
                        if club_str:
                            lines.append(f"  💳 {club_str} Clubcard")
                            lines.append(f"  {reg_str} regular")
                        else:
                            lines.append(f"  {reg_str}")

                lines.append("")

            lines.append("Type Clubcard for specials")
            return "\n".join(lines).rstrip()

        except Exception as exc:
            log.exception("Unhandled error in TescoHandler: %s", exc)
            return self.error_response()



class ClubHandler(HandlerBase):

    def handle(self, sender_identity: str, params: dict | None = None) -> str:
        try:
            if self.resolve_sender(sender_identity) is None:
                return self.error_response()

            state = self.load_state("tesco_state.json")
            if state is None:
                return self.no_data_response("Club deals")

            items = state.get("clubcard_specials") or []

            updated = _fmt_last_updated(state)
            lines = [f"🃏 Club Deals — {updated}", ""]

            if not items:
                lines.append("No specials found today")
                return "\n".join(lines)

            groups: dict[str, list] = defaultdict(list)
            for item in items:
                groups[item.get("description", "?")].append(item)

            for desc, group in groups.items():
                lines.append(desc)
                for item in group:
                    pack      = item.get("pack_size") or ""
                    regular   = item.get("regular_price")
                    clubcard  = item.get("clubcard_price")
                    unit      = item.get("price_per_unit") or ""

                    reg_str  = f"£{regular:.2f}"  if isinstance(regular,  (int, float)) else str(regular)
                    club_str = f"£{clubcard:.2f}" if isinstance(clubcard, (int, float)) else str(clubcard)

                    unit_str = f" ({unit})" if unit and not str(unit).endswith("/each") else ""
                    pack_str = f"({pack}) " if pack else ""

                    lines.append(f"  {pack_str}💳 {club_str} / {reg_str}")
                lines.append("")

            return "\n".join(lines).rstrip()

        except Exception as exc:
            log.exception("Unhandled error in ClubHandler: %s", exc)
            return self.error_response()
