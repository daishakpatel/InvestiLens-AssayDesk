"""SMTP email backend (ADR-0077): timeout, STARTTLS, login, and retry only on transient errors."""

from __future__ import annotations

import smtplib
import time
from email.message import EmailMessage
from typing import Any, ClassVar

import pytest

import app.notifications.sender as sender
from app.config import Settings


class _FakeSmtp:
    """Stands in for `smtplib.SMTP`; `failures` are raised one per connection before sending."""

    failures: ClassVar[list[Exception]] = []
    calls: ClassVar[list[str]] = []
    sent: ClassVar[list[EmailMessage]] = []

    def __init__(self, host: str, port: int, *, timeout: float) -> None:
        self.calls.append(f"connect {host}:{port} timeout={timeout}")

    def __enter__(self) -> _FakeSmtp:
        return self

    def __exit__(self, *exc: Any) -> None:
        return None

    def starttls(self) -> None:
        self.calls.append("starttls")

    def login(self, user: str, password: str) -> None:
        self.calls.append(f"login {user}")

    def send_message(self, msg: EmailMessage) -> None:
        if self.failures:
            raise self.failures.pop(0)
        self.sent.append(msg)


@pytest.fixture
def smtp(monkeypatch: pytest.MonkeyPatch) -> type[_FakeSmtp]:
    _FakeSmtp.failures, _FakeSmtp.calls, _FakeSmtp.sent = [], [], []
    monkeypatch.setattr(smtplib, "SMTP", _FakeSmtp)
    monkeypatch.setattr(time, "sleep", lambda _s: None)
    return _FakeSmtp


def _backend(**overrides: Any) -> sender.SmtpEmailBackend:
    settings = Settings(smtp_host="mail.test", smtp_port=587, smtp_user="u", **overrides)
    return sender.SmtpEmailBackend(settings)


def test_sends_over_starttls_with_login(smtp: type[_FakeSmtp]) -> None:  # AUTH-003
    _backend().send(to="a@example.com", subject="Hi", body="Body")
    assert smtp.calls == ["connect mail.test:587 timeout=10.0", "starttls", "login u"]
    [msg] = smtp.sent
    assert msg["To"] == "a@example.com" and msg["Subject"] == "Hi"


def test_starttls_can_be_turned_off_for_a_local_relay(smtp: type[_FakeSmtp]) -> None:
    _backend(smtp_starttls=False).send(to="a@example.com", subject="Hi", body="Body")
    assert "starttls" not in smtp.calls


def test_retries_a_transient_reply_then_sends(smtp: type[_FakeSmtp]) -> None:
    smtp.failures = [smtplib.SMTPResponseException(421, b"busy"), ConnectionResetError()]
    _backend().send(to="a@example.com", subject="Hi", body="Body")
    assert len(smtp.sent) == 1 and smtp.calls.count("starttls") == 3


def test_a_permanent_reply_is_not_retried(smtp: type[_FakeSmtp]) -> None:
    smtp.failures = [smtplib.SMTPResponseException(550, b"no such user")]
    with pytest.raises(smtplib.SMTPResponseException):
        _backend().send(to="a@example.com", subject="Hi", body="Body")
    assert smtp.calls.count("starttls") == 1


def test_gives_up_after_three_transient_failures(smtp: type[_FakeSmtp]) -> None:
    smtp.failures = [TimeoutError(), TimeoutError(), TimeoutError()]
    with pytest.raises(TimeoutError):
        _backend().send(to="a@example.com", subject="Hi", body="Body")
    assert smtp.sent == []
