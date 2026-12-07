"""plugins 测试：不加载仓库根 conftest（避免起 DB）；默认不写调用流水。"""

from __future__ import annotations

import pytest


@pytest.fixture(autouse=True)
def _disable_plugin_call_log_db(monkeypatch):
    async def _noop(**_kwargs):
        return None

    monkeypatch.setattr(
        "app.plugins.ecology10.http_transport._default_log_sink",
        _noop,
    )
