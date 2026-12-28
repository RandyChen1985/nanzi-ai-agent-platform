from fastapi import APIRouter, Body, Depends, File, Form, HTTPException, UploadFile
from fastapi.responses import StreamingResponse
from typing import List, Dict, Any, Optional
from pydantic import BaseModel
from app.core.dependencies import require_admin, require_permission, require_api_key
from app.core.config import settings
from app.core import redis
from sqlalchemy.ext.asyncio import AsyncSession
from app.core.orm import get_db_session
from app.services.config_service import ConfigService
from app.schemas.branding import BrandingSettingsUpdate
from app.services.branding_settings_service import (
    APPLE_TOUCH_ICON_FILENAME,
    BRANDING_UPLOAD_DIR,
    BrandingSettingsService,
    normalize_apple_touch_params,
)
from app.services.ai.ragflow_client import RagFlowClient
from app.schemas.system_config import ConfigHistoryItem
import logging
import asyncio
import traceback
import os
import time
import json
import httpx

logger = logging.getLogger(__name__)

router = APIRouter()

ALLOWED_ICON_TYPES = {
    "image/png": ".png",
    "image/jpeg": ".jpg",
    "image/webp": ".webp",
    "image/svg+xml": ".svg",
}
# Apple touch icon 由前端 canvas 合成为 PNG 后随原图提交，固定 image/png。
ALLOWED_APPLE_TOUCH_ICON_TYPES = {"image/png": ".png"}
MAX_ICON_BYTES = 512 * 1024


def _apple_touch_icon_url() -> Optional[str]:
    """已生成的桌面图标 URL；文件不存在返回 None（前端据此显示「未生成」态）。

    带 ``?v=<mtime>`` 而不是随机串：内容没变时 URL 稳定，浏览器缓存仍能命中；
    重新生成后立刻换 URL，预览不用手动刷新。
    """
    path = os.path.join(BRANDING_UPLOAD_DIR, APPLE_TOUCH_ICON_FILENAME)
    if not os.path.isfile(path):
        return None
    try:
        # 毫秒级：同一秒内连续应用两次（不同参数）也要换 URL，否则浏览器会命中旧图
        version = int(os.path.getmtime(path) * 1000)
    except OSError:
        version = int(time.time() * 1000)
    return f"/branding/{APPLE_TOUCH_ICON_FILENAME}?v={version}"


def _apple_touch_params_from_form(scale: Optional[str], background: Optional[str],
                                  color1: Optional[str], color2: Optional[str],
                                  gradient: Optional[str]) -> Dict[str, Any]:
    """把可选表单字段收敛成合法参数；缺省字段回退默认值（后端永远是参数权威）。"""
    return normalize_apple_touch_params({
        "scale": scale,
        "background": background,
        "color1": color1,
        "color2": color2,
        "gradient": gradient,
    })

@router.get("/configs/{key}/history", response_model=List[ConfigHistoryItem])
async def get_config_history(
    key: str,
    limit: int = 50,
    user: Dict = Depends(require_permission("menu", "menu:system:config"))
):
    """
    Get history for a specific config key.
    """
    try:
        return await ConfigService.get_config_history(key, limit)
    except Exception as e:
        logging.error(f"Failed to fetch config history for {key}: {e}")
        raise HTTPException(status_code=500, detail=str(e))

class ConnectionTestResponse(BaseModel):
    status: str
    message: str
    logs: List[str]
    dataset_count: Optional[int] = None
    dimensions: Optional[int] = None

class EmbedConnectionTestPayload(BaseModel):
    embed_source: Optional[str] = None
    embed_model_id: Optional[str] = None
    embed_api_url: Optional[str] = None
    embed_api_key: Optional[str] = None
    embed_model_name: Optional[str] = None
    ragflow_api_url: Optional[str] = None
    ragflow_api_key: Optional[str] = None
    use_saved_api_key: bool = False
    external_sql_api_url: Optional[str] = None
    external_sql_api_key: Optional[str] = None
    external_sql_data_source: Optional[str] = None
    use_saved_external_sql_api_key: bool = False


class RagFlowConnectionTestPayload(EmbedConnectionTestPayload):
    """RAGFlow 元数据连接测试的显式请求模型。"""

@router.post("/test-connection/{component}", response_model=ConnectionTestResponse)
async def test_connection(
    component: str,
    payload: Optional[RagFlowConnectionTestPayload] = None,
    user: Dict = Depends(require_permission("element", "element:system:config_save"))
):
    """
    Test connection to infrastructure components (Redis, Global Embeddings) with detailed logs.
    """
    logs = []
    status = "failed"
    message = ""
    dataset_count: Optional[int] = None
    dimensions: Optional[int] = None
    sensitive_values: List[str] = []

    def log(msg: str):
        logs.append(msg)
        logging.info(f"[SystemCheck] {msg}")

    try:
        if component == "redis":
            log(f"Target: Redis ({settings.REDIS_HOST}:{settings.REDIS_PORT})")
            log(f"DB: {settings.REDIS_DB}, Enabled: {settings.REDIS_ENABLE}")
            
            if not settings.REDIS_ENABLE:
                log("Redis is disabled in configuration.")
                status = "skipped"
                message = "Redis is disabled."
            else:
                log("Getting Redis client...")
                r = await redis.get_redis()
                if not r:
                     # Attempt to init if not ready (though lifespan should have done it)
                     log("Redis client not ready, attempting initialization...")
                     await redis.init_redis()
                     r = await redis.get_redis()
                
                if not r:
                    raise Exception("Failed to initialize Redis client")

                log("Executing: PING")
                result = await r.ping()
                log(f"PING Result: {result}")
                
                status = "success"
                message = "Redis connection successful."

        elif component == "chatbi_kb":
            log("Target: ChatBI RAGFlow KB (chatbi-example-meta)")
            log("Ensuring KB initialization (Auto-create if not exists)...")
            from app.services.chatbi_example_service import ExampleService
            kb_id = await ExampleService.ensure_chatbi_sample_kb_id()
            log(f"Successfully ensured KB. ID: {kb_id}")
            
            # Verify connectivity to RAGFlow by listing documents
            client = RagFlowClient()
            log("Testing connection to RAGFlow by listing documents...")
            docs = await client.list_documents(kb_id, page_size=5)
            log(f"Successfully connected. Found {len(docs)} documents in dataset.")
            
            status = "success"
            message = f"ChatBI KB connection successful. ID: {kb_id}"

        elif component == "ragflow_metadata":
            log("Target: RAGFlow metadata service")
            test_url = (payload.ragflow_api_url if payload else "") or ""
            test_key = (payload.ragflow_api_key if payload else "") or ""
            test_url = test_url.strip().rstrip("/")
            test_key = test_key.strip()

            if payload and payload.use_saved_api_key:
                test_key = (await ConfigService.get("ragflow_api_key") or "").strip()
            elif "****" in test_key:
                # 兼容未更新的前端：脱敏值不能用于外部认证，应回退到保存值。
                test_key = (await ConfigService.get("ragflow_api_key") or "").strip()

            if test_key:
                sensitive_values.append(test_key)
            if not test_url:
                raise ValueError("RAGFlow 服务地址为空，请先填写 URL。")
            if not test_key:
                raise ValueError("RAGFlow API Key 为空，请先填写 API Key。")

            log(f"API URL: {test_url}")
            log("Sending dataset list request (page=1, page_size=1)...")
            client = RagFlowClient(
                config_prefix="ragflow",
                override_url=test_url,
                override_key=test_key,
            )
            datasets = await client.list_datasets(page=1, page_size=1)
            dataset_count = len(datasets or [])
            status = "success"
            if dataset_count:
                message = f"RAGFlow 连接成功，已获取 {dataset_count} 个数据集"
            else:
                message = "RAGFlow 连接成功，当前没有数据集"

        elif component == "remote_sql":
            log("Target: remote SQL execution service")
            test_url = ((payload.external_sql_api_url if payload else "") or "").strip().rstrip("/")
            test_key = ((payload.external_sql_api_key if payload else "") or "").strip()
            data_source = ((payload.external_sql_data_source if payload else "") or "").strip()

            if payload and payload.use_saved_external_sql_api_key or "****" in test_key:
                test_key = (await ConfigService.get("external_sql_api_key") or "").strip()
            if test_key:
                sensitive_values.append(test_key)
            if not test_url:
                raise ValueError("远程 SQL 服务地址为空，请先填写 URL。")
            if not test_key:
                raise ValueError("远程 SQL API Key 为空，请先填写 API Key。")
            if not data_source:
                raise ValueError("远程 SQL 数据源 ID 为空，请先填写数据源。")

            log(f"API URL: {test_url}")
            log(f"Data source: {data_source}")
            log("Executing: SELECT 1")
            async with httpx.AsyncClient(timeout=10.0) as client:
                response = await client.post(
                    test_url,
                    headers={"Content-Type": "application/json", "X-API-Key": test_key},
                    json={"data_source": data_source, "sql": "SELECT 1", "params": {}},
                )
                response.raise_for_status()
                response_data = response.json()
            if isinstance(response_data, dict) and response_data.get("code") not in (None, 200):
                raise ValueError(response_data.get("message") or "远程 SQL 服务返回失败")
            status = "success"
            message = "远程 SQL 连接成功，SELECT 1 执行正常"

        elif component == "global_embed":
            log("Target: Global Embedding Service (local-redis backend)")
            from app.services.ai.embedding_client import EmbeddingClient

            payload_fields_set = getattr(payload, "model_fields_set", set()) if payload else set()
            if (
                payload is not None
                and "embed_source" in payload_fields_set
                and payload.embed_source is not None
            ):
                embed_source = str(payload.embed_source or "").strip().lower()
            else:
                # 省略 source 与显式传空串不同：前者应继承数据库配置，只有显式 ''
                # 才表示存量兼容模式（走 embed_* -> llm_* 的非严格回退）。
                embed_source = str(await ConfigService.get("embed_source") or "").strip().lower()
            embed_model_id = str((payload.embed_model_id if payload else None) or "").strip()
            test_url = payload.embed_api_url if payload else None
            test_key = payload.embed_api_key if payload else None
            test_model = payload.embed_model_name if payload else None
            provider: Optional[str] = None
            embed_custom_headers: dict[str, str] = {}

            if embed_source == "registry":
                log("Source: Model Registry (with credential resolver)")
                if not test_model and not embed_model_id:
                    test_model = await ConfigService.get("embed_model_name", default="")
                connection = await EmbeddingClient.resolve_registry_connection(
                    model_ref=str(test_model or "").strip(),
                    model_record_id=embed_model_id or None,
                    strict=True,
                )
                test_url, test_key, test_model, provider = connection
                embed_custom_headers = getattr(connection, "custom_headers", {}) or {}
            else:
                # manual 或存量未指定来源：优先使用 Payload 中的临时测试参数
                # 清洗掩码参数（如果包含 '*' 或者是全 '.'，说明是前端脱敏展示的伪密钥，不能用于真实测试，需降级读取数据库）
                raw_url_supplied = payload is not None and payload.embed_api_url is not None
                raw_key_supplied = payload is not None and payload.embed_api_key is not None
                raw_model_supplied = payload is not None and payload.embed_model_name is not None
                key_is_masked = bool(test_key and ("*" in test_key or all(c == "." for c in test_key)))
                if key_is_masked:
                    test_key = None

                explicit_empty_manual_url = (
                    embed_source == "manual"
                    and raw_url_supplied
                    and str(payload.embed_api_url or "").strip() == ""
                )
                # manual 模式下前端显式传了空串 "" 表示测试无鉴权本地网关，不得回退读旧 Key / llm_api_key
                explicit_empty_manual_key = (
                    embed_source == "manual"
                    and raw_key_supplied
                    and not key_is_masked
                    and str(payload.embed_api_key or "").strip() == ""
                )
                # manual 模式下前端显式清空模型名时，与运行时 embed_text 保持一致（兜底默认 bge-m3），
                # 不得回退读取数据库里已保存的旧模型名。
                explicit_empty_manual_model = (
                    embed_source == "manual"
                    and raw_model_supplied
                    and str(payload.embed_model_name or "").strip() == ""
                )

                # 如果没有显式传入，从数据库拉取
                if not test_url and not explicit_empty_manual_url:
                    test_url = await ConfigService.get("embed_api_url")
                if explicit_empty_manual_model:
                    test_model = "bge-m3"
                elif not test_model:
                    test_model = await ConfigService.get("embed_model_name", default="bge-m3")
                if not test_key and not explicit_empty_manual_key:
                    test_key = await ConfigService.get("embed_api_key")

                # 仅存量未指定来源时降级读取 LLM 底座配置，并与运行时 embed_text 同口径
                # 走一次非严格模型管理解析（strict=False），避免「运行时能回退/走模型管理，
                # 点测试却丢失回退或测到不同地址」；显式 manual 模式绝不查模型管理也不串用 llm_*。
                if embed_source != "manual":
                    if not test_url:
                        test_url = await ConfigService.get("llm_base_url")
                    if not test_key:
                        test_key = await ConfigService.get("llm_api_key")
                    connection = await EmbeddingClient.resolve_registry_connection(
                        model_ref=str(test_model or "").strip(),
                        fallback_url=str(test_url or "").strip(),
                        fallback_key=str(test_key or "").strip(),
                        strict=False,
                    )
                    test_url, test_key, test_model, provider = connection
                    embed_custom_headers = getattr(connection, "custom_headers", {}) or {}

            test_url = (test_url or "").strip()
            test_key = (test_key or "").strip()
            test_model = (test_model or "").strip()
            if test_key:
                sensitive_values.append(test_key)
            for header_val in embed_custom_headers.values():
                clean_val = str(header_val or "").strip()
                if len(clean_val) >= 6:
                    sensitive_values.append(clean_val)

            log(f"API URL: {test_url}")
            log(f"Model Name: {test_model}")

            if not test_url:
                raise Exception("Embedding API URL 为空，未完成配置。")

            from app.services.ai.embedding_client import EMBED_KEY_OPTIONAL_PROVIDERS

            provider_key = str(provider or "").strip().lower()
            key_optional = embed_source == "manual" or provider_key in EMBED_KEY_OPTIONAL_PROVIDERS
            if embed_source == "registry" and not test_key and not key_optional:
                raise Exception("所选模型未配置 API Key，请先到模型管理补充密钥或凭据。")

            from app.utils.model_providers import normalize_embedding_endpoint
            from app.services.ai.model_custom_headers import merge_headers_preserving_builtin

            url = normalize_embedding_endpoint(test_url)
            builtin_headers: dict[str, str] = {"Content-Type": "application/json"}
            request_url = url
            if str(provider or "").strip().lower() == "azure":
                from app.utils.model_providers import azure_openai_request_config

                chat_url, api_version = azure_openai_request_config(test_url, test_model)
                request_url = f"{chat_url.rstrip('/')}/embeddings?api-version={api_version}"
                if test_key:
                    builtin_headers["api-key"] = test_key
            elif test_key:
                builtin_headers["Authorization"] = f"Bearer {test_key}"
            headers = merge_headers_preserving_builtin(embed_custom_headers, builtin_headers)

            log(f"Sending test vector request to: {request_url}")
            payload_data = {"model": test_model, "input": "hello"}

            async with httpx.AsyncClient(timeout=10.0) as client:
                resp = await client.post(request_url, json=payload_data, headers=headers)
                resp.raise_for_status()
                data = resp.json()

            items = data.get("data") or []
            if not items:
                raise Exception("Embedding API 返回空 data")
            emb = items[0].get("embedding")
            if not emb:
                raise Exception("Embedding API 返回结果无 embedding 字段")

            dimensions = len(emb)
            log(f"Successfully generated embedding vector of length: {dimensions}")
            status = "success"
            message = "Embedding connection test successful."

        else:
            raise HTTPException(status_code=400, detail=f"Unknown component: {component}")

    except HTTPException:
        # Re-raise HTTP exceptions to be handled by FastAPI's exception handlers
        raise
    except Exception as e:
        error_message = str(e)
        for sensitive_value in sensitive_values:
            if sensitive_value:
                error_message = error_message.replace(sensitive_value, "[REDACTED]")
        log(f"❌ Error: {error_message}")
        traceback_text = traceback.format_exc()
        for sensitive_value in sensitive_values:
            if sensitive_value:
                traceback_text = traceback_text.replace(sensitive_value, "[REDACTED]")
        log(f"Traceback: {traceback_text}")
        status = "error"
        message = f"Connection failed: {error_message}"

    return ConnectionTestResponse(
        status=status,
        message=message,
        logs=logs,
        dataset_count=dataset_count,
        dimensions=dimensions,
    )

class RedisKeysResponse(BaseModel):
    count: int
    keys: List[str]

@router.post("/redis/keys", response_model=RedisKeysResponse)
async def get_redis_keys(
    user: Dict = Depends(require_permission("element", "element:system:config_save"))
):
    """
    Get Redis total key count and list all keys.
    """
    try:
        if not settings.REDIS_ENABLE:
             raise HTTPException(status_code=400, detail="Redis is disabled")
             
        r = await redis.get_redis()
        if not r:
            await redis.init_redis()
            r = await redis.get_redis()
            
        if not r:
             raise HTTPException(status_code=500, detail="Redis client not available")

        # Get count
        count = await r.dbsize()
        
        # Get keys (using KEYS * as requested, careful in prod)
        keys = await r.keys("*")
        # keys are already decoded because decode_responses=True in app.core.redis
        
        return RedisKeysResponse(count=count, keys=keys)
        
    except Exception as e:
        logging.error(f"Failed to scan redis keys: {e}")
        raise HTTPException(status_code=500, detail=str(e))

@router.post("/redis/flush")
async def flush_redis_keys(
    user: Dict = Depends(require_permission("element", "element:system:config_save"))
):
    """
    Clear all keys in the current Redis database.
    """
    try:
        if not settings.REDIS_ENABLE:
             raise HTTPException(status_code=400, detail="Redis is disabled")
             
        r = await redis.get_redis()
        if not r:
            await redis.init_redis()
            r = await redis.get_redis()
            
        if not r:
             raise HTTPException(status_code=500, detail="Redis client not available")

        # Intelligent Flush: Preserve conversation history
        # Instead of flushdb(), we scan and delete selective keys
        cursor = '0'
        deleted_count = 0
        preserved_count = 0
        
        while cursor != 0:
            cursor, keys = await r.scan(cursor=cursor, match='*', count=1000)
            if keys:
                keys_to_delete = []
                for key in keys:
                    # Check if key should be preserved
                    # Pattern: conversation:{user_id}:{conversation_id}:history
                    if key.startswith("conversation:"):
                        preserved_count += 1
                    else:
                        keys_to_delete.append(key)
                
                if keys_to_delete:
                    await r.delete(*keys_to_delete)
                    deleted_count += len(keys_to_delete)

        logging.info(f"Redis cleanup by {user.get('user_name')}: Deleted {deleted_count}, Preserved {preserved_count} conversation keys.")
        return {
            "status": "success", 
            "message": f"Cleaned {deleted_count} keys. Preserved {preserved_count} conversation histories."
        }
        
    except Exception as e:
        logging.error(f"Failed to flush redis keys: {e}")
        raise HTTPException(status_code=500, detail=str(e))

class RedisDeleteKeysRequest(BaseModel):
    keys: List[str]

class RedisDeleteKeysResponse(BaseModel):
    status: str
    deleted_count: int
    message: str

@router.post("/redis/delete-keys", response_model=RedisDeleteKeysResponse)
async def delete_redis_keys_batch(
    data: RedisDeleteKeysRequest,
    user: Dict = Depends(require_permission("element", "element:system:config_save")),
):
    """Batch delete selected Redis keys."""
    try:
        if not settings.REDIS_ENABLE:
            raise HTTPException(status_code=400, detail="Redis is disabled")

        if not data.keys:
            raise HTTPException(status_code=400, detail="No keys specified")

        if len(data.keys) > 5000:
            raise HTTPException(status_code=400, detail="Too many keys (max 5000)")

        r = await redis.get_redis()
        if not r:
            await redis.init_redis()
            r = await redis.get_redis()

        if not r:
            raise HTTPException(status_code=500, detail="Redis client not available")

        deleted_count = 0
        chunk_size = 500
        for i in range(0, len(data.keys), chunk_size):
            chunk = data.keys[i : i + chunk_size]
            if chunk:
                deleted_count += await r.delete(*chunk)

        logging.info(
            "Redis selective cleanup by %s: deleted %s keys",
            user.get("user_name"),
            deleted_count,
        )
        return RedisDeleteKeysResponse(
            status="success",
            deleted_count=deleted_count,
            message=f"Deleted {deleted_count} key(s).",
        )

    except HTTPException:
        raise
    except Exception as e:
        logging.error(f"Failed to batch delete redis keys: {e}")
        raise HTTPException(status_code=500, detail=str(e))

@router.post("/redis/rebuild-vectors")
async def rebuild_vector_indexes(
    user: Dict = Depends(require_permission("element", "element:system:config_save"))
):
    """启动一次任务化的本地向量重构（删除旧索引 → 重建 → 全量重新向量化）。

    立即返回 ``task_id``，进度与逐条日志通过
    ``GET /redis/rebuild-vectors/{task_id}/events``（SSE）订阅。
    """
    try:
        from app.services.ai.local_vector_rebuild import (
            get_active_rebuild_task_id,
            start_local_vector_rebuild,
        )
        from app.services.task_lock import describe_lock_owner

        task_id = await start_local_vector_rebuild(trigger="manual")
        if not task_id:
            running = await get_active_rebuild_task_id()
            raise HTTPException(
                status_code=409,
                detail=(
                    f"已有重构任务正在执行（{describe_lock_owner(running)}）。"
                    "该锁带 30 分钟 TTL，会自动释放；若确认没有任务在跑，可稍后重试。"
                ),
            )
        return {
            "status": "success",
            "task_id": task_id,
            "message": "本地向量重构任务已启动，正在后台执行，可在进度抽屉中查看实时日志",
        }
    except HTTPException:
        raise
    except RuntimeError as e:
        detail = str(e)
        if "disabled" in detail.lower():
            raise HTTPException(status_code=400, detail=detail)
        raise HTTPException(status_code=500, detail=detail)
    except Exception as e:
        logging.error(f"Failed to rebuild vector indexes: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/redis/rebuild-vectors/{task_id}/events")
async def rebuild_vector_indexes_events(
    task_id: str,
    user: Dict = Depends(require_permission("element", "element:system:config_save")),
):
    """订阅本地向量重构任务的实时进度与日志（先回放历史事件，再阻塞推送新事件）。"""
    from app.services.task_log_service import task_log_service

    task = await task_log_service.get_task(task_id)
    if not task:
        raise HTTPException(status_code=404, detail="重构任务不存在或已过期")

    async def event_stream():
        last_id = "0-0"
        try:
            while True:
                events = await task_log_service.read_events(task_id, after_id=last_id)
                if not events:
                    events = await task_log_service.read_new_events(
                        task_id, after_id=last_id, block_ms=1000
                    )
                for item in events:
                    event_id = item.pop("id", None)
                    if event_id:
                        last_id = event_id
                    event_name = item.get("event", "progress")
                    yield (
                        f"id: {last_id}\nevent: {event_name}\n"
                        f"data: {json.dumps(item, ensure_ascii=False)}\n\n"
                    )
                    if task_log_service.is_terminal(event_name):
                        return
                await asyncio.sleep(0)
        except asyncio.CancelledError:
            raise

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )

# --- Redis Browser Endpoints ---

class RedisKeyListItem(BaseModel):
    name: str
    type: str

class RedisKeyListResponse(BaseModel):
    count: int
    keys: List[RedisKeyListItem]

@router.get("/redis/keys-list", response_model=RedisKeyListResponse)
async def list_redis_keys(
    pattern: str = "*",
    user: Dict = Depends(require_permission("element", "element:system:config_save"))
):
    """
    List Redis keys matching a pattern, along with their data type.
    """
    try:
        if not settings.REDIS_ENABLE:
            raise HTTPException(status_code=400, detail="Redis is disabled")
            
        r = await redis.get_redis()
        if not r:
            await redis.init_redis()
            r = await redis.get_redis()
            
        if not r:
            raise HTTPException(status_code=500, detail="Redis client not available")

        # Use SCAN to scan matched keys safely
        keys = []
        cursor = '0'
        
        # Limit to 5000 keys maximum to prevent OOM
        while len(keys) < 5000:
            cursor, batch = await r.scan(cursor=cursor, match=pattern, count=1000)
            keys.extend(batch)
            if cursor == 0 or int(cursor) == 0:
                break
                
        # Fetch types
        results = []
        for key in keys[:5000]:
            k_type = await r.type(key)
            results.append(RedisKeyListItem(name=key, type=k_type))
            
        return RedisKeyListResponse(count=len(results), keys=results)
        
    except Exception as e:
        logging.error(f"Failed to list redis keys: {e}")
        raise HTTPException(status_code=500, detail=str(e))

class RedisKeyDetailResponse(BaseModel):
    name: str
    type: str
    ttl: int
    value: Any

@router.get("/redis/key-detail", response_model=RedisKeyDetailResponse)
async def get_redis_key_detail(
    key: str,
    user: Dict = Depends(require_permission("element", "element:system:config_save"))
):
    """
    Get detailed value and metadata of a specific Redis key.
    """
    try:
        if not settings.REDIS_ENABLE:
            raise HTTPException(status_code=400, detail="Redis is disabled")
            
        r = await redis.get_redis()
        if not r:
            await redis.init_redis()
            r = await redis.get_redis()
            
        if not r:
            raise HTTPException(status_code=500, detail="Redis client not available")

        # Verify key exists
        exists = await r.exists(key)
        if not exists:
            raise HTTPException(status_code=404, detail="Key not found")

        # Get type & ttl
        k_type = await r.type(key)
        ttl = await r.ttl(key)

        # Retrieve value based on type
        value = None
        if k_type == "string":
            value = await r.get(key)
        elif k_type == "hash":
            # 使用 binary 客户端读取，防止含 embedding 等二进制字段时 UnicodeDecodeError
            r_binary = await redis.get_redis_binary()
            raw_hash = await r_binary.hgetall(key)
            value = {}
            for field_bytes, val_bytes in raw_hash.items():
                # 字段名解码
                try:
                    field_str = field_bytes.decode("utf-8") if isinstance(field_bytes, bytes) else field_bytes
                except Exception:
                    field_str = f"<binary-key: {len(field_bytes)} bytes>"
                # 字段值解码
                if isinstance(val_bytes, bytes):
                    try:
                        value[field_str] = val_bytes.decode("utf-8")
                    except Exception:
                        value[field_str] = f"<binary: {len(val_bytes)} bytes>"
                else:
                    value[field_str] = val_bytes
        elif k_type == "list":
            value = await r.lrange(key, 0, -1)
        elif k_type == "set":
            value = list(await r.smembers(key))
        elif k_type == "zset":
            zset_data = await r.zrange(key, 0, -1, withscores=True)
            # Format as [{"member": m, "score": s}]
            value = [{"member": m, "score": s} for m, s in zset_data]
        else:
            value = f"(Unsupported type: {k_type})"

        return RedisKeyDetailResponse(name=key, type=k_type, ttl=ttl, value=value)

    except HTTPException as he:
        raise he
    except Exception as e:
        logging.error(f"Failed to get redis key detail for {key}: {e}")
        raise HTTPException(status_code=500, detail=str(e))

@router.delete("/redis/key")
async def delete_redis_key(
    key: str,
    user: Dict = Depends(require_permission("element", "element:system:config_save"))
):
    """
    Delete a specific key from Redis.
    """
    try:
        if not settings.REDIS_ENABLE:
            raise HTTPException(status_code=400, detail="Redis is disabled")
            
        r = await redis.get_redis()
        if not r:
            await redis.init_redis()
            r = await redis.get_redis()
            
        if not r:
            raise HTTPException(status_code=500, detail="Redis client not available")

        deleted = await r.delete(key)
        if not deleted:
            raise HTTPException(status_code=404, detail="Key not found or already deleted")

        return {"status": "success", "message": f"Key '{key}' deleted successfully."}

    except HTTPException as he:
        raise he
    except Exception as e:
        logging.error(f"Failed to delete redis key {key}: {e}")
        raise HTTPException(status_code=500, detail=str(e))

# --- New Configuration Endpoints ---

class ConfigItem(BaseModel):
    key: str
    value: str
    description: Optional[str] = None
    is_secret: bool = False

class ConfigUpdateRequest(BaseModel):
    updates: List[ConfigItem]


DEPLOYMENT_CHECKLIST_KEY = "deployment_setup_checklist"
DEPLOYMENT_CHECKLIST_VERSION = "post_install_v2"
DEPLOYMENT_CHECKLIST_ITEMS = (
    "model_config",
    "knowledge_environment",
    "system_config",
    "agent_config",
)


class DeploymentChecklistUpdate(BaseModel):
    item_id: str
    completed: bool = True


def _default_deployment_checklist() -> Dict[str, Any]:
    return {
        "version": DEPLOYMENT_CHECKLIST_VERSION,
        "completed": {item_id: False for item_id in DEPLOYMENT_CHECKLIST_ITEMS},
    }


async def _get_deployment_checklist() -> Dict[str, Any]:
    default = _default_deployment_checklist()
    raw = await ConfigService.get(DEPLOYMENT_CHECKLIST_KEY)
    if not raw:
        return default
    try:
        value = json.loads(raw)
    except (TypeError, json.JSONDecodeError):
        return default
    if not isinstance(value, dict) or value.get("version") != DEPLOYMENT_CHECKLIST_VERSION:
        return default
    completed = value.get("completed")
    if not isinstance(completed, dict):
        return default
    return {
        "version": DEPLOYMENT_CHECKLIST_VERSION,
        "completed": {
            item_id: bool(completed.get(item_id, False))
            for item_id in DEPLOYMENT_CHECKLIST_ITEMS
        },
    }


@router.get("/setup-checklist")
async def get_deployment_checklist(user: Dict = Depends(require_admin)):
    """Return the deployment checklist; only administrators can see it."""
    return await _get_deployment_checklist()


@router.put("/setup-checklist")
async def update_deployment_checklist(
    request: DeploymentChecklistUpdate,
    user: Dict = Depends(require_admin),
):
    """Update one deployment checklist item for the whole installation."""
    if request.item_id not in DEPLOYMENT_CHECKLIST_ITEMS:
        raise HTTPException(status_code=400, detail="Invalid deployment checklist item")
    checklist = await _get_deployment_checklist()
    checklist["completed"][request.item_id] = request.completed
    await ConfigService.set_config(
        DEPLOYMENT_CHECKLIST_KEY,
        json.dumps(checklist, ensure_ascii=False, separators=(",", ":")),
        description="首次部署后的管理员检查清单状态",
        category="internal",
        is_secret=False,
        changed_by=user.get("user_name", "admin"),
        change_reason="Update deployment setup checklist",
    )
    return checklist

@router.get("/configs", response_model=Dict[str, List[Dict[str, Any]]])
async def get_system_configs(
    user: Dict = Depends(require_permission("menu", "menu:system:config"))
):
    """
    Get all system configurations grouped by category.
    Sensitive values are masked.
    """
    try:
        return await ConfigService.get_all_configs_grouped()
    except Exception as e:
        logging.error(f"Failed to get configs: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/configs/oauth2/meta")
async def get_oauth2_config_meta(
    user: Dict = Depends(require_permission("menu", "menu:system:config"))
):
    """返回 OAuth2 实际生效的回调地址，供配置页展示与测试登录使用。

    优先口径必须是后端 ``app_public_url → APP_PUBLIC_URL → 空``，不能用
    ``window.location.origin`` 猜，否则内网访问或环境变量回退时与真实
    redirect_uri 不一致，IdP 会拒绝授权。
    """
    from app.services.app_public_url_service import get_app_public_url
    from app.services.oauth2_config import (
        build_oauth2_callback_url,
        load_oauth2_config,
        oauth2_login_available,
    )

    cfg = await load_oauth2_config()
    public_base = await get_app_public_url()
    return {
        "status": "success",
        "data": {
            "public_base_url": public_base,
            "callback_url": build_oauth2_callback_url(public_base),
            "login_available": oauth2_login_available(cfg, public_base),
        },
    }


@router.put("/configs")
async def update_system_configs(
    request: ConfigUpdateRequest,
    user: Dict = Depends(require_permission("element", "element:system:config_save"))
):
    """
    Bulk update system configurations.
    """
    try:
        updates = [item.model_dump() for item in request.updates]
        # Pass the username to the service for audit logging
        result = await ConfigService.bulk_update(
            updates, changed_by=user.get("user_name", "admin")
        )

        touched_keys = {str(item.get("key") or "") for item in updates}
        if "platform_timezone" in touched_keys:
            from app.services.platform_timezone import (
                PLATFORM_TIMEZONE_CONFIG_KEY,
                refresh_platform_timezone,
                validate_timezone_name,
            )
            from app.services.ai.scheduler_service import scheduler_service
            from app.services.ai.time_anchor import get_default_timezone

            # Re-validate persisted value and refresh caches
            raw = await ConfigService.get(PLATFORM_TIMEZONE_CONFIG_KEY, "Asia/Shanghai")
            validated = validate_timezone_name(raw)
            if validated != raw:
                await ConfigService.update_config_value(
                    PLATFORM_TIMEZONE_CONFIG_KEY,
                    validated,
                    changed_by=user.get("user_name", "admin"),
                    change_reason="Normalize invalid platform_timezone",
                )
            await refresh_platform_timezone()
            get_default_timezone.cache_clear()
            try:
                await scheduler_service.apply_platform_timezone_change()
            except Exception as sched_exc:
                logging.warning(f"Scheduler reload after timezone change failed: {sched_exc}")

        # skipped 一定要回给前端：密钥输入框里回显的是脱敏串，原样提交回来会被服务层
        # 跳过（保留库里的真实密钥）。只回「保存成功」的话，管理员会以为密钥换掉了。
        skipped = result.get("skipped") or []
        return {
            "status": "success",
            "message": "Configurations updated successfully.",
            "updated": result.get("updated") or [],
            "skipped": skipped,
        }
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    except Exception as e:
        logging.error(f"Failed to update configs: {e}")
        raise HTTPException(status_code=500, detail=str(e))


class EmailTestRequest(BaseModel):
    to: Optional[str] = None


@router.post("/configs/email/test", summary="测试邮件服务配置")
async def test_email_service(
    payload: EmailTestRequest,
    user: Dict = Depends(require_permission("element", "element:system:config_save")),
):
    """用**已保存**的配置发一封测试邮件。

    刻意不接受请求体里的 SMTP 参数：前端拿到的是脱敏后的密码，无法用它发信；
    因此这里只认库里已保存的值，界面必须提示「请先保存再测试」。
    """
    from starlette.concurrency import run_in_threadpool

    from app.services.email_delivery_service import EmailDeliveryService

    settings = await EmailDeliveryService.load_global_smtp_settings()
    if settings is None:
        return {"ok": False, "message": "邮件服务未启用，或配置不完整（至少需要 SMTP 服务器地址）"}

    try:
        to = EmailDeliveryService.parse_recipients(payload.to)
    except ValueError as exc:
        # 粘贴带 tab/换行的地址原会冒泡成 500；这是表单输入错误，应返回可读 400。
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if not to:
        fallback = settings.effective_from()
        if not fallback:
            return {"ok": False, "message": "未指定收件人，且未配置发件人地址可用于自测"}
        to = [fallback]

    # send_mail 是同步阻塞的（smtplib），必须丢到线程池，否则会卡住事件循环。
    ok, message = await run_in_threadpool(
        EmailDeliveryService.send_mail,
        settings,
        to,
        f"【{settings.sender_name}】邮件服务测试",
        "这是一封测试邮件。收到它说明平台邮件服务配置可用。\n",
    )
    return {"ok": ok, "message": message}


class ImageModelsRequest(BaseModel):
    """拉取图像模型列表的入参。

    两个字段都允许为空：为空时用库里已保存的地址/密钥，这样管理员打开弹窗就能
    直接看到列表；填了则用当前输入框里的值，便于「先验证再保存」。
    """

    base_url: Optional[str] = None
    api_key: Optional[str] = None


@router.post("/configs/image-models", summary="拉取图像模型列表（系统设置 · 图像）")
async def list_image_models_endpoint(
    payload: Optional[ImageModelsRequest] = Body(default=None),
    user: Dict = Depends(require_permission("element", "element:system:config_save")),
):
    """代理 ``GET {API 地址}/models``。

    由后端代发而不是让前端直连：密钥只应留在后端，且浏览器直连第三方网关会被跨域拦下。
    失败时把上游原文回给前端——管理员需要看到「401 密钥无效」这种话，才知道该改哪个字段。
    """
    from app.services.ai.tools.image_generation_tool import list_image_models

    body = payload or ImageModelsRequest()
    try:
        result = await list_image_models(
            base_url=body.base_url, api_key=body.api_key
        )
    except PermissionError as exc:
        return {"ok": False, "message": str(exc)}
    except ValueError as exc:
        return {"ok": False, "message": str(exc)}
    except Exception as exc:  # noqa: BLE001 - 兜底，别让弹窗因为异常白屏
        logging.error(f"Failed to list image models: {exc}")
        return {"ok": False, "message": f"拉取模型列表失败：{exc}"}
    return {"ok": True, **result}


class ImageTestRequest(BaseModel):
    """「测试生成」入参。

    三个配置字段都允许为空：空着就用库里已保存的值，填了就用输入框里的当前值，
    这样「改了地址/模型但还没保存」也能先试通再保存。
    """

    prompt: str
    size: Optional[str] = None
    base_url: Optional[str] = None
    api_key: Optional[str] = None
    model: Optional[str] = None
    # 协议也要能覆盖：改了格式没保存就点测试时，测的必须是界面上选的这个协议。
    api_format: Optional[str] = None
    # 开关 / 白名单 / 前缀 / 超时同样要能覆盖。少了它们，管理员「先关掉开关测一下会不会被拒」
    # 「把超时改大再测」这类操作永远测不准：真正跑的还是库里那一套。
    enabled: Optional[bool] = None
    allowed_sizes: Optional[List[str]] = None
    prompt_prefix: Optional[str] = None
    timeout_seconds: Optional[float] = None


class ImageEditTestRequest(BaseModel):
    """「测试改图」入参。

    没有 prompt / size：这一项测的是「这个模型能不能吃图输入」，用的是内置样图与
    固定指令，让不同模型之间可比。配置字段同样允许为空——空着就用库里已保存的值。
    """

    base_url: Optional[str] = None
    api_key: Optional[str] = None
    # 改图模型：``None`` = 没动这一项（按库里配置走）；空串 = 界面上点了「跟随生图」
    # 但还没保存；非空 = 界面指定了模型。三种状态语义不同，不能一律转成 None。
    model: Optional[str] = None
    # 改图协议（三档之一）。真正参与请求分派——与生图的 image_api_format 互不影响。
    api_format: Optional[str] = None
    # 界面当前的生图模型：``model`` 为空串（跟随）时用它回退，否则
    # 「改了生图模型还没保存就点测试」测的还是库里的旧模型。
    fallback_model: Optional[str] = None
    # 改图也有自己的超时体验：同一个网关，改图往往比文生图慢一半，
    # 不改大就得等它自己断。开关同理——测试要能验证「关掉后确实被拒」。
    enabled: Optional[bool] = None
    timeout_seconds: Optional[float] = None


@router.post(
    "/configs/image-generation/test-edit",
    summary="测试改图（系统设置 · 图像）",
)
async def test_image_edit(
    payload: ImageEditTestRequest,
    user: Dict = Depends(require_permission("element", "element:system:config_save")),
):
    """用内置样图真实调一次改图，验证当前模型能不能吃图输入。

    **不落盘、不发布产物、不写数据库**：结果以 data URL 直接回给设置页预览。

    为什么单独一个测试：一个只支持文生图的模型（例如只有 ``openai`` 端点的
    ``kolors``）在配置上完全合法，「测试生成」也会通过，但改图会全 500。
    这个差别只有真发一张图过去才看得出来。
    """
    from app.services.ai.tools.image_generation_tool import preview_image_edit

    try:
        result = await preview_image_edit(
            base_url=payload.base_url,
            api_key=payload.api_key,
            model=payload.model,
            api_format=payload.api_format,
            enabled=payload.enabled,
            timeout_seconds=payload.timeout_seconds,
            fallback_model=payload.fallback_model,
        )
    except (PermissionError, ValueError) as exc:
        return {"ok": False, "message": str(exc), "supports_edit": False}
    except Exception as exc:  # noqa: BLE001 - 设置页要看到原因，不能白屏
        logging.error(f"Image edit test failed: {exc}")
        return {
            "ok": False,
            "message": f"测试失败：{exc}",
            "supports_edit": False,
        }
    return {"ok": True, **result}


@router.post("/configs/image-generation/test", summary="测试生成（系统设置 · 图像）")
async def test_image_generation(
    payload: ImageTestRequest,
    user: Dict = Depends(require_permission("element", "element:system:config_save")),
):
    """用当前配置真实调一次图像模型，验证能不能出图。

    **不落盘、不发布产物、不写数据库**：结果以 data URL 直接回给设置页预览。
    管理员配完地址密钥最需要确认的就是「到底通不通」，而这个答案只有真跑一次才有。
    业务逻辑在 ``preview_image_generation`` 里，端点只负责权限与错误转成可读文案。
    """
    from app.services.ai.tools.image_generation_tool import preview_image_generation

    try:
        result = await preview_image_generation(
            prompt=payload.prompt,
            size=payload.size,
            base_url=payload.base_url,
            api_key=payload.api_key,
            model=payload.model,
            api_format=payload.api_format,
            enabled=payload.enabled,
            allowed_sizes=payload.allowed_sizes,
            prompt_prefix=payload.prompt_prefix,
            timeout_seconds=payload.timeout_seconds,
        )
    except (PermissionError, ValueError) as exc:
        return {"ok": False, "message": str(exc)}
    except Exception as exc:  # noqa: BLE001 - 设置页要看到原因，不能白屏
        logging.error(f"Image generation test failed: {exc}")
        return {"ok": False, "message": f"测试失败：{exc}"}
    return {"ok": True, **result}


@router.get("/configs/image-generation/status", summary="图像生成可用状态（对话页入口用）")
async def get_image_generation_status(
    agent_id: Optional[str] = None,
    user: Dict = Depends(require_api_key),
):
    """给对话输入框的「图像参数」入口判定能不能点。

    只看系统层：``system_enabled=False`` → 「未开启」，用户得找管理员。

    **不再回「当前智能体有没有勾 generate_image / edit_image」**。早先按
    ``agent_id`` 的已发布版本查过，但「智能委派」这类入口智能体只负责往下分发，
    本身不会勾业务工具，而真正执行的是被委派的子智能体——前端手里那个
    ``agent_id`` 代表不了它。判错会把「可用」显示成「不可用」，代价远大于
    让运行时去报错（用户至少知道发生了什么）。

    ``agent_id`` 参数保留：老前端仍在传，将来若要做「按智能体给不同尺寸白名单」
    还有用。

    只回布尔与尺寸白名单，**不回任何密钥**——这个接口普通登录用户可访问。
    """
    from app.services.ai.tools.image_generation_tool import load_image_generation_config

    config = await load_image_generation_config()
    # 改图只看总开关：它自己的协议是写死的聊天接口（见 request_image_once），
    # 不受「生图用哪个端点」影响，所以这里不再拿 api_format 判一遍。
    payload: Dict[str, Any] = {
        "system_enabled": bool(config["enabled"]),
        "allowed_sizes": config["allowed_sizes"],
        "default_size": config["default_size"],
        "max_images": config["max_images_per_call"],
        # 系统层面能不能改图：只看总开关，与智能体无关。
        "edit_system_enabled": bool(config["enabled"]),
        # 字段保留：前端已经按它渲染提示，豁免原因将来可能再加（比如换模型）
        "edit_unavailable_reason": "" if config["enabled"] else "图像生成总开关未开启，请联系管理员",
    }

    return payload


@router.get("/branding")
async def get_branding_settings(
    user: Dict = Depends(require_permission("menu", "menu:system:config"))
):
    """获取品牌个性化配置（管理端）。

    额外返回 ``apple_touch_icon_url``：iPhone 桌面图标是否已生成、当前是哪一版。
    前端用它渲染预览并区分「已生成 / 未生成（升级前上传的老图标）」两种状态。
    """
    settings = await BrandingSettingsService.get_raw_settings()
    settings["apple_touch_icon_url"] = _apple_touch_icon_url()
    return settings


@router.put("/branding")
async def update_branding_settings(
    body: BrandingSettingsUpdate,
    user: Dict = Depends(require_permission("element", "element:system:config_save")),
):
    """保存品牌个性化配置。"""
    await BrandingSettingsService.update_settings(
        enabled=body.enabled,
        product_name=body.product_name,
        login_subtitle=body.login_subtitle,
        icon_url=body.icon_url,
        hide_login_sso=body.hide_login_sso,
        hide_version_link=body.hide_version_link,
        contact_markdown=body.contact_markdown,
        copyright_text=body.copyright_text,
        default_agent_name=body.default_agent_name,
        changed_by=user.get("user_name", "admin"),
    )
    settings = await BrandingSettingsService.get_raw_settings()
    settings["apple_touch_icon_url"] = _apple_touch_icon_url()
    return settings


@router.post("/branding/icon")
async def upload_branding_icon(
    file: UploadFile = File(...),
    apple_touch_icon: Optional[UploadFile] = File(None),
    apple_touch_scale: Optional[str] = Form(None),
    apple_touch_background: Optional[str] = Form(None),
    apple_touch_color1: Optional[str] = Form(None),
    apple_touch_color2: Optional[str] = Form(None),
    apple_touch_gradient: Optional[str] = Form(None),
    user: Dict = Depends(require_permission("element", "element:system:config_save")),
):
    """上传品牌 Logo / Favicon（PNG/JPEG/WebP/SVG，最大 512KB）。

    可同时提交 ``apple_touch_icon``：前端用 canvas 合成的 180×180 满版不透明 PNG，
    专供 iOS「添加到主屏幕」使用。它是**可选**的——SVG（或浏览器合成失败）时前端
    不传，此时会删掉上一次的自定义桌面图标，让 `/apple-touch-icon.png` 回退默认图，
    而不是让换了品牌的实例继续挂着上一家的桌面图标。
    """
    content_type = (file.content_type or "").lower()
    ext = ALLOWED_ICON_TYPES.get(content_type)
    if not ext:
        raise HTTPException(status_code=400, detail="仅支持 PNG、JPEG、WebP、SVG 图片")

    data = await file.read()
    if len(data) > MAX_ICON_BYTES:
        raise HTTPException(status_code=400, detail="图片大小不能超过 512KB")

    apple_touch_data: Optional[bytes] = None
    if apple_touch_icon is not None:
        touch_type = (apple_touch_icon.content_type or "").lower()
        if touch_type not in ALLOWED_APPLE_TOUCH_ICON_TYPES:
            raise HTTPException(status_code=400, detail="桌面图标必须是 PNG 图片")
        apple_touch_data = await apple_touch_icon.read()
        if len(apple_touch_data) > MAX_ICON_BYTES:
            raise HTTPException(status_code=400, detail="桌面图标大小不能超过 512KB")

    os.makedirs(BRANDING_UPLOAD_DIR, exist_ok=True)
    filename = f"icon{ext}"
    save_path = os.path.join(BRANDING_UPLOAD_DIR, filename)
    with open(save_path, "wb") as f:
        f.write(data)

    apple_touch_path = os.path.join(BRANDING_UPLOAD_DIR, APPLE_TOUCH_ICON_FILENAME)
    if apple_touch_data is not None:
        with open(apple_touch_path, "wb") as f:
            f.write(apple_touch_data)
    # 没带合成图时**保留**旧图：这条分支几乎只在浏览器合成真的失败时出现，
    # 为它删掉一张正在生效的桌面图标，等于让 iOS 立刻退回默认图；换品牌时前端正常都会
    # 带上新合成图，真要清空请走「还原默认」（那里会删）。

    if apple_touch_data is not None:
        # 只有真的带来了合成图才写参数：否则「只换 favicon」的调用会把管理员调好的
        # 桌面图标参数冲成表单默认值。
        params = _apple_touch_params_from_form(
            apple_touch_scale,
            apple_touch_background,
            apple_touch_color1,
            apple_touch_color2,
            apple_touch_gradient,
        )
        await BrandingSettingsService.save_apple_touch_params(
            params, changed_by=user.get("user_name", "admin")
        )
    else:
        # 没带合成图：把「已存储」的参数回给前端，而不是表单默认值，
        # 否则前端会把本地调好的参数覆盖成默认，界面与实际配置对不上。
        stored = await BrandingSettingsService.get_raw_settings()
        params = stored.get("apple_touch_icon_params") or {}

    icon_url = f"/branding/{filename}?t={int(time.time())}"
    return {
        "icon_url": icon_url,
        "apple_touch_icon": bool(apple_touch_data),
        "apple_touch_icon_url": _apple_touch_icon_url(),
        "apple_touch_icon_params": params,
    }


@router.post("/branding/icon/apple-touch")
async def upload_apple_touch_icon(
    apple_touch_icon: UploadFile = File(...),
    apple_touch_scale: Optional[str] = Form(None),
    apple_touch_background: Optional[str] = Form(None),
    apple_touch_color1: Optional[str] = Form(None),
    apple_touch_color2: Optional[str] = Form(None),
    apple_touch_gradient: Optional[str] = Form(None),
    user: Dict = Depends(require_permission("element", "element:system:config_save")),
):
    """单独（重）生成 iPhone 桌面图标，不动 favicon 原图。

    两个场景：① 管理员只调缩放/背景，只想重出这一张；② 品牌图标是旧版本上传的、
    库里还没有合成图（此时 iOS 只能拿到默认图），用现有原图补生成一次即可，
    不需要重新上传原图。
    """
    touch_type = (apple_touch_icon.content_type or "").lower()
    if touch_type not in ALLOWED_APPLE_TOUCH_ICON_TYPES:
        raise HTTPException(status_code=400, detail="桌面图标必须是 PNG 图片")
    data = await apple_touch_icon.read()
    if len(data) > MAX_ICON_BYTES:
        raise HTTPException(status_code=400, detail="桌面图标大小不能超过 512KB")

    os.makedirs(BRANDING_UPLOAD_DIR, exist_ok=True)
    with open(os.path.join(BRANDING_UPLOAD_DIR, APPLE_TOUCH_ICON_FILENAME), "wb") as f:
        f.write(data)

    params = _apple_touch_params_from_form(
        apple_touch_scale,
        apple_touch_background,
        apple_touch_color1,
        apple_touch_color2,
        apple_touch_gradient,
    )
    await BrandingSettingsService.save_apple_touch_params(
        params, changed_by=user.get("user_name", "admin")
    )
    return {
        "apple_touch_icon_url": _apple_touch_icon_url(),
        "apple_touch_icon_params": params,
    }


@router.post("/branding/icon/reset")
async def reset_branding_icon(
    user: Dict = Depends(require_permission("element", "element:system:config_save")),
):
    """还原品牌 Logo / Favicon 为平台默认图标，并清理已上传的自定义图标文件。"""
    removed: List[str] = []
    filenames = [f"icon{ext}" for ext in sorted(set(ALLOWED_ICON_TYPES.values()))]
    filenames.append(APPLE_TOUCH_ICON_FILENAME)
    for filename in filenames:
        path = os.path.join(BRANDING_UPLOAD_DIR, filename)
        if not os.path.isfile(path):
            continue
        try:
            os.remove(path)
            removed.append(filename)
        except OSError as exc:
            # 文件删除失败不影响配置还原，仅记录日志
            logging.warning("Failed to remove branding icon %s: %s", path, exc)

    raw = await BrandingSettingsService.reset_icon(changed_by=user.get("user_name", "admin"))
    return {
        "icon_url": raw["icon_url"],
        "removed": removed,
        "apple_touch_icon_url": _apple_touch_icon_url(),
        "apple_touch_icon_params": raw["apple_touch_icon_params"],
    }


# --- Log & Partition Management Endpoints (Admin Only) ---

class LogConfigUpdateRequest(BaseModel):
    audit_log_retention_days: int

@router.get("/logs/config")
async def get_logs_config(
    user: Dict = Depends(require_admin)
):
    """
    Get audit log retention configuration days.
    """
    retention = await ConfigService.get("audit_log_retention_days", default="90")
    return {"audit_log_retention_days": int(retention) if retention.isdigit() else 90}

@router.post("/logs/config")
async def update_logs_config(
    payload: LogConfigUpdateRequest,
    user: Dict = Depends(require_admin)
):
    """
    Update log retention days configuration.
    """
    days = payload.audit_log_retention_days
    if days <= 0 or days > 3650:
        raise HTTPException(status_code=400, detail="日志保留天数必须在 1 到 3650 之间")
    
    await ConfigService.update_config_value(
        "audit_log_retention_days", 
        str(days), 
        changed_by=user.get("user_name", "admin"),
        change_reason="Update via Log Management Tab"
    )
    return {"status": "success", "message": "配置更新成功"}

@router.get("/logs/partitions")
async def get_logs_partitions(
    user: Dict = Depends(require_admin),
    db: AsyncSession = Depends(get_db_session)
):
    """
    Get MySQL physical partition lists for audit and trace logs.
    """
    from app.services.partition_service import PartitionService
    try:
        partitions = await PartitionService.get_partition_status(db)
        return partitions
    except Exception as e:
        logging.error(f"Failed to fetch partitions: {e}")
        raise HTTPException(status_code=500, detail=f"获取分区状态失败: {str(e)}")

@router.post("/logs/cleanup")
async def manual_cleanup_logs(
    user: Dict = Depends(require_admin),
    db: AsyncSession = Depends(get_db_session)
):
    """
    Manually trigger cleanup of expired audit and trace logs.
    """
    from app.services.partition_service import PartitionService
    retention_str = await ConfigService.get("audit_log_retention_days", default="90")
    try:
        retention_days = int(retention_str)
    except (ValueError, TypeError):
        retention_days = 90
        
    try:
        res = await PartitionService.prune_expired_logs(db, retention_days)
        return res
    except Exception as e:
        logging.error(f"Failed to cleanup logs: {e}")
        raise HTTPException(status_code=500, detail=f"清理历史日志失败: {str(e)}")

# ---------------------------------------------------------------------------
# 系统配置功能引导（全局一份，存 Redis 单键）
# ---------------------------------------------------------------------------

SYSTEM_CONFIG_TOUR_KEY = "agent:tour:system_config"


class SystemConfigTourState(BaseModel):
    """引导完成态。

    引导是系统级、全局共用：谁看完（或谁关掉）都写同一份，
    所以没有 step —— 进度只存前端 sessionStorage，全局存步数会让下一个人从半路开始。
    """

    version: int = 0
    completed_at: str = ""
    completed_by: int = 0
    completed_by_name: str = ""
    skipped: bool = False


class SystemConfigTourUpdate(BaseModel):
    version: int = 0
    completed_at: str = ""
    skipped: bool = False


def _tour_user_name(user: Dict[str, Any]) -> str:
    return str(user.get("real_name") or user.get("user_name") or "")


async def _read_tour_state() -> SystemConfigTourState:
    redis_client = await redis.get_redis()
    if not redis_client:
        raise HTTPException(status_code=503, detail="Redis 服务不可用")
    raw = await redis_client.get(SYSTEM_CONFIG_TOUR_KEY)
    if not raw:
        return SystemConfigTourState()
    text = raw.decode("utf-8") if isinstance(raw, bytes) else str(raw)
    try:
        return SystemConfigTourState(**json.loads(text))
    except Exception as exc:
        # 值被写坏时按未完成处理：宁可多播一次，也不让新部署的人漏掉引导
        logging.warning("系统配置引导状态解析失败，按未完成处理: %s", exc)
        return SystemConfigTourState()


@router.get("/tour", summary="读取系统配置引导的全局完成状态")
async def get_system_config_tour(
    user: Dict = Depends(require_permission("menu", "menu:system:config"))
):
    """任何能进系统配置页的人都可以读，用来决定要不要自动播。"""
    state = await _read_tour_state()
    return {"code": 0, "data": state.model_dump()}


@router.put("/tour", summary="写入系统配置引导的全局完成状态")
async def update_system_config_tour(
    body: SystemConfigTourUpdate,
    user: Dict = Depends(require_permission("menu", "menu:system:config"))
):
    """看完或跳过都写完成态；只要求菜单权限，不要求 config_save。"""
    redis_client = await redis.get_redis()
    if not redis_client:
        raise HTTPException(status_code=503, detail="Redis 服务不可用")

    state = SystemConfigTourState(
        version=int(body.version),
        completed_at=body.completed_at.strip(),
        completed_by=int(user.get("user_id") or 0),
        completed_by_name=_tour_user_name(user),
        skipped=bool(body.skipped),
    )
    await redis_client.set(SYSTEM_CONFIG_TOUR_KEY, state.model_dump_json())
    return {"code": 0, "data": state.model_dump()}


# ── 版本检测（当前版本 vs Gitee 最新 tag）────────────────────────────────
#
# 任何人登录后都能看到「有没有新版本」：普通用户升不了级，但「我用的是不是旧版」
# 本身不该只对管理员可见。升级动作仍在运维手里，接口不提供也不引导一键升级。

PORTAL_PREFS_KEY = "agent:portal_prefs:{user_id}"


class UpdateCheckRequest(BaseModel):
    """手动检查的入参。

    ``current`` 由前端传它正在展示的版本号：界面显示什么，就按什么判断，
    避免出现「界面写着 1.0.23 却说你已是最新」这种自相矛盾。
    不传则退回后端 APP_VERSION。
    """

    current: Optional[str] = None


async def _read_ignored_update_version(user_id: int) -> str:
    """读用户「忽略此版本」偏好。

    与 portal_prefs 同键同结构（整个账号偏好是一个 JSON），这里只取一个字段，
    所以不引入那套模型解析，读不到就当作没忽略。
    """

    redis_client = await redis.get_redis()
    if not redis_client:
        return ""
    try:
        raw = await redis_client.get(PORTAL_PREFS_KEY.format(user_id=user_id))
        if not raw:
            return ""
        decoded = raw.decode("utf-8") if isinstance(raw, bytes) else str(raw)
        parsed = json.loads(decoded)
        if not isinstance(parsed, dict):
            return ""
        return str(parsed.get("ignored_update_version") or "").strip()
    except Exception as exc:  # noqa: BLE001 - 偏好读失败不该让版本检测整体失败
        logger.warning("Failed to read ignored update version: %s", exc)
        return ""


def _with_user_prefs(payload: Dict[str, Any], ignored_version: str) -> Dict[str, Any]:
    """把「用户忽略过哪个版本」合并进结果。

    只按**归一化后的三段版本**比对：忽略 1.0.24 之后，上游出现 1.0.25 会重新提示，
    这正是「忽略此版本」该有的语义——不是永久静音。
    """

    latest_normalized = str(payload.get("latest_normalized") or "").strip()
    ignored = bool(ignored_version) and ignored_version == latest_normalized
    result = dict(payload)
    result["ignored_version"] = ignored_version
    result["ignored"] = ignored
    result["should_prompt"] = bool(payload.get("has_update")) and not ignored
    return result


@router.get("/update-check", summary="读取平台版本检测结果（有新版本时提示）")
async def get_update_check(
    current: Optional[str] = None,
    user: Dict = Depends(require_api_key),
):
    """读缓存结果，缓存缺失时才回源一次 Gitee。

    打开菜单就回源会让「看一眼版本号」变成每次一个外部请求，因此这里默认读缓存；
    想立刻刷新走 POST。
    """

    from app.services.update_check_service import check_for_update

    payload = await check_for_update(current)
    ignored_version = await _read_ignored_update_version(int(user["user_id"]))
    return {"code": 0, "data": _with_user_prefs(payload, ignored_version)}


@router.post("/update-check", summary="立即检查是否有新版本")
async def post_update_check(
    body: Optional[UpdateCheckRequest] = Body(default=None),
    user: Dict = Depends(require_api_key),
):
    """用户点「检查更新」时调用：绕过 24h 缓存，受 60 秒节流约束。

    上游失败也返回 200 —— 失败原因放在 ``data.error`` 里交给前端展示成一句人话。
    """

    from app.services.update_check_service import check_for_update

    payload = await check_for_update(getattr(body, "current", None), force=True)
    ignored_version = await _read_ignored_update_version(int(user["user_id"]))
    return {"code": 0, "data": _with_user_prefs(payload, ignored_version)}
