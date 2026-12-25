"""Embedding API client (OpenAI-compatible).

Uses system-wide embed_* config for all callers (memory, metadata, examples).
"""
import logging
from typing import List, Optional

import httpx

from app.services.config_service import ConfigService

logger = logging.getLogger(__name__)

EMBED_KEY_OPTIONAL_PROVIDERS = frozenset({"ollama", "other"})


class EmbeddingRegistryConnection(tuple):
    """保持既有四元组解包契约，同时携带解析后的自定义请求头。

    现有调用与测试都把 ``resolve_registry_connection`` 的返回值解包为
    ``(url, key, model, provider)``；直接改成五元组会打断所有调用方与既有
    monkeypatch。这里返回 tuple 子类，解包/相等比较仍按四元组，而真实调用
    可以额外读取 ``custom_headers``。
    """

    def __new__(
        cls,
        base_url: str,
        api_key: str,
        model: str,
        provider: Optional[str],
        custom_headers: Optional[dict[str, str]] = None,
    ):
        obj = super().__new__(cls, (base_url, api_key, model, provider))
        obj.custom_headers = dict(custom_headers or {})
        return obj


class EmbeddingClient:
    @staticmethod
    async def _resolve_credentials(use_global: bool = True) -> tuple[str, str, str]:
        """Resolve Embedding credentials from system config.

        ``use_global`` is retained for call-site compatibility; all paths now
        read ``embed_*`` (with LLM URL/Key fallback). Memory-specific
        ``memory_embedding_*`` keys are no longer consulted.
        """
        _ = use_global  # unused; kept for API compatibility
        base_url = (await ConfigService.get("embed_api_url") or "").strip()
        api_key = (await ConfigService.get("embed_api_key") or "").strip()
        model = (await ConfigService.get("embed_model_name") or "").strip() or "bge-m3"
        if not base_url:
            base_url = (await ConfigService.get("llm_base_url") or "").strip()
        if not api_key:
            api_key = (await ConfigService.get("llm_api_key") or "").strip()
        return base_url.rstrip("/"), api_key, model

    @staticmethod
    async def _lookup_registered_embedding_model(
        *,
        model_ref: str = "",
        model_record_id: Optional[str] = None,
    ):
        """按记录主键（可选）或 model_id/名称查找已启用的模型管理记录。"""
        from app.services.ai.model_registry import (
            ModelDisabledError,
            lookup_registered_model,
        )

        record_id = str(model_record_id or "").strip()
        if record_id:
            from sqlalchemy import select

            from app.core.orm import AsyncSessionLocal
            from app.models.ai_model import AIModel

            async with AsyncSessionLocal() as session:
                result = await session.execute(
                    select(AIModel).where(AIModel.id == record_id)
                )
                record = result.scalars().first()
            if record is not None:
                if not bool(getattr(record, "is_active", False)):
                    raise ModelDisabledError(
                        str(getattr(record, "model_id", "") or getattr(record, "name", "") or record_id)
                    )
                return record
            # 若主键没查到，继续按 model_ref 回退查找

        if model_ref:
            return await lookup_registered_model(model_ref)
        return None

    @staticmethod
    async def resolve_registry_connection(
        *,
        model_ref: str = "",
        model_record_id: Optional[str] = None,
        fallback_url: str = "",
        fallback_key: str = "",
        strict: bool = False,
    ) -> tuple[str, str, str, Optional[str]]:
        """解析模型管理中的 Embedding 模型接入地址与密钥（支持凭据中心）。

        ``strict=True`` 用于显式 ``embed_source='registry'``：找不到模型时直接报错，
        不会悄悄退回手填配置；凭据失效（``ModelCredentialError``）在任何模式下都直接抛出。
        """
        from app.services.ai.model_credential_resolver import (
            ModelCredentialError,
            resolve_model_api_key,
        )
        from app.services.ai.model_registry import ModelRegistryError
        from app.utils.model_providers import default_model_api_base_url

        registered = None
        try:
            registered = await EmbeddingClient._lookup_registered_embedding_model(
                model_ref=model_ref,
                model_record_id=model_record_id,
            )
        except (ModelRegistryError, ModelCredentialError):
            raise
        except Exception as exc:
            if strict:
                raise RuntimeError(f"读取模型管理 Embedding 配置失败：{exc}") from exc
            # Registry lookup is additive for legacy global settings;
            # an unavailable registry must not break those existing settings.
            logger.debug("Embedding model registry lookup unavailable: %s", exc)
            return EmbeddingRegistryConnection(
                fallback_url, fallback_key, model_ref, None, {}
            )

        if registered is None:
            if strict:
                raise RuntimeError(
                    f"未在模型管理中找到已启用的 Embedding 模型：{model_ref or model_record_id or '未选择'}"
                )
            return EmbeddingRegistryConnection(
                fallback_url, fallback_key, model_ref, None, {}
            )

        if getattr(registered, "type", None) != "embedding":
            raise RuntimeError(f"模型不是 Embedding 类型：{model_ref or getattr(registered, 'model_id', '')}")

        resolved_model = str(getattr(registered, "model_id", model_ref) or model_ref).strip()
        provider = getattr(registered, "provider", None)
        provider_default_url = default_model_api_base_url(provider) or ""
        if strict:
            resolved_url = (
                getattr(registered, "api_base_url", None)
                or provider_default_url
                or fallback_url
                or ""
            ).strip().rstrip("/")
        else:
            # 存量未指定来源（embed_source=''）保留既有优先级：
            # 模型管理显式 api_base_url > 全局手填/LLM fallback_url > 供应商默认地址，
            # 防止模型管理留空 URL 时供应商默认地址覆盖掉自定义网关。
            resolved_url = (
                getattr(registered, "api_base_url", None)
                or fallback_url
                or provider_default_url
                or ""
            ).strip().rstrip("/")
        try:
            resolved_key = await resolve_model_api_key(
                registered,
                target_url=resolved_url or None,
                expose_credential_name=False,
            )
        except (ModelRegistryError, ModelCredentialError):
            raise
        if not resolved_key and not strict:
            resolved_key = fallback_key
        from app.services.ai.model_custom_headers import resolve_model_custom_headers

        custom_headers = await resolve_model_custom_headers(
            getattr(registered, "custom_headers", None),
            target_url=resolved_url or None,
            model_ref=resolved_model,
        )
        return EmbeddingRegistryConnection(
            resolved_url,
            (resolved_key or "").strip(),
            resolved_model,
            provider,
            custom_headers,
        )

    @staticmethod
    async def embed_text(text: str, use_global: bool = True) -> List[float]:
        embed_source = str(await ConfigService.get("embed_source") or "").strip().lower()
        provider = None
        custom_headers: dict[str, str] = {}

        # registry：严格走模型管理与凭据解析，且不把空的 embed_model_name 悄悄兜底成 bge-m3；
        # manual：严格使用手填的 embed_*（不回退 llm_base_url/llm_api_key，允许无鉴权本地网关留空 Key）；
        # 空串（存量环境）：沿用兼容行为，先尝试匹配模型管理再回退全局/LLM 配置。
        if embed_source == "registry":
            configured_model = (await ConfigService.get("embed_model_name") or "").strip()
            connection = await EmbeddingClient.resolve_registry_connection(
                model_ref=configured_model,
                strict=True,
            )
            base_url, api_key, model, provider = connection
            custom_headers = getattr(connection, "custom_headers", {}) or {}
        elif embed_source == "manual":
            base_url = (await ConfigService.get("embed_api_url") or "").strip().rstrip("/")
            api_key = (await ConfigService.get("embed_api_key") or "").strip()
            model = (await ConfigService.get("embed_model_name") or "").strip() or "bge-m3"
        else:
            base_url, api_key, model = await EmbeddingClient._resolve_credentials(use_global)
            connection = await EmbeddingClient.resolve_registry_connection(
                model_ref=model,
                fallback_url=base_url,
                fallback_key=api_key,
                strict=False,
            )
            base_url, api_key, model, provider = connection
            custom_headers = getattr(connection, "custom_headers", {}) or {}

        provider_key = str(provider or "").strip().lower()
        key_optional = embed_source == "manual" or provider_key in EMBED_KEY_OPTIONAL_PROVIDERS
        if not base_url or (not api_key and not key_optional):
            raise RuntimeError(
                "Embedding API 未配置：请在系统配置中配置全局 Embedding URL 与 Key"
            )

        from app.utils.model_providers import normalize_embedding_endpoint

        url = normalize_embedding_endpoint(base_url)

        payload = {"model": model, "input": text}
        builtin_headers: dict[str, str] = {"Content-Type": "application/json"}
        request_url = url
        if provider_key == "azure":
            from app.utils.model_providers import azure_openai_request_config

            chat_url, api_version = azure_openai_request_config(base_url, model)
            request_url = f"{chat_url.rstrip('/')}/embeddings"
            request_url = f"{request_url}?api-version={api_version}"
            if api_key:
                builtin_headers["api-key"] = api_key
        elif api_key:
            builtin_headers["Authorization"] = f"Bearer {api_key}"

        from app.services.ai.model_custom_headers import merge_headers_preserving_builtin

        headers = merge_headers_preserving_builtin(custom_headers, builtin_headers)

        async with httpx.AsyncClient(timeout=60.0) as client:
            resp = await client.post(request_url, json=payload, headers=headers)
            resp.raise_for_status()
            data = resp.json()

        items = data.get("data") or []
        if not items:
            raise RuntimeError("Embedding API 返回空 data")
        embedding = items[0].get("embedding")
        if not embedding:
            raise RuntimeError("Embedding API 返回无 embedding 字段")
        return [float(x) for x in embedding]

    @staticmethod
    async def get_dimensions(use_global: bool = True) -> int:
        """Return configured embedding dimensions from system ``embed_dimensions``."""
        _ = use_global  # unused; kept for API compatibility
        dim_str = await ConfigService.get("embed_dimensions")
        if dim_str and str(dim_str).isdigit():
            return int(dim_str)
        return 1024
