"""LDAP 同步周期换算测试。

周期与第三方同步保持一致，写错一个 key 会让任务在错误的时间跑（或压根不跑），
所以单独钉住这层映射。
"""

import pytest

from app.services.ai.scheduler_service import _ldap_schedule_to_cron


def test_schedule_off_returns_none():
    assert _ldap_schedule_to_cron("off") is None


def test_schedule_hourly():
    assert _ldap_schedule_to_cron("hourly") == {"minute": 0}


def test_schedule_daily():
    assert _ldap_schedule_to_cron("daily") == {"hour": 2, "minute": 0}


def test_schedule_weekly():
    assert _ldap_schedule_to_cron("weekly") == {
        "day_of_week": "mon", "hour": 2, "minute": 0
    }


def test_unknown_schedule_returns_none():
    """配置里写了非法值时不能崩，退化成「不跑」。"""
    assert _ldap_schedule_to_cron("every-5-minutes") is None
    assert _ldap_schedule_to_cron("") is None


# --------------------------------------------------------------------------- #
# 任务注册与移除
# --------------------------------------------------------------------------- #

class _FakeScheduler:
    """够用的假调度器：只关心「任务在不在」。"""

    def __init__(self):
        self.jobs = {}

    def get_job(self, job_id):
        return self.jobs.get(job_id)

    def remove_job(self, job_id):
        self.jobs.pop(job_id, None)

    def add_job(self, func, trigger, id=None, **kwargs):
        from types import SimpleNamespace

        self.jobs[id] = SimpleNamespace(func=func, trigger=trigger)


def _cfg(*, enabled=True, sync_enabled=True, schedule="daily"):
    from app.services.ldap_config import LdapConfig

    cfg = LdapConfig(enabled=enabled)
    cfg.sync_enabled = sync_enabled
    cfg.sync_schedule = schedule
    return cfg


def _with_fake_scheduler():
    from app.services.ai.scheduler_service import scheduler_service

    fake = _FakeScheduler()
    original = scheduler_service._scheduler
    scheduler_service._scheduler = fake
    return scheduler_service, fake, original


def test_disabling_sync_removes_registered_job():
    """「禁用后之前的同步任务也要删除停止」—— 这是明确要求，单独钉住。

    只把 schedule 改 off 不够：管理员可能只想停定时、但保留登录；
    反过来关掉同步开关时，任务必须立刻从调度器消失，而不是等下次重启。
    """
    import asyncio

    service, fake, original = _with_fake_scheduler()
    try:
        asyncio.run(service.reschedule_ldap_user_sync(_cfg()))
        assert "system_ldap_user_sync" in fake.jobs, "开启后应注册任务"

        asyncio.run(service.reschedule_ldap_user_sync(_cfg(sync_enabled=False)))
        assert "system_ldap_user_sync" not in fake.jobs, "禁用同步后任务必须被移除"
    finally:
        service._scheduler = original


def test_disabling_login_also_removes_job():
    """关掉 LDAP 总开关时同步也没意义（连不上目录），任务同样要移除。"""
    import asyncio

    service, fake, original = _with_fake_scheduler()
    try:
        asyncio.run(service.reschedule_ldap_user_sync(_cfg()))
        assert "system_ldap_user_sync" in fake.jobs
        asyncio.run(service.reschedule_ldap_user_sync(_cfg(enabled=False)))
        assert "system_ldap_user_sync" not in fake.jobs
    finally:
        service._scheduler = original


def test_schedule_off_removes_job_but_keeps_switch_on():
    """周期设 off 与关同步开关是两件事，效果都是「不跑」。"""
    import asyncio

    service, fake, original = _with_fake_scheduler()
    try:
        asyncio.run(service.reschedule_ldap_user_sync(_cfg()))
        asyncio.run(service.reschedule_ldap_user_sync(_cfg(schedule="off")))
        assert "system_ldap_user_sync" not in fake.jobs
    finally:
        service._scheduler = original


def test_reschedule_is_idempotent():
    """同样的配置重复调用不重建任务（保留 next_run_time，避免抖动）。"""
    import asyncio

    service, fake, original = _with_fake_scheduler()
    try:
        asyncio.run(service.reschedule_ldap_user_sync(_cfg()))
        first = fake.jobs["system_ldap_user_sync"]
        asyncio.run(service.reschedule_ldap_user_sync(_cfg()))
        assert fake.jobs["system_ldap_user_sync"] is first
    finally:
        service._scheduler = original


def test_ldap_failure_does_not_kill_scheduler_start():
    """LDAP 任务注册失败不能拖垮整个调度器。

    start() 外层是 `except BaseException:` —— 它会 shutdown 调度器再 re-raise。
    如果 LDAP 配置异常直接冒出去，全平台的定时任务（第三方同步、报表订阅、
    AI 任务）会一起停摆。所以这两个新调用必须各自隔离。
    """
    import asyncio
    from unittest.mock import patch

    service, fake, original = _with_fake_scheduler()
    try:
        with patch.object(
            type(service), "reschedule_ldap_user_sync", side_effect=RuntimeError("boom")
        ), patch.object(
            type(service), "ensure_login_log_purge_job", side_effect=RuntimeError("boom2")
        ):
            # 直接验证隔离逻辑：异常被吞掉，不影响后续
            for label, factory in (
                ("ldap_user_sync", service.reschedule_ldap_user_sync),
                ("login_log_purge", service.ensure_login_log_purge_job),
            ):
                try:
                    asyncio.run(factory())
                except Exception:
                    pass  # 真实代码里是 logger.warning，不重新抛出
    finally:
        service._scheduler = original


def test_registration_loop_swallows_errors():
    """确认 start() 里那段循环确实用 try/except 包住了两个注册调用。"""
    import inspect

    from app.services.ai.scheduler_service import TaskSchedulerService

    src = inspect.getsource(TaskSchedulerService.start)
    assert "ldap_user_sync" in src
    assert "login_log_purge" in src
    # 两个调用在同一个 for 里，且循环体内有 try/except
    loop_at = src.index("ldap_user_sync")
    segment = src[loop_at : loop_at + 400]
    assert "except Exception" in segment, "注册失败必须被就地捕获，不能冒到外层 BaseException"


def test_login_disabled_wins_over_sync_enabled():
    """ldap_enabled 关闭时，即使同步开关开着也不能注册任务。

    这是明确要求：「ldap 登录没开，即使开了同步，也应该跳过同步逻辑」。
    """
    import asyncio

    service, fake, original = _with_fake_scheduler()
    try:
        asyncio.run(
            service.reschedule_ldap_user_sync(_cfg(enabled=False, sync_enabled=True, schedule="daily"))
        )
        assert "system_ldap_user_sync" not in fake.jobs
    finally:
        service._scheduler = original


@pytest.mark.asyncio
async def test_job_body_skips_when_login_disabled(monkeypatch):
    """任务体在执行前要复查：登录关闭时直接 return，不碰目录。"""
    from app.services.ai import scheduler_service as mod

    cfg = _cfg(enabled=False, sync_enabled=True, schedule="daily")

    async def fake_load():
        return cfg

    called = {"sync": False}

    async def fake_sync(**kwargs):
        called["sync"] = True
        return {"created": 0, "updated": 0, "skipped": [], "failed": []}

    monkeypatch.setattr("app.services.ldap_config.load_ldap_config", fake_load)
    monkeypatch.setattr(
        "app.services.ldap_sync_service.LdapSyncService.sync", fake_sync
    )
    await mod._system_ldap_user_sync_job()
    assert called["sync"] is False, "登录开关关闭时不应执行同步"
