"""Unit tests for global Embedding configuration, fallback strategies, and connection testing."""
import pytest
from unittest.mock import AsyncMock, patch, MagicMock
from app.services.ai.embedding_client import EmbeddingClient
from app.api.portal.endpoints.system import test_connection as system_test_connection, EmbedConnectionTestPayload

pytestmark = pytest.mark.no_infrastructure

@pytest.mark.asyncio
async def test_resolve_credentials_global_configured():
    # Test case: Global config is fully provided
    async def mock_config_get(key, default=None):
        configs = {
            "embed_api_url": "https://global-embed.yovole.com/v1",
            "embed_api_key": "global-key",
            "embed_model_name": "global-model-v1"
        }
        return configs.get(key, default)

    with patch("app.services.ai.embedding_client.ConfigService.get", side_effect=mock_config_get):
        url, key, model = await EmbeddingClient._resolve_credentials(use_global=True)
        assert url == "https://global-embed.yovole.com/v1"
        assert key == "global-key"
        assert model == "global-model-v1"

@pytest.mark.asyncio
async def test_resolve_credentials_memory_path_uses_global():
    # Memory callers (historically use_global=False) now also read system embed_*
    async def mock_config_get(key, default=None):
        configs = {
            "embed_api_url": "https://global-embed.yovole.com/v1",
            "embed_api_key": "global-key",
            "embed_model_name": "global-model-v1",
            "llm_base_url": "https://should-not-use.example/v1",
            "llm_api_key": "llm-key",
        }
        return configs.get(key, default)

    with patch("app.services.ai.embedding_client.ConfigService.get", side_effect=mock_config_get):
        url, key, model = await EmbeddingClient._resolve_credentials(use_global=False)
        assert url == "https://global-embed.yovole.com/v1"
        assert key == "global-key"
        assert model == "global-model-v1"

@pytest.mark.asyncio
async def test_resolve_credentials_ignores_memory_embedding_keys():
    # Even if memory_embedding_* exist, they must not be used
    async def mock_config_get(key, default=None):
        configs = {
            "llm_base_url": "https://llm-base.yovole.com/v1",
            "llm_api_key": "llm-key",
            "embed_model_name": "fallback-global-model",
        }
        return configs.get(key, default)

    with patch("app.services.ai.embedding_client.ConfigService.get", side_effect=mock_config_get):
        # MemoryConfigService import was removed; ensure resolve still works via LLM fallback
        url, key, model = await EmbeddingClient._resolve_credentials(use_global=True)
        assert url == "https://llm-base.yovole.com/v1"
        assert key == "llm-key"
        assert model == "fallback-global-model"

@pytest.mark.asyncio
async def test_resolve_credentials_global_fallback_llm():
    # Test case: Global URL/Key empty, fallback to LLM config
    async def mock_config_get(key, default=None):
        configs = {
            "llm_base_url": "https://llm-base.yovole.com/v1",
            "llm_api_key": "llm-key",
            "embed_model_name": "fallback-global-model"
        }
        return configs.get(key, default)

    with patch("app.services.ai.embedding_client.ConfigService.get", side_effect=mock_config_get):
        url, key, model = await EmbeddingClient._resolve_credentials(use_global=True)
        assert url == "https://llm-base.yovole.com/v1"
        assert key == "llm-key"
        assert model == "fallback-global-model"

@pytest.mark.asyncio
async def test_get_dimensions_global():
    # Test case: Global dimensions configured
    async def mock_config_get(key, default=None):
        if key == "embed_dimensions":
            return "512"
        return None

    with patch("app.services.ai.embedding_client.ConfigService.get", side_effect=mock_config_get):
        dim = await EmbeddingClient.get_dimensions(use_global=True)
        assert dim == 512

@pytest.mark.asyncio
async def test_get_dimensions_memory_path_uses_global():
    async def mock_config_get(key, default=None):
        if key == "embed_dimensions":
            return "1024"
        return None

    with patch("app.services.ai.embedding_client.ConfigService.get", side_effect=mock_config_get):
        dim = await EmbeddingClient.get_dimensions(use_global=False)
        assert dim == 1024

@pytest.mark.asyncio
async def test_get_dimensions_global_fallback_default():
    # Test case: No configs, fallback to 1024
    async def mock_config_get(key, default=None):
        return None

    with patch("app.services.ai.embedding_client.ConfigService.get", side_effect=mock_config_get):
        dim = await EmbeddingClient.get_dimensions(use_global=True)
        assert dim == 1024

@pytest.mark.asyncio
async def test_global_embed_connection_api():
    # Test connection endpoint logic for global_embed
    payload = EmbedConnectionTestPayload(
        # 这个旧用例模拟存量兼容模式：显式传空串才走 payload+llm 回退；
        # 省略 source 的语义是继承库里的显式配置，见下方新增用例。
        embed_source="",
        embed_api_url="https://test-conn-embed.yovole.com",
        embed_api_key="test-conn-key",
        embed_model_name="test-conn-model"
    )

    mock_resp = MagicMock()
    mock_resp.raise_for_status = MagicMock()
    mock_resp.json = MagicMock(return_value={
        "data": [{"embedding": [0.1, 0.2, 0.3, 0.4]}]
    })

    mock_client = MagicMock()
    mock_client.post = AsyncMock(return_value=mock_resp)

    # Use AsyncContextManager mock for httpx.AsyncClient
    class MockClientContext:
        async def __aenter__(self):
            return mock_client
        async def __aexit__(self, exc_type, exc_val, exc_tb):
            pass

    with patch("httpx.AsyncClient", return_value=MockClientContext()), \
         patch("app.api.portal.endpoints.system.require_permission", return_value=lambda x: None):
        res = await system_test_connection(
            component="global_embed",
            payload=payload,
            user={"username": "admin"}
        )
        assert res.status == "success"
        assert "Embedding connection test successful" in res.message
        assert res.dimensions == 4
        assert any("length: 4" in log for log in res.logs)


@pytest.mark.asyncio
async def test_global_embed_connection_registry_source_resolves_credential_and_returns_dimensions():
    """模型管理来源下，测试连接应通过模型管理与凭据解析器取 URL 与 Key，并返回实测维度。"""
    payload = EmbedConnectionTestPayload(
        embed_source="registry",
        embed_model_id="m-emb-1",
        embed_model_name="bge-m3",
    )

    mock_resp = MagicMock()
    mock_resp.raise_for_status = MagicMock()
    mock_resp.json = MagicMock(return_value={
        "data": [{"embedding": [0.1] * 1024}]
    })
    mock_client = MagicMock()
    mock_client.post = AsyncMock(return_value=mock_resp)

    class MockClientContext:
        async def __aenter__(self):
            return mock_client
        async def __aexit__(self, exc_type, exc_val, exc_tb):
            pass

    with patch("httpx.AsyncClient", return_value=MockClientContext()), \
         patch(
             "app.services.ai.embedding_client.EmbeddingClient.resolve_registry_connection",
             new_callable=AsyncMock,
             return_value=("https://api.siliconflow.cn/v1", "cred-secret-key", "BAAI/bge-m3", "siliconflow"),
         ) as mock_resolve:
        res = await system_test_connection(
            component="global_embed",
            payload=payload,
            user={"username": "admin"},
        )

    assert res.status == "success"
    assert res.dimensions == 1024
    mock_resolve.assert_awaited_once_with(
        model_ref="bge-m3",
        model_record_id="m-emb-1",
        strict=True,
    )
    assert mock_client.post.call_args.kwargs["headers"]["Authorization"] == "Bearer cred-secret-key"
    assert mock_client.post.call_args.kwargs["json"]["model"] == "BAAI/bge-m3"


@pytest.mark.asyncio
async def test_embed_text_manual_source_does_not_get_overridden_by_same_name_registry_model():
    """embed_source='manual' 时必须使用手填地址与密钥，不得被模型管理里同名模型覆盖。"""
    async def mock_config_get(key, default=None):
        return {
            "embed_source": "manual",
            "embed_api_url": "https://private-embed.corp/v1",
            "embed_api_key": "manual-only-key",
            "embed_model_name": "bge-m3",
        }.get(key, default)

    mock_resp = MagicMock()
    mock_resp.raise_for_status = MagicMock()
    mock_resp.json = MagicMock(return_value={"data": [{"embedding": [0.5, 0.6]}]})
    mock_client = MagicMock()
    mock_client.post = AsyncMock(return_value=mock_resp)

    class MockClientContext:
        async def __aenter__(self):
            return mock_client
        async def __aexit__(self, exc_type, exc_val, exc_tb):
            pass

    with patch("app.services.ai.embedding_client.ConfigService.get", side_effect=mock_config_get), \
         patch("httpx.AsyncClient", return_value=MockClientContext()), \
         patch(
             "app.services.ai.embedding_client.EmbeddingClient.resolve_registry_connection",
             new_callable=AsyncMock,
         ) as mock_registry:
        vec = await EmbeddingClient.embed_text("hello")

    assert vec == [0.5, 0.6]
    mock_registry.assert_not_awaited()
    assert mock_client.post.call_args.args[0] == "https://private-embed.corp/v1/embeddings"
    assert mock_client.post.call_args.kwargs["headers"]["Authorization"] == "Bearer manual-only-key"


def test_validate_embed_source_config_values():
    from app.services.config_service import validate_config_update

    for valid in ("", "registry", "manual", "REGISTRY"):
        validate_config_update("embed_source", valid)
    with pytest.raises(ValueError, match="embed_source"):
        validate_config_update("embed_source", "invalid_mode")


@pytest.mark.asyncio
async def test_global_embed_connection_manual_explicit_empty_key_does_not_fallback_to_saved_key():
    """manual 模式下前端显式清空 API Key（无鉴权本地网关）时，不得回退读取库里的旧 Key 或 llm_api_key。"""
    payload = EmbedConnectionTestPayload(
        embed_source="manual",
        embed_api_url="http://ollama.local/v1",
        embed_api_key="",
        embed_model_name="nomic-embed-text",
    )

    mock_resp = MagicMock()
    mock_resp.raise_for_status = MagicMock()
    mock_resp.json = MagicMock(return_value={"data": [{"embedding": [0.1, 0.2, 0.3]}]})
    mock_client = MagicMock()
    mock_client.post = AsyncMock(return_value=mock_resp)

    class MockClientContext:
        async def __aenter__(self):
            return mock_client
        async def __aexit__(self, exc_type, exc_val, exc_tb):
            pass

    async def mock_config_get(key, default=None):
        return {
            "embed_api_url": "https://old.example/v1",
            "embed_api_key": "stale-old-key",
            "llm_api_key": "stale-llm-key",
            "embed_model_name": "bge-m3",
        }.get(key, default)

    with patch("httpx.AsyncClient", return_value=MockClientContext()), \
         patch("app.api.portal.endpoints.system.ConfigService.get", side_effect=mock_config_get):
        res = await system_test_connection(
            component="global_embed",
            payload=payload,
            user={"username": "admin"},
        )

    assert res.status == "success"
    assert res.dimensions == 3
    assert mock_client.post.call_args.kwargs["headers"] == {"Content-Type": "application/json"}


@pytest.mark.asyncio
async def test_global_embed_connection_omitted_source_respects_db_manual_source():
    """请求省略 embed_source 时不能因为带了其他连接字段就绕过库里显式 manual。"""
    payload = EmbedConnectionTestPayload(embed_model_name="bge-m3")

    mock_resp = MagicMock()
    mock_resp.raise_for_status = MagicMock()
    mock_resp.json = MagicMock(return_value={"data": [{"embedding": [0.1, 0.2]}]})
    mock_client = MagicMock()
    mock_client.post = AsyncMock(return_value=mock_resp)

    class MockClientContext:
        async def __aenter__(self):
            return mock_client
        async def __aexit__(self, exc_type, exc_val, exc_tb):
            pass

    async def mock_config_get(key, default=None):
        return {
            "embed_source": "manual",
            "embed_api_url": "https://private-embed.corp/v1",
            "embed_api_key": "manual-only-key",
            "embed_model_name": "bge-m3",
        }.get(key, default)

    with patch("httpx.AsyncClient", return_value=MockClientContext()), \
         patch("app.api.portal.endpoints.system.ConfigService.get", side_effect=mock_config_get), \
         patch(
             "app.services.ai.embedding_client.EmbeddingClient.resolve_registry_connection",
             new_callable=AsyncMock,
             return_value=("https://registry.example/v1", "registry-key", "bge-m3", "openai"),
         ) as mock_registry:
        res = await system_test_connection(
            component="global_embed",
            payload=payload,
            user={"username": "admin"},
        )

    assert res.status == "success"
    assert mock_registry.await_count == 0
    assert mock_client.post.call_args.args[0] == "https://private-embed.corp/v1/embeddings"
    assert mock_client.post.call_args.kwargs["headers"]["Authorization"] == "Bearer manual-only-key"


@pytest.mark.asyncio
async def test_embed_text_registry_source_empty_model_name_raises_instead_of_bge_fallback():
    """embed_source='registry' 且未选模型时直接报明确错误，不静默兜底查 bge-m3。"""
    async def mock_config_get(key, default=None):
        return {
            "embed_source": "registry",
            "embed_model_name": "",
        }.get(key, default)

    with patch("app.services.ai.embedding_client.ConfigService.get", side_effect=mock_config_get), \
         patch(
             "app.services.ai.embedding_client.EmbeddingClient._lookup_registered_embedding_model",
             new_callable=AsyncMock,
             return_value=None,
         ) as mock_lookup:
        with pytest.raises(RuntimeError, match="未在模型管理中找到已启用的 Embedding 模型"):
            await EmbeddingClient.embed_text("hello")
        mock_lookup.assert_awaited_once_with(model_ref="", model_record_id=None)


@pytest.mark.asyncio
async def test_embed_text_manual_source_allows_empty_key_without_leaking_llm_api_key():
    """embed_source='manual' 且留空 Key（如本地 Ollama）时，运行时应正常发出无鉴权请求且绝不泄漏 llm_api_key。"""
    async def mock_config_get(key, default=None):
        return {
            "embed_source": "manual",
            "embed_api_url": "http://localhost:11434/v1",
            "embed_api_key": "",
            "embed_model_name": "nomic-embed-text",
            "llm_base_url": "https://api.openai.com/v1",
            "llm_api_key": "sk-must-not-leak-to-ollama",
        }.get(key, default)

    mock_resp = MagicMock()
    mock_resp.raise_for_status = MagicMock()
    mock_resp.json = MagicMock(return_value={"data": [{"embedding": [0.1, 0.2]}]})
    mock_client = MagicMock()
    mock_client.post = AsyncMock(return_value=mock_resp)

    class MockClientContext:
        async def __aenter__(self):
            return mock_client
        async def __aexit__(self, exc_type, exc_val, exc_tb):
            pass

    with patch("app.services.ai.embedding_client.ConfigService.get", side_effect=mock_config_get), \
         patch("httpx.AsyncClient", return_value=MockClientContext()):
        vec = await EmbeddingClient.embed_text("hello")

    assert vec == [0.1, 0.2]
    assert mock_client.post.call_args.args[0] == "http://localhost:11434/v1/embeddings"
    assert mock_client.post.call_args.kwargs["headers"] == {"Content-Type": "application/json"}


@pytest.mark.asyncio
async def test_global_embed_connection_manual_explicit_empty_url_fails_without_fallback():
    """manual 模式下显式清空 URL 点测试应直接报 URL 为空，不得回退去测旧 URL 或 llm_base_url。"""
    payload = EmbedConnectionTestPayload(
        embed_source="manual",
        embed_api_url="",
        embed_api_key="",
        embed_model_name="bge-m3",
    )

    async def mock_config_get(key, default=None):
        return {
            "embed_api_url": "https://old.example/v1",
            "llm_base_url": "https://llm.example/v1",
        }.get(key, default)

    with patch("app.api.portal.endpoints.system.ConfigService.get", side_effect=mock_config_get):
        res = await system_test_connection(
            component="global_embed",
            payload=payload,
            user={"username": "admin"},
        )

    assert res.status == "error"
    assert "Embedding API URL 为空" in res.message


@pytest.mark.asyncio
async def test_global_embed_connection_allows_empty_api_key():
    payload = EmbedConnectionTestPayload(
        embed_api_url="http://ollama.local/v1",
        embed_api_key="",
        embed_model_name="nomic-embed-text",
    )

    mock_resp = MagicMock()
    mock_resp.raise_for_status = MagicMock()
    mock_resp.json = MagicMock(return_value={
        "data": [{"embedding": [0.1, 0.2]}]
    })
    mock_client = MagicMock()
    mock_client.post = AsyncMock(return_value=mock_resp)

    class MockClientContext:
        async def __aenter__(self):
            return mock_client
        async def __aexit__(self, exc_type, exc_val, exc_tb):
            pass

    async def mock_config_get(key, default=None):
        return {
            "embed_api_url": "http://ollama.local/v1",
            "embed_api_key": "",
            "embed_model_name": "nomic-embed-text",
            "llm_base_url": "",
            "llm_api_key": "",
        }.get(key, default)

    with patch("httpx.AsyncClient", return_value=MockClientContext()), \
         patch("app.api.portal.endpoints.system.ConfigService.get", side_effect=mock_config_get):
        res = await system_test_connection(
            component="global_embed",
            payload=payload,
            user={"username": "admin"},
        )

    assert res.status == "success"
    assert mock_client.post.call_args.kwargs["headers"] == {
        "Content-Type": "application/json",
    }

@pytest.mark.asyncio
async def test_rebuild_vector_indexes_api():
    """端点现在只负责启动任务并返回 task_id，进度改由 SSE 推送。"""
    from app.api.portal.endpoints.system import rebuild_vector_indexes

    with patch(
        "app.services.ai.local_vector_rebuild.start_local_vector_rebuild",
        new_callable=AsyncMock,
        return_value="task_abc",
    ) as mock_start, \
         patch("app.api.portal.endpoints.system.require_permission", return_value=lambda x: None):

        res = await rebuild_vector_indexes(user={"username": "admin"})
        assert res["status"] == "success"
        assert res["task_id"] == "task_abc"
        assert "已启动" in res["message"]
        mock_start.assert_awaited_once_with(trigger="manual")


@pytest.mark.asyncio
async def test_rebuild_vector_indexes_api_conflicts_when_task_running():
    """已有重构任务在跑时必须返回 409，并带上正在运行的任务 ID。"""
    from fastapi import HTTPException
    from app.api.portal.endpoints.system import rebuild_vector_indexes

    with patch(
        "app.services.ai.local_vector_rebuild.start_local_vector_rebuild",
        new_callable=AsyncMock,
        return_value=None,
    ), patch(
        "app.services.ai.local_vector_rebuild.get_active_rebuild_task_id",
        new_callable=AsyncMock,
        return_value="task_running",
    ), patch(
        "app.api.portal.endpoints.system.require_permission", return_value=lambda x: None
    ):
        with pytest.raises(HTTPException) as exc:
            await rebuild_vector_indexes(user={"username": "admin"})
        assert exc.value.status_code == 409
        assert "task_running" in exc.value.detail
        # 锁带 TTL，提示里要说清会自动释放，避免用户以为被永久锁死
        assert "TTL" in exc.value.detail


@pytest.mark.asyncio
async def test_rebuild_vector_indexes_conflict_message_does_not_fake_a_task():
    """残留锁的持有者不是 task_id 时，不能提示成一个可以在抽屉里看的任务。"""
    from fastapi import HTTPException
    from app.api.portal.endpoints.system import rebuild_vector_indexes

    with patch(
        "app.services.ai.local_vector_rebuild.start_local_vector_rebuild",
        new_callable=AsyncMock,
        return_value=None,
    ), patch(
        "app.services.ai.local_vector_rebuild.get_active_rebuild_task_id",
        new_callable=AsyncMock,
        return_value="startup",
    ), patch(
        "app.api.portal.endpoints.system.require_permission", return_value=lambda x: None
    ):
        with pytest.raises(HTTPException) as exc:
            await rebuild_vector_indexes(user={"username": "admin"})
        assert exc.value.status_code == 409
        assert "task_id=startup" not in exc.value.detail
        assert "非任务持有者" in exc.value.detail

@pytest.mark.asyncio
async def test_search_examples_top_k_resolution():
    from app.services.chatbi_example_service import ExampleService
    
    mock_embed = [0.1, 0.2]
    
    async def mock_config_get(key, default=None):
        if key == "chatbi_sample_top_k":
            return "8"
        if key == "metadata_provider":
            return "local"
        return default

    with patch("app.services.chatbi_example_service.ConfigService.get", side_effect=mock_config_get), \
         patch("app.services.ai.embedding_client.EmbeddingClient.embed_text", return_value=mock_embed), \
         patch("app.services.ai.example_index_service.ExampleIndexService.search_knn", return_value=[]) as mock_search, \
         patch("app.services.chatbi_example_service.ExampleService._search_mysql_fallback", return_value=[]) as mock_fallback:
         
        await ExampleService.search_examples(query="hello", dataset_id=1, top_k=None)
        mock_search.assert_called_once_with(
            query_embedding=mock_embed,
            authorized_dataset_ids=[1],
            top_k=8
        )


@pytest.mark.asyncio
async def test_legacy_embed_source_empty_keeps_fallback_url_over_provider_default():
    """存量 embed_source=''（strict=False）下模型记录 api_base_url 为空时，
    应保留自定义 fallback_url，不被供应商默认地址覆盖；显式 registry（strict=True）仍走默认地址。
    """
    registered = MagicMock()
    registered.type = "embedding"
    registered.model_id = "BAAI/bge-m3"
    registered.provider = "siliconflow"
    registered.api_base_url = ""

    with patch(
        "app.services.ai.embedding_client.EmbeddingClient._lookup_registered_embedding_model",
        new_callable=AsyncMock,
        return_value=registered,
    ), patch(
        "app.services.ai.model_credential_resolver.resolve_model_api_key",
        new_callable=AsyncMock,
        return_value="reg-key",
    ):
        legacy_url, legacy_key, legacy_model, _ = await EmbeddingClient.resolve_registry_connection(
            model_ref="BAAI/bge-m3",
            fallback_url="https://custom-gateway.corp/v1",
            fallback_key="manual-key",
            strict=False,
        )
        assert legacy_url == "https://custom-gateway.corp/v1"
        assert legacy_key == "reg-key"
        assert legacy_model == "BAAI/bge-m3"

        strict_url, _, _, _ = await EmbeddingClient.resolve_registry_connection(
            model_ref="BAAI/bge-m3",
            fallback_url="https://custom-gateway.corp/v1",
            fallback_key="manual-key",
            strict=True,
        )
        assert strict_url == "https://api.siliconflow.cn/v1"


@pytest.mark.asyncio
async def test_global_embed_connection_legacy_empty_source_falls_back_to_llm_config():
    """存量 embed_source='' 且前端未改动连接三要素直接点测试时，后端应继续回退 llm_base_url/llm_api_key。"""
    payload = EmbedConnectionTestPayload(
        embed_source="",
        embed_api_url=None,
        embed_api_key=None,
        embed_model_name="custom-embed",
    )

    mock_resp = MagicMock()
    mock_resp.raise_for_status = MagicMock()
    mock_resp.json = MagicMock(return_value={"data": [{"embedding": [0.1, 0.2, 0.3]}]})
    mock_client = MagicMock()
    mock_client.post = AsyncMock(return_value=mock_resp)

    class MockClientContext:
        async def __aenter__(self):
            return mock_client
        async def __aexit__(self, exc_type, exc_val, exc_tb):
            pass

    async def mock_config_get(key, default=None):
        return {
            "embed_source": "",
            "embed_api_url": "",
            "embed_api_key": "",
            "embed_model_name": "custom-embed",
            "llm_base_url": "https://llm-fallback.example/v1",
            "llm_api_key": "llm-fallback-key",
        }.get(key, default)

    with patch("httpx.AsyncClient", return_value=MockClientContext()), \
         patch("app.api.portal.endpoints.system.ConfigService.get", side_effect=mock_config_get):
        res = await system_test_connection(
            component="global_embed",
            payload=payload,
            user={"username": "admin"},
        )

    assert res.status == "success"
    assert res.dimensions == 3
    assert mock_client.post.call_args.args[0] == "https://llm-fallback.example/v1/embeddings"
    assert mock_client.post.call_args.kwargs["headers"]["Authorization"] == "Bearer llm-fallback-key"


@pytest.mark.asyncio
async def test_global_embed_connection_legacy_registry_match_without_key_falls_back_to_llm_key():
    """存量 embed_source='' 下命中模型管理中无 Key 的活跃模型时，测试连接应走 strict=False，
    使用模型管理地址并回退 llm_api_key，与运行时行为完全一致。
    """
    payload = EmbedConnectionTestPayload(
        embed_source="",
        embed_api_url=None,
        embed_api_key=None,
        embed_model_name="bge-m3",
    )

    registered = MagicMock()
    registered.type = "embedding"
    registered.model_id = "BAAI/bge-m3"
    registered.provider = "siliconflow"
    registered.api_base_url = "https://registry-embed.example/v1"

    mock_resp = MagicMock()
    mock_resp.raise_for_status = MagicMock()
    mock_resp.json = MagicMock(return_value={"data": [{"embedding": [0.1, 0.2]}]})
    mock_client = MagicMock()
    mock_client.post = AsyncMock(return_value=mock_resp)

    class MockClientContext:
        async def __aenter__(self):
            return mock_client
        async def __aexit__(self, exc_type, exc_val, exc_tb):
            pass

    async def mock_config_get(key, default=None):
        return {
            "embed_source": "",
            "embed_api_url": "https://old-unused-url.example/v1",
            "embed_api_key": "",
            "embed_model_name": "bge-m3",
            "llm_base_url": "https://llm-fallback.example/v1",
            "llm_api_key": "llm-fallback-key",
        }.get(key, default)

    with patch("httpx.AsyncClient", return_value=MockClientContext()), \
         patch("app.api.portal.endpoints.system.ConfigService.get", side_effect=mock_config_get), \
         patch(
             "app.services.ai.embedding_client.EmbeddingClient._lookup_registered_embedding_model",
             new_callable=AsyncMock,
             return_value=registered,
         ), \
         patch(
             "app.services.ai.model_credential_resolver.resolve_model_api_key",
             new_callable=AsyncMock,
             return_value="",
         ):
        res = await system_test_connection(
            component="global_embed",
            payload=payload,
            user={"username": "admin"},
        )

    assert res.status == "success"
    assert res.dimensions == 2
    assert mock_client.post.call_args.args[0] == "https://registry-embed.example/v1/embeddings"
    assert mock_client.post.call_args.kwargs["headers"]["Authorization"] == "Bearer llm-fallback-key"
    assert mock_client.post.call_args.kwargs["json"]["model"] == "BAAI/bge-m3"


@pytest.mark.asyncio
async def test_global_embed_connection_manual_explicit_empty_model_uses_default_bge_not_old_saved():
    """manual 模式下显式清空 embed_model_name='' 点测试应走默认 bge-m3（与运行时一致），不回退旧模型。"""
    payload = EmbedConnectionTestPayload(
        embed_source="manual",
        embed_api_url="https://manual.example/v1",
        embed_api_key="sk-manual",
        embed_model_name="",
    )
    mock_resp = MagicMock()
    mock_resp.raise_for_status = MagicMock()
    mock_resp.json = MagicMock(return_value={"data": [{"embedding": [0.1] * 1024}]})
    mock_client = MagicMock()
    mock_client.post = AsyncMock(return_value=mock_resp)

    class MockClientContext:
        async def __aenter__(self):
            return mock_client
        async def __aexit__(self, exc_type, exc_val, exc_tb):
            pass

    async def mock_config_get(key, default=None):
        return {"embed_model_name": "old-saved-model-1536"}.get(key, default)

    with patch("httpx.AsyncClient", return_value=MockClientContext()), \
         patch("app.api.portal.endpoints.system.ConfigService.get", side_effect=mock_config_get):
        res = await system_test_connection(
            component="global_embed",
            payload=payload,
            user={"username": "admin"},
        )

    assert res.status == "success"
    assert mock_client.post.call_args.kwargs["json"]["model"] == "bge-m3"


@pytest.mark.asyncio
async def test_global_embed_connection_registry_without_key_for_non_optional_provider_fails():
    """显式 registry 模式选中无 Key 的非免 Key 供应商模型，测试连接应报错，与运行时一致。"""
    payload = EmbedConnectionTestPayload(
        embed_source="registry",
        embed_model_id="m-no-key",
        embed_model_name="text-embedding-3-small",
    )

    with patch(
        "app.services.ai.embedding_client.EmbeddingClient.resolve_registry_connection",
        new_callable=AsyncMock,
        return_value=("https://api.openai.com/v1", "", "text-embedding-3-small", "openai"),
    ):
        res = await system_test_connection(
            component="global_embed",
            payload=payload,
            user={"username": "admin"},
        )

    assert res.status == "error"
    assert "API Key" in res.message
