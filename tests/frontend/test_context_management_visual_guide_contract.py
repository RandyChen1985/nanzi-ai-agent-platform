"""契约：系统配置页「上下文管理 · 可视化说明」弹层与全量参数覆盖守卫。

本文件锁住以下不可回退的约束：
1. `configSchema.ts` 的 `agent_context` 分组所有配置键必须在 `contextManagementGuide.ts`
   里全部有对应图解定义（双向相等，防止后续新增配置项漏加图解）；
2. 入口按钮只在 `agent_context` 分组出现，且在移动端隐藏（`hidden sm:inline-flex`）；
3. 弹层严格只读，不引入 `axios`、不产生任何配置写请求；
4. 保留原有 4 个页签并新增「技能目录」页签、聊天端同名水位线（自动压缩触发线 / 请求输入上限）、痛点反查、
   4 幕情景控制、`prefers-reduced-motion`、无障碍语义与一键定位跳转接线。
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

pytestmark = pytest.mark.no_infrastructure

ROOT = Path(__file__).resolve().parents[2]
CONFIG_SCHEMA = ROOT / "frontend" / "src" / "constants" / "configSchema.ts"
GUIDE_DATA = ROOT / "frontend" / "src" / "constants" / "contextManagementGuide.ts"
GUIDE_MODAL = ROOT / "frontend" / "src" / "components" / "system" / "ContextManagementGuideModal.vue"
SYSTEM_CONFIG = ROOT / "frontend" / "src" / "views" / "SystemConfig.vue"
PROTOTYPE = ROOT / "prototypes" / "2026-12-16-context-management-visual-guide.html"


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def _extract_agent_context_keys_from_schema(schema: str) -> list[str]:
    body = schema.split("export const CONFIG_SECTIONS", 1)[1].split("export const CONFIG_ITEM_META", 1)[0]
    match = re.search(r"^  'agent_context': \[(.*?)^  \],", body, re.S | re.M)
    assert match is not None, "configSchema.ts 缺少 agent_context 分组"
    keys: list[str] = []
    for line in match.group(1).splitlines():
        if "items:" not in line:
            continue
        keys.extend(re.findall(r"'([a-z0-9_]+)'", line.split("items:", 1)[1]))
    return keys


def _extract_guide_param_keys(guide_data: str) -> list[str]:
    block = guide_data.split("export const CONTEXT_GUIDE_PARAMS", 1)[1].split(
        "export const CONTEXT_GUIDE_PARAM_KEYS", 1
    )[0]
    return re.findall(r"key:\s*'([a-z0-9_]+)'", block)


def test_guide_covers_every_agent_context_key_without_drift():
    """agent_context 分组的全部配置键必须与图解数据严格一致（零遗漏、零孤儿键）。"""
    schema_keys = _extract_agent_context_keys_from_schema(_read(CONFIG_SCHEMA))
    guide_keys = _extract_guide_param_keys(_read(GUIDE_DATA))
    assert len(schema_keys) == 14
    assert set(guide_keys) == set(schema_keys), (
        f"图解键与 configSchema.agent_context 不一致："
        f"缺少={set(schema_keys) - set(guide_keys)}, 多余={set(guide_keys) - set(schema_keys)}"
    )
    assert len(guide_keys) == len(set(guide_keys)), "图解数据中存在重复的 key"


def test_system_config_wires_guide_entry_only_for_agent_context():
    page = _read(SYSTEM_CONFIG)
    assert "ContextManagementGuideModal" in page
    assert "v-if=\"String(category) === 'agent_context'\"" in page
    assert "可视化说明" in page
    assert "contextGuideModalOpen = true" in page
    assert '@locate="handleLocateContextGuideKey"' in page
    assert "locateConfigKey(key, 'agent_context')" in page

    # 入口按钮在移动端隐藏、桌面端（sm+）展示，与同行「复制非默认摘要」按钮保持一致
    btn_block = page.split("v-if=\"String(category) === 'agent_context'\"", 1)[1].split("</button>", 1)[0]
    assert "hidden sm:inline-flex" in btn_block


def test_guide_modal_is_strictly_read_only():
    """可视化说明弹层绝不能引入网络客户端或发起配置写请求。"""
    modal = _read(GUIDE_MODAL)
    data = _read(GUIDE_DATA)
    for src in (modal, data):
        assert "axios" not in src
        assert ".put(" not in src
        assert ".post(" not in src
        assert "fetch(" not in src


def test_guide_modal_has_four_tabs_watermarks_units_and_controls():
    data = _read(GUIDE_DATA)
    modal = _read(GUIDE_MODAL)

    for label in ("全景一张图", "上下文预算", "历史压缩", "技能目录", "工具结果配额"):
        assert label in data

    # 水位线与聊天面板同名
    assert "自动压缩触发线" in modal
    assert "请求输入上限" in modal

    # 痛点反查 + 4 幕情景 + 上下主从分层 + 动画控制 + 定位跳转
    assert "按遇到的问题找参数" in modal
    assert "看一次会话全过程" in modal
    assert "常见现象：" in modal
    assert "演练步骤：" in modal
    assert "自动播一遍" in modal
    assert "上一步" in modal and "下一步" in modal and "重播" in modal
    assert "去配置页定位" in modal

    # 单位区分与未知/未加载兜底
    assert "unitType: 'token'" in data
    assert "unitType: 'char'" in data
    assert "未加载" in modal
    assert "未保存" in modal
    assert "listUnregisteredAgentContextKeys" in modal

    # 无障碍语义、全局 Escape、背景滚动锁、卡片键盘操作与减少动效
    assert 'role="dialog"' in modal
    assert 'aria-modal="true"' in modal
    assert 'role="tablist"' in modal
    assert 'role="tab"' in modal
    assert 'role="tabpanel"' in modal
    assert "prefers-reduced-motion" in modal
    assert "event.key === 'Escape'" in modal
    assert "window.addEventListener('keydown', handleWindowKeydown)" in modal
    assert "window.removeEventListener('keydown', handleWindowKeydown)" in modal
    assert "lockBodyScroll()" in modal and "unlockBodyScroll()" in modal
    assert "getClientRects().length > 0" in modal
    assert '@keydown.enter.self="toggleSingleKey(p.key)"' in modal

    # 清空/null 的已加载配置不得假装回显成默认值或字面量 "null"
    assert "if (rawValue === null) return '（空）'" in data
    assert "if (!trimmed) return '（空）'" in data
    # 层级必须压过未保存吸底保存条（z-[70]），避免修改参数后打开弹层被底部条穿模遮挡
    assert "z-[135]" in modal
    # 定位跳转时不得把焦点拉回触发按钮抢滚动
    assert "previousFocusedEl.value = null" in modal
    assert "preventScroll: true" in modal

    # 弹层打开时底层快捷键 ⌘S / ⌘K / / 不得穿透
    page = _read(SYSTEM_CONFIG)
    assert "if (contextGuideModalOpen.value) return" in page

    # ① 生效口径必须对齐后端：系统默认模型仍走 agent_context_max_tokens，显式指定/切换模型才用模型窗口
    assert "系统默认模型" in data
    assert "系统默认模型" in modal
    assert "智能体显式指定" in modal

    # 文案使用「单个聊天会话（Session）」，不再使用令人困惑的「桌面」隐喻
    assert "桌面" not in modal
    assert "桌面" not in data


def test_prototype_file_exists_for_reference():
    assert PROTOTYPE.is_file()
