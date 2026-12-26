from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest


pytestmark = pytest.mark.no_infrastructure
ROOT = Path(__file__).resolve().parents[2]
HELPERS_RUNNER = Path(__file__).resolve().parent / "workbench_catalog_added_count.mjs"
REACTIVE_RUNNER = Path(__file__).resolve().parent / "workbench_catalog_counts_reactive.mjs"
SSR_RUNNER = Path(__file__).resolve().parent / "workbench_catalog_drawer_ssr.cjs"


@pytest.mark.skipif(shutil.which("node") is None, reason="需要 node 才能执行纯函数行为测试")
def test_workbench_catalog_added_count_helpers_behaviour_via_node():
    result = subprocess.run(
        ["node", "--experimental-strip-types", "--no-warnings", str(HELPERS_RUNNER)],
        cwd=ROOT,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr
    assert "ok workbench catalog added count helpers" in result.stdout


def test_workbench_catalog_drawer_counts_only_current_view_widgets():
    page = (ROOT / "frontend/src/views/PersonalWorkbench.vue").read_text(encoding="utf-8")
    drawer = (
        ROOT / "frontend/src/components/workbench/WorkbenchCatalogDrawer.vue"
    ).read_text(encoding="utf-8")

    assert 'from "@/composables/useWorkbenchCatalogCounts"' in page
    assert "const activeViewWidgetCounts = useWorkbenchCatalogCounts(activeView)" in page
    assert ':added-counts="activeViewWidgetCounts"' in page

    assert "addedCounts" in drawer
    assert "props.addedCounts[type] ?? 0" in drawer
    assert "addedCount(item.type)" in drawer
    assert 'data-testid="workbench-catalog-added-count"' in drawer
    assert "未添加" in drawer
    assert "已添加 ${count} 次" in drawer
    assert "仅统计当前视图" in drawer
    assert "text-primary-dark" in drawer
    assert '<span class="sr-only">（仅统计当前视图）</span>' in drawer


@pytest.mark.skipif(shutil.which("node") is None, reason="需要 node 才能执行响应式行为测试")
def test_workbench_catalog_counts_follow_edits_and_view_switch():
    result = subprocess.run(
        ["node", "--experimental-strip-types", "--no-warnings", str(REACTIVE_RUNNER)],
        cwd=ROOT,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr
    assert "ok workbench catalog reactive counts" in result.stdout


def _can_render_catalog_drawer() -> bool:
    if shutil.which("node") is None:
        return False
    node_modules = ROOT / "frontend/node_modules"
    return all((node_modules / name).exists() for name in ("vue", "esbuild", "@vue/server-renderer"))


@pytest.mark.skipif(
    not _can_render_catalog_drawer(),
    reason="需要 node 与 frontend 依赖才能真渲染组件库抽屉",
)
def test_workbench_catalog_drawer_renders_added_count_labels():
    result = subprocess.run(
        ["node", str(SSR_RUNNER)],
        cwd=ROOT / "frontend",
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    data = json.loads(result.stdout)

    empty = data["empty"]
    assert empty["total"] > 0
    assert empty["labelCounts"] == {"未添加": empty["total"]}
    assert empty["positiveTags"] == 0
    assert empty["neutralTags"] == empty["total"]

    mixed = data["mixed"]
    assert mixed["total"] == empty["total"]
    assert mixed["labelCounts"] == {
        "已添加 2 次": 1,
        "未添加": mixed["total"] - 2,
        "已添加 1 次": 1,
    }
    assert mixed["positiveTags"] == 2
    assert mixed["neutralTags"] == mixed["total"] - 2
    assert empty["viewOnlyDescriptions"] == empty["total"]
    assert mixed["viewOnlyDescriptions"] == mixed["total"]
    assert mixed["hasCurrentViewHint"] is True
