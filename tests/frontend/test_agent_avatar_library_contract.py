"""智能体头像图标库扩到 100 个的契约。

原型（2026-12-31）确认后落地，口径：
1. 18 个旧预设全部保留，扩到 100 个，分 6 个场景组（14 / 20 / 16 / 18 / 18 / 14）；
2. 图标全部是 `frontend/public/agent-avatars/` 下的短路径 SVG（< 4KB），不得内联 data URI；
3. 纯函数行为由 Node 真跑（见 `agent_avatar_library.mjs`），组件只负责交互；
4. 头像字段的常用区只渲染常用位，其余收进「更多」弹框；弹框确认才写回 `avatar_url`。
"""

import re
import shutil
import subprocess
import xml.etree.ElementTree as ET
from collections import Counter
from pathlib import Path

import pytest

pytestmark = pytest.mark.no_infrastructure

ROOT = Path(__file__).resolve().parents[2]
LIBRARY = ROOT / "frontend/src/utils/agentAvatarLibrary.ts"
PRESETS = ROOT / "frontend/src/utils/presetAgentAvatars.ts"
FIELD = ROOT / "frontend/src/components/agent/AgentAvatarField.vue"
PICKER = ROOT / "frontend/src/components/agent/AgentAvatarPickerModal.vue"
ASSET_DIR = ROOT / "frontend/public/agent-avatars"

RECORD_PATTERN = re.compile(
    r'\{ id: "([^"]+)", name: "([^"]+)", group: "([a-z]+)"(?:, isDefault: true)? \}'
)
LEGACY_IDS = (
    "default",
    "robot",
    "spark",
    "cyber",
    "scholar",
    "service",
    "analytics",
    "shield",
    "code",
    "creative",
    "writer",
    "translate",
    "legal",
    "finance",
    "medical",
    "devops",
    "marketing",
    "assistant",
)


def _run_node(script: str) -> str:
    proc = subprocess.run(
        ["node", "--experimental-strip-types", "--no-warnings", script],
        cwd=ROOT,
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    return proc.stdout


def _records() -> list[tuple[str, str, str]]:
    source = LIBRARY.read_text(encoding="utf-8")
    records = RECORD_PATTERN.findall(source)
    assert len(records) == 100, f"解析到 {len(records)} 条预设记录，期望 100"
    return records


def test_library_behaviour_runs_in_node():
    """分组过滤、搜索、选中判定、快选数量必须由 Node 真跑一遍。"""
    if shutil.which("node") is None:
        pytest.skip("需要 node 才能执行纯函数行为测试")
    output = _run_node("tests/frontend/agent_avatar_library.mjs")
    assert "agent_avatar_library: all assertions passed" in output


def test_preset_records_are_100_unique_avatars_in_six_groups():
    records = _records()
    ids = [record[0] for record in records]
    names = [record[1] for record in records]
    groups = Counter(record[2] for record in records)

    assert len(set(ids)) == 100, "id 重复会让两个头像同时高亮"
    assert len(set(names)) == 100, "名称重复会让用户无法区分"
    assert groups == Counter(
        {"official": 14, "tech": 20, "data": 16, "work": 18, "create": 18, "life": 14}
    )
    assert set(groups) == {"official", "tech", "data", "work", "create", "life"}
    for legacy_id in LEGACY_IDS:
        assert legacy_id in ids, f"原有预设不能丢：{legacy_id}"
    assert ids.count("default") == 1
    assert records[0][0] == "default"


def test_quick_slot_lists_twelve_existing_avatars_and_they_all_exist():
    source = LIBRARY.read_text(encoding="utf-8")
    block = re.search(
        r"export const QUICK_AGENT_AVATAR_IDS[^=]*=\s*\[(.*?)\];", source, re.S
    )
    assert block, "必须导出 QUICK_AGENT_AVATAR_IDS"
    quick_ids = re.findall(r"['\"]([^'\"]+)['\"]", block.group(1))
    ids = {record[0] for record in _records()}

    assert quick_ids == [
        "default",
        "robot",
        "spark",
        "cyber",
        "scholar",
        "service",
        "analytics",
        "shield",
        "code",
        "creative",
        "writer",
        "translate",
    ]
    assert len(set(quick_ids)) == 12
    assert set(quick_ids) <= ids, "常用位里的 id 必须都存在于预设"


def test_every_preset_has_a_short_static_svg_asset():
    records = _records()
    library_source = LIBRARY.read_text(encoding="utf-8")
    presets_source = PRESETS.read_text(encoding="utf-8")

    # 资源一律短路径，不允许把 SVG 塞进 data URI（会触发后端长度上限）
    assert "data:image" not in library_source
    assert "data:image" not in presets_source
    assert "AGENT_AVATAR_DIR = '/agent-avatars'" in library_source or 'AGENT_AVATAR_DIR = "/agent-avatars"' in library_source
    assert "MAX_AGENT_AVATAR_URL_LENGTH = 2048" in presets_source
    assert "PRESET_AGENT_AVATAR_RECORDS" in presets_source
    assert "agentAvatarUrl(record.id)" in presets_source
    assert "record.isDefault ? defaultAgentAvatarUrl : agentAvatarUrl(record.id)" in presets_source

    asset_count = 0
    for preset_id, _name, _group in records:
        if preset_id == "default":
            continue
        asset_path = ASSET_DIR / f"nanzi-agent-avatar-{preset_id}.svg"
        assert asset_path.is_file(), asset_path.name
        # 必须能解析成 SVG；public 资源按原样拷贝，<4KB 才不会触发 Vite 内联阈值
        root = ET.fromstring(asset_path.read_text(encoding="utf-8"))
        assert root.tag.endswith("svg"), asset_path.name
        assert asset_path.stat().st_size < 4096, asset_path.name
        asset_count += 1
        url = f"/agent-avatars/nanzi-agent-avatar-{preset_id}.svg"
        assert len(url) <= 255, "智能体头像字段上限是 255，预设路径必须远小于它"

    assert asset_count == 99, "官方默认用打包资源，其余 99 个走 public 静态资源"
    assert (ROOT / "frontend/src/assets/nanzi-agent-avatar.svg").is_file()


def test_picker_modal_wiring():
    assert PICKER.is_file(), "必须新增独立的图标选择弹框组件"
    source = PICKER.read_text(encoding="utf-8")

    # 浮层：Teleport 到 body、遮挡层点击关闭、可访问性
    for token in (
        '<Teleport to="body">',
        'role="dialog"',
        'aria-modal="true"',
        'aria-labelledby="agentAvatarPickerTitle"',
        '@click.self="emit(\'close\')"',
        'aria-label="搜索图标"',
        "在全部图标中查看",
        'data-avatar-option',
        'aria-pressed',
        "filterAgentAvatars(",
        "buildAgentAvatarGroupTabs(",
        "findAgentAvatarPresetIdByValue(",
        "getAgentAvatarGroupName(",
    ):
        assert token in source, f"弹框缺少契约片段：{token}"

    # Esc 必须在本层拦截，避免把背后的智能体编辑抽屉一并关掉
    assert '@keydown="handleKeydown"' in source
    assert "event.key === 'Escape'" in source
    assert "event.stopPropagation()" in source

    # 草稿态：点图标只改 draftId，确认才 emit；取消 / 关闭只 emit close
    assert "const draftId = ref<string | null>(null)" in source
    assert "emit('confirm', draftPreset.value.isDefault ? '' : draftPreset.value.url)" in source
    assert "emit('close')" in source

    # 焦点：打开时聚焦选中项（无选中则搜索框），关闭时归还；Tab 圈在弹框内；锁定背景滚动
    for token in (
        "previousActive",
        "document.body.style.overflow",
        "previousBodyOverflow",
        "event.key !== 'Tab'",
        "getFocusableElements",
        "focus({ preventScroll: true })",
        "gridRef.value?.querySelector",
    ):
        assert token in source, f"弹框焦点管理缺少契约片段：{token}"


def test_avatar_field_quick_row_and_more_entry():
    source = FIELD.read_text(encoding="utf-8")

    # 常用区只渲染常用位，不再把 100 个预设全部平铺
    assert 'v-for="preset in visibleQuickPresets"' in source
    assert 'v-for="preset in PRESET_AGENT_AVATARS"' not in source
    assert "QUICK_AGENT_AVATAR_IDS" in source
    assert "getVisibleAgentAvatarCount(" in source
    assert "ResizeObserver" in source
    assert "quickRowRef" in source

    # 「更多」：展示剩余数量；当前选择被收进「更多」时按钮带上缩略图与高亮
    assert "更多" in source
    assert "selectedHiddenQuickPreset" in source
    assert "hiddenQuickCount" in source
    assert "+{{ hiddenQuickCount }}" in source

    # 选择：常用位直接写回；弹框确认后才写回；默认项写空串以继承全局形象
    assert '@click="selectPreset(preset)"' in source
    assert "isAgentAvatarPresetSelected(" in source
    assert "<AgentAvatarPickerModal" in source
    assert "@confirm=\"handlePresetConfirmed\"" in source
    assert "avatarUrl.value = preset.isDefault ? '' : preset.url;" in source
    assert "avatarUrl.value = url;" in source

    # 既有能力不能丢：URL 输入 / 上传 / 裁剪 / 继承全局 / 真实长度上限
    for legacy in (
        "智能体头像",
        "未设置",
        "继承全局形象",
        "AvatarCropperModal",
        "useAgentAvatarUpload",
        "AGENT_AVATAR_URL_MAX_LENGTH",
        "rounded-xl border border-gray-200 bg-gray-50/70 p-3",
    ):
        assert legacy in source, f"头像字段既有契约不能回退：{legacy}"
