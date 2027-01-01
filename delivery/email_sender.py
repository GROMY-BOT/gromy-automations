#!/usr/bin/env python3
"""
MYAPP-SVR v2 — Email Sender
delivery/email_sender.py

Sends email via osascript → Mail.app using user@example.com.
Used by the watchdog (Step 7) for morning error reports only.

Can be imported as a module or run standalone for testing:
  python3 email_sender.py --to admin@example.com --subject "Test" --body "Hello"
"""

import argparse
import subprocess
import sys
from pathlib import Path

BASE = Path(__file__).parent.parent
sys.path.insert(0, str(BASE))

from shared.myapp_logger import get_logger

log = get_logger("email_sender", "delivery")

FROM_ADDRESS = "user@example.com"

_MAIL_SCRIPT = '''on run argv
    set toAddr to item 1 of argv
    set fromAddr to item 2 of argv
    set subjectLine to item 3 of argv
    set bodyText to item 4 of argv
    tell application "Mail"
        set newMessage to make new outgoing message with properties ¬
            {subject:subjectLine, content:bodyText, visible:false}
        tell newMessage
            make new to recipient with properties {address:toAddr}
            set sender to fromAddr
        end tell
        send newMessage
        -- Exchange retains a draft copy in Drafts after sending; purge it.
        -- NOTE: 'drafts mailbox' property and 'whose' filter on email addresses
        -- both fail silently on Exchange accounts. Must use explicit loops.
        -- user@example.com is a bot account — no legitimate drafts ever exist,
        -- so deleting all Drafts messages is safe.
        delay 8
        try
            set myappAcct to missing value
            repeat with acct in accounts
                if fromAddr is in (email addresses of acct) then
                    set myappAcct to acct
                    exit repeat
                end if
            end repeat
            if myappAcct is not missing value then
                set draftBox to missing value
                repeat with mb in mailboxes of myappAcct
                    if name of mb is "Drafts" then
                        set draftBox to mb
                        exit repeat
                    end if
                end repeat
                if draftBox is not missing value then
                    repeat
                        if (count of messages of draftBox) = 0 then
                            exit repeat
                        end if
                        delete first message of draftBox
                    end repeat
                end if
            end if
        end try
    end tell
end run'''



def send_email(to: str, subject: str, body: str, from_addr: str = FROM_ADDRESS) -> bool:
    """
    Send an email via osascript → Mail.app.
    Parameters are passed as argv to the AppleScript (never interpolated).
    Returns True on success.
    """
    result = subprocess.run(
        ["osascript", "-e", _MAIL_SCRIPT, to, from_addr, subject, body],
        capture_output=True, text=True
    )
    if result.returncode == 0:
        log.info(f"Email sent to {to}: {subject!r}")
        return True

    log.error(f"Email failed to {to}: {result.stderr.strip()}")
    return False



def main() -> None:
    parser = argparse.ArgumentParser(description="MYAPP email sender")
    parser.add_argument("--to",      required=True, help="Recipient email address")
    parser.add_argument("--subject", required=True, help="Email subject")
    parser.add_argument("--body",    required=True, help="Email body text")
    args = parser.parse_args()

    ok = send_email(args.to, args.subject, args.body)
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
