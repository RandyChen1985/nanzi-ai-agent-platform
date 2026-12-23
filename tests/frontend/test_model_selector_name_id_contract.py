"""方案 A：模型选择器「模型名称主显示 + 小号 model_id 辅助」的接线契约。

用户确认的展示口径：
- 菜单：第一行模型名称（主），下一行小号等宽 model_id；名称与 ID 相同时不重复；
- 版本配置的宽触发器保留「名称 + 小号 ID」同行；
- 对话输入框位置窄，触发器只显示模型名称，但菜单里仍要显示 model_id；
- 搜索同时匹配名称与 ID，命中片段需要高亮。
"""

from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
MODEL_SELECT = ROOT / "frontend/src/components/common/ModelSelect.vue"
DRAWER = ROOT / "frontend/src/components/agent/AgentVersionEditorDrawer.vue"
CHAT_INPUT = ROOT / "frontend/src/components/embed/ChatInput.vue"


def test_version_editor_requests_model_id_for_both_model_pickers():
    source = DRAWER.read_text(encoding="utf-8")
    model_step = source[source.index("versionConfigStep === 'model'"):source.index("<!-- Step 2: Tools -->")]

    assert model_step.count("<ModelSelect") == 2
    assert model_step.count("show-model-id") == 2, "编排/合成两个下拉都要走「名称 + 小号 ID」展示"


def test_model_select_menu_uses_name_primary_id_secondary_and_search_highlight():
    source = MODEL_SELECT.read_text(encoding="utf-8")

    assert "modelDisplayInfo" in source
    assert "highlightMatchSegments" in source
    # 菜单模型行拆出名称 / meta / model_id 三层，而不是把名称与 ID 拼成一个括号字符串
    assert "option.displayName" in source
    assert "option.meta" in source
    assert "option.modelId" in source
    # 窄触发器用独立的当前模型展示信息；只有 showModelId 的宽场景才显示 ID
    assert "currentDisplay" in source
    assert "showModelId" in source
    # 列表变高后按实际可用空间定高/定方向，避免在视口底部被裁掉
    assert "resolveModelMenuPlacement" in source
    assert "maxHeight" in source
    # 输入搜索词后要重置键盘高亮项，否则缩小后的列表里没有可回车选中的项
    assert "resolveModelSearchActiveIndex" in source


def test_chat_input_model_menu_shows_small_id_but_trigger_stays_name_only():
    source = CHAT_INPUT.read_text(encoding="utf-8")

    assert "modelDisplayInfo" in source
    assert "highlightMatchSegments" in source
    # 菜单项增加小号 ID 行；触发器仍渲染 modelLabel（只取名称）
    assert "modelDisplayOf(model).modelId" in source
    assert "{{ modelLabel }}" in source
    assert 'placeholder="搜索模型名称或 ID…"' in source
