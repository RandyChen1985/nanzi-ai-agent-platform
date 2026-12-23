"""模型 API Key 的凭据引用：校验口径与解析入口。

这里锁的是最容易再退回去的几条边界：

* 只有「系统共享 + 凭据类型 + 单值 + 启用 model 场景 + 启用且未过期」的凭据可用；
* 有凭据引用就只解析凭据——失败抛 ``ModelCredentialError``，不能静默回落手填 key；
* 没有凭据引用时，仍走原来的 ``decrypt_model_api_key``；
* 轮换过渡期（新值过期但旧值仍在双写窗口）沿用凭据中心既有的过期语义。
"""

from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest

from app.services.ai import model_credential_resolver as resolver

pytestmark = pytest.mark.no_infrastructure


def test_effective_base_url_respects_model_type_runtime_precedence():
    from app.utils.model_providers import resolve_effective_base_url_for_model

    assert resolve_effective_base_url_for_model(
        "llm", "openai", None, "https://gateway.example/v1"
    ) == "https://gateway.example/v1"
    assert resolve_effective_base_url_for_model(
        "multimodal", "openai", None, "https://gateway.example/v1"
    ) == "https://gateway.example/v1"
    # Embedding strict registry 与 STT 不使用 LLM 的 system 回退，仍按模型地址/provider 默认。
    assert resolve_effective_base_url_for_model(
        "embedding", "openai", None, "https://gateway.example/v1"
    ) == "https://api.openai.com/v1"
    assert resolve_effective_base_url_for_model(
        "stt", "openai", None, "https://gateway.example/v1"
    ) == "https://api.openai.com/v1"
    assert resolve_effective_base_url_for_model(
        "embedding", "openai", "https://custom.example/v1", "https://gateway.example/v1"
    ) == "https://custom.example/v1"


def test_draft_effective_url_matches_what_save_persists():
    from app.utils.model_providers import resolve_effective_base_url_after_model_save

    assert resolve_effective_base_url_after_model_save(
        "llm", "openai", None, "https://gateway.example/v1"
    ) == "https://api.openai.com/v1"
    # 无 provider 默认值的 provider 才会回退到系统 llm_base_url。
    assert resolve_effective_base_url_after_model_save(
        "llm", "other", "", "https://gateway.example/v1"
    ) == "https://gateway.example/v1"


def test_embedding_legacy_fallback_url_overrides_provider_default():
    from app.utils.model_providers import resolve_effective_base_url_for_model

    assert resolve_effective_base_url_for_model(
        "embedding",
        "siliconflow",
        None,
        "https://gateway.example/v1",
        embedding_fallback_url="https://custom-gateway.corp/v1",
    ) == "https://custom-gateway.corp/v1"
    # 模型显式 URL 仍然优先于 legacy fallback。
    assert resolve_effective_base_url_for_model(
        "embedding",
        "siliconflow",
        "https://model.example/v1",
        "https://gateway.example/v1",
        embedding_fallback_url="https://custom-gateway.corp/v1",
    ) == "https://model.example/v1"


@pytest.mark.asyncio
async def test_embedding_legacy_fallback_is_read_only_for_empty_embed_source(monkeypatch):
    from app.services.config_service import ConfigService

    async def fake_get(key, default=None):
        values = {
            "embed_source": "",
            "embed_api_url": "https://custom-gateway.corp/v1",
            "llm_base_url": "https://gateway.example/v1",
        }
        return values.get(key, default)

    monkeypatch.setattr(ConfigService, "get", fake_get)
    assert (
        await resolver.get_embedding_legacy_fallback_base_url()
        == "https://custom-gateway.corp/v1"
    )

    async def registry_get(key, default=None):
        values = {
            "embed_source": "registry",
            "embed_api_url": "https://custom-gateway.corp/v1",
            "llm_base_url": "https://gateway.example/v1",
        }
        return values.get(key, default)

    monkeypatch.setattr(ConfigService, "get", registry_get)
    assert await resolver.get_embedding_legacy_fallback_base_url() == ""

    async def llm_fallback_get(key, default=None):
        values = {"embed_source": "", "embed_api_url": "", "llm_base_url": "https://gateway.example/v1"}
        return values.get(key, default)

    monkeypatch.setattr(ConfigService, "get", llm_fallback_get)
    assert await resolver.get_embedding_legacy_fallback_base_url() == "https://gateway.example/v1"


def _secret(**overrides):
    data = dict(
        id="sec-1",
        name="阿里云百炼 · 生产 Key",
        owner_scope="system",
        status="active",
        secret_type="credential",
        value_format="text",
        allowed_scenarios=["model"],
        allowed_hosts=["*"],
        expires_at=None,
        previous_expires_at=None,
        value_encrypted="cipher-current",
        previous_value_encrypted=None,
    )
    data.update(overrides)
    return SimpleNamespace(**data)


class _Session:
    def __init__(self, row):
        self.row = row
        self.requested = []

    async def get(self, model_cls, key):
        self.requested.append(key)
        return self.row


def test_usable_system_credential_passes_validation():
    assert resolver.model_credential_issue(_secret()) is None
    assert resolver.describe_model_credential(_secret()) == {
        "name": "阿里云百炼 · 生产 Key",
        "status": "active",
        "reason": None,
    }


@pytest.mark.parametrize(
    ("overrides", "needle"),
    [
        ({"status": "disabled"}, "已停用"),
        ({"owner_scope": "user"}, "系统共享"),
        ({"secret_type": "variable"}, "凭据"),
        ({"value_format": "json"}, "单值"),
        ({"allowed_scenarios": ["mcp"]}, "模型管理"),
        ({"value_encrypted": ""}, "没有可用"),
    ],
)
def test_unavailable_credentials_explain_the_reason(overrides, needle):
    issue = resolver.model_credential_issue(_secret(**overrides))
    assert issue is not None
    assert needle in issue
    meta = resolver.describe_model_credential(_secret(**overrides))
    assert meta["status"] == "unavailable"
    assert meta["reason"] == issue


def test_missing_credential_is_unavailable_not_usable():
    assert "已删除" in resolver.model_credential_issue(None)
    assert resolver.describe_model_credential(None)["status"] == "unavailable"


def test_expired_credential_without_rotation_window_is_unavailable():
    past = datetime.utcnow() - timedelta(minutes=1)
    assert resolver.model_credential_issue(_secret(expires_at=past)) == "已过期"


def test_rotated_previous_value_keeps_the_credential_live_in_window():
    now = datetime.utcnow()
    row = _secret(
        expires_at=now - timedelta(minutes=1),
        previous_expires_at=now + timedelta(minutes=10),
        previous_value_encrypted="cipher-previous",
    )
    assert resolver.model_credential_issue(row) is None
    assert resolver._pick_ciphertext(row, now) == "cipher-previous"


@pytest.mark.asyncio
async def test_resolve_uses_referenced_credential_value(monkeypatch):
    session = _Session(_secret())
    seen = []

    def fake_decrypt(ciphertext):
        seen.append(ciphertext)
        return "sk-from-credential"

    monkeypatch.setattr(resolver, "_decrypt_ciphertext", fake_decrypt)
    model = SimpleNamespace(
        api_key="old-manual",
        api_key_credential_id="sec-1",
        provider="openai",
        api_base_url="https://api.openai.com/v1",
    )

    value = await resolver.resolve_model_api_key(
        model, session=session, allow_external_host=True
    )

    assert value == "sk-from-credential"
    assert seen == ["cipher-current"]
    assert session.requested == ["sec-1"]


@pytest.mark.asyncio
async def test_resolve_raises_instead_of_falling_back_to_manual_key(monkeypatch):
    session = _Session(_secret(status="disabled"))
    monkeypatch.setattr(resolver, "_decrypt_ciphertext", lambda _: "should-not-run")
    model = SimpleNamespace(api_key="old-manual", api_key_credential_id="sec-1")

    with pytest.raises(resolver.ModelCredentialError) as error:
        await resolver.resolve_model_api_key(model, session=session)

    assert "已停用" in str(error.value)
    assert "阿里云百炼" in str(error.value)


@pytest.mark.asyncio
async def test_resolve_without_reference_keeps_manual_key_path(monkeypatch):
    monkeypatch.setattr(
        resolver,
        "decrypt_model_api_key",
        lambda stored: f"manual:{stored}",
    )
    model = SimpleNamespace(api_key="encrypted-manual", api_key_credential_id=None)

    value = await resolver.resolve_model_api_key(model, session=_Session(None))

    assert value == "manual:encrypted-manual"


@pytest.mark.asyncio
async def test_decrypt_failure_is_a_credential_error_not_a_silent_empty_key(monkeypatch):
    session = _Session(_secret())

    def boom(_ciphertext):
        raise ValueError("bad cipher")

    monkeypatch.setattr(resolver, "_decrypt_ciphertext", boom)
    model = SimpleNamespace(
        api_key=None,
        api_key_credential_id="sec-1",
        provider="openai",
        api_base_url="https://api.openai.com/v1",
    )

    with pytest.raises(resolver.ModelCredentialError) as error:
        await resolver.resolve_model_api_key(
            model, session=session, allow_external_host=True
        )

    assert "解密失败" in str(error.value)


def test_allowed_hosts_and_external_host_policy_are_enforced():
    # 白名单限定 api.openai.com：同域放行，任意第三方域名拒绝
    scoped = _secret(allowed_hosts=["api.openai.com"])
    assert resolver.model_credential_issue(scoped, target_url="https://api.openai.com/v1") is None
    evil_issue = resolver.model_credential_issue(scoped, target_url="https://evil.example/v1")
    assert evil_issue is not None
    assert "白名单" in evil_issue

    # 白名单为空：只允许内部地址，禁止公网
    internal_only = _secret(allowed_hosts=[])
    assert resolver.model_credential_issue(internal_only, target_url="http://localhost:11434/v1") is None
    pub_issue = resolver.model_credential_issue(internal_only, target_url="https://api.openai.com/v1")
    assert pub_issue is not None
    assert "白名单" in pub_issue

    # 平台关闭外部域名策略时，即使白名单写 * 也禁止外部域名
    ext_blocked = resolver.model_credential_issue(
        _secret(allowed_hosts=["*"]),
        target_url="https://api.openai.com/v1",
        allow_external_host=False,
    )
    assert ext_blocked is not None
    assert "外部域名" in ext_blocked


def test_allowed_hosts_uses_real_url_hostname_not_query_or_userinfo():
    """候选/保存/运行时共用的 resolver 必须按真实 hostname 校验白名单。"""
    wildcard = _secret(allowed_hosts=["*.trusted.example"])
    assert resolver.model_credential_issue(
        wildcard,
        target_url="https://evil.example?x=.trusted.example",
        check_host=True,
    ) is not None
    exact = _secret(allowed_hosts=["allowed.example"])
    assert resolver.model_credential_issue(
        exact,
        target_url="https://allowed.example:443@evil.example/v1",
        check_host=True,
    ) is not None


@pytest.mark.asyncio
async def test_resolve_runtime_hides_credential_name_when_expose_false():
    session = _Session(_secret(status="disabled", name="核心生产私钥"))
    model = SimpleNamespace(
        api_key=None,
        api_key_credential_id="sec-1",
        provider="openai",
        api_base_url="https://api.openai.com/v1",
    )
    with pytest.raises(resolver.ModelCredentialError) as error:
        await resolver.resolve_model_api_key(model, session=session, expose_credential_name=False)

    assert "核心生产私钥" not in str(error.value)
    assert "已停用" in str(error.value)


@pytest.mark.asyncio
async def test_resolve_rejects_empty_target_url_and_fails_closed_on_policy_error(monkeypatch):
    # 1) provider="other" 且 api_base_url 为空时不得跳过 allowed_hosts 直接返回明文
    session = _Session(_secret(allowed_hosts=["api.openai.com"]))
    monkeypatch.setattr(resolver, "_decrypt_ciphertext", lambda _: "sk-secret")
    model_no_url = SimpleNamespace(
        api_key=None,
        api_key_credential_id="sec-1",
        provider="other",
        api_base_url="",
    )
    with pytest.raises(resolver.ModelCredentialError) as err:
        await resolver.resolve_model_api_key(model_no_url, session=session)
    assert "未确定请求目标地址" in str(err.value)

    # 2) 读取平台外部域名策略抛异常时必须 fail-closed 返回 False
    async def boom_flags():
        raise RuntimeError("db down")

    monkeypatch.setattr(
        "app.services.secrets.resolver.SecretResolver._platform_flags",
        staticmethod(boom_flags),
    )
    assert await resolver._read_allow_external_host() is False


@pytest.mark.asyncio
async def test_blank_plaintext_from_credential_is_rejected(monkeypatch):
    session = _Session(_secret())
    monkeypatch.setattr(resolver, "_decrypt_ciphertext", lambda _: "   ")

    with pytest.raises(resolver.ModelCredentialError) as error:
        await resolver.resolve_model_credential_value(
            "sec-1",
            session=session,
            target_url="https://api.openai.com/v1",
            allow_external_host=True,
        )

    assert "没有可用" in str(error.value)


def test_credential_error_is_the_shared_credential_exception_type():
    """手填 Key 解密失败（utils 抛的也是 ModelCredentialError）要被同一处 except 兜住。"""

    from app.utils.model_credentials import ModelCredentialError as LegacyModelCredentialError

    assert resolver.ModelCredentialError is LegacyModelCredentialError


@pytest.mark.asyncio
async def test_manual_decrypt_failure_is_the_same_error_type(monkeypatch):
    from app.utils.model_credentials import ModelCredentialError as LegacyModelCredentialError

    def boom(_stored):
        raise LegacyModelCredentialError(
            "模型 API Key 密文无法解密，请检查 ENCRYPTION_KEY 或重新录入密钥"
        )

    monkeypatch.setattr(resolver, "decrypt_model_api_key", boom)
    model = SimpleNamespace(api_key="modelkey:v1:broken", api_key_credential_id=None)

    with pytest.raises(resolver.ModelCredentialError):
        await resolver.resolve_model_api_key(model)
