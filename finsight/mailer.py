"""Send plain-text email through the user's own Gmail account."""

import smtplib
import ssl
from email.message import EmailMessage


class EmailError(RuntimeError):
    """An email could not be sent; the message is safe to show and never holds the password."""


def missing_settings(settings) -> list[str]:
    """Names of the .env entries that still need a value."""
    needed = {
        "GMAIL_ADDRESS": settings.gmail_address,
        "GMAIL_APP_PASSWORD": settings.gmail_app_password,
    }
    return [name for name, value in needed.items() if not value.strip()]


def recipient(settings) -> str:
    return settings.alert_email_to.strip() or settings.gmail_address.strip()


def send_email(settings, subject: str, body: str) -> None:
    if missing := missing_settings(settings):
        raise EmailError(f"Email is not set up. Add {' and '.join(missing)} to .env.")
    message = EmailMessage()
    message["Subject"] = subject
    message["From"] = settings.gmail_address.strip()
    message["To"] = recipient(settings)
    message.set_content(body)
    try:
        with smtplib.SMTP_SSL(
            "smtp.gmail.com", 465, timeout=30, context=ssl.create_default_context()
        ) as server:
            # Google shows app passwords in groups separated by spaces.
            try:
                server.login(message["From"], "".join(settings.gmail_app_password.split()))
            except smtplib.SMTPServerDisconnected as exc:
                # Gmail can hang up on a wrong password instead of answering.
                raise smtplib.SMTPAuthenticationError(535, b"disconnected at sign-in") from exc
            server.send_message(message)
    except smtplib.SMTPAuthenticationError as exc:
        raise EmailError(
            "Gmail rejected the sign-in. Check GMAIL_ADDRESS and GMAIL_APP_PASSWORD in .env. "
            "It must be a 16-letter app password, not your normal Google password."
        ) from exc
    except smtplib.SMTPRecipientsRefused as exc:
        raise EmailError("Gmail refused the recipient. Check ALERT_EMAIL_TO in .env.") from exc
    except (OSError, smtplib.SMTPException) as exc:
        raise EmailError(
            f"Gmail could not be reached or refused the email ({type(exc).__name__})."
        ) from exc


def send_test_email(settings) -> None:
    send_email(
        settings,
        "FinSight test email",
        "Email alerts can reach you. Nothing was checked, and this is not an alert.\n",
    )
