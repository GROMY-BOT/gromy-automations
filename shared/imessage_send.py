#!/usr/bin/env python3
"""
MYAPP-SVR v2 - Shared iMessage sender
shared/imessage_send.py

"""
import shutil
import subprocess
import sys
import time
import uuid
from pathlib import Path
from typing import Callable, Optional

SEND_TIMEOUT = 30
RETRY_WAIT = 10

APPLESCRIPT = '''on run argv
    set theHandle to item 1 of argv
    set theMessage to item 2 of argv
    tell application "Messages"
        set targetService to 1st service whose service type = iMessage
        set targetBuddy to buddy theHandle of targetService
        send theMessage to targetBuddy
    end tell
end run'''


def _run_once(handle: str, message: str, timeout: float):
    """One osascript call.  Returns (ok, error text)."""
    try:
        r = subprocess.run(["osascript", "-e", APPLESCRIPT, handle, message],
                           capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        return False, f"timed out after {timeout:g}s"
    except Exception as e:
        return False, f"{type(e).__name__}: {e}"
    return r.returncode == 0, (r.stderr or r.stdout or "").strip()


def send_imessage(handle: str, message: str, log=None, retry_wait: float = RETRY_WAIT,
                  timeout: float = SEND_TIMEOUT, sleep: Callable = time.sleep,
                  runner: Optional[Callable] = None) -> bool:
    """Send an iMessage.  On failure wait `retry_wait` seconds and try once more.  True on success."""
    runner = runner or _run_once
    say = (lambda level, text: getattr(log, level)(text)) if log is not None else (lambda level, text: None)
    ok, err = runner(handle, message, timeout)
    if ok:
        return True
    say("error", f"osascript send failed to {handle}: {err}")
    say("info", f"Retrying in {retry_wait:g}s...")
    sleep(retry_wait)
    ok, err = runner(handle, message, timeout)
    if ok:
        say("info", f"Retry succeeded for {handle}")
        return True
    say("error", f"Retry also failed to {handle}: {err}")
    return False


FILE_APPLESCRIPT = '''on run argv
    set theHandle to item 1 of argv
    set theFile to POSIX file (item 2 of argv)
    tell application "Messages"
        set targetService to 1st service whose service type = iMessage
        set targetBuddy to buddy theHandle of targetService
        send theFile to targetBuddy
    end tell
end run'''
OUTBOX = Path.home() / "Pictures" / "myapp_outbox"


def _run_file(handle: str, path: str, timeout: float):
    try:
        r = subprocess.run(["osascript", "-e", FILE_APPLESCRIPT, handle, path],
                           capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        return False, f"timed out after {timeout:g}s"
    except Exception as e:
        return False, f"{type(e).__name__}: {e}"
    return r.returncode == 0, (r.stderr or r.stdout or "").strip()


def send_imessage_file(handle: str, path, log=None, retry_wait: float = RETRY_WAIT, timeout: float = 120,
                       sleep: Callable = time.sleep, runner: Optional[Callable] = None,
                       outbox: Optional[Path] = None) -> bool:
    """Copy a file into the outbox and send it as an iMessage attachment (one retry). True on success."""
    say = (lambda level, text: getattr(log, level)(text)) if log is not None else (lambda level, text: None)
    src = Path(path)
    try:
        d = (outbox or OUTBOX) / f"fe-{uuid.uuid4().hex[:12]}"
        d.mkdir(parents=True, exist_ok=True)
        copy = d / src.name
        shutil.copyfile(src, copy)
    except OSError as e:
        say("error", f"could not prepare {src.name}: {type(e).__name__}")
        return False
    return send_imessage(handle, str(copy), log=log, retry_wait=retry_wait, timeout=timeout, sleep=sleep,
                         runner=runner or _run_file)


TEST_MESSAGES = [
    'Test 1 of 5: plain text',
    'Test 2 of 5: "double quotes" and \'single quotes\' and a backslash \\ and \\n written out',
    'Test 3 of 5: two lines\nsecond line',
    'Test 4 of 5: emoji and accents \U0001F916 \U0001F4C5 caf\u00e9 \u00fcber',
    '-Test 5 of 5: starts with a hyphen; done',
]


def _self_test(handle: str) -> int:
    print(f"Sending {len(TEST_MESSAGES)} test messages to {handle} ...")
    bad = 0
    for i, m in enumerate(TEST_MESSAGES, 1):
        ok = send_imessage(handle, m, retry_wait=3)
        print(f"  {i}: {'sent' if ok else 'FAILED'}")
        bad += 0 if ok else 1
        time.sleep(1)
    print("Now check your phone: each message must read exactly as written above (quotes, backslash, two lines, emoji, leading hyphen).")
    return 1 if bad else 0


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "--test-to":
        sys.exit(_self_test(sys.argv[2]))
    print(__doc__)
