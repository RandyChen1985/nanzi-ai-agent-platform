"""管理员邮件群发的解析与投递契约。

这些用例刻意不碰真实数据库与真实 SMTP：真发一次会往几十上百个邮箱投递，既污染
收件箱又无法回收。用假 session / 假发送函数固定住五件事：

1. **没填邮箱的人被跳过，不计为失败**，且 ``total == mailable + skipped``；
2. 命中的人全都没邮箱时直接拒绝，并提示改用站内信；
3. 两道人数闸门（命中数、可发封数）任一漂移都必须拒绝发送；
4. 投递的终态要落到记录上：成功/失败计数、失败样本、中止与整体失败；
5. 配置脏值不能把群发搞挂（回落默认节奏）。
"""

from unittest.mock import AsyncMock

import pytest

pytestmark = pytest.mark.no_infrastructure


class _FakeScalars:
    def __init__(self, rows):
        self._rows = rows

    def all(self):
        return list(self._rows)


class _FakeResult:
    def __init__(self, rows, rowcount=None):
        self._rows = list(rows)
        #: 条件 UPDATE 的受影响行数；None 表示「driver 不回报」这条分支
        self._rowcount = rowcount

    def all(self):
        return list(self._rows)

    def first(self):
        return self._rows[0] if self._rows else None

    def scalars(self):
        return _FakeScalars(self._rows)

    def scalar(self):
        return self._rows[0] if self._rows else None

    def scalar_one_or_none(self):
        return self._rows[0] if self._rows else None

    @property
    def rowcount(self):
        return self._rowcount


class _FakeSession:
    """按调用顺序返回预设结果，并记录执行过的语句。"""

    def __init__(self, results):
        self._results = list(results)
        self.statements = []
        self.parameters = []
        self.added = []
        self.committed = False
        self.rolled_back = False
        self.commit = AsyncMock(side_effect=self._mark_commit)
        self.rollback = AsyncMock(side_effect=self._mark_rollback)

    def _mark_commit(self):
        self.committed = True

    def _mark_rollback(self):
        self.rolled_back = True

    def add(self, obj):
        self.added.append(obj)

    async def refresh(self, obj):
        if getattr(obj, "id", None) is None:
            obj.id = 101

    async def execute(self, statement, *args, **kwargs):
        self.statements.append(statement)
        self.parameters.append(args[0] if args else kwargs.get("parameters"))
        if not self._results:
            return _FakeResult([])
        return self._results.pop(0)


def _audience(**kwargs):
    from app.schemas.portal_broadcast import BroadcastAudience

    return BroadcastAudience(**kwargs)


def _stub_active(monkeypatch, record_id=None):
    """并发护栏查询已改为独立会话（为了绕开 MySQL 快照问题），测试里必须打桩。"""
    from app.services.portal_email_broadcast_service import PortalEmailBroadcastService

    async def _query():
        return record_id

    monkeypatch.setattr(
        PortalEmailBroadcastService, "find_active_record", staticmethod(_query)
    )


def _stub_ready(monkeypatch, ready=True):
    """就绪检查已挪到「抢锁之前」，凡是要走到抢锁那一步的用例都得打桩。"""
    from app.services.portal_email_broadcast_service import PortalEmailBroadcastService

    async def _check():
        return {"ready": ready, "message": "" if ready else "未就绪"}

    monkeypatch.setattr(
        PortalEmailBroadcastService, "readiness", staticmethod(_check)
    )


def _operator():
    return {"user_id": 7, "user_name": "admin", "real_name": "管理员"}


@pytest.fixture()
def fake_recipients(monkeypatch):
    """把范围解析固定成 4 个人：2 个有邮箱、2 个没有。

    这样每条用例都不需要关心部门/角色怎么解析——那部分规则由站内信群发的
    用例覆盖，这里只关心「有邮箱 / 没邮箱」的分拣。
    """

    async def _resolve(db, audience):
        if audience.is_empty():
            return []
        return [
            {"user_id": 1, "user_name": "linjiayi", "real_name": "林嘉怡"},
            {"user_id": 2, "user_name": "zhouziqian", "real_name": "周子谦"},
            {"user_id": 3, "user_name": "wanghaitao", "real_name": "王海涛"},
            {"user_id": 4, "user_name": "chenmin", "real_name": "陈敏"},
        ]

    from app.services.portal_broadcast_service import PortalBroadcastService

    monkeypatch.setattr(
        PortalBroadcastService, "resolve_recipients", staticmethod(_resolve)
    )
    return _resolve


def _email_result():
    """User.email 查询结果：1/3 有邮箱，2/4 没有。"""
    return _FakeResult(
        [
            (1, "lin.jiayi@nanzi-ai.com"),
            (2, None),
            (3, "wang.haitao@nanzi-ai.com"),
            (4, ""),
        ]
    )


# --------------------------------------------------------------------------- #
# 分拣：没邮箱的人被跳过
# --------------------------------------------------------------------------- #


@pytest.mark.asyncio
async def test_resolve_targets_splits_out_users_without_email(fake_recipients):
    from app.services.portal_email_broadcast_service import (
        PortalEmailBroadcastService,
    )

    db = _FakeSession([_email_result()])
    targets = await PortalEmailBroadcastService.resolve_targets(db, _audience(user_ids=[1, 2, 3, 4]))

    assert targets["total"] == 4
    assert [item["user_id"] for item in targets["mailable"]] == [1, 3]
    assert [item["user_id"] for item in targets["skipped"]] == [2, 4]
    # 契约：命中人数恒等于「能发的 + 跳过的」，前端三个数必须自洽
    assert targets["total"] == len(targets["mailable"]) + len(targets["skipped"])


@pytest.mark.asyncio
async def test_preview_marks_has_email_and_keeps_skipped_in_sample(fake_recipients):
    from app.services.portal_email_broadcast_service import (
        PortalEmailBroadcastService,
    )

    db = _FakeSession([_email_result()])
    data = await PortalEmailBroadcastService.preview(
        db, _audience(user_ids=[1, 2, 3, 4]), limit=10
    )

    assert (data["total"], data["mailable"], data["skipped"]) == (4, 2, 2)
    # 抽样里必须能看见「谁没有邮箱」，否则管理员没法解释为什么少了两个人
    flags = {item["user_id"]: item["has_email"] for item in data["sample"]}
    assert flags == {1: True, 2: False, 3: True, 4: False}
    no_email = [item for item in data["sample"] if not item["has_email"]]
    assert all(item["email"] == "" or item["email"] is None for item in no_email)


@pytest.mark.asyncio
async def test_preview_of_empty_audience_is_all_zero(fake_recipients):
    from app.services.portal_email_broadcast_service import (
        PortalEmailBroadcastService,
    )

    db = _FakeSession([])
    data = await PortalEmailBroadcastService.preview(db, _audience(user_ids=[]))
    assert (data["total"], data["mailable"], data["skipped"]) == (0, 0, 0)
    assert data["sample"] == []


def test_preview_sample_always_shows_users_without_email():
    """抽样必须让「没邮箱被跳过」的人露面。

    早先是「两类合并按 ID 升序取前 N」——前 10 个恰好都填了邮箱时，样本里一个红色
    「未填邮箱 · 跳过」都没有，而「谁会收不到」正是本功能最容易被误解的一点。
    """
    from app.services.portal_email_broadcast_service import (
        PortalEmailBroadcastService,
    )

    mailable = [
        {"user_id": i, "user_name": f"u{i}", "real_name": None, "email": f"u{i}@x.com"}
        for i in range(1, 21)
    ]
    skipped = [
        {"user_id": 100 + i, "user_name": f"s{i}", "real_name": None, "email": ""}
        for i in range(3)
    ]
    sample = PortalEmailBroadcastService.build_sample(mailable, skipped, limit=10)

    assert len(sample) == 10
    assert any(not item["has_email"] for item in sample), "样本里必须出现被跳过的人"
    # 顺序仍是按 user_id 升序，便于核对与复现
    assert [item["user_id"] for item in sample] == sorted(item["user_id"] for item in sample)
    # 两类各保底一半名额（5 个），剩下的名额补 mailable → 3 个被跳过的全都在样本里
    assert sum(1 for item in sample if not item["has_email"]) == 3


def test_preview_sample_fills_all_slots_when_one_side_is_short():
    """一类人不够时，名额要给另一类，而不是留空。"""
    from app.services.portal_email_broadcast_service import (
        PortalEmailBroadcastService,
    )

    mailable = [
        {"user_id": i, "user_name": f"u{i}", "real_name": None, "email": f"u{i}@x.com"}
        for i in range(1, 21)
    ]
    skipped = [{"user_id": 99, "user_name": "s", "real_name": None, "email": ""}]
    sample = PortalEmailBroadcastService.build_sample(mailable, skipped, limit=10)
    assert len(sample) == 10
    assert sum(1 for item in sample if not item["has_email"]) == 1


# --------------------------------------------------------------------------- #
# 发送：闸门与拒绝
# --------------------------------------------------------------------------- #


@pytest.mark.asyncio
async def test_send_rejects_when_nobody_has_email(fake_recipients, monkeypatch):
    """全都没邮箱：一封都发不出去，必须拒绝并指路站内信群发。"""
    from app.services.portal_email_broadcast_service import (
        PortalEmailBroadcastService,
        EmailBroadcastNothingToSend,
    )

    db = _FakeSession([_FakeResult([(1, None), (2, None), (3, None), (4, None)])])
    with pytest.raises(EmailBroadcastNothingToSend) as excinfo:
        await PortalEmailBroadcastService.send(
            db,
            operator=_operator(),
            audience=_audience(user_ids=[1, 2, 3, 4]),
            subject="维护通知",
            content="正文",
        )
    assert "站内信群发" in str(excinfo.value)
    assert db.added == []


@pytest.mark.asyncio
async def test_send_rejects_when_mailable_count_drifted(fake_recipients):
    """预览时说 3 封、现在只有 2 封 —— 必须 409 让前端重新预览。"""
    from app.services.portal_email_broadcast_service import (
        PortalEmailBroadcastService,
        EmailAudienceChanged,
    )

    db = _FakeSession([_email_result()])
    with pytest.raises(EmailAudienceChanged) as excinfo:
        await PortalEmailBroadcastService.send(
            db,
            operator=_operator(),
            audience=_audience(user_ids=[1, 2, 3, 4]),
            subject="维护通知",
            content="正文",
            confirm_mailable=3,
            confirm_total=4,
        )
    assert "可发信封数已变化" in str(excinfo.value)
    assert db.added == []


@pytest.mark.asyncio
async def test_send_rejects_when_total_drifted(fake_recipients):
    """总数漂移但「可发封数」没变，也必须拒绝。

    这是最容易漏的分支：有人被停用、同时另一个人补了邮箱，两个数一个变一个不变。
    """
    from app.services.portal_email_broadcast_service import (
        PortalEmailBroadcastService,
        EmailAudienceChanged,
    )

    db = _FakeSession([_email_result()])
    with pytest.raises(EmailAudienceChanged) as excinfo:
        await PortalEmailBroadcastService.send(
            db,
            operator=_operator(),
            audience=_audience(user_ids=[1, 2, 3, 4]),
            subject="维护通知",
            content="正文",
            confirm_mailable=2,
            confirm_total=5,
        )
    assert "命中人数已变化" in str(excinfo.value)


def test_send_request_requires_both_confirm_counts():
    """两个确认人数是**必填**：漏传等于关掉防误发保护，脚本/curl 最容易犯。

    服务层的 confirm_* 仍是 Optional（站内信群发复用同一套闸门语义），
    但 HTTP 入口的 schema 不允许省略——要发就必须先预览过。
    """
    from pydantic import ValidationError

    from app.schemas.portal_broadcast import EmailBroadcastSendRequest

    payload = {"audience": {"user_ids": [1]}, "subject": "主题", "content": "正文"}
    with pytest.raises(ValidationError):
        EmailBroadcastSendRequest(**payload)

    with pytest.raises(ValidationError):
        EmailBroadcastSendRequest(**payload, confirm_mailable=3)  # 少一个

    ok = EmailBroadcastSendRequest(**payload, confirm_mailable=3, confirm_total=4)
    assert (ok.confirm_mailable, ok.confirm_total) == (3, 4)


@pytest.mark.asyncio
async def test_send_rejects_when_another_task_is_running(fake_recipients, monkeypatch):
    """同一时刻只允许一个邮件群发：SMTP 出口与速率限制是全局资源。"""
    from app.services.portal_email_broadcast_service import (
        PortalEmailBroadcastService,
        EmailBroadcastBusy,
    )

    _stub_active(monkeypatch, record_id=88)
    _stub_ready(monkeypatch)
    db = _FakeSession([_email_result()])
    with pytest.raises(EmailBroadcastBusy) as excinfo:
        await PortalEmailBroadcastService.send(
            db,
            operator=_operator(),
            audience=_audience(user_ids=[1, 2, 3, 4]),
            subject="维护通知",
            content="正文",
        )
    assert "88" in str(excinfo.value)


@pytest.mark.asyncio
async def test_send_rejects_when_smtp_not_ready(fake_recipients, monkeypatch):
    from app.services.portal_email_broadcast_service import (
        PortalEmailBroadcastService,
        EmailBroadcastNotReady,
    )

    async def _not_ready():
        return {"ready": False, "message": "平台邮件服务未启用：请到「参数配置 → 邮件服务」打开总开关并保存"}

    monkeypatch.setattr(
        PortalEmailBroadcastService, "readiness", staticmethod(_not_ready)
    )
    _stub_active(monkeypatch)
    db = _FakeSession([_email_result()])
    with pytest.raises(EmailBroadcastNotReady) as excinfo:
        await PortalEmailBroadcastService.send(
            db,
            operator=_operator(),
            audience=_audience(user_ids=[1, 2, 3, 4]),
            subject="维护通知",
            content="正文",
        )
    assert "邮件服务未启用" in str(excinfo.value)


@pytest.mark.asyncio
async def test_send_creates_queued_record_with_three_counts(fake_recipients, monkeypatch):
    """记录落库时三个数就要齐：命中 4 / 可发 2 / 跳过 2，状态 queued。"""
    from app.models.portal_broadcast import (
        CHANNEL_EMAIL,
        STATUS_QUEUED,
    )
    from app.services.portal_email_broadcast_service import (
        PortalEmailBroadcastService,
    )

    async def _ready():
        return {"ready": True, "message": ""}

    monkeypatch.setattr(PortalEmailBroadcastService, "readiness", staticmethod(_ready))
    _stub_active(monkeypatch)

    db = _FakeSession([_email_result()])
    result = await PortalEmailBroadcastService.send(
        db,
        operator=_operator(),
        audience=_audience(user_ids=[1, 2, 3, 4]),
        subject="维护通知",
        content="正文",
    )

    assert db.committed is True
    record = db.added[0]
    assert record.channel == CHANNEL_EMAIL
    assert record.status == STATUS_QUEUED
    assert (record.recipient_count, record.mailable_count, record.skipped_count) == (4, 2, 2)
    assert record.title == "维护通知"
    assert result["record_id"] == int(record.id)
    assert [item["email"] for item in result["mailable"]] == [
        "lin.jiayi@nanzi-ai.com",
        "wang.haitao@nanzi-ai.com",
    ]
    assert result["skipped_count"] == 2


# --------------------------------------------------------------------------- #
# 节奏配置
# --------------------------------------------------------------------------- #


@pytest.mark.asyncio
async def test_send_pacing_falls_back_on_dirty_config(monkeypatch):
    """脏配置不能把群发搞挂：坏值一律回落 300ms / 2 次。"""
    from app.services.portal_email_broadcast_service import (
        DEFAULT_INTERVAL_MS,
        DEFAULT_MAX_RETRIES,
        PortalEmailBroadcastService,
    )

    async def _bad_get(key, default=None):
        return {"email_broadcast_interval_ms": "abc", "email_broadcast_max_retries": "-3"}[key]

    from app.services.config_service import ConfigService

    monkeypatch.setattr(ConfigService, "get", staticmethod(_bad_get))
    interval, retries = await PortalEmailBroadcastService._send_pacing()
    # 非整数回落默认；越界（-3）收到边界 0 —— 两者都保证群发不会因为脏配置报错
    assert interval == DEFAULT_INTERVAL_MS
    assert retries == 0
    assert DEFAULT_MAX_RETRIES == 2


@pytest.mark.asyncio
async def test_send_pacing_reads_valid_config(monkeypatch):
    from app.services.config_service import ConfigService
    from app.services.portal_email_broadcast_service import (
        PortalEmailBroadcastService,
    )

    async def _get(key, default=None):
        return {"email_broadcast_interval_ms": "1000", "email_broadcast_max_retries": "1"}[key]

    monkeypatch.setattr(ConfigService, "get", staticmethod(_get))
    assert await PortalEmailBroadcastService._send_pacing() == (1000, 1)


# --------------------------------------------------------------------------- #
# 投递：单封重试与终态
# --------------------------------------------------------------------------- #


@pytest.mark.asyncio
async def test_deliver_one_retries_transient_failure(monkeypatch):
    """瞬时失败要重试，第二次成功就算成功。"""
    from app.services import portal_email_broadcast_service as module

    calls = {"n": 0}

    def _send_mail(settings, to, subject, body, **kwargs):
        calls["n"] += 1
        if calls["n"] == 1:
            return False, "timeout: SMTP connect timed out"
        return True, "发送成功"

    monkeypatch.setattr(
        module.EmailDeliveryService, "send_mail", staticmethod(_send_mail)
    )
    monkeypatch.setattr(module, "RETRY_BACKOFF_SECONDS", 0)

    ok, reason = await module.PortalEmailBroadcastService._deliver_one(
        settings=object(), email="a@b.com", subject="s", body="b", max_retries=2
    )
    assert ok is True and reason == ""
    assert calls["n"] == 2


@pytest.mark.asyncio
async def test_deliver_one_does_not_retry_business_failure(monkeypatch):
    """配置类失败重试没有意义：一眼看出是配置问题就不该把同一错误撞三遍。"""
    from app.services import portal_email_broadcast_service as module

    calls = {"n": 0}

    def _send_mail(settings, to, subject, body, **kwargs):
        calls["n"] += 1
        return False, "邮件服务配置不完整（至少需要填写 SMTP 服务器地址）"

    monkeypatch.setattr(
        module.EmailDeliveryService, "send_mail", staticmethod(_send_mail)
    )

    ok, reason = await module.PortalEmailBroadcastService._deliver_one(
        settings=object(), email="a@b.com", subject="s", body="b", max_retries=3
    )
    assert ok is False
    assert "配置不完整" in reason
    assert calls["n"] == 1


@pytest.mark.asyncio
async def test_deliver_one_feeds_body_through_markdown_renderer(monkeypatch):
    """正文必须走 Markdown 渲染（render_markdown=True），否则正文里的排版全是符号。"""
    from app.services import portal_email_broadcast_service as module

    seen = {}

    def _send_mail(settings, to, subject, body, **kwargs):
        seen.update({"to": to, "subject": subject, "body": body, "kwargs": kwargs})
        return True, ""

    monkeypatch.setattr(
        module.EmailDeliveryService, "send_mail", staticmethod(_send_mail)
    )
    await module.PortalEmailBroadcastService._deliver_one(
        settings=object(), email="a@b.com", subject="主题", body="**粗体**", max_retries=0
    )
    assert seen["to"] == ["a@b.com"]
    assert seen["kwargs"].get("render_markdown") is True


@pytest.mark.asyncio
async def test_run_records_sent_failed_and_samples(monkeypatch):
    """三封里两封成功一封失败：终态 done，计数与失败样本都要落库。"""
    from app.models.portal_broadcast import STATUS_DONE
    from app.services import portal_email_broadcast_service as module

    flushes = []

    async def _flush(record_id, **fields):
        flushes.append(fields)

    async def _never_aborted(record_id):
        return False

    async def _deliver(settings, email, subject, body, max_retries):
        if email == "bad@nanzi-ai.com":
            return False, "550 mailbox unavailable"
        return True, ""

    async def _settings():
        return object()

    async def _pacing():
        return (0, 0)

    finished = []

    async def _claimed(record_id):
        return True

    async def _finish(record_id, **kwargs):
        finished.append(kwargs)

    monkeypatch.setattr(module.PortalEmailBroadcastService, "_mark_running", staticmethod(_claimed))
    monkeypatch.setattr(module.PortalEmailBroadcastService, "_finish", staticmethod(_finish))
    monkeypatch.setattr(module.PortalEmailBroadcastService, "_flush_progress", staticmethod(_flush))
    monkeypatch.setattr(module.PortalEmailBroadcastService, "_is_aborted", staticmethod(_never_aborted))
    monkeypatch.setattr(module.PortalEmailBroadcastService, "_deliver_one", staticmethod(_deliver))
    monkeypatch.setattr(module.PortalEmailBroadcastService, "_send_pacing", staticmethod(_pacing))
    monkeypatch.setattr(
        module.EmailDeliveryService, "load_global_smtp_settings", staticmethod(_settings)
    )

    targets = [
        {"user_id": 1, "user_name": "a", "email": "ok1@nanzi-ai.com"},
        {"user_id": 2, "user_name": "b", "email": "bad@nanzi-ai.com"},
        {"user_id": 3, "user_name": "c", "email": "ok2@nanzi-ai.com"},
    ]
    await module.PortalEmailBroadcastService._run(
        record_id=9, targets=targets, subject="主题", body="正文\n\n---\n页脚"
    )

    final = finished[-1]
    assert final["status"] == STATUS_DONE
    assert final["sent_count"] == 2
    assert final["failed_count"] == 1
    assert [item["email"] for item in final["failed_samples"]] == ["bad@nanzi-ai.com"]
    # running 打点已改成条件更新（_mark_running），不再走进度 flush；
    # 这里只确认进度 flush 写的是计数，而不是又去写一次状态
    assert "sent_count" in flushes[0]
    assert "status" not in flushes[0]


@pytest.mark.asyncio
async def test_run_stops_when_aborted(monkeypatch):
    """被中止后不再继续投递，终态是 aborted。"""
    from app.models.portal_broadcast import STATUS_ABORTED
    from app.services import portal_email_broadcast_service as module

    flushes = []
    delivered = []

    async def _flush(record_id, **fields):
        flushes.append(fields)

    async def _aborted(record_id):
        return True

    async def _deliver(settings, email, subject, body, max_retries):
        delivered.append(email)
        return True, ""

    async def _settings():
        return object()

    async def _pacing():
        return (0, 0)

    finished = []

    async def _claimed(record_id):
        return True

    async def _finish(record_id, **kwargs):
        finished.append(kwargs)

    monkeypatch.setattr(module.PortalEmailBroadcastService, "_mark_running", staticmethod(_claimed))
    monkeypatch.setattr(module.PortalEmailBroadcastService, "_finish", staticmethod(_finish))
    monkeypatch.setattr(module.PortalEmailBroadcastService, "_flush_progress", staticmethod(_flush))
    monkeypatch.setattr(module.PortalEmailBroadcastService, "_is_aborted", staticmethod(_aborted))
    monkeypatch.setattr(module.PortalEmailBroadcastService, "_deliver_one", staticmethod(_deliver))
    monkeypatch.setattr(module.PortalEmailBroadcastService, "_send_pacing", staticmethod(_pacing))
    monkeypatch.setattr(
        module.EmailDeliveryService, "load_global_smtp_settings", staticmethod(_settings)
    )

    await module.PortalEmailBroadcastService._run(
        record_id=9,
        targets=[{"user_id": 1, "user_name": "a", "email": "ok@nanzi-ai.com"}],
        subject="主题",
        body="正文",
    )
    assert delivered == []
    assert finished[-1]["status"] == STATUS_ABORTED


@pytest.mark.asyncio
async def test_run_marks_failed_when_smtp_became_unavailable(monkeypatch):
    """任务开跑时 SMTP 已不可用：记录标 failed 而不是永远 running。"""
    from app.models.portal_broadcast import STATUS_FAILED
    from app.services import portal_email_broadcast_service as module

    recorded = {}

    async def _finish(record_id, **kwargs):
        recorded.update(kwargs)

    async def _no_settings():
        return None

    monkeypatch.setattr(module.PortalEmailBroadcastService, "_finish", staticmethod(_finish))
    monkeypatch.setattr(
        module.EmailDeliveryService, "load_global_smtp_settings", staticmethod(_no_settings)
    )

    await module.PortalEmailBroadcastService._run(
        record_id=9,
        targets=[{"user_id": 1, "user_name": "a", "email": "ok@nanzi-ai.com"}],
        subject="主题",
        body="正文",
    )
    assert recorded["status"] == STATUS_FAILED
    assert recorded["error"].startswith("邮件服务未就绪")


@pytest.mark.asyncio
async def test_run_trips_circuit_breaker_on_identical_failures(monkeypatch):
    """连续 N 封「同一个原因」失败 → 熔断停下整批，而不是把剩余几百封也撞一遍。

    单封最坏 6 次尝试 × 10s 超时 + 退避 ≈ 75s，300 封就是六个多小时，期间进度条
    几乎不动、并发护栏一直占着，管理员只能看着它一封一封撞墙。
    """
    from app.models.portal_broadcast import STATUS_FAILED
    from app.services import portal_email_broadcast_service as module

    delivered = []
    finished = {}

    async def _deliver(settings, email, subject, body, max_retries):
        delivered.append(email)
        return False, "ConnectionRefusedError: [Errno 111] Connection refused"

    async def _settings():
        return object()

    async def _pacing():
        return (0, 0)

    async def _claimed(record_id):
        return True

    async def _never_aborted(record_id):
        return False

    async def _flush(record_id, **fields):
        return None

    async def _finish(record_id, **kwargs):
        finished.update(kwargs)

    for name, fn in (
        ("_mark_running", _claimed),
        ("_is_aborted", _never_aborted),
        ("_flush_progress", _flush),
        ("_deliver_one", _deliver),
        ("_finish", _finish),
        ("_send_pacing", _pacing),
    ):
        monkeypatch.setattr(module.PortalEmailBroadcastService, name, staticmethod(fn))
    monkeypatch.setattr(
        module.EmailDeliveryService, "load_global_smtp_settings", staticmethod(_settings)
    )

    targets = [
        {"user_id": i, "user_name": f"u{i}", "email": f"u{i}@nanzi-ai.com"}
        for i in range(1, 26)
    ]
    await module.PortalEmailBroadcastService._run(
        record_id=9, targets=targets, subject="主题", body="正文"
    )

    # 只撞到熔断阈值就停：25 个目标不该全发一遍
    assert len(delivered) == module.CONSECUTIVE_FAILURE_LIMIT
    assert finished["status"] == STATUS_FAILED
    assert (finished["sent_count"], finished["failed_count"]) == (
        0,
        module.CONSECUTIVE_FAILURE_LIMIT,
    )
    # 熔断原因写在样本末尾，管理员不用翻日志就知道「怎么停在这里」
    tail = finished["failed_samples"][-1]
    assert tail["email"] == "" and tail["user_name"] == ""
    assert "同一原因连续 10 封投递失败" in tail["reason"]
    assert "剩余 15 封未发送" in tail["reason"]


@pytest.mark.asyncio
async def test_run_does_not_trip_breaker_on_distinct_reasons(monkeypatch):
    """每封失败原因都不同 = 收件人各自的问题（地址不存在），不该停。"""
    from app.models.portal_broadcast import STATUS_DONE
    from app.services import portal_email_broadcast_service as module

    finished = {}

    async def _deliver(settings, email, subject, body, max_retries):
        return False, f"550 5.1.1 <{email}> user unknown"

    async def _settings():
        return object()

    async def _pacing():
        return (0, 0)

    async def _claimed(record_id):
        return True

    async def _never_aborted(record_id):
        return False

    async def _flush(record_id, **fields):
        return None

    async def _finish(record_id, **kwargs):
        finished.update(kwargs)

    for name, fn in (
        ("_mark_running", _claimed),
        ("_is_aborted", _never_aborted),
        ("_flush_progress", _flush),
        ("_deliver_one", _deliver),
        ("_finish", _finish),
        ("_send_pacing", _pacing),
    ):
        monkeypatch.setattr(module.PortalEmailBroadcastService, name, staticmethod(fn))
    monkeypatch.setattr(
        module.EmailDeliveryService, "load_global_smtp_settings", staticmethod(_settings)
    )

    targets = [
        {"user_id": i, "user_name": f"u{i}", "email": f"u{i}@nanzi-ai.com"}
        for i in range(1, 26)
    ]
    await module.PortalEmailBroadcastService._run(
        record_id=9, targets=targets, subject="主题", body="正文"
    )

    assert finished["status"] == STATUS_DONE
    assert finished["failed_count"] == 25
    assert "熔断" not in finished["failed_samples"][-1]["reason"]


@pytest.mark.asyncio
async def test_dispatch_turns_unexpected_error_into_failed_record(monkeypatch):
    """任何未预期异常都要落成 failed，否则前端会永远转圈。"""
    from app.models.portal_broadcast import STATUS_FAILED
    from app.services import portal_email_broadcast_service as module

    recorded = {}

    async def _boom(**kwargs):
        raise RuntimeError("线程池炸了")

    async def _finish(record_id, *, status, **kwargs):
        recorded.update({"record_id": record_id, "status": status, **kwargs})

    monkeypatch.setattr(module.PortalEmailBroadcastService, "_run", staticmethod(_boom))
    monkeypatch.setattr(module.PortalEmailBroadcastService, "_finish", staticmethod(_finish))

    await module.PortalEmailBroadcastService.dispatch(
        record_id=11, targets=[], subject="主题", content="正文"
    )
    assert recorded["status"] == STATUS_FAILED
    assert "RuntimeError" in recorded["error"]


# --------------------------------------------------------------------------- #
# SMTP 就绪分档
# --------------------------------------------------------------------------- #


def _configs(**overrides):
    base = {
        "email_service_enabled": {"value": "true"},
        "email_smtp_host": {"value": "smtp.exmail.qq.com"},
        "email_smtp_port": {"value": "465"},
        "email_smtp_security": {"value": "ssl"},
        "email_smtp_user": {"value": "no-reply@nanzi-ai.com"},
        "email_smtp_password": {"value": "secret"},
        "email_from_address": {"value": ""},
        "email_sender_name": {"value": "南子平台"},
    }
    for key, value in overrides.items():
        base[key] = {"value": value}
    return base


@pytest.mark.asyncio
async def test_readiness_reports_which_step_is_missing(monkeypatch):
    from app.services.config_service import ConfigService
    from app.services.portal_email_broadcast_service import (
        PortalEmailBroadcastService,
    )

    cases = [
        ({"email_service_enabled": "false"}, "未启用"),
        ({"email_smtp_host": ""}, "SMTP 服务器地址"),
        ({"email_smtp_password": ""}, "要么都填"),
        (
            {"email_smtp_user": "", "email_smtp_password": "", "email_from_address": ""},
            "发件人地址",
        ),
    ]
    for overrides, expected in cases:
        async def _get_all(overrides=overrides):
            return _configs(**overrides)

        monkeypatch.setattr(ConfigService, "get_all_from_db", staticmethod(_get_all))
        result = await PortalEmailBroadcastService.readiness()
        assert result["ready"] is False
        assert expected in result["message"], f"{overrides} 的提示应包含「{expected}」"


@pytest.mark.asyncio
async def test_readiness_ok_when_config_complete(monkeypatch):
    from app.services.config_service import ConfigService
    from app.services.portal_email_broadcast_service import (
        PortalEmailBroadcastService,
    )

    async def _get_all():
        return _configs()

    monkeypatch.setattr(ConfigService, "get_all_from_db", staticmethod(_get_all))
    result = await PortalEmailBroadcastService.readiness()
    assert result["ready"] is True
    assert result["host"] == "smtp.exmail.qq.com"
    assert result["port"] == 465


@pytest.mark.asyncio
async def test_readiness_rejects_unsupported_security(monkeypatch):
    """加密方式写错要在进面板时就拦下。

    放过去的话，send_mail 会在**每一封**上返回「不支持的加密方式」，一次误配置
    变成几百条失败记录才被发现。
    """
    from app.services.config_service import ConfigService
    from app.services.portal_email_broadcast_service import (
        PortalEmailBroadcastService,
    )

    async def _get_all():
        return _configs(email_smtp_security="tls")

    monkeypatch.setattr(ConfigService, "get_all_from_db", staticmethod(_get_all))
    result = await PortalEmailBroadcastService.readiness()
    assert result["ready"] is False
    assert "不受支持" in result["message"]
    assert "tls" in result["message"]


# --------------------------------------------------------------------------- #
# 中止与重启清理
# --------------------------------------------------------------------------- #


@pytest.mark.asyncio
async def test_abort_only_affects_active_email_records():
    from app.models.portal_broadcast import (
        CHANNEL_EMAIL,
        STATUS_ABORTED,
        STATUS_DONE,
        PortalBroadcastRecord,
    )
    from app.services.portal_email_broadcast_service import (
        PortalEmailBroadcastService,
    )

    # 第一次 SELECT 拿到状态，条件 UPDATE 抢到（rowcount=1）
    db = _FakeSession([_FakeResult(["running"]), _FakeResult([], rowcount=1)])
    result = await PortalEmailBroadcastService.abort(db, 5)
    assert result == {"found": True, "aborted": True, "status": STATUS_ABORTED}
    assert db.committed is True
    # 中止必须是**条件** UPDATE：无条件覆盖会把刚跑完的记录从 done 改写成 aborted，
    # 而「已中止」在管理语义上等于「没发完、要重发」
    statement = str(db.statements[1])
    assert "portal_broadcast_records" in statement
    assert "status IN" in statement, "中止必须是带 status 条件的 UPDATE"

    # 记录已结束：条件 UPDATE 影响 0 行 → 回读状态报 409
    db2 = _FakeSession(
        [_FakeResult([STATUS_DONE]), _FakeResult([], rowcount=0), _FakeResult([STATUS_DONE])]
    )
    result2 = await PortalEmailBroadcastService.abort(db2, 6)
    assert result2["aborted"] is False
    assert result2["status"] == STATUS_DONE

    # 记录不存在
    db3 = _FakeSession([_FakeResult([])])
    result3 = await PortalEmailBroadcastService.abort(db3, 7)
    assert result3 == {"found": False, "aborted": False}


@pytest.mark.asyncio
async def test_abort_returns_not_found_for_missing_record():
    from app.services.portal_email_broadcast_service import (
        PortalEmailBroadcastService,
    )

    db = _FakeSession([_FakeResult([])])
    assert await PortalEmailBroadcastService.abort(db, 404) == {
        "found": False,
        "aborted": False,
    }


# --------------------------------------------------------------------------- #
# 真实表结构：mail 记录必须能插进 portal_broadcast_records
# --------------------------------------------------------------------------- #


def test_email_record_is_insertable_into_real_table():
    """用真实表结构（SQLite 内存库）插一条邮件记录。

    假 session 发现不了「列名写错 / 类型不匹配」这类编译期错误，而邮件群发正是
    给这张表加了 9 个新列的那次改动 —— 真插一次才敢说能上线。
    """
    from datetime import datetime

    from sqlalchemy import create_engine, insert, select

    from app.core.orm import Base
    from app.models.portal_broadcast import (
        CHANNEL_EMAIL,
        STATUS_RUNNING,
        PortalBroadcastRecord,
    )

    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine, tables=[PortalBroadcastRecord.__table__])

    with engine.begin() as conn:
        conn.execute(
            insert(PortalBroadcastRecord),
            [
                {
                    "id": 1,
                    "sender_user_id": 9,
                    "sender_user_name": "admin",
                    "sender_real_name": "管理员",
                    "title": "维护通知",
                    "content": "正文",
                    "level": "info",
                    "audience_user_ids": [1, 2, 3],
                    "audience_dept_ids": [],
                    "audience_role_ids": [],
                    "recipient_count": 3,
                    "created_at": datetime(2026, 12, 7, 15, 0),
                    "channel": CHANNEL_EMAIL,
                    "status": STATUS_RUNNING,
                    "mailable_count": 2,
                    "skipped_count": 1,
                    "sent_count": 1,
                    "failed_count": 0,
                    "failed_samples": [{"email": "x@y.com", "reason": "550"}],
                    "started_at": datetime(2026, 12, 7, 15, 0),
                    "finished_at": None,
                }
            ],
        )

    with engine.connect() as conn:
        row = conn.execute(
            select(
                PortalBroadcastRecord.channel,
                PortalBroadcastRecord.status,
                PortalBroadcastRecord.recipient_count,
                PortalBroadcastRecord.mailable_count,
                PortalBroadcastRecord.skipped_count,
                PortalBroadcastRecord.sent_count,
                PortalBroadcastRecord.failed_samples,
            )
        ).first()

    assert row[0] == CHANNEL_EMAIL
    assert row[1] == STATUS_RUNNING
    # 三个数自洽：命中 = 可发 + 跳过
    assert row[2] == row[3] + row[4] == 3
    assert row[5] == 1
    assert row[6][0]["reason"] == "550"


# --------------------------------------------------------------------------- #
# 试发（只发给自己）
# --------------------------------------------------------------------------- #


@pytest.mark.asyncio
async def test_portal_test_send_writes_a_single_row_to_operator(monkeypatch):
    """站内信试发：只写自己一条，带 is_test 来源标记，不进群发历史。"""
    from app.services import broadcast_test_guard
    from app.services.portal_broadcast_service import TEST_METADATA_SOURCE, PortalBroadcastService

    broadcast_test_guard.reset_for_tests()
    db = _FakeSession([])
    result = await PortalBroadcastService.send_test(
        db, operator=_operator(), title="试发标题", content="**正文**", level="warning"
    )

    assert result["sent"] is True
    assert result["channel"] == "portal"
    assert len(db.added) == 0, "试发不该写 portal_broadcast_records"
    rows = db.parameters[0]
    assert len(rows) == 1
    row = rows[0]
    # 只发给操作者本人
    assert row["user_id"] == 7
    assert row["title"] == "试发标题"
    assert row["level"] == "warning"
    assert row["read_at"] is None, "未读：否则铃铛里看不到红点"
    assert row["meta_info"]["source"] == TEST_METADATA_SOURCE
    assert row["meta_info"]["is_test"] is True


@pytest.mark.asyncio
async def test_test_send_is_rate_limited_per_operator(monkeypatch):
    """同一管理员 60 秒内第二次试发要被拦住——试发是真实投递，不能连点。"""
    from app.services import broadcast_test_guard
    from app.services.portal_broadcast_service import PortalBroadcastService

    broadcast_test_guard.reset_for_tests()
    await PortalBroadcastService.send_test(
        _FakeSession([]), operator=_operator(), title="t", content="c"
    )
    with pytest.raises(broadcast_test_guard.TestSendRateLimited) as excinfo:
        await PortalBroadcastService.send_test(
            _FakeSession([]), operator=_operator(), title="t2", content="c2"
        )
    assert excinfo.value.wait_seconds >= 1


@pytest.mark.asyncio
async def test_email_test_send_goes_to_operator_mailbox(monkeypatch):
    from app.services import broadcast_test_guard
    from app.services import portal_email_broadcast_service as module

    broadcast_test_guard.reset_for_tests()
    sent = {}

    async def _self_email(user_id, db):
        assert user_id == 7, "必须按操作者取邮箱，不能用请求体里的地址"
        return "wang.haitao@nanzi-ai.com"

    async def _settings():
        return object()

    def _send_mail(settings, to, subject, body, **kwargs):
        sent.update({"to": to, "subject": subject, "body": body, "kwargs": kwargs})
        return True, "发送成功"

    monkeypatch.setattr(
        module.EmailDeliveryService, "resolve_self_email", staticmethod(_self_email)
    )
    monkeypatch.setattr(
        module.EmailDeliveryService, "load_global_smtp_settings", staticmethod(_settings)
    )
    monkeypatch.setattr(
        module.EmailDeliveryService, "send_mail", staticmethod(_send_mail)
    )

    result = await module.PortalEmailBroadcastService.send_test(
        _FakeSession([]), operator=_operator(), subject="试发主题", content="正文"
    )

    assert result == {
        "channel": "email",
        "sent": True,
        "target": "wang.haitao@nanzi-ai.com",
        "message": "",
    }
    assert sent["to"] == ["wang.haitao@nanzi-ai.com"]
    assert sent["kwargs"].get("render_markdown") is True
    # 页脚与正式群发一致，试发才能验证「收件人最终看到的样子」
    assert "请勿直接回复" in sent["body"]


@pytest.mark.asyncio
async def test_email_test_send_rejects_when_operator_has_no_email(monkeypatch):
    from app.services import broadcast_test_guard
    from app.services import portal_email_broadcast_service as module

    broadcast_test_guard.reset_for_tests()

    async def _no_email(user_id, db):
        return None

    monkeypatch.setattr(
        module.EmailDeliveryService, "resolve_self_email", staticmethod(_no_email)
    )
    with pytest.raises(module.EmailBroadcastTestTargetMissing) as excinfo:
        await module.PortalEmailBroadcastService.send_test(
            _FakeSession([]), operator=_operator(), subject="s", content="c"
        )
    assert "补充" in str(excinfo.value)


@pytest.mark.asyncio
async def test_email_test_send_reports_delivery_failure_without_raising(monkeypatch):
    """SMTP 退信要作为 sent=false + 原因返回，而不是抛异常变成 500。"""
    from app.services import broadcast_test_guard
    from app.services import portal_email_broadcast_service as module

    broadcast_test_guard.reset_for_tests()

    async def _self_email(user_id, db):
        return "a@b.com"

    async def _settings():
        return object()

    def _send_mail(settings, to, subject, body, **kwargs):
        return False, "550 mailbox unavailable"

    monkeypatch.setattr(
        module.EmailDeliveryService, "resolve_self_email", staticmethod(_self_email)
    )
    monkeypatch.setattr(
        module.EmailDeliveryService, "load_global_smtp_settings", staticmethod(_settings)
    )
    monkeypatch.setattr(
        module.EmailDeliveryService, "send_mail", staticmethod(_send_mail)
    )

    result = await module.PortalEmailBroadcastService.send_test(
        _FakeSession([]), operator=_operator(), subject="s", content="c"
    )
    assert result["sent"] is False
    assert "550" in result["message"]


@pytest.mark.asyncio
async def test_run_does_nothing_when_aborted_before_it_starts(monkeypatch):
    """send 返回后、任务真正开跑前被点了中止：不能把记录复活成 running 再照发。

    这是「中止静默失效」最容易发生的窗口，也是本条用例的存在理由。
    """
    from app.services import portal_email_broadcast_service as module

    delivered = []
    finished = []

    async def _not_claimed(record_id):
        return False

    async def _deliver(settings, email, subject, body, max_retries):
        delivered.append(email)
        return True, ""

    async def _settings():
        return object()

    async def _pacing():
        return (0, 0)

    async def _finish(record_id, **kwargs):
        finished.append(kwargs)

    monkeypatch.setattr(
        module.PortalEmailBroadcastService, "_mark_running", staticmethod(_not_claimed)
    )
    monkeypatch.setattr(
        module.PortalEmailBroadcastService, "_deliver_one", staticmethod(_deliver)
    )
    monkeypatch.setattr(
        module.PortalEmailBroadcastService, "_send_pacing", staticmethod(_pacing)
    )
    monkeypatch.setattr(
        module.PortalEmailBroadcastService, "_finish", staticmethod(_finish)
    )
    monkeypatch.setattr(
        module.EmailDeliveryService, "load_global_smtp_settings", staticmethod(_settings)
    )

    await module.PortalEmailBroadcastService._run(
        record_id=9,
        targets=[{"user_id": 1, "user_name": "a", "email": "ok@nanzi-ai.com"}],
        subject="主题",
        body="正文",
    )
    assert delivered == [], "已被中止的记录不该继续投递"
    assert finished == [], "终态由中止请求写过，这里不要再覆盖"


# --------------------------------------------------------------------------- #
# 进度轮询：带心跳，供前端判断「任务是不是卡住了」
# --------------------------------------------------------------------------- #


@pytest.mark.asyncio
async def test_progress_payload_carries_heartbeat():
    """只有 status 的话，一条卡死的 queued/running 记录在前端看起来和正在发的一样。"""
    from datetime import datetime, timedelta

    from app.services.portal_email_broadcast_service import (
        PortalEmailBroadcastService,
    )

    # 心跳取「现在 - 90 秒」：用例不该依赖机器时钟，又要能验证 age 的计算
    heartbeat = datetime.now() - timedelta(seconds=90)
    row = (
        12,
        "email",
        "running",
        10,
        8,
        2,
        3,
        1,
        datetime(2026, 12, 7, 15, 0),
        None,
        heartbeat,
    )
    db = _FakeSession([_FakeResult([row])])
    data = await PortalEmailBroadcastService.get_progress(db, 12)

    assert data["record_id"] == 12
    assert (data["total"], data["mailable"], data["skipped"]) == (10, 8, 2)
    assert (data["sent"], data["failed"]) == (3, 1)
    assert data["started_at"] == "2026-12-07T15:00:00"
    assert data["finished_at"] is None
    assert data["progress_at"] == heartbeat.isoformat()
    # 距今秒数由服务端算：前端拿时间戳自己减会有时区问题（容器 UTC / 浏览器 +08:00）
    assert 89 <= data["heartbeat_age_seconds"] <= 95


# --------------------------------------------------------------------------- #
# 心跳 / 判死窗口 / 熔断分桶 / 异常收尾
# --------------------------------------------------------------------------- #


@pytest.mark.asyncio
async def test_stale_window_grows_with_retry_budget(monkeypatch):
    """判死窗口必须覆盖「一封邮件的最坏耗时」，否则活着的任务会被当成僵尸。

    单封最坏 = (max_retries + 1) 次尝试 × 每次若干 socket 往返 × 超时。
    窗口小于它 → 护栏放行第二个群发 → 同一批人收到两封。
    """
    from app.services import portal_email_broadcast_service as module

    async def _fast():
        return (0, 0)

    async def _slow():
        return (60000, 5)

    monkeypatch.setattr(
        module.PortalEmailBroadcastService, "_send_pacing", staticmethod(_fast)
    )
    baseline = await module.PortalEmailBroadcastService.stale_window_seconds()
    assert baseline == module.STALE_ACTIVE_SECONDS, "默认配置下用基准窗口"

    monkeypatch.setattr(
        module.PortalEmailBroadcastService, "_send_pacing", staticmethod(_slow)
    )
    # 当前最大配置（重试 5 次）下，单封最坏 ≈ 6×60s = 360s，2 倍仍小于 900s 的基准窗口，
    # 所以此刻仍然是基准窗口 —— 每封刷心跳已经把真实 gap 压到「一封」量级。
    assert await module.PortalEmailBroadcastService.stale_window_seconds() == baseline

    # 但只要基准窗口小于「一封的最坏耗时」，就必须按配置放大（防止将来放宽重试上限）
    monkeypatch.setattr(module, "STALE_ACTIVE_SECONDS", 60)
    widened = await module.PortalEmailBroadcastService.stale_window_seconds()
    assert widened >= 2 * 360, f"窗口必须覆盖一封的最坏耗时，实际 {widened}"


@pytest.mark.asyncio
async def test_run_heartbeats_before_every_email(monkeypatch):
    """每封开头都要刷心跳：只在每 3 封的进度里刷，gap 会超过判死窗口。"""
    from app.services import portal_email_broadcast_service as module

    beats = []
    delivered = []

    async def _beat(record_id):
        beats.append(record_id)

    async def _deliver(settings, email, subject, body, max_retries):
        delivered.append(email)
        return True, ""

    async def _settings():
        return object()

    async def _pacing():
        return (0, 0)

    async def _claimed(record_id):
        return True

    async def _never_aborted(record_id):
        return False

    async def _flush(record_id, **fields):
        return None

    async def _finish(record_id, **kwargs):
        return None

    for name, fn in (
        ("_heartbeat", _beat),
        ("_mark_running", _claimed),
        ("_is_aborted", _never_aborted),
        ("_flush_progress", _flush),
        ("_deliver_one", _deliver),
        ("_finish", _finish),
        ("_send_pacing", _pacing),
    ):
        monkeypatch.setattr(module.PortalEmailBroadcastService, name, staticmethod(fn))
    monkeypatch.setattr(
        module.EmailDeliveryService, "load_global_smtp_settings", staticmethod(_settings)
    )

    await module.PortalEmailBroadcastService._run(
        record_id=9,
        targets=[
            {"user_id": 1, "user_name": "a", "email": "a@x.com"},
            {"user_id": 2, "user_name": "b", "email": "b@x.com"},
            {"user_id": 3, "user_name": "c", "email": "c@x.com"},
            {"user_id": 4, "user_name": "d", "email": "d@x.com"},
        ],
        subject="主题",
        body="正文",
    )

    assert len(delivered) == 4
    assert beats == [9, 9, 9, 9], "每封都得打一次心跳（不是每 3 封）"


@pytest.mark.asyncio
async def test_run_keeps_counts_when_loop_raises(monkeypatch):
    """投递循环中途抛异常：收尾必须带着已发的计数，而不是「失败但 0/0」。"""
    from app.models.portal_broadcast import STATUS_FAILED
    from app.services import portal_email_broadcast_service as module

    calls = []

    async def _deliver(settings, email, subject, body, max_retries):
        if email == "boom@x.com":
            raise RuntimeError("DB 连接被回收")
        calls.append(email)
        return True, ""

    async def _settings():
        return object()

    async def _pacing():
        return (0, 0)

    async def _claimed(record_id):
        return True

    async def _never_aborted(record_id):
        return False

    async def _flush(record_id, **fields):
        return None

    async def _beat(record_id):
        return None

    finished = {}

    async def _finish(record_id, **kwargs):
        finished.update(kwargs)

    for name, fn in (
        ("_heartbeat", _beat),
        ("_mark_running", _claimed),
        ("_is_aborted", _never_aborted),
        ("_flush_progress", _flush),
        ("_deliver_one", _deliver),
        ("_finish", _finish),
        ("_send_pacing", _pacing),
    ):
        monkeypatch.setattr(module.PortalEmailBroadcastService, name, staticmethod(fn))
    monkeypatch.setattr(
        module.EmailDeliveryService, "load_global_smtp_settings", staticmethod(_settings)
    )

    await module.PortalEmailBroadcastService._run(
        record_id=9,
        targets=[
            {"user_id": 1, "user_name": "a", "email": "ok1@x.com"},
            {"user_id": 2, "user_name": "b", "email": "ok2@x.com"},
            {"user_id": 3, "user_name": "c", "email": "boom@x.com"},
            {"user_id": 4, "user_name": "d", "email": "ok3@x.com"},
        ],
        subject="主题",
        body="正文",
    )

    assert finished["status"] == STATUS_FAILED
    assert finished["sent_count"] == 2, "异常前发出去的封数必须落库"
    assert "DB 连接被回收" in finished["failed_samples"][-1]["reason"]


@pytest.mark.asyncio
async def test_breaker_also_trips_on_alternating_reasons(monkeypatch):
    """网关在两种错误之间交替时也必须熔断。

    只比较「上一次原因」的写法会被交替错误打穿：streak 永远回到 1，300 封全失败
    也不熔断 —— 而「全失败且耗时几小时」正是熔断要解决的问题。
    """
    from app.models.portal_broadcast import STATUS_FAILED
    from app.services import portal_email_broadcast_service as module

    reasons = ["421 4.7.0 Too many messages", "451 4.3.0 Try again later"]
    delivered = []
    finished = {}

    async def _deliver(settings, email, subject, body, max_retries):
        delivered.append(email)
        return False, reasons[len(delivered) % 2]

    async def _settings():
        return object()

    async def _pacing():
        return (0, 0)

    async def _claimed(record_id):
        return True

    async def _never_aborted(record_id):
        return False

    async def _flush(record_id, **fields):
        return None

    async def _beat(record_id):
        return None

    async def _finish(record_id, **kwargs):
        finished.update(kwargs)

    for name, fn in (
        ("_heartbeat", _beat),
        ("_mark_running", _claimed),
        ("_is_aborted", _never_aborted),
        ("_flush_progress", _flush),
        ("_deliver_one", _deliver),
        ("_finish", _finish),
        ("_send_pacing", _pacing),
    ):
        monkeypatch.setattr(module.PortalEmailBroadcastService, name, staticmethod(fn))
    monkeypatch.setattr(
        module.EmailDeliveryService, "load_global_smtp_settings", staticmethod(_settings)
    )

    targets = [
        {"user_id": i, "user_name": f"u{i}", "email": f"u{i}@x.com"} for i in range(1, 61)
    ]
    await module.PortalEmailBroadcastService._run(
        record_id=9, targets=targets, subject="主题", body="正文"
    )

    # 两种错误各撞到 10 次就停（第 19 封命中第二种错误的第 10 次），不会把 60 封全撞一遍
    assert module.CONSECUTIVE_FAILURE_LIMIT <= len(delivered) < 60
    assert len(delivered) <= module.CONSECUTIVE_FAILURE_LIMIT * 2
    assert finished["status"] == STATUS_FAILED
    assert "同一原因连续" in finished["failed_samples"][-1]["reason"]


def test_sample_never_exceeds_limit_when_limit_is_one():
    """limit=1 时两类各取 1 条会返回 2 条，违反「<= limit」的约定。"""
    from app.services.portal_email_broadcast_service import (
        PortalEmailBroadcastService,
    )

    mailable = [{"user_id": 1, "user_name": "a", "real_name": None, "email": "a@x.com"}]
    skipped = [{"user_id": 2, "user_name": "b", "real_name": None, "email": ""}]
    assert len(PortalEmailBroadcastService.build_sample(mailable, skipped, 1)) == 1
    assert len(PortalEmailBroadcastService.build_sample(mailable, skipped, 2)) == 2


@pytest.mark.asyncio
async def test_aborted_check_treats_missing_record_as_stopped(monkeypatch):
    """记录被删掉时不能再发：发完也没地方记结果，还占着 SMTP 出口。"""
    from app.services import portal_email_broadcast_service as module

    db = _FakeSession([_FakeResult([])])

    class _Ctx:
        async def __aenter__(self):
            return db

        async def __aexit__(self, *args):
            return False

    monkeypatch.setattr(module, "AsyncSessionLocal", lambda: _Ctx())
    assert await module.PortalEmailBroadcastService._is_aborted(123) is True


@pytest.mark.asyncio
async def test_progress_query_is_scoped_to_email_channel():
    """progress 与 abort 同口径：只认 email 通道，站内信记录按 404 处理。"""
    from app.services.portal_email_broadcast_service import (
        PortalEmailBroadcastService,
    )

    db = _FakeSession([_FakeResult([])])
    assert await PortalEmailBroadcastService.get_progress(db, 5) is None
    assert "channel" in str(db.statements[0])

@pytest.mark.asyncio
async def test_send_translates_unique_violation_into_busy(fake_recipients, monkeypatch):
    """多进程下进程内锁不管用，DB 唯一约束才是权威。

    撞唯一键（另一个活跃群发已存在）必须变成「已有任务在跑」的 409 语义，
    而不是把 IntegrityError 冒成 500。
    """
    from sqlalchemy.exc import IntegrityError

    from app.services.portal_email_broadcast_service import (
        EmailBroadcastBusy,
        PortalEmailBroadcastService,
    )

    calls = {"n": 0}

    async def _active():
        # 第一次（抢锁前）查空，冲突之后再查能拿到正在跑的那条
        calls["n"] += 1
        return 77 if calls["n"] > 1 else None

    monkeypatch.setattr(
        PortalEmailBroadcastService, "find_active_record", staticmethod(_active)
    )
    _stub_ready(monkeypatch)

    db = _FakeSession([_email_result()])
    db.commit = AsyncMock(
        side_effect=IntegrityError(
            "INSERT INTO portal_broadcast_records", {}, Exception("Duplicate entry 'email'")
        )
    )

    with pytest.raises(EmailBroadcastBusy) as excinfo:
        await PortalEmailBroadcastService.send(
            db,
            operator=_operator(),
            audience=_audience(user_ids=[1, 2, 3, 4]),
            subject="维护通知",
            content="正文",
            confirm_mailable=2,
            confirm_total=4,
        )

    assert "77" in str(excinfo.value)
    assert db.rolled_back is True


@pytest.mark.asyncio
async def test_aborted_check_stops_on_failed_record(monkeypatch):
    """记录被标成 failed（多副本滚动发布误杀 / 无心跳回收）时也要停批。

    这是「误杀后仍继续发」的最后一道闸：不停的话，新群发的名单会和它重叠。
    """
    from app.models.portal_broadcast import STATUS_FAILED
    from app.services import portal_email_broadcast_service as module

    db = _FakeSession([_FakeResult([STATUS_FAILED])])

    class _Ctx:
        async def __aenter__(self):
            return db

        async def __aexit__(self, *args):
            return False

    monkeypatch.setattr(module, "AsyncSessionLocal", lambda: _Ctx())
    assert await module.PortalEmailBroadcastService._is_aborted(9) is True
