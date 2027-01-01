#!/usr/bin/env python3
"""
MYAPP-SVR v2 - Microsoft Graph sign-in (personal Microsoft account, delegated, device code)
shared/ms_graph_auth.py

"""
from __future__ import annotations

import argparse
import fcntl
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

SCOPE = "https://graph.microsoft.com/Calendars.ReadWrite offline_access"
AUTHORITY = "https://login.microsoftonline.com/consumers/oauth2/v2.0"
DEFAULT_CACHE = Path(__file__).resolve().parent / "ms_graph_token.json"
RELOGIN_HINT = "run on MYAPP-SVR:  /opt/homebrew/bin/python3 ~/Automations-v2/shared/ms_graph_auth.py --login"
SKEW = 300


class GraphAuthError(Exception):
    """Sign-in problem. .permanent=True means a person must sign in again; False means try again later (network)."""

    def __init__(self, msg: str, permanent: bool = False):
        super().__init__(msg)
        self.permanent = permanent


def _post_form(url: str, data: dict, timeout: int = 30):
    req = urllib.request.Request(url, urllib.parse.urlencode(data).encode(), method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.loads(e.read() or b"{}")
        except ValueError:
            return e.code, {}


def _client_id_from_credentials() -> str | None:
    try:
        sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
        from shared import credentials
        return credentials.get("ms_graph", "client_id")
    except Exception:
        return None


class GraphAuth:
    def __init__(self, client_id: str | None = None, cache_path: Path | str | None = None,
                 http=_post_form, now=time.time, authority: str = AUTHORITY):
        self.client_id = client_id or _client_id_from_credentials()
        self.cache = Path(cache_path) if cache_path else DEFAULT_CACHE
        self.http = http
        self.now = now
        self.authority = authority
        self._mem: tuple[str, float] | None = None

    def _read(self) -> dict:
        try:
            return json.loads(self.cache.read_text())
        except (OSError, ValueError):
            return {}

    def _write(self, d: dict) -> None:
        tmp = self.cache.with_name(self.cache.name + ".tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as f:
            json.dump(d, f)
        os.replace(tmp, self.cache)
        os.chmod(self.cache, 0o600)

    class _Lock:
        def __init__(self, path: Path):
            self.path = path.with_name(path.name + ".lock")

        def __enter__(self):
            self.f = open(self.path, "a")
            fcntl.flock(self.f, fcntl.LOCK_EX)
            return self

        def __exit__(self, *a):
            fcntl.flock(self.f, fcntl.LOCK_UN)
            self.f.close()

    def token(self, force: bool = False) -> str:
        if not self.client_id:
            raise GraphAuthError("No ms_graph client_id (credentials.json key ms_graph.client_id)", permanent=True)
        if not force and self._mem and self._mem[1] - self.now() > SKEW:
            return self._mem[0]
        with self._Lock(self.cache):
            c = self._read()
            if not force and c.get("access_token") and c.get("expires_at", 0) - self.now() > SKEW:
                self._mem = (c["access_token"], c["expires_at"])
                return c["access_token"]
            rt = c.get("refresh_token")
            if not rt:
                raise GraphAuthError(f"No saved Microsoft sign-in - {RELOGIN_HINT}", permanent=True)
            try:
                st, j = self.http(self.authority + "/token", {"client_id": self.client_id, "admin_type": "refresh_token",
                                                              "refresh_token": rt, "scope": SCOPE})
            except (urllib.error.URLError, OSError, TimeoutError) as ex:
                raise GraphAuthError(f"Could not reach Microsoft sign-in ({type(ex).__name__}); will retry") from None
            if st != 200:
                err = j.get("error", f"http {st}")
                if err in ("invalid_admin", "interaction_required", "consent_required", "invalid_client", "unauthorized_client"):
                    raise GraphAuthError(f"Microsoft sign-in expired or was revoked ({err}) - {RELOGIN_HINT}", permanent=True)
                raise GraphAuthError(f"Microsoft sign-in refresh failed ({err}); will retry")
            self._store(j, c)
            return j["access_token"]

    def _store(self, j: dict, old: dict) -> None:
        exp = self.now() + int(j.get("expires_in", 3600))
        self._write({"refresh_token": j.get("refresh_token") or old.get("refresh_token"),
                     "access_token": j["access_token"], "expires_at": exp,
                     "updated": time.strftime("%Y-%m-%d %H:%M:%S")})
        self._mem = (j["access_token"], exp)

    def invalidate(self) -> None:
        """Drop the cached access token (after a 401) so the next token() refreshes."""
        self._mem = None
        with self._Lock(self.cache):
            c = self._read()
            if c:
                c.pop("access_token", None)
                c["expires_at"] = 0
                self._write(c)

    def login(self, out=print) -> None:
        if not self.client_id:
            raise GraphAuthError("No ms_graph client_id", permanent=True)
        st, d = self.http(self.authority + "/devicecode", {"client_id": self.client_id, "scope": SCOPE})
        if st != 200:
            raise GraphAuthError(f"Device code request failed: {d.get('error_description', st)}", permanent=True)
        out("\n" + d["message"] + "\n")
        end = self.now() + d["expires_in"]
        while self.now() < end:
            time.sleep(d.get("interval", 5))
            st, j = self.http(self.authority + "/token", {"client_id": self.client_id, "device_code": d["device_code"],
                                                          "admin_type": "urn:ietf:params:oauth:admin-type:device_code"})
            if st == 200:
                with self._Lock(self.cache):
                    self._store(j, {})
                out("Signed in. Saved.")
                return
            if j.get("error") != "authorization_pending":
                raise GraphAuthError(f"Sign-in failed: {j.get('error')}: {str(j.get('error_description', ''))[:200]}", permanent=True)
        raise GraphAuthError("Sign-in timed out", permanent=True)

    def import_refresh_token(self, path: str) -> None:
        rt = json.load(open(path)).get("refresh_token")
        if not rt:
            raise GraphAuthError("No refresh_token in that file", permanent=True)
        with self._Lock(self.cache):
            self._write({"refresh_token": rt, "expires_at": 0, "updated": time.strftime("%Y-%m-%d %H:%M:%S")})


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--login", action="store_true")
    ap.add_argument("--status", action="store_true")
    ap.add_argument("--import-token", metavar="FILE")
    a = ap.parse_args()
    auth = GraphAuth()
    try:
        if a.login:
            auth.login()
        elif a.import_token:
            auth.import_refresh_token(a.import_token)
            auth.token(force=True)
            print("Imported and verified (a fresh refresh token has been saved).")
        else:
            auth.token(force=True)
            print("Microsoft sign-in OK (token refreshed, nothing printed).")
    except GraphAuthError as ex:
        print("PROBLEM:", ex)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
