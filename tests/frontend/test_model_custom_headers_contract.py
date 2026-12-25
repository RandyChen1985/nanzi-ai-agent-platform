from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
MODEL_API = ROOT / "frontend/src/api/model.ts"
MODEL_REGISTRY = ROOT / "frontend/src/components/system/ModelRegistry.vue"
EDITOR = ROOT / "frontend/src/components/system/ModelCustomHeadersEditor.vue"
HELPERS = ROOT / "frontend/src/utils/modelCustomHeaders.ts"


def test_api_types_carry_custom_headers_on_model_payloads():
    source = MODEL_API.read_text(encoding="utf-8")

    assert "export interface AIModelCustomHeader" in source
    assert source.count("custom_headers?: AIModelCustomHeader[]") >= 5


def test_model_registry_has_four_collapsible_sections_and_header_editor():
    source = MODEL_REGISTRY.read_text(encoding="utf-8")

    for section in ("supplier", "identity", "reasoning", "headers"):
        assert f"collapsedModelSections.{section}" in source
    assert "toggleAllModelSections" in source
    assert "折叠全部" in source and "展开全部" in source
    assert "分区 4：自定义请求头" in source
    assert '<ModelCustomHeadersEditor' in source
    assert 'v-model="customHeaderRows"' in source
    assert ':credential-params="modelCredentialTargetParams"' in source


def test_protocol_probe_context_and_invalidation_track_custom_headers():
    source = MODEL_REGISTRY.read_text(encoding="utf-8")
    start = source.index("const modelApiProtocolProbeContextKey")
    block = source[start:source.index("]))", start)]

    assert "customHeadersPayload.value" in block
    assert "customHeadersLoadError" in source
    assert "resetUnreadableCustomHeaders" in source
    assert "已配置 · 读取失败" in source
    assert "custom_headers_error" in MODEL_API.read_text(encoding="utf-8")


def test_custom_headers_are_sent_with_save_test_probe_and_discover():
    source = MODEL_REGISTRY.read_text(encoding="utf-8")

    assert source.count("custom_headers: customHeadersPayload.value") >= 4
    assert "const customHeadersPayload = computed" in source
    assert "serializeCustomHeaderRows(customHeaderRows.value)" in source
    assert "ensureCustomHeadersValid()" in source
    assert "customHeaderRowsFromModel(model.custom_headers)" in source


def test_header_editor_supports_manual_context_and_credential_sources():
    source = EDITOR.read_text(encoding="utf-8")
    helpers = HELPERS.read_text(encoding="utf-8")

    assert "<McpHeaderSourceMenu" in source
    assert "<McpContextAttrPicker" in source
    assert "<CredentialPicker" in source
    assert '@update:model-value="setCredentialId(row, $event)"' in source
    assert 'picker-endpoint="/api/portal/models/credential-options"' in source
    assert "isModelCredentialEligible" in source
    assert "固定值 · 非 ASCII 会编码发送" in source
    assert "原样发送" not in source
    assert "运行时取值：" in source
    assert "运行时注入 · 不在配置中落明文" in source
    assert "validateCustomHeaderRows" in helpers
    assert "serializeCustomHeaderRows" in helpers


def test_frontend_reserved_header_list_blocks_host_and_hop_by_hop_headers():
    source = HELPERS.read_text(encoding="utf-8")
    start = source.index("const RESERVED_HEADER_NAMES = new Set([")
    block = source[start:source.index("])", start)]

    for name in (
        "'host'",
        "'connection'",
        "'keep-alive'",
        "'proxy-authorization'",
        "'te'",
        "'trailer'",
        "'upgrade'",
    ):
        assert name in block
