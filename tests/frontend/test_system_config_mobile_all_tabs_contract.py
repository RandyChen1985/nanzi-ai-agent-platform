"""系统设置（SystemConfig）全 7 Tab 移动端响应式布局契约。

对应原型：`prototypes/2026-11-29-system-config-mobile.html`。
锁定全 7 个 Tab 的移动端专属适配（桌面端零回归）：
1. 外壳：移动端补左右与顶部间距、隐藏重复 h1 大标题；
2. 模型管理（ModelRegistry）：1 行紧凑工具条 + Bottom Sheet 筛选/行操作 + <768px 卡片流；
3. 工具管理（ToolRegistry / ScriptToolList）：1 行工具条 + Bottom Sheet 筛选/主操作/行操作 + <768px 卡片流；
4. 参数配置（SystemConfig）：移动端补齐全局参数搜索框、分组头可折行、底部未保存条锁全宽贴安全区；
5. 日志管理（SystemConfig）：<768px 分区状态卡片化，消除 4 列宽表横滑；
6. 系统诊断（SystemConfig / InstanceNodesPanel / SystemBroadcastPanel）：Redis Master-Detail 切屏、实例别名按钮触屏可见、站内信双按钮铺满；
7. 品牌个性化 & 链路追踪（SystemConfig / LangfuseConfig）：开关左右同行、密钥区规整换行、主操作按钮铺满。
"""

from __future__ import annotations

from pathlib import Path

import pytest

pytestmark = pytest.mark.no_infrastructure

ROOT = Path(__file__).resolve().parents[2]
SYS_CFG = ROOT / "frontend/src/views/SystemConfig.vue"
MODEL_REG = ROOT / "frontend/src/components/system/ModelRegistry.vue"
TOOL_REG = ROOT / "frontend/src/components/system/ToolRegistry.vue"
SCRIPT_LIST = ROOT / "frontend/src/components/system/ScriptToolList.vue"
INSTANCES = ROOT / "frontend/src/components/system/InstanceNodesPanel.vue"
BROADCAST = ROOT / "frontend/src/components/system/SystemBroadcastPanel.vue"
LANGFUSE = ROOT / "frontend/src/components/system/LangfuseConfig.vue"


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def test_shell_adds_mobile_padding_and_hides_duplicate_heading():
    src = _read(SYS_CFG)
    assert "px-3 pt-2.5 sm:gap-6 sm:px-0 sm:pt-0" in src
    assert 'class="hidden text-xl font-semibold text-gray-900 sm:block sm:text-2xl">系统配置与运维</h1>' in src


def test_model_registry_uses_mobile_cards_and_bottom_sheets():
    src = _read(MODEL_REG)
    assert "showMobileModelFilterSheet" in src
    assert "mobileActionModel" in src
    assert "runMobileModelAction" in src
    assert "activeModelFilterCount" in src
    assert 'key="`mobile-model-${m.id}`"' in src
    assert '<div class="hidden md:block overflow-x-auto">' in src
    assert "pb-[calc(1rem+env(safe-area-inset-bottom))]" in src


def test_tool_registry_and_script_list_use_mobile_cards_and_bottom_sheets():
    api_src = _read(TOOL_REG)
    assert "showMobileToolActionsSheet" in api_src
    assert "mobileActionTool" in api_src
    assert "runMobileToolAction" in api_src
    assert 'key="`mobile-tool-${t.id}`"' in api_src
    assert '<div class="hidden md:block overflow-x-auto">' in api_src

    script_src = _read(SCRIPT_LIST)
    assert "showMobileActionsSheet" in script_src
    assert "mobileActionScript" in script_src
    assert "runMobileScriptAction" in script_src
    assert 'key="`mobile-script-${tool.id || tool.name}`"' in script_src
    assert '<table class="hidden md:table w-full">' in script_src


def test_configs_logs_branding_and_redis_mobile_layouts():
    src = _read(SYS_CFG)
    # 参数配置：移动端补齐全局参数搜索 + 底部未保存条锁宽 + 隐藏重复的头部沙箱管理按钮 + 顶部工具条移动端隐藏 (⌘S)
    assert 'placeholder="搜索全部参数名或说明…"' in src
    assert "w-[calc(100vw-24px)] max-w-xl sm:w-auto" in src
    assert "mb-[env(safe-area-inset-bottom)] sm:mb-0" in src
    assert "hidden sm:inline-flex shrink-0 items-center gap-1.5 rounded-lg border border-primary/30" in src
    assert "overflow-y-auto overflow-x-hidden custom-scrollbar md:overflow-hidden" in src
    # 顶部重复保存按钮已收敛至底部唯一悬浮保存条，移动端仍隐藏 (⌘S) 后缀
    assert src.count('<span class="sm:hidden">{{ saving ? \'保存中...\' : \'保存变更\' }}</span>') == 1

    # 日志管理：移动端分区状态卡片化
    assert 'key="`mobile-part-${index}`"' in src
    assert '<div class="hidden md:block overflow-x-auto flex-1 min-h-[300px]">' in src

    # 系统诊断：Redis Master-Detail 切屏
    assert "backToMobileRedisList" in src
    assert "← Key 列表" in src

    # 品牌个性化：开关移动端左右同行、保存按钮移动端全宽
    assert "flex items-center justify-between gap-3 py-2 border-t border-gray-100" in src
    assert "inline-flex w-full sm:w-auto items-center justify-center" in src


def test_instances_broadcast_and_langfuse_mobile_refinements():
    inst_src = _read(INSTANCES)
    assert "opacity-100 transition hover:text-primary sm:text-gray-300 sm:opacity-0 sm:group-hover:opacity-100" in inst_src

    bc_src = _read(BROADCAST)
    assert "grid grid-cols-2 gap-2 sm:flex sm:flex-wrap" in bc_src
    assert "grid w-full grid-cols-2 gap-2 sm:flex sm:w-auto sm:items-center" in bc_src
    assert bc_src.count("whitespace-nowrap rounded-lg") >= 2

    lf_src = _read(LANGFUSE)
    assert "w-full sm:flex-1 sm:min-w-[16rem]" in lf_src
    assert "grid w-full grid-cols-2 gap-2 sm:flex sm:w-auto sm:flex-wrap sm:items-center sm:gap-3" in lf_src
    assert lf_src.count("whitespace-nowrap px-4 py-2") >= 4
