from pathlib import Path
import shutil
import subprocess

import pytest


pytestmark = pytest.mark.no_infrastructure

ROOT = Path(__file__).resolve().parents[2]
MODEL_API = ROOT / "frontend/src/api/model.ts"
MODEL_REGISTRY = ROOT / "frontend/src/components/system/ModelRegistry.vue"
MODEL_REGISTRY_HELPERS = ROOT / "frontend/src/utils/modelRegistryHelpers.ts"


def test_model_api_declares_protocol_and_probe_diagnostics():
    source = MODEL_API.read_text(encoding="utf-8")

    assert "export type ModelApiProtocol = 'chat_completions' | 'responses'" in source
    assert source.count("api_protocol?: ModelApiProtocol") >= 4
    assert "http_status?: number | null" in source


def test_model_registry_shows_protocol_selector_and_detection_panel():
    source = MODEL_REGISTRY.read_text(encoding="utf-8")
    helper_source = MODEL_REGISTRY_HELPERS.read_text(encoding="utf-8")

    for text in (
        "接口协议",
        "检测协议",
        "重新检测",
        "Chat Completions",
        "Responses 只有部分模型与网关支持",
        "结果只对当前地址、模型和凭据有效",
        "「测试连接」始终按当前选择的协议请求。",
        "仅 Responses 可用",
        "无法判定，协议未更改",
    ):
        assert text in source or text in helper_source
    assert 'v-model="modelForm.api_protocol"' in source
    assert 'data-testid="model-api-protocol-field"' in source
    assert "modelApiProtocolProbeRows" in source
    assert "modelApiProtocolProbeVerdict" in source
    assert "isDefinitiveProtocolUnsupportedStatus" in helper_source


def test_model_registry_sends_protocol_for_form_save_and_test():
    source = MODEL_REGISTRY.read_text(encoding="utf-8")

    assert "const effectiveModelApiProtocol = computed<ModelApiProtocol>" in source
    assert "api_protocol: effectiveModelApiProtocol.value" in source
    assert source.count("api_protocol: protocolAtRequest") == 1
    assert "api_protocol: 'chat_completions'" in source
    assert "api_protocol: protocol" in source
    assert "const protocols: ModelApiProtocol[] = ['chat_completions', 'responses']" in source
    assert "http_status" in source


def test_model_registry_only_shows_protocol_for_llm_and_multimodal_models():
    source = MODEL_REGISTRY.read_text(encoding="utf-8")

    field_index = source.index('data-testid="model-api-protocol-field"')
    assert 'v-if="modelSupportsApiProtocol"' in source[
        max(0, field_index - 300) : field_index + 100
    ]


def test_protocol_probe_keeps_error_summary_and_only_trusts_backend_status():
    source = MODEL_REGISTRY.read_text(encoding="utf-8")
    start = source.index("const detectModelApiProtocols")
    end = source.index("const testCurrentModel", start)
    block = source[start:end]

    assert "String(data.message || '')" in block
    assert "message: providerErrorMessage(e)" in block
    assert "httpStatus: null" in block
    assert "e?.response?.status" not in block
    assert "row.errorSummary" in source


def test_test_connection_summary_uses_protocol_snapshot_from_request():
    source = MODEL_REGISTRY.read_text(encoding="utf-8")
    start = source.index("const testCurrentModel")
    end = source.index("const closeModelModal", start)
    block = source[start:end]

    assert "const protocolAtRequest: ModelApiProtocol" in block
    assert "api_protocol: protocolAtRequest" in block
    assert "formatModelApiProtocolLabel(protocolAtRequest)" in block
    assert "const supportsProtocolAtRequest" in block
    assert "protocolNote" in block


def test_protocol_probe_is_invalidated_when_component_unmounts_and_blocks_save():
    source = MODEL_REGISTRY.read_text(encoding="utf-8")
    start = source.index("const detectModelApiProtocols")
    end = source.index("const testCurrentModel", start)
    detect_block = source[start:end]

    assert "savingModel.value) return" in detect_block
    unmount_hook = source[source.index("onBeforeUnmount(() => {"):]
    assert "resetModelApiProtocolProbe()" in unmount_hook


def test_model_list_shows_protocol_and_collapses_row_actions_into_more_menu():
    source = MODEL_REGISTRY.read_text(encoding="utf-8")

    # 三种列表视图（移动端卡片、桌面卡片、桌面表格）都显示协议，非聊天模型不显示。
    assert source.count("协议 {{ formatModelApiProtocolLabel(m.api_protocol) }}") == 3
    assert source.count('v-if="isChatProtocolModelType(m.type)"') == 3
    assert "const isChatProtocolModelType" in source

    # 编辑 / 复制 / 删除不再直排在桌面操作栏，而是进入 ... 更多菜单。
    assert source.count("toggleModelActionMenu($event, m)") == 2
    assert 'aria-haspopup="menu"' in source
    assert "runModelAction('edit')" in source
    assert "runModelAction('clone')" in source
    assert "runModelAction('delete')" in source
    assert 'title="编辑模型"' not in source
    assert 'title="复制模型"' not in source

    # 移动端「更多」底部菜单也补上编辑，操作栏从四列收为三列。
    assert "runMobileModelAction('edit')" in source
    assert 'class="grid grid-cols-3 divide-x divide-gray-100 border-t border-gray-100 bg-white text-xs font-medium"' in source


@pytest.mark.skipif(shutil.which("node") is None, reason="需要 node 才能执行纯函数行为测试")
def test_model_api_protocol_probe_helpers_behaviour_via_node():
    runner = Path(__file__).resolve().parent / "model_api_protocol_helpers.mjs"
    result = subprocess.run(
        ["node", "--experimental-strip-types", "--no-warnings", str(runner)],
        cwd=ROOT,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr
    assert "ok" in result.stdout


def test_model_registry_sends_current_thinking_configuration_for_test_and_probe():
    source = MODEL_REGISTRY.read_text(encoding="utf-8")

    assert "const modelThinkingTestPayload" in source
    assert source.count("...modelThinkingTestPayload()") == 2
    assert "thinking_enable: Boolean(modelForm.value.thinking_enable)" in source
    assert "supported_reasoning_efforts: modelForm.value.supported_reasoning_efforts?.length" in source


def test_protocol_probe_uses_shared_decision_helpers():
    source = MODEL_REGISTRY.read_text(encoding="utf-8")
    helper_source = MODEL_REGISTRY_HELPERS.read_text(encoding="utf-8")

    assert "resolveModelApiProtocolProbeVerdict" in source
    assert "resolveModelApiProtocolSwitch(" in source
    assert "isDefinitiveProtocolUnsupportedStatus(" in helper_source


def test_protocol_change_invalidates_previous_test_state():
    source = MODEL_REGISTRY.read_text(encoding="utf-8")

    assert '@change="invalidateModelProtocolTestState"' in source
    start = source.index("const invalidateModelProtocolTestState")
    end = source.index("const detectModelApiProtocols", start)
    block = source[start:end]
    assert "clearDiagnostics()" in block
    assert "testedInCurrentEdit.value = false" in block
    assert "diagnosticOpSeq += 1" in block
    assert "testReqSeq += 1" in block
    assert "testingFormModel.value = false" in block

    detect_block = source[end:source.index("const testCurrentModel", end)]
    assert "invalidateModelProtocolTestState()" in detect_block

    context_start = source.index("const modelApiProtocolProbeContextKey")
    context_end = source.index("watch(modelApiProtocolProbeContextKey", context_start)
    context_block = source[context_start:context_end]
    assert "modelThinkingTestPayload()" in context_block


def test_thinking_controls_invalidate_previous_test_and_probe_context():
    source = MODEL_REGISTRY.read_text(encoding="utf-8")

    assert source.count('@change="invalidateModelProtocolTestState"') >= 5
    start = source.index("const handleReasoningEffortChange")
    block = source[start:source.index("const invalidateModelProtocolTestState", start)]
    assert "invalidateModelProtocolTestState()" in block


def test_model_id_change_invalidates_previous_test_state():
    source = MODEL_REGISTRY.read_text(encoding="utf-8")

    select_start = source.index("const selectDiscoveredModel")
    select_block = source[select_start:source.index("const DISCOVERED_TYPE_TONE", select_start)]
    assert "invalidateModelProtocolTestState()" in select_block

    model_id_input_start = source.index('v-model="modelForm.model_id"')
    model_id_input_block = source[model_id_input_start:model_id_input_start + 500]
    assert "invalidateModelProtocolTestState" in model_id_input_block


def test_protocol_probe_meta_does_not_claim_exactly_two_requests():
    source = MODEL_REGISTRY.read_text(encoding="utf-8")

    assert "2 次请求" not in source
    assert "2 个协议" in source


def test_model_drawer_takes_focus_when_opened():
    source = MODEL_REGISTRY.read_text(encoding="utf-8")

    assert 'ref="modelModalEl"' in source
    assert 'tabindex="-1"' in source
    assert "modelModalEl.value?.focus()" in source


def test_any_test_request_context_change_invalidates_previous_state():
    source = MODEL_REGISTRY.read_text(encoding="utf-8")

    watch_start = source.index("watch(modelApiProtocolProbeContextKey")
    watch_block = source[watch_start:source.index("const modelApiProtocolProbeRows", watch_start)]
    assert "invalidateModelProtocolTestState()" in watch_block
    assert "suppressModelTestInvalidation" in watch_block

    open_start = source.index("const openModelModal")
    open_block = source[open_start:source.index("const cloneModel", open_start)]
    assert "suppressModelTestInvalidation = true" in open_block
    assert "suppressModelTestInvalidation = false" in open_block


def test_model_modal_suppression_is_reset_on_open_failure_close_and_unmount():
    source = MODEL_REGISTRY.read_text(encoding="utf-8")

    open_start = source.index("const openModelModal =")
    open_block = source[open_start:source.index("const openModelModalInternal", open_start)]
    assert "try {" in open_block
    assert "catch (error)" in open_block
    assert "suppressModelTestInvalidation = false" in open_block
    assert "throw error" in open_block

    close_start = source.index("const closeModelModal")
    close_block = source[close_start:source.index("const openModelModal =", close_start)]
    assert "suppressModelTestInvalidation = false" in close_block

    unmount_start = source.index("onBeforeUnmount(")
    unmount_block = source[unmount_start:source.index("</script>", unmount_start)]
    assert "suppressModelTestInvalidation = false" in unmount_block


def test_model_type_change_invalidates_previous_test_state():
    source = MODEL_REGISTRY.read_text(encoding="utf-8")

    assert '@change="handleModelTypeChange"' in source
    assert "const handleModelTypeChange" in source
    start = source.index("const handleModelTypeChange")
    block = source[start:source.index("const detectModelApiProtocols", start)]
    assert "typeTouched.value = true" in block
    assert "invalidateModelProtocolTestState()" in block

    select_start = source.index("const selectDiscoveredModel")
    select_end = source.index("const DISCOVERED_TYPE_TONE", select_start)
    assert "invalidateModelProtocolTestState()" in source[select_start:select_end]


def test_model_action_menu_is_keyboard_accessible():
    source = MODEL_REGISTRY.read_text(encoding="utf-8")

    assert 'ref="modelActionMenuEl"' in source
    assert '@keydown="handleModelActionMenuKeydown"' in source
    assert "resolveModelActionMenuFocusIndex" in source
    assert 'aria-controls="model-action-menu"' in source
    assert 'id="model-action-menu"' in source
