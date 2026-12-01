"""Email alerts, sent through a Gmail account with an App Password.

GitHub secrets needed (both, or emails are simply skipped):
  GMAIL_ADDRESS       the Gmail address that sends the alerts
  GMAIL_APP_PASSWORD  a 16-character Google App Password (not your normal password)

Tests: DESK_TEST_EMAIL_DIR=folder writes each email to a file instead of sending.
"""

import os
import smtplib
import ssl
from email.message import EmailMessage
from pathlib import Path

SENDER = os.environ.get("GMAIL_ADDRESS", "").strip()
PASSWORD = os.environ.get("GMAIL_APP_PASSWORD", "").replace(" ", "").strip()
TEST_DIR = os.environ.get("DESK_TEST_EMAIL_DIR")
_count = 0


def enabled():
    return bool(TEST_DIR or (SENDER and PASSWORD))


def send(to, subject, text):
    """Send one plain-text email. Returns True if sent. Never raises."""
    global _count
    if not to or not enabled():
        return False
    msg = EmailMessage()
    msg["From"] = f"Global Paper Desk <{SENDER or 'desk@example.com'}>"
    msg["To"] = to
    msg["Subject"] = subject
    msg.set_content(text)
    _count += 1
    if TEST_DIR:
        Path(TEST_DIR).mkdir(parents=True, exist_ok=True)
        (Path(TEST_DIR) / f"email_{_count}.txt").write_text(f"To: {to}\nSubject: {subject}\n\n{text}")
        return True
    try:
        with smtplib.SMTP_SSL("smtp.gmail.com", 465, context=ssl.create_default_context(), timeout=30) as s:
            s.login(SENDER, PASSWORD)
            s.send_message(msg)
        return True
    except Exception as exc:          # an email problem must never stop trading logic
        print(f"An alert email could not be sent ({type(exc).__name__}).")
        return False
