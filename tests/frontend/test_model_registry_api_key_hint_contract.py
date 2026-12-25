"""模型配置页「复制后必须重新填密钥」契约测试。

复制模型时后端会清空 api_key（安全要求），但界面曾经仍然显示
「留空则使用系统默认密钥」，让用户以为留空可以沿用原密钥，接着在
「加载模型列表」上拿到一个 401 Invalid token。这里锁定三件事：
复制要显式告知密钥没带出、placeholder 要说真话、空 Key 不再白跑请求。
"""

from pathlib import Path

import pytest

pytestmark = pytest.mark.no_infrastructure

ROOT = Path(__file__).resolve().parents[2]
REGISTRY = ROOT / "frontend/src/components/system/ModelRegistry.vue"


def _registry_source() -> str:
    return REGISTRY.read_text(encoding="utf-8")


def test_clone_tracks_source_model_and_clears_saved_key_state():
    source = _registry_source()

    assert "const clonedFromModelName = ref('')" in source
    # 复制分支要记住来源名称（提示条里点名），并把「已配置」状态一起清掉
    assert "clonedFromModelName.value = model.name" in source
    assert "has_api_key: false" in source


def test_clone_modal_explains_that_api_key_is_not_copied():
    source = _registry_source()

    assert "这是一份复制出来的配置：API Key 不会被复制" in source
    assert "{{ clonedFromModelName }}" in source
    assert "都会被供应商以 401 拒绝" in source


def test_placeholder_only_promises_reuse_for_saved_models_with_a_key():
    source = _registry_source()

    assert "const canReuseSavedApiKey = computed(() => Boolean(" in source
    assert (
        "credentialStatusContextKey.value === currentCredentialTargetKey.value"
        in source
    ), "目标地址/供应商/类型改过之后，界面不能再承诺留空沿用旧 Key"
    assert "const apiKeyPlaceholder = computed(() => {" in source
    # 旧的「留空则使用系统默认密钥」在复制/新建场景是误导性承诺
    assert "留空则使用系统默认密钥" not in source
    assert "复制不会带出密钥，请粘贴该供应商的 API Key" in source
    assert "粘贴该供应商的 API Key（必填）" in source


def test_missing_key_is_reported_next_to_the_field():
    source = _registry_source()

    assert "const apiKeyMissing = computed(() => (" in source
    assert "尚未填写密钥。留空保存后，调用会退回系统默认密钥，通常与当前供应商不匹配。" in source
    assert "ref=\"apiKeyInputRef\"" in source
    # 新建表单一打开就报警会制造错觉：只有复制场景或真的点了加载列表才高亮
    assert "const apiKeyHighlighted = computed(() => (" in source
    assert "Boolean(clonedFromModelName.value) || apiKeyNeedsAttention.value" in source


def test_clone_action_toasts_immediately():
    source = _registry_source()

    assert "已复制配置，但 API Key 需要重新填写" in source
    assert "原模型的密钥不会带到新模型" in source


def test_discover_refuses_to_run_without_a_key():
    source = _registry_source()

    assert "if (apiKeyMissing.value && providerRequiresApiKey.value) {" in source
    # 复制场景的提示要指出「复制没有密钥」，而不是笼统地让人填 Key
    assert "复制出来的配置没有密钥，请先填写原模型的 API Key 再加载模型列表" in source
    assert "请先填写 API Key 再加载模型列表（留空不会使用系统默认密钥）" in source
    # 拦下来之后把焦点送到 Key 输入框，用户不用自己找
    assert "apiKeyInputRef.value?.focus()" in source


def test_discover_allows_keyless_ollama_and_local_gateways():
    source = _registry_source()

    assert "const API_KEY_OPTIONAL_PROVIDERS = new Set(['ollama', 'other'])" in source
    assert "const providerRequiresApiKey = computed(() =>" in source
    assert "粘贴该供应商的 API Key（本地/无鉴权网关可留空）" in source


def test_saving_without_a_key_warns_about_system_default_fallback():
    source = _registry_source()

    assert "创建成功，但没有填写 API Key：调用时会退回系统默认密钥，可能与该供应商不匹配" in source


def test_testing_without_a_key_says_which_key_will_be_used():
    source = _registry_source()

    assert "未填写 API Key：本次测试会退回系统默认密钥，通常与当前供应商不匹配" in source


def test_missing_key_messages_are_model_type_aware():
    source = _registry_source()

    assert "const modelTypeRuntimeUsesSystemDefaultKey = computed(() =>" in source
    assert "const modelTypeTestUsesSystemDefaultKey = computed(() =>" in source
    # Embedding 运行时回退与 STT 不回退要分开，不能两者共用一句文案
    assert "Embedding 运行时会回退到全局 Embedding / LLM 密钥" in source
    assert "创建成功，但没有填写 API Key：该模型类型不会回退到系统默认密钥" in source
    assert "本次测试不会使用系统默认密钥" in source
    # ollama / other 无鉴权网关的提示不能还要求补 Key
    assert "该供应商可留空（本地/无鉴权网关可不用填写）" in source
    assert "该供应商通常可留空" in source
    # 可选供应商上 LLM 测试仍可能走系统默认密钥，提示不能一律说“不带鉴权头”
    assert "若配置了系统默认密钥，本次测试会回退使用" in source
    # 可选供应商上创建 Embedding 模型也应区分「全局 Embedding / LLM 密钥」
    assert "若配置了全局 Embedding / LLM 密钥，调用会回退使用，否则会失败" in source
    # 复制模型填完 API Key 后，「加载模型列表」按钮 title 不能再误报缺密钥
    assert "apiKeyMissing && providerRequiresApiKey ? (clonedFromModelName ?" in source
