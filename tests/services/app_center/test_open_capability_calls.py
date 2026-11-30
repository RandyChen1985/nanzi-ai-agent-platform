"""App 侧 event.publish / notify.test 实现单测。"""

from __future__ import annotations

import pytest

from app.services.app_center.open_capability_calls import run_notify_test
from app.services.app_center.open_security import AppOpenSecurityError

pytestmark = pytest.mark.no_infrastructure


@pytest.mark.asyncio
async def test_notify_test_rejects_machine_caller():
    with pytest.raises(AppOpenSecurityError) as ei:
        await run_notify_test(
            app_id="expense",
            user={"user_id": -1, "auth_mode": "app_secret", "user_name": "app:expense"},
            channel_type="email",
            config_data={},
            db=None,  # type: ignore[arg-type]
        )
    assert ei.value.code == "notify_test_session_required"
