"""Email alerts; a fake mail server stands in for Gmail, so nothing is ever sent."""

import smtplib
from datetime import UTC, date, datetime, timedelta

import pytest
from streamlit.testing.v1 import AppTest

from finsight.config import Settings
from finsight.data.http import DataUnavailable
from finsight.data.service import FinanceService
from finsight.mailer import EmailError, send_email
from finsight.memory.manager import MemoryManager
from finsight.models.digest import CompanyState, DigestEvent
from finsight.models.thesis import Condition, Thesis
from finsight.workflows import alerts
from finsight.workflows.alerts import run_alerts

TODAY = date(2026, 3, 2)
PASSWORD = "abcd efgh ijkl mnop"


class FakeGmail:
    sent = []
    logins = []
    error = None

    def __init__(self, *args, **kwargs):
        if isinstance(self.error, OSError) and not isinstance(self.error, smtplib.SMTPException):
            raise self.error

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def login(self, user, password):
        self.logins.append((user, password))
        if self.error:
            raise self.error

    def send_message(self, message):
        self.sent.append(message)


@pytest.fixture(autouse=True)
def gmail(monkeypatch):
    class Server(FakeGmail):
        sent, logins, error = [], [], None

    monkeypatch.setattr(smtplib, "SMTP_SSL", Server)
    return Server


def make_settings(path, **values):
    options = {
        "FINSIGHT_DATA_DIR": path,
        "FINSIGHT_MODE": "live",
        "gmail_address": "sender@example.com",
        "gmail_app_password": PASSWORD,
        "alert_email_to": "me@example.com",
        **values,
    }
    return Settings(_env_file=None, **options).prepare()


class OfflineService(FinanceService):
    """Synthetic data in place of the live providers."""

    margin = None
    failing = False

    def __init__(self, path):
        super().__init__(Settings(FINSIGHT_DATA_DIR=path, FINSIGHT_MODE="demo", _env_file=None))

    def financials(self, ticker, years=5):
        if self.failing:
            raise DataUnavailable("SEC is down")
        data = super().financials(ticker, years)
        if self.margin is not None:
            latest = data.periods[-1].values
            latest["operating_income"] = latest["revenue"] * self.margin
        return data


@pytest.fixture
def setup(tmp_path):
    settings = make_settings(tmp_path)
    memory = MemoryManager(tmp_path)
    thesis = Thesis(
        ticker="MSFT",
        demo=False,
        reason="my private reason",
        risks="my private risk",
        conditions=[
            Condition(metric="operating_margin", threshold=0.2),
            Condition(text="my private written condition", manual_status="broken"),
        ],
    )
    memory.apply_approved("a", {"kind": "save_thesis", "thesis": thesis.model_dump(mode="json")})
    return settings, memory, OfflineService(tmp_path)


def event(name, urgent=False, age=0):
    return DigestEvent(
        id=name,
        ticker="KO",
        demo=False,
        kind="rating",
        detail=f"detail {name}",
        urgent=urgent,
        created_at=datetime.now(UTC) - timedelta(days=age),
    )


def add(memory, *events):
    memory.save_check(CompanyState(ticker="KO", demo=False), list(events))


def text(message):
    return message.get_content()


def test_first_summary_then_quiet_days_then_alert_once(setup, gmail):
    settings, memory, service = setup
    assert run_alerts(settings, service, TODAY) == "Weekly summary sent."
    assert "nothing new" in gmail.sent[0]["Subject"]
    assert "follows MSFT" in text(gmail.sent[0])
    assert run_alerts(settings, service, TODAY + timedelta(days=1)) == "No email was needed."

    service.margin = 0.1
    run_alerts(settings, service, TODAY + timedelta(days=2))
    assert len(gmail.sent) == 2
    assert "important change" in gmail.sent[1]["Subject"] and "MSFT" in gmail.sent[1]["Subject"]
    assert "Condition broken: Operating margin at least 20.0%" in text(gmail.sent[1])
    assert "rating changed" not in text(gmail.sent[1])
    run_alerts(settings, service, TODAY + timedelta(days=3))
    assert len(gmail.sent) == 2

    # The weekly summary repeats the alert and adds the less important changes.
    run_alerts(settings, service, TODAY + timedelta(days=7))
    assert "Condition broken" in text(gmail.sent[2]) and "rating changed" in text(gmail.sent[2])
    run_alerts(settings, service, TODAY + timedelta(days=14))
    assert "nothing new" in gmail.sent[3]["Subject"]
    assert all("private" not in text(m) for m in gmail.sent)


def test_failed_email_is_retried(setup, gmail):
    settings, memory, service = setup
    run_alerts(settings, service, TODAY)
    add(memory, event("big", urgent=True))
    gmail.error = TimeoutError()
    with pytest.raises(EmailError, match="could not be reached"):
        run_alerts(settings, service, TODAY + timedelta(days=1))
    assert "will be retried" in memory.alert_value("last_result")
    gmail.error = None
    assert "Alert sent" in run_alerts(settings, service, TODAY + timedelta(days=2))
    assert "detail big" in text(gmail.sent[-1])


def test_alert_on_summary_day_is_one_email(setup, gmail):
    settings, memory, service = setup
    run_alerts(settings, service, TODAY)
    add(memory, event("big", urgent=True), event("small"))
    run_alerts(settings, service, TODAY + timedelta(days=7))
    assert len(gmail.sent) == 2
    assert gmail.sent[1]["Subject"] == "FinSight weekly summary: 1 important change (KO)"
    assert "! " in text(gmail.sent[1]) and "detail small" in text(gmail.sent[1])
    run_alerts(settings, service, TODAY + timedelta(days=8))
    assert len(gmail.sent) == 2


def test_old_history_and_demo_events_are_not_emailed(setup, gmail):
    settings, memory, service = setup
    add(memory, event("ancient", urgent=True, age=30), event("recent", age=2))
    demo = event("synthetic", urgent=True).model_copy(update={"demo": True})
    memory.save_check(CompanyState(ticker="KO", demo=True), [demo])
    run_alerts(settings, service, TODAY)
    body = text(gmail.sent[0])
    assert "detail recent" in body
    assert "ancient" not in body and "synthetic" not in body


def test_repeated_failures_and_a_crashed_check_are_reported(setup, gmail, monkeypatch):
    settings, memory, service = setup
    service.failing = True
    run_alerts(settings, service, TODAY)
    assert "nothing new" in gmail.sent[0]["Subject"]
    run_alerts(settings, service, TODAY + timedelta(days=7))
    assert "Couldn't check Financials: SEC is down (2 checks in a row" in text(gmail.sent[1])

    def crash(*args, **kwargs):
        raise RuntimeError("disk full")

    monkeypatch.setattr(alerts, "run_digest", crash)
    add(memory, event("big", urgent=True))
    result = run_alerts(settings, service, TODAY + timedelta(days=8))
    assert "Alert sent" in result and "disk full" in result


def test_needs_live_mode_and_credentials(tmp_path):
    with pytest.raises(ValueError, match="live mode"):
        run_alerts(make_settings(tmp_path, FINSIGHT_MODE="demo"))
    with pytest.raises(EmailError, match="GMAIL_APP_PASSWORD"):
        run_alerts(make_settings(tmp_path, gmail_app_password=" "))


def test_message_addresses_and_password_handling(tmp_path, gmail):
    settings = make_settings(tmp_path)
    send_email(settings, "Hello", "Body")
    assert gmail.logins == [("sender@example.com", "abcdefghijklmnop")]
    assert (gmail.sent[0]["From"], gmail.sent[0]["To"]) == ("sender@example.com", "me@example.com")
    send_email(make_settings(tmp_path, alert_email_to=""), "Hello", "Body")
    assert gmail.sent[1]["To"] == "sender@example.com"
    assert PASSWORD not in repr(settings)
    for error in (
        smtplib.SMTPAuthenticationError(535, b"bad credentials"),
        smtplib.SMTPServerDisconnected("Connection unexpectedly closed"),
    ):
        gmail.error = error
        with pytest.raises(EmailError, match="rejected the sign-in") as caught:
            send_email(settings, "Hello", "Body")
        assert "abcd" not in str(caught.value)


def test_dashboard_test_button(tmp_path, monkeypatch, gmail):
    monkeypatch.setenv("FINSIGHT_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("FINSIGHT_MODE", "demo")
    monkeypatch.setenv("GMAIL_ADDRESS", "")
    monkeypatch.setenv("GMAIL_APP_PASSWORD", "")
    monkeypatch.setenv("ALERT_EMAIL_TO", "me@example.com")
    app = AppTest.from_file("../app.py", default_timeout=60).run()
    assert not app.exception
    assert not any(b.label == "Send test email" for b in app.button)
    monkeypatch.setenv("GMAIL_ADDRESS", "sender@example.com")
    monkeypatch.setenv("GMAIL_APP_PASSWORD", PASSWORD)
    app.run()
    next(b for b in app.button if b.label == "Send test email").click().run()
    assert not app.exception
    assert [m["To"] for m in gmail.sent] == ["me@example.com"]
    assert any("Check your inbox" in s.value for s in app.success)
