
from __future__ import annotations
import subprocess
import sys
from pathlib import Path

from .handler_base import HandlerBase
from shared.myapp_logger import get_logger

log = get_logger("plex_handler", "handler")

COLLECTOR = Path.home() / "Automations-v2" / "collectors" / "plex_collector.py"


def _trigger(mode: str) -> None:
    """Fire plex_collector.py --mode {mode} non-blocking."""
    try:
        subprocess.Popen(
            [sys.executable, str(COLLECTOR), "--mode", mode],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            cwd=str(Path.home() / "Automations-v2"),
        )
    except Exception as exc:
        log.error("Failed to launch plex_collector --mode %s: %s", mode, exc)


class PlexHandler(HandlerBase):
    """Handles 'plex' — full scan chain (5701)."""

    def handle(self, sender_identity: str, params: dict | None = None) -> str:
        try:
            if self.resolve_sender(sender_identity) is None:
                return self.error_response()

            state = self.load_state("plex_state.json")

            if state and state.get("meta", {}).get("scan_active"):
                return "🎬 Plex scan already in progress — hang tight"

            _trigger("scan")
            return "🎬 Plex scan started\n📡 Mount → Copy → Library scan in progress"

        except Exception as exc:
            log.exception("Unhandled error in PlexHandler: %s", exc)
            return self.error_response()


class PlexStartHandler(HandlerBase):
    """Handles 'start plex' — start Plex only, no scan (5711)."""

    def handle(self, sender_identity: str, params: dict | None = None) -> str:
        try:
            if self.resolve_sender(sender_identity) is None:
                return self.error_response()

            state = self.load_state("plex_state.json")

            if state and state.get("plex", {}).get("running"):
                return "🎬 Plex is already running"

            _trigger("start")
            return "🎬 Starting Plex..."

        except Exception as exc:
            log.exception("Unhandled error in PlexStartHandler: %s", exc)
            return self.error_response()
