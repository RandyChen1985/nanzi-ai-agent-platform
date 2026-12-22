"""模型管理（ModelRegistry.vue）方案 A UI/UX 优化契约与行为测试。

锁定核心能力：
1. 纯函数行为（node 真跑 modelRegistryHelpers.ts）；
2. 顶部两行分层：类型分段切换条（含计数）+ 状态胶囊 + 已选筛选 Chips；
3. 列表增强：系统默认角色角标、思考能力胶囊、Embedding 专属图标、最近连通态与一键复制 Model ID；
4. 宽幅右侧编辑抽屉（顶栏/底栏吸顶吸底 + 3 段分组卡 + API Key 显隐 + 发现列表搜索过滤与已存在标记）。
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest


pytestmark = pytest.mark.no_infrastructure
ROOT = Path(__file__).resolve().parents[2]
MODEL_REGISTRY = ROOT / "frontend/src/components/system/ModelRegistry.vue"
HELPERS_RUNNER = Path(__file__).resolve().parent / "model_registry_helpers.mjs"


@pytest.mark.skipif(shutil.which("node") is None, reason="需要 node 才能执行纯函数行为测试")
def test_model_registry_helpers_behaviour_via_node():
    result = subprocess.run(
        ["node", "--experimental-strip-types", "--no-warnings", str(HELPERS_RUNNER)],
        cwd=ROOT,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr
    assert "ok" in result.stdout


def test_top_toolbar_has_type_segments_status_pills_and_filter_chips():
    src = MODEL_REGISTRY.read_text(encoding="utf-8")

    assert "modelTypeCounts" in src
    assert 'role="tablist" aria-label="按模型类型筛选"' in src
    assert "activeFilterChips" in src
    assert "activeModelsCount" in src
    assert "modelViewMode" in src
    assert "setModelViewMode('card')" in src


def test_table_shows_role_badges_thinking_summary_ping_status_and_copy_id():
    src = MODEL_REGISTRY.read_text(encoding="utf-8")

    assert "getModelSystemRoleBadges(" in src
    assert "formatThinkingSummary(" in src
    assert "modelPingStatus" in src
    assert "openModelDiagnostic(" in src
    assert "copyModelId(" in src
    assert "CubeIcon" in src
    # 点击测试（测试 ↔ 测试中）及连通状态切换（未测试 → 179ms / 失败 · 诊断）时表格列宽稳定不抖动
    assert "w-[72px] shrink-0 items-center justify-center" in src
    assert "w-[120px] min-w-[120px] px-4 py-2.5" in src


def test_role_badges_render_through_tone_palette_not_hardcoded_primary():
    """角色角标必须走 `modelRoleBadgeClass(badge.tone)`。

    `ModelRoleBadge.tone` 曾经没有任何消费者：三处渲染各自硬写
    `bg-primary/10 text-primary-dark`，于是「识图兜底」「全局向量」「默认语音」
    全部和「默认对话」同色，新增角色在列表里根本看不出来。这条钉住「tone 真的被用上」。
    """
    src = MODEL_REGISTRY.read_text(encoding="utf-8")

    assert src.count(':class="modelRoleBadgeClass(badge.tone)"') == 3
    # 三处渲染里不得再有硬编码的角色角标配色
    assert "rounded bg-primary/10 px-1.5 py-0.5" not in src
    # 温度参考的「当前」胶囊是另一套语义，仍保留自己的配色
    assert "rounded-full bg-primary/10 px-1.5 py-0.5" in src


def test_editor_drawer_has_api_key_toggle_and_discover_search():
    src = MODEL_REGISTRY.read_text(encoding="utf-8")

    assert "max-w-[584px] flex-col bg-white" in src
    assert "showApiKey" in src
    assert "discoveredModelQuery" in src
    assert "filteredDiscoveredModels" in src
    assert "existingModelIdSet" in src
    # 温度参考弹窗必须高于编辑抽屉（z-[100]），防止点开被抽屉遮挡
    assert 'z-[120]' in src
    assert "if (showTemperatureGuide.value)" in src
