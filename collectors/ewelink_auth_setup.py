#!/opt/homebrew/bin/python3
"""
MYAPP-SVR v2 — EWeLink One-Time Auth Setup
collectors/ewelink_auth_setup.py
"""

import base64
import hashlib
import hmac
import json
import os
import sys
import tempfile
import threading
import time
import uuid
import urllib.parse
import urllib.request
import webbrowser
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

BASE_DIR   = Path.home() / "Automations-v2"
CREDS_PATH = BASE_DIR / "shared" / "credentials.json"
sys.path.insert(0, str(BASE_DIR))
from shared.credentials import get as _cred_get

APP_ID       = _cred_get("ewelink", "app_id")
APP_SECRET   = _cred_get("ewelink", "app_secret")
REST_BASE    = "https://eu-apia.coolkit.cc"
OAUTH_BASE   = "https://c2ccdn.coolkit.cc/oauth/index.html"
CALLBACK_URL = "http://localhost:8899/callback"
PORT         = 8899

_captured = {}
_server   = None


class _Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        if parsed.path != "/callback":
            self.send_response(404)
            self.end_headers()
            return
        params = urllib.parse.parse_qs(parsed.query)
        code   = params.get("code",   [None])[0]
        region = params.get("region", ["eu"])[0]
        self.send_response(200)
        self.send_header("Content-Type", "text/html")
        self.end_headers()
        if code:
            _captured["code"]   = code
            _captured["region"] = region
            html = b"<h2 style='font-family:sans-serif;color:#22c55e'>&#10003; Authorised! You can close this tab.</h2>"
        else:
            _captured["error"] = parsed.query
            html = b"<h2 style='font-family:sans-serif;color:#ef4444'>No code received. Check developer console redirect URL.</h2>"
        self.wfile.write(html)

    def log_message(self, *args):
        pass


def _sign(msg: str) -> str:
    """HMAC-SHA256(app_secret, msg) → base64 string."""
    return base64.b64encode(
        hmac.new(APP_SECRET.encode(), msg.encode(), hashlib.sha256).digest()
    ).decode()


def build_login_url() -> str:
    """
    Build EWeLink OAuth login URL.
    authorization param = raw base64 HMAC (NO 'Sign ' prefix).
    URL is concatenated without percent-encoding (matches JS SDK behaviour).
    """
    nonce = uuid.uuid4().hex[:8]
    seq   = str(int(time.time() * 1000))
    sig   = _sign(f"{APP_ID}_{seq}")
    parts = [
        f"clientId={APP_ID}",
        f"redirectUrl={CALLBACK_URL}",
        f"adminType=authorization_code",
        f"state=myapp",
        f"nonce={nonce}",
        f"seq={seq}",
        f"authorization={sig}",
    ]
    return OAUTH_BASE + "?" + "&".join(parts)


def exchange_code(code: str) -> dict:
    nonce   = uuid.uuid4().hex[:8]
    ts      = int(time.time())
    payload = json.dumps({
        "adminType":   "authorization_code",
        "code":        code,
        "redirectUrl": CALLBACK_URL,
    })
    body    = payload.encode("utf-8")
    headers = {
        "Content-Type":  "application/json",
        "Authorization": f"Sign {_sign(payload)}",
        "X-CK-Appid":    APP_ID,
        "X-CK-Nonce":    nonce,
        "X-CK-Ts":       str(ts),
        "X-CK-Version":  "8",
    }
    req = urllib.request.Request(
        f"{REST_BASE}/v2/user/oauth/token",
        data=body, headers=headers, method="POST"
    )
    with urllib.request.urlopen(req, timeout=20) as resp:
        return json.loads(resp.read())


def save_tokens(access_token: str, refresh_token: str, user_apikey: str) -> None:
    from shared.credentials import set as _cset
    _cset("ewelink", "access_token",  access_token,  "ewelink_auth_setup")
    _cset("ewelink", "refresh_token", refresh_token, "ewelink_auth_setup")
    if user_apikey:
        _cset("ewelink", "user_apikey", user_apikey, "ewelink_auth_setup")
        print(f"  ✅ Tokens + user_apikey saved to shared/credentials.json")
    else:
        print(f"  ✅ Tokens saved (user_apikey not in response — collector will fetch via /v2/user/profile)")


def main():
    print("\n── EWeLink One-Time Auth Setup ──────────────────────────────")
    print(f"App ID: {APP_ID[:8]}…\n")
    print("⚠️  First time only: in your EWeLink Developer Center app settings,")
    print(f"    add this Redirect URL and save:\n")
    print(f"      http://localhost:8899/callback\n")
    input("Press Enter once that's done (or if already added)…")

    global _server
    _server = HTTPServer(("localhost", PORT), _Handler)
    t = threading.Thread(target=_server.serve_forever, daemon=True)
    t.start()
    print(f"\nCallback server listening on port {PORT} …")

    url = build_login_url()
    print("\nOpening EWeLink login in your browser…")
    print(f"  {url}\n")
    try:
        webbrowser.open(url)
    except Exception:
        print("(Could not auto-open — paste the URL above into Safari/Chrome manually)\n")

    print("Waiting for authorisation (timeout 120s)…")
    deadline = time.time() + 120
    while not _captured and time.time() < deadline:
        time.sleep(0.5)
    _server.shutdown()

    if not _captured:
        print("❌ Timed out waiting for callback.")
        sys.exit(1)
    if "error" in _captured:
        print(f"❌ Callback had no code. Raw query: {_captured['error']}")
        print("   Check the Redirect URL in your EWeLink Developer Center app.")
        sys.exit(1)

    code   = _captured["code"]
    region = _captured.get("region", "eu")
    print(f"\n✅ Code received (region={region}). Exchanging for tokens…")

    try:
        result = exchange_code(code)
    except Exception as e:
        print(f"❌ Token exchange failed: {e}")
        sys.exit(1)

    if result.get("error", -1) != 0:
        print(f"❌ API error: {result.get('error')} {result.get('msg')}")
        sys.exit(1)

    td          = result["data"]
    at          = td["accessToken"]
    rt          = td["refreshToken"]
    user_apikey = td.get("user", {}).get("apikey", "")
    print(f"  accessToken:  {at[:12]}…")
    print(f"  refreshToken: {rt[:12]}…")
    if user_apikey:
        print(f"  user_apikey:  {user_apikey[:8]}…")

    save_tokens(at, rt, user_apikey)
    print("\n✅ Done. Restart the collector:")
    print("   launchctl unload ~/Library/LaunchAgents/com.myapp.v2.collector.ewelink.plist")
    print("   launchctl load   ~/Library/LaunchAgents/com.myapp.v2.collector.ewelink.plist")


if __name__ == "__main__":
    main()
