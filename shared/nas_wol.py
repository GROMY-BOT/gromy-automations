
"""
Shared Wake-on-LAN helper for MYAPP-NAS (192.0.2.77).

Extracted from webadmin2/nas_ui.py so that command-layer modules
(commands/) can call handle_wol() without importing from webadmin2/.

Layer: shared/ — importable by any layer.

"""

from __future__ import annotations

import json
import logging
from pathlib import Path

try:
    import sys as _sys
    _BASE_DIR_BOOT = Path.home() / "Automations-v2"
    if str(_BASE_DIR_BOOT) not in _sys.path:
        _sys.path.insert(0, str(_BASE_DIR_BOOT))
    from shared.myapp_logger import get_logger as _get_logger
    log = _get_logger("nas_dsm", "shared")
except Exception:
    log = logging.getLogger("nas_wol")

_BASE_DIR = Path.home() / "Automations-v2"


def handle_wol() -> dict:
    """Send a WOL magic packet to the NAS (192.0.2.77).

    Returns {"success": True, "message": ...} or {"success": False, "error": ...}.
    """
    import re
    import socket
    import subprocess

    mac = None

    try:
        creds = json.loads((_BASE_DIR / "shared" / "credentials.json").read_text())
        mac = creds.get("nas_dsm", {}).get("mac", "") or None
    except Exception:
        pass

    if not mac:
        for arp_cmd in (["/usr/sbin/arp", "192.0.2.77"],
                        ["/usr/sbin/arp", "-n", "192.0.2.77"]):
            try:
                out = subprocess.check_output(
                    arp_cmd, text=True, timeout=5, stderr=subprocess.DEVNULL
                )
                m = re.search(r'at\s+([0-9a-fA-F:]{11,17})\s', out)
                if m:
                    parts = m.group(1).split(":")
                    mac = ":".join(p.zfill(2) for p in parts)
                    break
            except Exception as exc:
                log.debug("arp cmd %s failed: %s", arp_cmd[0], exc)

    if not mac:
        return {
            "success": False,
            "error": "Cannot determine NAS MAC address — add nas_dsm.mac to credentials.json",
        }
    try:
        mac_hex = mac.replace(":", "").replace("-", "").upper()
        if len(mac_hex) != 12:
            return {"success": False, "error": f"Invalid MAC '{mac}'"}
        magic = bytes.fromhex("FF" * 6 + mac_hex * 16)

        local_ip = ""
        try:
            ifcfg = subprocess.check_output(
                ["/sbin/ifconfig"], text=True, timeout=5, stderr=subprocess.DEVNULL
            )
            m = re.search(r"inet (172\.17\.71\.\d+)", ifcfg)
            if m:
                local_ip = m.group(1)
        except Exception as exc:
            log.debug("ifconfig failed: %s", exc)
        if not local_ip:
            try:
                probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
                probe.connect(("8.8.8.8", 53))
                local_ip = probe.getsockname()[0]
                probe.close()
            except Exception:
                pass

        sent = False
        errors: list[str] = []
        targets = [
            ("192.0.2.255", 9),
            ("192.0.2.77",  9),
            ("192.0.2.255", 7),
        ]
        for dest_ip, dest_port in targets:
            try:
                with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
                    s.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
                    if local_ip:
                        s.bind((local_ip, 0))
                    s.sendto(magic, (dest_ip, dest_port))
                log.info(
                    "WOL magic packet sent mac=%s dest=%s:%d local=%s",
                    mac, dest_ip, dest_port, local_ip,
                )
                sent = True
                break
            except OSError as e:
                err = f"{dest_ip}:{dest_port}→errno{e.errno}"
                errors.append(err)
                log.warning("WOL %s failed: %s", err, e)

        if not sent:
            raise RuntimeError("All send attempts failed — " + " | ".join(errors))
        return {"success": True, "message": f"WOL packet sent ({mac})"}
    except Exception as exc:
        log.error("handle_wol error: %s", exc)
        return {"success": False, "error": str(exc)}
