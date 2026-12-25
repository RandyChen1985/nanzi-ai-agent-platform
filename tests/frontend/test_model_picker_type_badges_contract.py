"""模型下拉类型徽章契约（方案 A：右侧文字徽章 + 选中自动填类型）。

锁定四件事：
1. 推断逻辑在纯函数 `inferModelType()` 里，且**顺序即优先级**（语音 → 向量 → 多模态 → LLM 兜底）；
2. 发现模型下拉每行都渲染类型徽章，配色走 `modelRoleBadgeClass(tone)` 而不是硬编码；
3. 选中模型时按推断结果自动填「模型类型」，但**用户手动改过就不再覆盖**；
4. 打开弹窗会重置「手动改过」标记，避免上一轮编辑影响下一次。

为什么只能推断：上游 `/v1/models` 标准字段只有 `id / object / created / owned_by`；
部分网关多给 `supported_endpoint_types`，但实测不可靠（yovole 上 30 个模型全是
`["openai"]`，连 `bge-m3`、`qwen3-asr-1.7b` 也是）。所以徽章是启发式提示，
允许误判，用户仍可在「模型类型」下拉里改。
"""

from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
HELPERS = ROOT / "frontend" / "src" / "utils" / "modelRegistryHelpers.ts"
MODEL_REGISTRY = ROOT / "frontend" / "src" / "components" / "system" / "ModelRegistry.vue"


def test_inference_rules_are_ordered_and_documented():
    source = HELPERS.read_text(encoding="utf-8")

    assert "export function inferModelType(" in source
    assert "export const MODEL_TYPE_RULES" in source
    # 顺序即优先级：先语音，再向量，再多模态
    stt_at = source.index("type: 'stt'")
    embedding_at = source.index("type: 'embedding'")
    multimodal_at = source.index("type: 'multimodal'")
    assert stt_at < embedding_at < multimodal_at
    # 未命中兜底 LLM 且 matched=false —— 这是「不自动填类型」的依据
    assert "matched: false" in source
    assert "未命中任何规则" in source


def test_discovered_list_renders_type_badge_through_tone_palette():
    source = MODEL_REGISTRY.read_text(encoding="utf-8")
    helpers_source = HELPERS.read_text(encoding="utf-8")

    # 每行一个徽章，label + tone 来自「每行只推断一次」的视图模型（模板里不再调函数）
    assert "discoveredModelOptions" in source
    assert "v-for=\"option in discoveredModelOptions\"" in source
    assert "{{ option.typeLabel }}" in source
    assert ':class="modelRoleBadgeClass(option.typeTone)"' in source
    assert "discoveredTypeBadge" not in source
    # 自动填类型只覆盖向量 / 语音；多模态只标徽章（常被直接当对话模型用）
    assert "MODEL_TYPE_AUTO_FILL" in helpers_source
    assert "'embedding'," in helpers_source and "'stt'," in helpers_source

    # 四种类型都要有配色（复用角色角标色板，不新增硬编码颜色）
    assert "DISCOVERED_TYPE_TONE" in source
    assert "llm: 'primary'" in source
    assert "multimodal: 'violet'" in source
    assert "embedding: 'emerald'" in source
    assert "stt: 'cyan'" in source
    # 推断说明挂在 title 上，误判时鼠标悬停能看依据
    assert ':title="option.typeTitle"' in source


def test_selecting_discovered_model_fills_type_unless_user_touched_it():
    source = MODEL_REGISTRY.read_text(encoding="utf-8")

    assert "const typeTouched = ref(false)" in source
    # 守卫：命中规则 + 该类型适合自动填 + 用户没手动改过，三个条件都满足才填
    assert "const guess = inferModelType(option.model_id)" in source
    assert "if (shouldAutoFillModelType(guess) && !typeTouched.value)" in source
    assert "modelForm.value.type = guess.type" in source
    # 用户改类型即置位
    assert '@change="handleModelTypeChange"' in source
    # 每次打开弹窗重置，避免上一轮编辑影响下一次
    assert source.count("typeTouched.value = false") >= 1
    # 先选 STT/Embedding 被自动切类型后，改选普通 LLM 时应自动恢复初始类型，不能单向粘滞
    assert "const initialModelType = ref('llm')" in source
    assert "const typeAutoFilled = ref(false)" in source
    assert "else if (!typeTouched.value && typeAutoFilled.value)" in source
    assert "modelForm.value.type = initialModelType.value" in source
    # 桌面表格视图不能把已配 context_size 的 Embedding 模型参数列隐藏成空白
    assert "m.type !== 'stt' && m.context_size" in source
    assert "m.type === 'embedding' ? '上下文' : '输入'" in source
