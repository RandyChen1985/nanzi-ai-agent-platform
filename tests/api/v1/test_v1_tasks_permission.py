"""V1 定时任务 API 权限：移除白名单放行，写操作对齐 element:task:manage / 本人自助。"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import HTTPException

pytestmark = pytest.mark.no_infrastructure

ROOT = Path(__file__).resolve().parents[3]
TASKS_PY = ROOT / "app/api/v1/endpoints/tasks.py"


def test_tasks_paths_not_in_v1_api_whitelist():
    from app.core.v1_api_access import is_v1_api_whitelisted

    assert is_v1_api_whitelisted("/api/v1/tasks/") is False
    assert is_v1_api_whitelisted("/api/v1/tasks/42/run") is False


def test_v1_task_api_path_prefix_helper():
    from app.core.v1_api_access import is_v1_task_api_path

    assert is_v1_task_api_path("/api/v1/tasks/") is True
    assert is_v1_task_api_path("/api/v1/tasks/7/logs") is True
    assert is_v1_task_api_path("/api/v1/chat/completions") is False
    assert is_v1_task_api_path("/api/v1/not-tasks/foo/tasks/bar") is False


def test_tasks_endpoint_uses_task_access_guard_on_writes():
    source = TASKS_PY.read_text(encoding="utf-8")
    assert "async def _check_task_access" in source
    assert "element:task:manage" in source
    for marker in (
        "async def create_task",
        "async def update_task",
        "async def delete_task",
        "async def run_task_immediately",
    ):
        start = source.index(marker)
        chunk = source[start : start + 1200]
        assert "await _check_task_access" in chunk, marker


@pytest.mark.asyncio
async def test_check_task_access_owner_without_manage():
    from app.api.v1.endpoints.tasks import _check_task_access

    task = SimpleNamespace(user_id=9)
    db = MagicMock()
    await _check_task_access(db, {"user_id": 9, "role": "user"}, task=task)


@pytest.mark.asyncio
async def test_check_task_access_create_self_service():
    from app.api.v1.endpoints.tasks import _check_task_access

    db = MagicMock()
    await _check_task_access(db, {"user_id": 3, "role": "user"}, for_create=True)


@pytest.mark.asyncio
async def test_check_task_access_other_task_requires_manage():
    from app.api.v1.endpoints.tasks import _check_task_access

    task = SimpleNamespace(user_id=99)
    db = MagicMock()
    with patch(
        "app.services.permission_service.PermissionService.check_permission",
        new=AsyncMock(return_value=False),
    ):
        with pytest.raises(HTTPException) as exc:
            await _check_task_access(db, {"user_id": 1, "role": "user"}, task=task)
    assert exc.value.status_code == 403
    assert "element:task:manage" in str(exc.value.detail)


@pytest.mark.asyncio
async def test_check_task_access_manage_permission_allows_other_owner():
    from app.api.v1.endpoints.tasks import _check_task_access

    task = SimpleNamespace(user_id=99)
    db = MagicMock()
    with patch(
        "app.services.permission_service.PermissionService.check_permission",
        new=AsyncMock(return_value=True),
    ):
        await _check_task_access(
            db, {"user_id": 1, "role": "user"}, task=task
        )