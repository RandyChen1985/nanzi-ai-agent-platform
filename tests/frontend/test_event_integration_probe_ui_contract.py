"""来源详情一键验通 / 脚本导出入口契约。"""

from __future__ import annotations

from pathlib import Path

import pytest

pytestmark = pytest.mark.no_infrastructure

ROOT = Path(__file__).resolve().parents[2]
DETAIL = ROOT / "frontend/src/views/EventSourceDetail.vue"
API = ROOT / "frontend/src/api/eventIngress.ts"


def test_detail_has_probe_and_script_actions():
    src = DETAIL.read_text(encoding="utf-8")
    assert "一键验通" in src
    assert "runIntegrationProbe" in src
    assert "copyIntegrationBashScript" in src
    assert "downloadIntegrationBashScript" in src
    assert "buildIntegrationBashScript" in src
    assert "integrationProbe" in src
    assert "门户 IP" in src or "出口" in src
    assert "source.enabled === false" in src
    assert "来源已停用" in src
    # 验通前按映射补齐样例，避免停在通用 demo-1 导致 alert_id/case_id 类源失败
    assert "alignSampleToDraft(currentDraftObject.value)" in src


def test_api_client_has_integration_probe():
    src = API.read_text(encoding="utf-8")
    assert "integrationProbe" in src
    assert "integration-probe" in src
    assert "IntegrationProbeResult" in src
