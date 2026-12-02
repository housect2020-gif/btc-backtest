"""Send one test email, to check that alert emails work end to end.

Started by the "Send test email" button on the System check page (admin only),
or by hand from the Actions tab. It uses the same GitHub secrets as the real
alerts and sends to GMAIL_ADDRESS (your own Gmail). It never trades.
"""

import datetime as dt
import os
import smtplib
import ssl
import sys
from email.message import EmailMessage

sender = os.environ.get("GMAIL_ADDRESS", "").strip()
password = os.environ.get("GMAIL_APP_PASSWORD", "").replace(" ", "").strip()
repo = os.environ.get("GITHUB_REPOSITORY", "owner/repo").split("/")
site = f"https://{repo[0]}.github.io/{repo[-1]}/"

if not sender:
    sys.exit("FAILED: the GMAIL_ADDRESS secret is missing. Add it under GitHub > Settings > "
             "Secrets and variables > Actions.")
if not password:
    sys.exit("FAILED: the GMAIL_APP_PASSWORD secret is missing. Add it under GitHub > Settings > "
             "Secrets and variables > Actions.")
if len(password) != 16:
    print(f"Warning: the app password has {len(password)} characters; Google's are 16 letters.")

msg = EmailMessage()
msg["From"] = f"Global Paper Desk <{sender}>"
msg["To"] = sender
msg["Subject"] = "Paper desk: test email. Your alerts are working"
msg.set_content(
    "This is a test from your Global Paper Desk.\n\n"
    "If you're reading this, every link in the alert chain works: the GitHub secrets, "
    "your Gmail app password, and delivery. Real alerts (orders waiting for you, trades "
    "executed, shutoffs) will arrive the same way.\n\n"
    f"Sent {dt.datetime.now(dt.timezone.utc):%Y-%m-%d %H:%M} UTC.\n"
    f"Your desk: {site}\n\n"
    "Paper trading only: no real money moves.")

try:
    with smtplib.SMTP_SSL("smtp.gmail.com", 465, context=ssl.create_default_context(), timeout=30) as s:
        s.login(sender, password)
        s.send_message(msg)
except smtplib.SMTPAuthenticationError:
    sys.exit("FAILED: Gmail rejected the login. Check that GMAIL_ADDRESS is your full Gmail address "
             "and GMAIL_APP_PASSWORD is a current 16-letter App Password (myaccount.google.com > "
             "Security > App passwords; 2-Step Verification must be on).")
except Exception as exc:
    sys.exit(f"FAILED: could not send ({type(exc).__name__}: {str(exc)[:200]}).")

print("Test email sent. Check your inbox (and Sent folder) in a minute or two.")
