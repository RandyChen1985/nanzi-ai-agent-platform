from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest


pytestmark = pytest.mark.no_infrastructure
ROOT = Path(__file__).resolve().parents[2]
SSR_SCRIPT = ROOT / "tests/frontend/workbench_hide_header_ssr.cjs"

SSR_CHECKS = [
    "kpiHeaderShownByDefault",
    "kpiHeaderHiddenAndBodyKept",
    "quickAskBothHeadersHiddenAndContentKept",
    "attentionChildHeadersHiddenAndRowsKept",
    "attentionEmptyHeaderHiddenAndBodyKept",
    "feedOnlyHeaderHidden",
    "workspaceTabsStayAccessibleWhenHeaderHidden",
    "markdownAvoidsDeadEditPromptWhenHeaderHidden",
    "multiKpiAvoidsDeadConfigPromptWhenHeaderHidden",
    "reportChartHiddenKeepsOpenReportInBody",
    "attentionHiddenKeepsViewAllInBody",
    "agentsHiddenKeepsViewAllInBody",
]

EXTENDED_WIDGETS = [
    "AccessRequestsWidget",
    "ConnectorHealthWidget",
    "EmbedWebWidget",
    "FavoritesWidget",
    "FocusCountdownWidget",
    "InboxWidget",
    "KbSearchWidget",
    "MemoryPinWidget",
    "MetricAlertWidget",
    "NotesWidget",
    "QuickLinksWidget",
    "ReportChartWidget",
    "ScenarioLauncherWidget",
    "TaskRunnerWidget",
    "TeamRecentWidget",
    "TokenQuotaWidget",
]


def _node_ready() -> bool:
    if shutil.which("node") is None:
        return False
    node_modules = ROOT / "frontend/node_modules"
    return all(
        (node_modules / name).exists() for name in ("vue", "esbuild", "@vue/server-renderer")
    )


@pytest.fixture(scope="module")
def ssr_result() -> dict:
    if not _node_ready():
        pytest.skip("需要 node 与 frontend/node_modules（vue / esbuild / @vue/server-renderer）")
    completed = subprocess.run(
        ["node", str(SSR_SCRIPT)],
        cwd=ROOT / "frontend",
        check=True,
        capture_output=True,
        text=True,
        env={**os.environ},
    )
    return json.loads(completed.stdout)


@pytest.mark.parametrize("check", SSR_CHECKS)
def test_header_hiding_is_applied_during_real_render(ssr_result: dict, check: str):
    assert ssr_result["checks"][check], f"渲染契约未满足：{check}"


def test_remaining_standard_widgets_hide_headers_during_real_render(ssr_result: dict):
    checks = ssr_result.get("extendedStandardCards", {})
    missing = [name for name in EXTENDED_WIDGETS if name not in checks]
    assert not missing, f"SSR harness 缺少标准卡片：{missing}"
    failed = [name for name in EXTENDED_WIDGETS if not checks.get(name)]
    assert not failed, f"以下标准卡片隐藏头部或正文渲染未通过：{failed}"
