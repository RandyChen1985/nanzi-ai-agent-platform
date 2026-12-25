"""Provider presets for OpenAI-compatible model endpoints."""

from __future__ import annotations

from typing import Mapping
from urllib.parse import parse_qs, quote, urlsplit, urlunsplit


# These are SDK ``base_url`` values, not the full ``/chat/completions`` URL.
# Azure and arbitrary compatible gateways are intentionally left configurable.
MODEL_PROVIDER_DEFAULT_BASE_URLS: Mapping[str, str] = {
    "openai": "https://api.openai.com/v1",
    "deepseek": "https://api.deepseek.com",
    "kimi": "https://api.moonshot.cn/v1",
    "zhipu": "https://open.bigmodel.cn/api/paas/v4",
    "siliconflow": "https://api.siliconflow.cn/v1",
    "dashscope": "https://dashscope.aliyuncs.com/compatible-mode/v1",
    "volcengine": "https://ark.cn-beijing.volces.com/api/v3",
    "volces": "https://ark.cn-beijing.volces.com/api/v3",
    "ollama": "http://localhost:11434/v1",
}


def default_model_api_base_url(provider: str | None) -> str | None:
    """Return the official/default compatible endpoint for a provider."""

    return MODEL_PROVIDER_DEFAULT_BASE_URLS.get(str(provider or "").strip().lower())


def resolve_model_api_base_url(
    provider: str | None,
    configured_url: str | None,
) -> str | None:
    """Use a configured URL when present, otherwise use the provider preset."""

    normalized_url = (configured_url or "").strip()
    return normalized_url or default_model_api_base_url(provider)


def resolve_effective_llm_base_url(
    provider: str | None,
    configured_url: str | None,
    system_base_url: str | None = None,
) -> str | None:
    """Return the same base_url the LLM client will actually use.

    Priority mirrors ``AgentConfigProvider`` / ``get_llm_async``:
    model-level URL → system ``llm_base_url`` / env → provider preset.
    Credential host checks and runtime requests must share this one value.
    """
    configured = str(configured_url or "").strip()
    if configured:
        return configured
    fallback = str(system_base_url or "").strip()
    if fallback:
        return fallback
    return default_model_api_base_url(provider) or None


def resolve_effective_base_url_for_model(
    model_type: str | None,
    provider: str | None,
    configured_url: str | None,
    system_base_url: str | None = None,
    *,
    embedding_fallback_url: str | None = None,
) -> str | None:
    """按模型类型的真实运行时口径解析 base_url。

    LLM / multimodal 使用系统 ``llm_base_url`` 回退；STT 用 ``model URL →
    provider 默认``；Embedding 的存量 ``embed_source=''`` 路径还允许把
    ``embedding_fallback_url``（embed_api_url / llm_base_url）放在 provider 默认之前。
    """
    normalized_type = str(model_type or "").strip().lower()
    if normalized_type == "embedding":
        configured = str(configured_url or "").strip()
        if configured:
            return configured
        fallback = str(embedding_fallback_url or "").strip()
        if fallback:
            return fallback
        return default_model_api_base_url(provider) or None
    if normalized_type == "stt":
        return resolve_model_api_base_url(provider, configured_url)
    return resolve_effective_llm_base_url(provider, configured_url, system_base_url)


def resolve_effective_base_url_after_model_save(
    model_type: str | None,
    provider: str | None,
    configured_url: str | None,
    system_base_url: str | None = None,
    *,
    embedding_fallback_url: str | None = None,
) -> str | None:
    """草稿表单保存后的实际请求地址：create/update 会先补 provider 默认 URL。

    test-config / discover / 凭据候选必须与保存后的模型地址同口径，否则会出现
    测试走全局网关、保存后却固化供应商默认地址的错位。
    """
    persisted_url = resolve_model_api_base_url(provider, configured_url)
    return resolve_effective_base_url_for_model(
        model_type,
        provider,
        persisted_url,
        system_base_url,
        embedding_fallback_url=embedding_fallback_url,
    )


def azure_openai_request_config(
    configured_url: str | None,
    deployment_id: str,
) -> tuple[str, str]:
    """Build the Azure deployment URL and API version for the OpenAI SDK.

    The UI stores the resource endpoint and optionally accepts
    ``?api-version=...``. Azure uses the model registry's ``model_id`` as the
    deployment name, rather than sending it as a normal OpenAI model name.
    """

    raw_url = (configured_url or "").strip().rstrip("/")
    if not raw_url:
        raise ValueError("Azure OpenAI 需要填写资源 Endpoint")
    parsed = urlsplit(raw_url)
    query = parse_qs(parsed.query)
    api_version = (query.get("api-version") or ["2024-10-21"])[0]
    base_path = parsed.path.rstrip("/")
    # This is the SDK base URL. AgentScope/OpenAI appends
    # ``chat/completions`` when it performs a chat request.
    deployment_path = f"{base_path}/openai/deployments/{quote(deployment_id, safe='')}"
    base_url = urlunsplit((parsed.scheme, parsed.netloc, deployment_path, "", ""))
    return base_url, api_version


def azure_openai_responses_base_url(configured_url: str | None) -> str:
    """Build the Azure OpenAI v1 base URL used by the Responses API.

    Azure's Responses API is served from the resource-level ``/openai/v1``
    endpoint (not the deployment-scoped Chat Completions path).  The v1
    endpoint does not take the dated ``api-version`` query parameter; callers
    pass the deployment name in the request body as usual.
    """
    raw_url = (configured_url or "").strip()
    if not raw_url:
        raise ValueError("Azure OpenAI 需要填写资源 Endpoint")
    parsed = urlsplit(raw_url)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise ValueError("Azure OpenAI 资源 Endpoint 必须是有效的 HTTP/HTTPS 地址")

    path = parsed.path.rstrip("/")
    resource_path = path
    for suffix in (
        "/openai/v1/responses",
        "/openai/responses",
        "/openai/v1",
        "/openai",
    ):
        if path.endswith(suffix):
            resource_path = path[: -len(suffix)]
            break
    else:
        deployment_marker = "/openai/deployments/"
        marker_index = path.rfind(deployment_marker)
        if marker_index >= 0:
            resource_path = path[:marker_index]
    base_path = f"{resource_path}/openai/v1"
    return urlunsplit((parsed.scheme, parsed.netloc, base_path, "", ""))


def normalize_embedding_endpoint(configured_url: str | None) -> str:
    """Normalize embedding endpoint URL.

    - If URL ends with `/embeddings`, keep as-is.
    - If URL path ends with a version prefix (e.g. `/v1`, `/v2`, `/v3`, `/v4`,
      `/v1beta1`, `/v2alpha`), append only `/embeddings`.
    - Otherwise (e.g. root domain `https://api.openai.com`), append `/v1/embeddings`.
    """
    import re

    raw_url = (configured_url or "").strip().rstrip("/")
    if not raw_url:
        return ""
    if raw_url.endswith("/embeddings"):
        return raw_url

    parsed = urlsplit(raw_url)
    path = parsed.path.rstrip("/")
    if re.search(r"/v\d+(?:[a-zA-Z0-9_\.-]+)?$", path, re.IGNORECASE):
        new_path = f"{path}/embeddings"
    else:
        new_path = f"{path}/v1/embeddings"
    return urlunsplit((parsed.scheme, parsed.netloc, new_path, parsed.query, ""))


def normalize_audio_transcriptions_endpoint(configured_url: str | None) -> str:
    """规范化 OpenAI 兼容的语音转文字（/audio/transcriptions）端点地址。

    - 若已以 `/audio/transcriptions` 结尾，直接保留。
    - 若路径以版本号结尾（如 `/v1`、`/v2`、`/v3`、`/v4`），直接拼接 `/audio/transcriptions`。
    - 否则拼接 `/v1/audio/transcriptions`。
    """
    import re

    raw_url = (configured_url or "").strip().rstrip("/")
    if not raw_url:
        return ""

    parsed = urlsplit(raw_url)
    path = parsed.path.rstrip("/")
    if path.endswith("/audio/transcriptions"):
        return urlunsplit((parsed.scheme, parsed.netloc, path, parsed.query, ""))
    if re.search(r"/v\d+(?:[a-zA-Z0-9_\.-]+)?$", path, re.IGNORECASE):
        new_path = f"{path}/audio/transcriptions"
    else:
        new_path = f"{path}/v1/audio/transcriptions"
    return urlunsplit((parsed.scheme, parsed.netloc, new_path, parsed.query, ""))
