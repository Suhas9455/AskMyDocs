"""Send the email-verification message over SMTP (stdlib only).

If SMTP_HOST is empty the link is printed in the API console instead (dev mode), so you can test
registration locally without an email account.
"""
import logging
import smtplib
import ssl
from email.message import EmailMessage

from . import config

log = logging.getLogger("mailer")


def smtp_login(server) -> None:
    """Log in with AUTH PLAIN when the server offers it.

    smtplib otherwise retries with AUTH LOGIN after a rejected PLAIN, and Gmail hangs up at that point, which
    hides the real error ("535 Username and Password not accepted") behind "Connection unexpectedly closed".
    """
    if "PLAIN" in server.esmtp_features.get("auth", "").split():
        server.esmtp_features["auth"] = "PLAIN"
    server.login(config.SMTP_USER, config.SMTP_PASSWORD)


def send_verification(to: str, link: str) -> None:
    if not config.SMTP_HOST:
        log.warning("SMTP not configured (dev mode). Verification link for %s:\n%s", to, link)
        return
    msg = EmailMessage()
    msg["Subject"] = "Verify your email address"
    msg["From"] = config.SMTP_FROM or config.SMTP_USER
    msg["To"] = to
    msg.set_content(
        "Hello,\n\nPlease confirm your email address to activate your account:\n\n"
        f"{link}\n\nThe link is valid for 24 hours. If you did not sign up, you can ignore this email.\n"
    )
    try:
        ctx = ssl.create_default_context()
        if config.SMTP_SSL:  # implicit TLS, usually port 465
            with smtplib.SMTP_SSL(config.SMTP_HOST, config.SMTP_PORT, timeout=20, context=ctx) as s:
                if config.SMTP_USER:
                    smtp_login(s)
                s.send_message(msg)
        else:  # STARTTLS, usually port 587
            with smtplib.SMTP(config.SMTP_HOST, config.SMTP_PORT, timeout=20) as s:
                s.starttls(context=ctx)
                if config.SMTP_USER:
                    smtp_login(s)
                s.send_message(msg)
        log.info("verification email sent to %s", to)
    except smtplib.SMTPAuthenticationError as e:
        log.error("SMTP login rejected (%s): check SMTP_USER / SMTP_PASSWORD (Gmail needs an app password). "
                  "Verification email to %s NOT sent.", e.smtp_code, to)
    except Exception:
        log.exception("could not send verification email to %s", to)