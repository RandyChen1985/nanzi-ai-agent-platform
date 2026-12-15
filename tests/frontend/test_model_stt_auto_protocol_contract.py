"""模型管理语音模型「静默自动适配协议」契约测试。

目标：不给用户协议选择，只按供应商自动选择上游协议并给一行提示：
- dashscope / volcengine → Chat Completions + input_audio
- Kimi → 不支持语音，提示并禁用测试/保存
- 其余 → OpenAI 标准 /audio/transcriptions
"""

from pathlib import Path

import pytest

pytestmark = pytest.mark.no_infrastructure

ROOT = Path(__file__).resolve().parents[2]
REGISTRY = ROOT / "frontend/src/components/system/ModelRegistry.vue"
STT_SERVICE = ROOT / "app/services/ai/stt_service.py"


def _registry_source() -> str:
    return REGISTRY.read_text(encoding="utf-8")


def _stt_source() -> str:
    return STT_SERVICE.read_text(encoding="utf-8")


def test_frontend_and_backend_share_auto_protocol_mapping():
    """前后端必须对同一供应商静默选择同一协议，防止前端提示与后端实际行为漂移。"""
    frontend = _registry_source()
    backend = _stt_source()

    assert "const STT_CHAT_COMPLETION_PROVIDERS = new Set(['dashscope', 'volcengine', 'volces'])" in frontend
    assert "const STT_UNSUPPORTED_PROVIDERS = new Set(['kimi', 'deepseek'])" in frontend
    assert 'STT_CHAT_COMPLETION_PROVIDERS = frozenset({"dashscope", "volcengine", "volces"})' in backend
    assert 'STT_UNSUPPORTED_PROVIDERS = frozenset({"kimi", "deepseek"})' in backend


def test_stt_form_shows_hint_without_protocol_choices():
    """STT 表单只展示一行自动适配提示，不再暴露协议下拉/协议卡片。"""
    source = _registry_source()

    assert "已自动适配该供应商的语音识别协议（Chat Completions +" in source
    assert "无需手动选择" in source
    assert "当前供应商暂不支持语音识别（STT / ASR）" in source
    # 没有新增协议选择控件
    assert "protocolSelect" not in source
    assert "protocol-cards" not in source
    assert "识别协议选择" not in source


def test_unsupported_stt_provider_blocks_test_and_save():
    """Kimi / DeepSeek 这类不支持语音的供应商：提示并禁用测试连接/保存，且函数体内补齐守卫。"""
    source = _registry_source()

    disabled_guard = "modelForm.type === 'stt' && sttProviderUnsupported"
    assert source.count(disabled_guard) >= 2
    assert '当前供应商不支持语音识别，请更换供应商' in source
    assert "if (modelForm.value.type === 'stt' && sttProviderUnsupported.value)" in source
    assert "if (modelType === 'stt' && sttProviderUnsupported.value)" in source


def test_model_list_protocol_label_follows_provider_auto_mapping():
    """列表/卡片里的识别协议回显必须跟随供应商自动适配，不能再硬编码 /audio/transcriptions。"""
    source = _registry_source()

    assert "const sttProtocolLabelFor = (provider?: string): string => {" in source
    assert "sttProtocolLabelFor(m.provider)" in source
    assert '<template v-if="m.type === \'stt\'">/audio/transcriptions</template>' not in source
    assert "return 'Chat Completions'" in source
    assert "return '不支持语音'" in source


def test_model_changes_sync_system_config_dropdowns_without_page_reload():
    """在模型管理新增/修改/启停/删除模型后，参数配置下拉（含默认语音模型）无需刷新页面即可选到最新模型。"""
    registry = _registry_source()
    system_config = (ROOT / "frontend/src/views/SystemConfig.vue").read_text(encoding="utf-8")

    assert "(e: 'models-changed'): void" in registry
    # 保存、启停、删除三处模型写操作都要发出 models-changed
    assert registry.count("emit('models-changed')") >= 3
    assert '<ModelRegistry @models-changed="fetchModelsForConfigs" />' in system_config
    # 切回「参数配置」Tab 时也静默刷新，并带并发序号防旧响应覆盖与卸载写入
    assert "watch(activeTab, (tab) => {" in system_config
    assert "if (tab === 'configs')" in system_config
    assert "let modelsFetchSeq = 0" in system_config
    assert "modelsFetchSeq += 1" in system_config
    # Embedding 模型被删除/停用后同步清理失效的 selectedEmbedModelId
    assert "watch(embeddingModelsForConfig, (list) => {" in system_config
