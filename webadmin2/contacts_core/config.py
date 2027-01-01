"""Paths. Config (shadow mode): the shadow folder must never be inside the live tree and live files are only ever READ.
LiveConfig (live mode, v0.3.0): the console runs inside webadmin2 and may write ONLY the files in LiveConfig.WRITABLE."""
from __future__ import annotations

import os
from pathlib import Path


class Config:
    def __init__(self, shadow_dir=None, live_base=None):
        self.shadow_dir = Path(shadow_dir or os.environ.get("MYAPP_SHADOW_DIR", "~/contacts_shadow")).expanduser().resolve()
        self.live_base = Path(live_base or os.environ.get("MYAPP_LIVE_BASE", "~/Automations-v2")).expanduser().resolve()
        sd, lb = str(self.shadow_dir), str(self.live_base)
        if sd == lb or sd.startswith(lb + os.sep):
            raise ValueError("Shadow folder must be outside the live tree (%s is inside %s)" % (sd, lb))
        self.data_dir = self.shadow_dir / "data"
        self.contacts_path = self.data_dir / "contacts.json"
        self.archive_path = self.data_dir / "contacts_deleted.json"
        self.audit_path = self.data_dir / "contacts_audit.jsonl"
        self.welcome_path = self.data_dir / "welcome_message.json"
        self.users_path = self.data_dir / "shadow_users.json"
        self.meta_path = self.data_dir / "shadow_meta.json"
        self.outbox_path = self.data_dir / "shadow_outbox.jsonl"
        self.queue_path = None
        self.usage_path = self.data_dir / "contacts_usage.json"
        self.live_contacts = self.live_base / "shared" / "contacts.json"
        self.live_orchestrator = self.live_base / "orchestrator" / "orchestrator.py"
        self.live_system_handler = self.live_base / "commands" / "system_handler.py"
        self.live_broadcast_base = self.live_base / "messages" / "broadcast_base.py"
        self.live_registry = self.live_base / "shared" / "subscription_registry.json"
        self.live_formats = self.live_base / "shared" / "message_formats.json"
        self.live_unknown = self.live_base / "state" / "unknown_senders.json"
        self.live_sub_requests = self.live_base / "state" / "subscription_requests.json"


class LiveConfig:
    """LIVE mode (v0.3.0): the console runs inside webadmin2 and edits the real contacts.json.

    Same attribute names as Config, so the store and the service work unchanged. The only files this mode
    may WRITE are listed in WRITABLE; everything else under the live tree is read-only (tested)."""
    live = True

    def __init__(self, live_base=None):
        self.live_base = Path(live_base or os.environ.get("MYAPP_BASE", "~/Automations-v2")).expanduser().resolve()
        shared, state = self.live_base / "shared", self.live_base / "state"
        self.shadow_dir = None
        self.data_dir = shared
        self.contacts_path = shared / "contacts.json"
        self.archive_path = shared / "contacts_deleted.json"
        self.welcome_path = shared / "welcome_message.json"
        self.usage_path = shared / "token_usage.json"
        self.audit_path = state / "contacts_audit.jsonl"
        self.outbox_path = state / "contacts_outbox.jsonl"
        self.backup_dir = Path("~/Automations-sandbox/backups/contacts_backups").expanduser().resolve()
        self.backup_keep = 300
        self.users_path = None
        self.meta_path = None
        self.live_contacts = self.contacts_path
        self.live_orchestrator = self.live_base / "orchestrator" / "orchestrator.py"
        self.live_system_handler = self.live_base / "commands" / "system_handler.py"
        self.live_broadcast_base = self.live_base / "messages" / "broadcast_base.py"
        self.live_registry = shared / "subscription_registry.json"
        self.live_formats = shared / "message_formats.json"
        self.live_unknown = state / "unknown_senders.json"
        self.live_sub_requests = state / "subscription_requests.json"

    @property
    def WRITABLE_DIRS(self):
        """Folders this mode may create files in (the dated backups of contacts.json)."""
        return {self.backup_dir}

    @property
    def WRITABLE(self):
        """Every file this mode may create or change (each also gets a sidecar <name>.lock or a temp file beside it)."""
        return {self.contacts_path, self.archive_path, self.welcome_path, self.audit_path, self.outbox_path}
