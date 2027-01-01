#!/usr/bin/env python3
"""
MYAPP-SVR v2 — Google Photos re-authentication helper
scripts/photos_auth.py

Run this whenever the Photos collector reports invalid_admin / token expired.
It will open a browser window on MYAPP-SVR for Google sign-in, then write a
fresh token to shared/google_photos_token.json.

Usage:
    /opt/homebrew/bin/python3 ~/Automations-v2/scripts/photos_auth.py

Requires:  google-auth-oauthlib
  Install: /opt/homebrew/bin/pip3 install google-auth-oauthlib
"""

import sys
from pathlib import Path

BASE       = Path(__file__).resolve().parent.parent
CREDS_FILE = BASE / "shared" / "google_photos_credentials.json"
TOKEN_FILE = BASE / "shared" / "google_photos_token.json"
SCOPES     = ["https://www.googleapis.com/auth/photoslibrary.appendonly"]


def main():
    if not CREDS_FILE.exists():
        print(f"ERROR: credentials file not found: {CREDS_FILE}")
        sys.exit(1)

    try:
        from google_auth_oauthlib.flow import InstalledAppFlow
    except ImportError:
        print("google-auth-oauthlib is not installed.")
        print("Run:  /opt/homebrew/bin/pip3 install google-auth-oauthlib")
        sys.exit(1)

    print(f"Loading credentials from: {CREDS_FILE}")
    print(f"Scope: {SCOPES[0]}")
    print()
    print("A browser window will open. Sign in with the Google account that")
    print("owns the Photos library, then come back here.")
    print()

    flow = InstalledAppFlow.from_client_secrets_file(str(CREDS_FILE), SCOPES)

    try:
        creds = flow.run_local_server(port=0, open_browser=True)
    except Exception:
        creds = flow.run_console()

    TOKEN_FILE.write_text(creds.to_json())
    TOKEN_FILE.chmod(0o600)

    print()
    print(f"Token written to: {TOKEN_FILE}")
    print("Photos collector will pick it up on its next run.")
    print()
    print("To trigger an immediate run:")
    print("  launchctl start com.myapp.v2.collector.photos")


if __name__ == "__main__":
    main()
