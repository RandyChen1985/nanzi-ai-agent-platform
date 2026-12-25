"""send_email 的 cc 抄送参数。

抄送人必须真的收到信：只在报文里加 Cc 头还不够，SMTP 信封收件人也要带上
cc，否则服务器只会投递给 To 里的地址。
"""
from email import message_from_string

import pytest

from app.services.email_delivery_service import EmailDeliveryService, SmtpSettings

pytestmark = pytest.mark.no_infrastructure


def _settings() -> SmtpSettings:
    return SmtpSettings(
        host="smtp.example.com",
        port=25,
        user="",
        password="",
        security="none",
        from_address="sender@example.com",
        sender_name="AI 智能体平台",
    )


def test_build_message_sets_cc_header_when_cc_is_provided():
    message = EmailDeliveryService.build_message(
        settings=_settings(),
        to=["to@example.com"],
        cc=["cc1@example.com", "cc2@example.com"],
        subject="s",
        body="b",
    )
    assert message["Cc"] == "cc1@example.com, cc2@example.com"


def test_build_message_has_no_cc_header_without_cc():
    message = EmailDeliveryService.build_message(
        settings=_settings(),
        to=["to@example.com"],
        subject="s",
        body="b",
    )
    assert message["Cc"] is None


_OMITTED = object()


def _send_with_cc(monkeypatch, *, to, cc=_OMITTED):
    captured = {}

    class _FakeSMTP:
        def __init__(self, host, port, timeout=None):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def ehlo(self):
            pass

        def sendmail(self, sender, recipients, raw):
            captured["sender"] = sender
            captured["recipients"] = recipients
            captured["raw"] = raw

    monkeypatch.setattr("smtplib.SMTP", _FakeSMTP)
    kwargs = {} if cc is _OMITTED else {"cc": cc}
    ok, detail = EmailDeliveryService.send_mail(_settings(), to, "s", "b", **kwargs)
    return ok, detail, captured


def test_send_mail_without_cc_leaves_existing_envelope_untouched(monkeypatch):
    """不传 cc 时必须完全走旧路径：SMTP 收件人就是原 to，不出现 Cc 头。"""
    to = ["to@example.com", "to@example.com"]
    ok, detail, captured = _send_with_cc(monkeypatch, to=to)
    assert ok is True, detail
    # 重复列表项同样要按地址去重（信封和 To 头都不能重复投递）。
    assert captured["recipients"] == ["to@example.com"]
    assert message_from_string(captured["raw"])["To"] == "to@example.com"
    assert message_from_string(captured["raw"])["Cc"] is None


def test_send_mail_delivers_cc_addresses_in_smtp_envelope(monkeypatch):
    ok, detail, captured = _send_with_cc(
        monkeypatch, to=["to@example.com"], cc=["cc@example.com"]
    )
    assert ok is True, detail
    assert captured["recipients"] == ["to@example.com", "cc@example.com"]
    message = message_from_string(captured["raw"])
    assert message["To"] == "to@example.com"
    assert message["Cc"] == "cc@example.com"


def test_send_mail_dedupes_cc_from_to_and_cc(monkeypatch):
    ok, detail, captured = _send_with_cc(
        monkeypatch,
        to=["to@example.com"],
        cc=["to@example.com", "cc@example.com", "cc@example.com"],
    )
    assert ok is True, detail
    assert captured["recipients"] == ["to@example.com", "cc@example.com"]
    assert message_from_string(captured["raw"])["Cc"] == "cc@example.com"
