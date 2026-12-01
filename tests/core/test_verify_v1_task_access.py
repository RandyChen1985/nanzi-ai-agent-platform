"""verify_v1_api_access：定时任务不经 api 资源权限，改由端点 element/归属校验。"""

from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest

pytestmark = pytest.mark.no_infrastructure


@pytest.mark.asyncio
async def test_verify_v1_api_access_skips_api_permission_for_task_paths():
    from app.core.dependencies import verify_v1_api_access

    request = MagicMock()
    request.scope = {"route": MagicMock(path="/api/v1/tasks/")}
    request.url.path = "/api/v1/tasks/"
    request.app.routes = []

    user_info = {"user_id": 7, "role": "user"}

    with patch(
        "app.core.v1_api_access.resolve_v1_api_resource_id",
        return_value=("GET:/api/v1/tasks/", "/api/v1/tasks/"),
    ):
        result = await verify_v1_api_access(
            request,
            user_info,
            db=MagicMock(),
        )
    assert result is user_info