"""邮件收件人解析与信封构造：数组、去重、控制字符与报文构造阶段错误分类。"""

from email import message_from_string

import pytest

from app.services.notification_service import NotificationService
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


def test_parse_recipients_flattens_nested_arrays_and_dedupes_case_insensitively():
    got = EmailDeliveryService.parse_recipients(
        ["a@x.com", ["b@y.com", "A@X.COM"], ("c@z.com",)]
    )

    assert got == ["a@x.com", "b@y.com", "c@z.com"]


@pytest.mark.parametrize("raw", ["a@x.com\r\nBcc: evil@x.com", ["a@x.com\n", "b@x.com"], "a@x.com\x00b@y.com"])
def test_parse_recipients_rejects_control_characters(raw):
    with pytest.raises(ValueError, match="控制字符"):
        EmailDeliveryService.parse_recipients(raw, strict=True)


def test_parse_recipients_strict_rejects_partial_invalid_fragment():
    with pytest.raises(ValueError, match="无效"):
        EmailDeliveryService.parse_recipients("a@x.com, not-an-email", strict=True)

    # 默认（历史配置读取路径）仍保留容忍无效词条的口径
    assert EmailDeliveryService.parse_recipients("a@x.com, not-an-email") == ["a@x.com"]


def _fake_smtp(monkeypatch):
    captured = {}

    class _FakeSMTP:
        def __init__(self, host, port, timeout=None):
            captured["connected"] = True

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def ehlo(self):
            pass

        def sendmail(self, sender, recipients, raw):
            captured["recipients"] = recipients
            captured["raw"] = raw

    monkeypatch.setattr("smtplib.SMTP", _FakeSMTP)
    return captured


def test_send_mail_accepts_string_cc_filters_blank_and_dedupes_case_insensitive(monkeypatch):
    captured = _fake_smtp(monkeypatch)
    ok, detail = EmailDeliveryService.send_mail(
        _settings(),
        ["To@X.com", "to@x.com"],
        "s",
        "b",
        cc="to@x.com, CC@X.com, cc@x.com,  ",
    )

    assert ok is True, detail
    assert captured["recipients"] == ["To@X.com", "CC@X.com"]
    assert message_from_string(captured["raw"])["To"] == "To@X.com"
    assert message_from_string(captured["raw"])["Cc"] == "CC@X.com"


def test_build_message_dedupes_list_recipients_and_caps_total():
    """build_message 是公开入口；直接传 list 也不能绕过地址去重与人数上限。"""
    from app.services.email_delivery_service import MAX_EMAIL_RECIPIENTS

    message = EmailDeliveryService.build_message(
        settings=_settings(),
        to=["A@x.com", "a@x.com", "b@x.com"],
        cc=["B@x.com", "c@x.com"],
        subject="s",
        body="b",
    )
    assert message["To"] == "A@x.com, b@x.com"
    assert message["Cc"] == "c@x.com"

    with pytest.raises(ValueError, match="上限"):
        EmailDeliveryService.build_message(
            settings=_settings(),
            to=[f"user{i}@x.com" for i in range(MAX_EMAIL_RECIPIENTS + 1)],
            subject="s",
            body="b",
        )


def test_build_message_rejects_header_injection_in_cc():
    with pytest.raises(ValueError, match="控制字符"):
        EmailDeliveryService.build_message(
            settings=_settings(),
            to=["to@x.com"],
            cc=["cc@x.com\r\nBcc: evil@x.com"],
            subject="s",
            body="b",
        )


def test_build_message_rejects_boundary_control_characters_without_serializing():
    """strip 后合法、原文却带边界换行的地址必须在写头之前被拒绝。"""
    with pytest.raises(ValueError, match="控制字符"):
        EmailDeliveryService.build_message(
            settings=_settings(),
            to=["\r\nvictim@example.com"],
            subject="s",
            body="b",
        )


def test_build_message_rejects_control_characters_in_effective_from():
    settings = SmtpSettings(
        host="smtp.example.com",
        port=25,
        user="",
        password="",
        security="none",
        from_address="sender@example.com\r\nBcc: evil@example.com",
        sender_name="AI 智能体平台",
    )
    with pytest.raises(ValueError, match="发件人"):
        EmailDeliveryService.build_message(
            settings=settings,
            to=["to@x.com"],
            subject="s",
            body="b",
        )


def test_send_mail_rejects_cc_control_characters_before_connecting(monkeypatch):
    captured = _fake_smtp(monkeypatch)
    ok, detail = EmailDeliveryService.send_mail(
        _settings(), ["to@x.com"], "s", "b", cc=["cc@x.com\r\nBcc: evil@x.com"]
    )

    assert ok is False
    assert "控制字符" in detail or "无效" in detail
    assert "connected" not in captured


def test_send_mail_serialization_error_is_business_failure_not_transport(monkeypatch):
    captured = _fake_smtp(monkeypatch)

    class _BadMessage:
        def as_string(self):
            raise ValueError("header broken")

    monkeypatch.setattr(
        EmailDeliveryService, "build_message", classmethod(lambda cls, **kwargs: _BadMessage())
    )

    ok, detail = EmailDeliveryService.send_mail(
        _settings(), ["to@x.com"], "s", "b", raise_on_transport_error=True
    )

    assert ok is False
    assert "header broken" in detail
    assert "connected" not in captured


@pytest.mark.asyncio
async def test_email_send_plan_returns_reason_for_legacy_bad_recipient(monkeypatch):
    """历史坏收件人应成为业务 reason，不能让就绪/发送链路抛 ValueError 当传输故障。"""
    from unittest.mock import AsyncMock

    monkeypatch.setattr(
        NotificationService,
        "load_raw_channel_config",
        AsyncMock(
            return_value={
                "is_enabled": True,
                "include_self": False,
                "recipients": "ok@example.com\r\nBcc: evil@example.com",
                "smtp_source": "custom",
            }
        ),
    )
    monkeypatch.setattr(
        EmailDeliveryService,
        "resolve_smtp_settings",
        AsyncMock(return_value=_settings()),
    )
    monkeypatch.setattr(
        EmailDeliveryService, "resolve_self_email", AsyncMock(return_value=None)
    )

    settings, recipients, reason = await NotificationService.resolve_email_send_plan(
        object(), 1
    )

    assert settings is not None
    assert recipients == []
    assert "收件人配置无效" in reason
    assert "控制字符" in reason
