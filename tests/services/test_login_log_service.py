"""登录日志服务测试。

三条必须守住的底线：
  1. 成功/失败都落库，失败带 reason
  2. 写入失败不影响调用方（旁路化）
  3. 用户名小写归一 —— 否则同一人大小写不同会被当成两条记录
"""

import pytest
from sqlalchemy import delete, select

from app.core.orm import AsyncSessionLocal
from app.models.login_log import LoginLog
from app.services.login_log_service import LoginLogService

PREFIX = "ldaptest_log_"


async def _cleanup():
    async with AsyncSessionLocal() as s:
        await s.execute(delete(LoginLog).where(LoginLog.user_name.like(f"{PREFIX}%")))
        await s.commit()


@pytest.mark.asyncio
async def test_record_success_and_failure():
    await _cleanup()
    await LoginLogService.record(
        user_name=f"{PREFIX}alice", auth_method="ldap", success=True, client_ip="10.0.0.1"
    )
    await LoginLogService.record(
        user_name=f"{PREFIX}alice", auth_method="ldap", success=False,
        reason="bad_credential", client_ip="10.0.0.1",
    )

    async with AsyncSessionLocal() as s:
        rows = (
            await s.execute(
                select(LoginLog)
                .where(LoginLog.user_name == f"{PREFIX}alice")
                .order_by(LoginLog.id)
            )
        ).scalars().all()

    assert len(rows) == 2
    assert rows[0].success == 1 and rows[0].reason is None
    assert rows[1].success == 0 and rows[1].reason == "bad_credential"
    await _cleanup()


@pytest.mark.asyncio
async def test_record_swallows_errors(monkeypatch):
    """写入失败绝不影响登录：record 不向上抛。"""

    class Boom:
        def __init__(self, *args, **kwargs):
            raise RuntimeError("db down")

    monkeypatch.setattr("app.services.login_log_service.AsyncSessionLocal", Boom)
    # 不抛异常即通过
    await LoginLogService.record(user_name="x", auth_method="local", success=True)


@pytest.mark.asyncio
async def test_user_name_normalized_lowercase():
    await _cleanup()
    await LoginLogService.record(
        user_name=f"{PREFIX}Alice", auth_method="local", success=True
    )
    async with AsyncSessionLocal() as s:
        row = (
            await s.execute(
                select(LoginLog).where(LoginLog.user_name == f"{PREFIX}alice")
            )
        ).scalar_one()
    assert row.user_name == f"{PREFIX}alice"
    await _cleanup()


@pytest.mark.asyncio
async def test_query_filters_and_cursor():
    await _cleanup()
    for i in range(5):
        await LoginLogService.record(
            user_name=f"{PREFIX}p{i}", auth_method="ldap",
            success=(i % 2 == 0), reason=None if i % 2 == 0 else "bad_credential",
        )

    page1 = await LoginLogService.query(user_name=PREFIX, limit=2)
    assert len(page1["items"]) == 2
    assert page1["next_cursor"] is not None

    page2 = await LoginLogService.query(user_name=PREFIX, limit=2, cursor_id=page1["next_cursor"])
    assert len(page2["items"]) == 2
    ids1 = {row["id"] for row in page1["items"]}
    ids2 = {row["id"] for row in page2["items"]}
    assert not (ids1 & ids2)          # 游标翻页不重

    failures = await LoginLogService.query(user_name=PREFIX, success=False, limit=10)
    assert all(row["success"] is False for row in failures["items"])

    await _cleanup()
