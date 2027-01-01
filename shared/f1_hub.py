#!/usr/bin/env python3
"""
MYAPP-SVR v2 — F1 live timing hub: short snapshots
shared/f1_hub.py

What the probe found (3 Oct 2026): when you call Subscribe on F1's SignalR hub, the result is the COMPLETE
current state of every subscribed topic (timing, session status, driver list ...), and the hub keeps the last
session's state after the session has ended (Qualifying's full order was still there an hour later, with the
session status "Ends"). So we never need to hold a connection open: connect, Subscribe, read the state,
disconnect. That takes a second or two, survives drops (every connection starts with the full state) and
leaves almost no footprint on F1's servers.

Polite by design: our own honest User-Agent, the light topics only (no car telemetry or positions), one
short connection per call, and callers rate-limit themselves.

Pure standard library (no websocket package needed). Python 3.9 compatible.

  fetch_snapshot()          -> {"SessionInfo": {...}, "SessionStatus": {...}, "TimingData": {...}, ...} or None
  snapshot_session(snap)    -> {"round", "name", "type", "path", "key"}
  snapshot_status(snap)     -> "Started" / "Finished" / "Finalised" / "Ends" / ... (or None)
  snapshot_is_finished(snap)
"""
from __future__ import annotations

import base64
import hashlib
import http.client
import json
import logging
import os
import socket
import ssl
import struct
import time

log = logging.getLogger("f1_hub")

HOST    = "livetiming.formula1.com"
PORT    = 443
TLS     = True
WS_HOST = None
WS_PORT = None

UA = "MYAPP-home/1.0 (personal family project)"
RS = "\x1e"
TOPICS = ["Heartbeat", "SessionInfo", "SessionStatus", "SessionData", "TimingData", "TimingStats",
          "DriverList", "RaceControlMessages", "LapCount", "TrackStatus", "ExtrapolatedClock"]
WS_PATHS = ["/signalrcore?id={token}", "/signalrcore/connect?id={token}"]
FINISHED = ("Finished", "Finalised", "Finalized", "Ends")
SETTLED = ("Finalised", "Finalized", "Ends")


class Refused(Exception):
    pass



class WS:
    def __init__(self, host, port, path, headers, tls=True, timeout=20):
        raw = socket.create_connection((host, port), timeout=timeout)
        self.sock = ssl.create_default_context().wrap_socket(raw, server_hostname=host) if tls else raw
        key = base64.b64encode(os.urandom(16)).decode()
        lines = [f"GET {path} HTTP/1.1", f"Host: {host}", "Upgrade: websocket", "Connection: Upgrade",
                 f"Sec-WebSocket-Key: {key}", "Sec-WebSocket-Version: 13"]
        lines += [f"{k}: {v}" for k, v in headers.items()]
        self.sock.sendall(("\r\n".join(lines) + "\r\n\r\n").encode())
        buf = b""
        while b"\r\n\r\n" not in buf:
            chunk = self.sock.recv(4096)
            if not chunk:
                raise Refused("connection closed during the upgrade")
            buf += chunk
        head, _, self.buf = buf.partition(b"\r\n\r\n")
        status = head.split(b"\r\n", 1)[0].decode(errors="replace")
        if " 101" not in status:
            raise Refused(f"upgrade refused: {status}")
        want = base64.b64encode(hashlib.sha1((key + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11").encode()).digest()).decode()
        got = next((l.split(":", 1)[1].strip() for l in head.decode(errors="replace").split("\r\n")
                    if l.lower().startswith("sec-websocket-accept")), "")
        if got != want:
            raise Refused("server did not complete the WebSocket handshake correctly")

    def _read(self, n):
        while len(self.buf) < n:
            chunk = self.sock.recv(65536)
            if not chunk:
                raise ConnectionError("connection closed by the server")
            self.buf += chunk
        out, self.buf = self.buf[:n], self.buf[n:]
        return out

    def _send_frame(self, opcode, payload):
        n = len(payload)
        head = bytearray([0x80 | opcode])
        if n < 126:
            head.append(0x80 | n)
        elif n < 65536:
            head += bytes([0x80 | 126]) + struct.pack(">H", n)
        else:
            head += bytes([0x80 | 127]) + struct.pack(">Q", n)
        mask = os.urandom(4)
        head += mask
        self.sock.sendall(bytes(head) + bytes(b ^ mask[i % 4] for i, b in enumerate(payload)))

    def send_text(self, text):
        self._send_frame(0x1, text.encode("utf-8"))

    def recv_message(self, wait=1.0):
        """One complete text message, or None if nothing arrived within `wait` seconds."""
        if len(self.buf) < 2:
            self.sock.settimeout(wait)
            try:
                chunk = self.sock.recv(65536)
            except (socket.timeout, ssl.SSLWantReadError):
                return None
            if not chunk:
                raise ConnectionError("connection closed by the server")
            self.buf += chunk
        self.sock.settimeout(30)
        message = b""
        while True:
            b1, b2 = self._read(2)
            fin, op, ln = b1 & 0x80, b1 & 0x0F, b2 & 0x7F
            if ln == 126:
                ln = struct.unpack(">H", self._read(2))[0]
            elif ln == 127:
                ln = struct.unpack(">Q", self._read(8))[0]
            mask = self._read(4) if b2 & 0x80 else None
            payload = self._read(ln)
            if mask:
                payload = bytes(b ^ mask[i % 4] for i, b in enumerate(payload))
            if op == 0x8:
                code = struct.unpack(">H", payload[:2])[0] if len(payload) >= 2 else None
                raise ConnectionError(f"server closed the connection (code {code})")
            if op == 0x9:
                self._send_frame(0xA, payload)
                continue
            if op == 0xA:
                continue
            if op in (0x1, 0x2):
                message = payload
            elif op == 0x0:
                message += payload
            if fin:
                return message.decode("utf-8", errors="replace")

    def close(self):
        try:
            self._send_frame(0x8, struct.pack(">H", 1000))
        except OSError:
            pass
        try:
            self.sock.close()
        except OSError:
            pass



def _negotiate(timeout=20):
    conn = (http.client.HTTPSConnection if TLS else http.client.HTTPConnection)(HOST, PORT, timeout=timeout)
    try:
        conn.request("POST", "/signalrcore/negotiate?negotiateVersion=1",
                     headers={"User-Agent": UA, "Accept": "application/json"})
        r = conn.getresponse()
        body = r.read()
        if r.status != 200:
            raise Refused(f"negotiate refused: HTTP {r.status}")
        cookies = [v.split(";", 1)[0] for k, v in r.getheaders() if k.lower() == "set-cookie"]
        return json.loads(body.decode("utf-8-sig")), cookies
    finally:
        conn.close()


def fetch_snapshot(topics=None, timeout=15, logger=None, connect_timeout=20):
    """Connect, Subscribe, return the hub's current state as {topic: state}, or None on any problem.
    Never raises. One attempt: the caller asks again next time. `timeout` is how long to wait for the state,
    `connect_timeout` for each connection step (interactive callers use short ones)."""
    lg = logger or log
    ws = None
    try:
        info, cookies = _negotiate(connect_timeout)
        headers = {"User-Agent": UA}
        if cookies:
            headers["Cookie"] = "; ".join(cookies)
        errors = []
        for tmpl in WS_PATHS:
            try:
                ws = WS(WS_HOST or HOST, WS_PORT or PORT, tmpl.format(token=info["connectionToken"]), headers, tls=TLS, timeout=connect_timeout)
                break
            except Refused as e:
                errors.append(f"{tmpl.split('?')[0]}: {e}")
        if ws is None:
            raise Refused("WebSocket not opened: " + " | ".join(errors))
        ws.send_text(json.dumps({"protocol": "json", "version": 1}) + RS)
        if ws.recv_message(10) is None:
            raise Refused("no handshake reply from the hub")
        ws.send_text(json.dumps({"type": 1, "invocationId": "1", "target": "Subscribe",
                                 "arguments": [topics or TOPICS]}) + RS)
        deadline = time.time() + timeout
        while time.time() < deadline:
            text = ws.recv_message(1.0)
            if text is None:
                continue
            for part in text.split(RS):
                if not part.strip():
                    continue
                m = json.loads(part)
                if m.get("type") == 3 and m.get("invocationId") == "1":
                    if m.get("error"):
                        raise Refused(f"Subscribe returned an error: {m['error']}")
                    return m.get("result") or {}
                if m.get("type") == 6:
                    ws.send_text(json.dumps({"type": 6}) + RS)
        lg.warning("F1 hub: no state received before the timeout")
        return None
    except Exception as e:
        lg.warning(f"F1 hub snapshot failed: {type(e).__name__}: {e}")
        return None
    finally:
        if ws is not None:
            ws.close()


def snapshot_session(snap: dict) -> dict:
    info = (snap or {}).get("SessionInfo") or {}
    meeting = info.get("Meeting") or {}
    return {"round": meeting.get("Number"), "name": info.get("Name"), "type": info.get("Type"),
            "path": info.get("Path"), "key": info.get("Key"), "info": info}


def snapshot_status(snap: dict):
    st = (snap or {}).get("SessionStatus") or {}
    return st.get("Status") if isinstance(st, dict) else None


def snapshot_is_finished(snap: dict) -> bool:
    return snapshot_status(snap) in FINISHED
