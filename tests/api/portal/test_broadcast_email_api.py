"""管理员群发接口（/api/portal/broadcast/*）的接口级契约。

为什么单独一个文件：`tests/services/test_portal_email_broadcast_service.py` 覆盖的是
「分拣 / 闸门 / 投递 / 状态机」这些**服务内部**行为，它看不见 HTTP 这一层最容易出错的
三件事：

1. **错误码映射**：人数漂移与并发占用都是 409、服务未就绪与全都没邮箱都是 400、
   记录不存在是 404、缺 `confirm_*` 是 422、结构未升级是 503 —— 前端按这些码分支，
   改错一个就会出现「明明该提示重新预览，页面却报了个红叉」。
2. **后台任务接线**：`/email/send` 必须把**这次解析出的名单**随任务传下去，
   而不是让任务自己再解析一遍（否则会出现「确认 51 封、实际发 52 封」）。
3. **试发不接受收件人字段**：请求体里根本没有该字段，收件人由服务端固定为操作者本人。

数据库与权限全部用依赖覆盖 / 服务打桩，不碰真实库与真实 SMTP（`no_infrastructure`）。
"""

from __future__ import annotations

import pytest
from httpx import ASGITransport, AsyncClient

pytestmark = pytest.mark.no_infrastructure

from app.api.portal.endpoints import broadcast as broadcast_module  # noqa: E402
from app.core.dependencies import require_admin, require_api_key  # noqa: E402
from app.core.orm import get_db_session  # noqa: E402
from app.main import app  # noqa: E402
from app.schemas.portal_broadcast import BroadcastAudience  # noqa: E402
from app.services import portal_email_broadcast_service as email_service  # noqa: E402
from app.services import portal_broadcast_service as portal_service  # noqa: E402

BASE = "/api/portal/broadcast"
ADMIN = {"user_id": 1, "user_name": "admin", "real_name": "管理员", "role": "admin"}


class _DummyDb:
    """接口层只把 session 透传给服务；服务已被打桩，所以这里不需要真会话。"""

    async def commit(self):  # pragma: no cover - 仅在漏打桩时才会被调用
        return None


@pytest.fixture
async def client():
    async def _fake_user():
        return dict(ADMIN)

    async def _fake_db():
        yield _DummyDb()

    app.dependency_overrides[require_api_key] = _fake_user
    app.dependency_overrides[require_admin] = _fake_user
    app.dependency_overrides[get_db_session] = _fake_db
    try:
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://testserver"
        ) as ac:
            yield ac
    finally:
        for dep in (require_api_key, require_admin, get_db_session):
            app.dependency_overrides.pop(dep, None)


def _audience_payload(**kwargs) -> dict:
    return BroadcastAudience(**kwargs).model_dump()


# --------------------------------------------------------------------------- #
# 邮件群发：预览 / 就绪
# --------------------------------------------------------------------------- #


@pytest.mark.asyncio
async def test_email_preview_returns_three_counts(client, monkeypatch):
    async def _preview(db, audience, limit=20):
        return {"total": 10, "mailable": 7, "skipped": 3, "sample": []}

    monkeypatch.setattr(
        email_service.PortalEmailBroadcastService, "preview", staticmethod(_preview)
    )

    resp = await client.post(
        f"{BASE}/email/preview",
        json={"audience": _audience_payload(user_ids=[1, 2]), "limit": 10},
    )
    assert resp.status_code == 200
    data = resp.json()["data"]
    # 三个数必须一起出现：只给「命中 10」会让管理员以为 10 封都发出去了
    assert (data["total"], data["mailable"], data["skipped"]) == (10, 7, 3)


@pytest.mark.asyncio
async def test_preview_rejects_empty_audience(client):
    resp = await client.post(f"{BASE}/email/preview", json={"audience": {}})
    assert resp.status_code == 400
    assert "收件人范围" in resp.json()["detail"]


@pytest.mark.asyncio
async def test_email_ready_passes_service_state_through(client, monkeypatch):
    async def _ready():
        return {
            "ready": False,
            "message": "平台邮件服务未启用",
            "host": "",
            "port": None,
            "security": "",
            "from_address": "",
            "sender_name": "",
        }

    monkeypatch.setattr(
        email_service.PortalEmailBroadcastService, "readiness", staticmethod(_ready)
    )

    resp = await client.get(f"{BASE}/email/ready")
    assert resp.status_code == 200
    assert resp.json()["data"]["ready"] is False
    assert "未启用" in resp.json()["data"]["message"]


# --------------------------------------------------------------------------- #
# 邮件群发：发送（含后台任务接线与错误码映射）
# --------------------------------------------------------------------------- #


@pytest.mark.asyncio
async def test_email_send_queues_and_hands_targets_to_background_task(client, monkeypatch):
    """名单随任务传入：任务不再重新解析，避免「确认 51 封、实际发 52 封」。"""
    dispatched: dict = {}

    async def _send(db, **kwargs):
        return {
            "record_id": 42,
            "total": 3,
            "mailable": [
                {"user_id": 1, "user_name": "a", "real_name": None, "email": "a@x.com"},
                {"user_id": 2, "user_name": "b", "real_name": None, "email": "b@x.com"},
            ],
            "skipped_count": 1,
        }

    async def _dispatch(**kwargs):
        dispatched.update(kwargs)

    monkeypatch.setattr(
        email_service.PortalEmailBroadcastService, "send", staticmethod(_send)
    )
    monkeypatch.setattr(
        email_service.PortalEmailBroadcastService, "dispatch", staticmethod(_dispatch)
    )

    resp = await client.post(
        f"{BASE}/email/send",
        json={
            "audience": _audience_payload(user_ids=[1, 2, 3]),
            "subject": "维护通知",
            "content": "正文",
            "confirm_mailable": 2,
            "confirm_total": 3,
        },
    )

    assert resp.status_code == 200
    data = resp.json()["data"]
    assert (data["record_id"], data["total"], data["mailable"], data["skipped"]) == (42, 3, 2, 1)
    # ASGITransport 会等 background task 跑完，所以这里能直接断言接线
    assert dispatched["record_id"] == 42
    assert [item["user_id"] for item in dispatched["targets"]] == [1, 2]
    assert dispatched["subject"] == "维护通知"
    assert dispatched["content"] == "正文"


@pytest.mark.asyncio
async def test_email_send_requires_both_confirm_counts(client):
    """两道闸门必填：漏传等于关掉防误发保护（脚本/curl 最容易犯）。

    注意平台把 RequestValidationError 统一转成 **400**（见 main.py 的
    validation_exception_handler），不是 FastAPI 默认的 422 —— 前端按码分支，
    这里按真实契约断言。
    """
    resp = await client.post(
        f"{BASE}/email/send",
        json={
            "audience": _audience_payload(user_ids=[1]),
            "subject": "维护通知",
            "content": "正文",
        },
    )
    assert resp.status_code == 400
    body = resp.json()
    assert body["message"] == "参数校验失败"
    # 报错必须点出是哪两个字段缺了，而不是一句泛泛的「参数错误」
    assert "confirm_mailable" in body["detail"]
    assert "confirm_total" in body["detail"]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("exc_factory", "expected_status", "fragment"),
    [
        (
            lambda: email_service.EmailAudienceChanged("命中人数已变化：预览时 3 人，当前 4 人"),
            409,
            "命中人数已变化",
        ),
        (lambda: email_service.EmailBroadcastBusy("已有邮件群发任务在执行"), 409, "已有邮件群发任务"),
        (lambda: email_service.EmailBroadcastNotReady("邮件服务未就绪"), 400, "未就绪"),
        (lambda: email_service.EmailBroadcastNothingToSend("命中的人都没填邮箱"), 400, "没填邮箱"),
    ],
)
async def test_email_send_maps_service_errors_to_http_codes(
    client, monkeypatch, exc_factory, expected_status, fragment
):
    async def _send(db, **kwargs):
        raise exc_factory()

    monkeypatch.setattr(
        email_service.PortalEmailBroadcastService, "send", staticmethod(_send)
    )

    resp = await client.post(
        f"{BASE}/email/send",
        json={
            "audience": _audience_payload(user_ids=[1]),
            "subject": "维护通知",
            "content": "正文",
            "confirm_mailable": 1,
            "confirm_total": 1,
        },
    )
    assert resp.status_code == expected_status
    assert fragment in resp.json()["detail"]


@pytest.mark.asyncio
async def test_schema_missing_column_becomes_actionable_503(client, monkeypatch):
    """迁移没执行时不能只回一句「发送失败」，要告诉运维去跑哪个文件。"""
    from sqlalchemy.exc import OperationalError

    missing_column = OperationalError(
        "SELECT * FROM portal_broadcast_records",
        {},
        Exception("(1054, \"Unknown column 'channel' in 'field list'\")"),
    )

    async def _send(db, **kwargs):
        raise missing_column

    monkeypatch.setattr(
        email_service.PortalEmailBroadcastService, "send", staticmethod(_send)
    )

    resp = await client.post(
        f"{BASE}/email/send",
        json={
            "audience": _audience_payload(user_ids=[1]),
            "subject": "维护通知",
            "content": "正文",
            "confirm_mailable": 1,
            "confirm_total": 1,
        },
    )
    assert resp.status_code == 503
    detail = resp.json()["detail"]
    assert "迁移" in detail
    assert "V230" in detail and "V128" in detail


# --------------------------------------------------------------------------- #
# 历史 / 进度 / 中止
# --------------------------------------------------------------------------- #


@pytest.mark.asyncio
async def test_records_channel_and_search_are_forwarded(client, monkeypatch):
    captured: dict = {}

    async def _list(db, **kwargs):
        captured.update(kwargs)
        return [], 0

    monkeypatch.setattr(
        portal_service.PortalBroadcastService, "list_records", staticmethod(_list)
    )

    resp = await client.get(f"{BASE}/records", params={"channel": "EMAIL", "search": " 维护 "})
    assert resp.status_code == 200
    # 通道归一化成小写；search 原样交给服务（服务内部再 trim）
    assert captured["channel"] == "email"


@pytest.mark.asyncio
async def test_records_rejects_unknown_channel(client):
    resp = await client.get(f"{BASE}/records", params={"channel": "sms"})
    assert resp.status_code == 400
    assert "portal 或 email" in resp.json()["detail"]


@pytest.mark.asyncio
async def test_progress_and_abort_error_codes(client, monkeypatch):
    async def _missing(db, record_id):
        return None

    monkeypatch.setattr(
        email_service.PortalEmailBroadcastService, "get_progress", staticmethod(_missing)
    )
    resp = await client.get(f"{BASE}/records/9/progress")
    assert resp.status_code == 404

    async def _progress(db, record_id):
        return {"record_id": record_id, "status": "running", "sent": 1, "failed": 0}

    monkeypatch.setattr(
        email_service.PortalEmailBroadcastService, "get_progress", staticmethod(_progress)
    )
    resp = await client.get(f"{BASE}/records/9/progress")
    assert resp.status_code == 200
    assert resp.json()["data"]["status"] == "running"

    async def _not_found(db, record_id):
        return {"found": False, "aborted": False}

    monkeypatch.setattr(
        email_service.PortalEmailBroadcastService, "abort", staticmethod(_not_found)
    )
    resp = await client.post(f"{BASE}/records/9/abort")
    assert resp.status_code == 404

    async def _already_done(db, record_id):
        return {"found": True, "aborted": False, "status": "done"}

    monkeypatch.setattr(
        email_service.PortalEmailBroadcastService, "abort", staticmethod(_already_done)
    )
    resp = await client.post(f"{BASE}/records/9/abort")
    assert resp.status_code == 409
    assert "done" in resp.json()["detail"]

    async def _ok(db, record_id):
        return {"found": True, "aborted": True, "status": "aborted"}

    monkeypatch.setattr(
        email_service.PortalEmailBroadcastService, "abort", staticmethod(_ok)
    )
    resp = await client.post(f"{BASE}/records/9/abort")
    assert resp.status_code == 200
    assert resp.json()["data"]["aborted"] is True


# --------------------------------------------------------------------------- #
# 试发：收件人固定为操作者本人
# --------------------------------------------------------------------------- #


@pytest.mark.asyncio
async def test_test_send_payload_has_no_recipient_field(client, monkeypatch):
    """请求体里没有收件人字段 → 前端给不了「填个地址」的入口。"""
    captured: dict = {}

    async def _send_test(db, **kwargs):
        captured.update(kwargs)
        return {"channel": "email", "sent": True, "target": "me@x.com", "message": ""}

    monkeypatch.setattr(
        email_service.PortalEmailBroadcastService, "send_test", staticmethod(_send_test)
    )

    resp = await client.post(
        f"{BASE}/test/email",
        json={"subject": "试发", "content": "正文", "to": "someone@else.com"},
    )
    assert resp.status_code == 200
    # 多传的 to 被忽略：服务只收到 subject/content/operator
    assert "to" not in captured
    assert set(captured) == {"operator", "subject", "content"}
    assert resp.json()["data"]["sent"] is True


@pytest.mark.asyncio
async def test_test_send_maps_errors(client, monkeypatch):
    async def _missing(db, **kwargs):
        raise email_service.EmailBroadcastTestTargetMissing("你还没有填写邮箱")

    monkeypatch.setattr(
        email_service.PortalEmailBroadcastService, "send_test", staticmethod(_missing)
    )
    resp = await client.post(f"{BASE}/test/email", json={"subject": "试发", "content": "正文"})
    assert resp.status_code == 400
    assert "邮箱" in resp.json()["detail"]

    async def _limited(db, **kwargs):
        raise broadcast_module.TestSendRateLimited(42)

    monkeypatch.setattr(
        portal_service.PortalBroadcastService, "send_test", staticmethod(_limited)
    )
    resp = await client.post(
        f"{BASE}/test/portal", json={"title": "试发", "content": "正文", "level": "info"}
    )
    assert resp.status_code == 429
    assert "42" in resp.json()["detail"]


@pytest.mark.asyncio
async def test_portal_test_send_returns_channel_and_target(client, monkeypatch):
    async def _send_test(db, **kwargs):
        return {"channel": "portal", "sent": True, "target": "你的消息中心", "message": ""}

    monkeypatch.setattr(
        portal_service.PortalBroadcastService, "send_test", staticmethod(_send_test)
    )
    resp = await client.post(
        f"{BASE}/test/portal", json={"title": "试发", "content": "正文", "level": "warning"}
    )
    assert resp.status_code == 200
    body = resp.json()["data"]
    assert (body["channel"], body["sent"], body["target"]) == ("portal", True, "你的消息中心")


# --------------------------------------------------------------------------- #
# 权限：未登录不得触达任何群发端点
# --------------------------------------------------------------------------- #


@pytest.mark.asyncio
async def test_broadcast_endpoints_require_api_key():
    """不覆盖依赖时，未登录调用必须被挡在入口（router 级 require_api_key）。"""
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://testserver"
    ) as ac:
        calls = (
            ("GET", f"{BASE}/email/ready"),
            ("GET", f"{BASE}/records"),
            ("POST", f"{BASE}/email/send"),
            ("POST", f"{BASE}/test/email"),
            ("POST", f"{BASE}/records/1/abort"),
        )
        for method, path in calls:
            if method == "GET":
                resp = await ac.get(path)
            else:
                resp = await ac.post(path, json={})
            assert resp.status_code in (401, 403), f"{method} {path} → {resp.status_code}"
