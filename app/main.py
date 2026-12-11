import sys

import logging

# Configure logging before importing application modules. FastMCP may configure
# a RichHandler at import time; the platform format must remain authoritative.
logging.basicConfig(
    level=logging.INFO,
    format='%(levelname)s:     %(message)s'
)

from fastapi import FastAPI, HTTPException, Cookie, Depends, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.openapi.docs import get_swagger_ui_html, get_redoc_html
from fastapi.responses import JSONResponse, RedirectResponse, Response
from fastapi.exceptions import RequestValidationError # Import Validation Error
from contextlib import asynccontextmanager
from typing import Optional
from app.api.portal.api import portal_router
from app.api.v1.api import v1_router
from app.core.config import resolve_cors_origins, settings
from app.core import database, redis
from app.core.middleware import AccessLogMiddleware, SecurityHeadersMiddleware
from app.core.logging_filters import install_cancellation_log_filters
from app.services.audit_service import AuditService
from app.services.auth_service import AuthService
from app.services.branding_settings_service import DEFAULT_PLATFORM_BRAND_NAME, BrandingSettingsService
from app.core.errors import ErrorCode, RagFlowError
from app.core.openapi import custom_openapi, tags_metadata # Import OpenAPI Logic
from asynch.errors import InterfaceError
from aiomysql import OperationalError
import datetime
import uuid
import os
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse
from app.core.orm import get_db_session
from app.services.mcp.echo_security import is_echo_mcp_mounted
from app.services.mcp.echo_server import (
    EchoServerIdMiddleware,
    echo_mcp_http_app,
    echo_mcp_lifespan,
)
from app.services.mcp.platform_mcp import platform_mcp_http_app, platform_mcp_lifespan
from app.api.mcp_platform import router as mcp_platform_router
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select
from sqlalchemy.exc import OperationalError as SQLAlchemyOperationalError, ProgrammingError

logger = logging.getLogger(__name__)


logging.getLogger('apscheduler').setLevel(logging.DEBUG)
install_cancellation_log_filters()

@asynccontextmanager
async def lifespan(app: FastAPI):
    # Startup
    import asyncio  # 启动链上的 deadline 与后台任务都要用，统一提到函数开头

    install_cancellation_log_filters()
    from app.core.vendor_license import current_decision

    license_decision = current_decision()
    if not license_decision.allowed:
        logging.error("厂商许可证未通过，打开页面会看到：%s", license_decision.message)
    elif license_decision.warn and license_decision.message:
        logging.warning("%s", license_decision.message)
    # 知识库图片原图曾放在 data/uploads/knowledge_images 下，而 data/uploads 整个
    # 挂在 /static/uploads 上（无鉴权）。现在目录已经挪到 data/knowledge_images，
    # 这里把历史文件搬过去——搬不动的只记日志，不影响启动。
    try:
        from app.services.knowledge_image_service import migrate_legacy_dir
        migrate_legacy_dir()
    except Exception as exc:  # noqa: BLE001 - 迁移是旁路
        logging.warning("知识库原图目录迁移失败（已忽略）: %s", exc)
    await database.init_db()
    await redis.init_redis()
    await AuditService.start_worker()

    # 多实例心跳：每 15s 把本节点快照写进共享 Redis，供「系统诊断 → 实例」聚合展示。
    # Redis 未启用时它自己会跳过，不阻塞启动。
    try:
        from app.services.instance_registry import heartbeat_reporter

        await heartbeat_reporter.start()
    except Exception as exc:  # noqa: BLE001 - 心跳是旁路，不能拖垮启动
        logging.warning("启动实例心跳上报失败（已忽略）: %s", exc)

    # 事件循环延迟采样：与心跳同属旁路。QPS / P95 只看 HTTP，事件循环被同步
    # 代码堵住时它们只会说「请求很少但很慢」，这个数能指出「里面堵住了」。
    try:
        from app.core.request_metrics import loop_lag

        loop_lag.start()
    except Exception as exc:  # noqa: BLE001 - 采样是旁路，不能拖垮启动
        logging.warning("启动事件循环延迟采样失败（已忽略）: %s", exc)
    
    # Initialize Oracle Thick Mode if requested
    if os.environ.get("USE_ORACLE_THICK_MODE") == "1":
        try:
            import oracledb
            lib_dir = os.environ.get("ORACLE_LIB_DIR", "/opt/oracle/instantclient")
            oracledb.init_oracle_client(lib_dir=lib_dir)
            logging.info(f"Oracle Thick Mode initialized with lib_dir: {lib_dir}")
        except Exception as e:
            logging.error(f"Failed to initialize Oracle Thick Mode: {e}")

    # Initialize Global HTTP Client
    from app.core.http_client import GlobalHttpClient
    await GlobalHttpClient.get_client()

    # 往下的启动步骤都是「旁路」：读配置、预热缓存、初始化追踪、装载调度器。
    # 它们原先只有 try/except——能兜住抛出的异常，兜不住「卡住」：目标库不可达、
    # 表被元数据锁挡住、对端连上却不回包时，协程会永远停在 await 上，日志停在上一条、
    # 端口不监听，而且一条报错都没有。这里统一加 deadline，超时即记 ERROR 并降级继续。
    from app.core.startup_guard import run_startup_step

    # Platform timezone cache (before scheduler)
    async def _refresh_platform_timezone_on_startup() -> None:
        from app.services.platform_timezone import refresh_platform_timezone
        from app.services.ai.time_anchor import get_default_timezone

        await refresh_platform_timezone()
        get_default_timezone.cache_clear()

    await run_startup_step(
        "平台时区缓存刷新",
        _refresh_platform_timezone_on_startup,
        timeout=10,
    )

    # 预热提示词品牌名缓存，并同步 API 文档品牌（未启用品牌个性化时回落到默认品牌）
    # 读的是 Redis + system_configs：读不到就保留启动时的默认标题，不阻断启动。
    brand_name = await run_startup_step(
        "提示词品牌名预热",
        BrandingSettingsService.refresh_prompt_brand_name,
        timeout=10,
    )
    if brand_name:
        app.title = brand_name
        app.description = _API_DESCRIPTION_TEMPLATE.replace("{platform_brand_name}", brand_name)
        app.openapi_schema = None

    try:
        from app.services.ai.skill_seeds import ensure_platform_skill_seeds

        ensure_platform_skill_seeds()
    except Exception as exc:
        logging.warning("Failed to install platform skill seeds on startup: %s", exc)

    # Start Task Scheduler
    # 两层兜底，缺一不可：
    # 1. jobstore 走同步 pymysql，且 SQL 在事件循环里执行——同步段由驱动自身的
    #    connect/read 超时兜住（见 scheduler_service._build_jobstore_url）；
    # 2. start() 里还有若干 async 读库（时区配置、reload_tasks、订阅装载），
    #    这里给整体一个 deadline，超时就丢弃半初始化的调度器。
    from app.services.ai.scheduler_service import scheduler_service
    if settings.TASK_SCHEDULER_ENABLED:
        try:
            await asyncio.wait_for(scheduler_service.start(), timeout=120)
        except asyncio.TimeoutError:
            logging.error(
                "启动任务调度器超时（120s），已丢弃半初始化的调度器，服务将以无调度器状态运行"
            )
            await scheduler_service.stop()
        except Exception as exc:
            # 调度器装载失败不应连带整个 API 服务起不来：先保证服务可用，
            # 用户还能登录修正导致失败的配置；装载循环本身已做逐条隔离。
            logging.error("启动任务调度器失败，服务将以无调度器状态运行: %s", exc, exc_info=True)
    else:
        logging.info("TASK_SCHEDULER_ENABLED 已关闭，当前节点不启动任务调度器")

    # local 元数据模式：启动时后台 ensure 索引 + 全量同步（不 DROP）
    from app.services.ai.local_vector_rebuild import maybe_rebuild_local_vectors_on_startup
    from app.services.ai.memory_index_service import maybe_ensure_memory_index_on_startup
    from app.services.ai.runtime.agentscope.workspace import (
        start_docker_workspace_reaper,
        start_k8s_workspace_reaper,
    )
    from app.services.ai.runtime.agentscope.docker_template_patch import (
        apply_agentscope_docker_patches,
    )

    apply_agentscope_docker_patches()
    start_docker_workspace_reaper()
    start_k8s_workspace_reaper()
    # 浏览器空闲会话巡检：clean_idle_sessions() 之前没有任何调用方（只有单测调过），
    # 导致空闲的 headless Chromium 只增不减，只能靠用户手动结束会话或重启服务。
    from app.services.ai.browser.browser_runtime import start_browser_session_reaper

    start_browser_session_reaper()
    # 启动时跳过自动全量同步本地向量（避免服务启动时大量调用 Embedding 接口与重度扫库），改由管理台按需手动触发
    # asyncio.create_task(maybe_rebuild_local_vectors_on_startup())
    # 记忆摘要索引：Redis 重启后易丢失，启动时自动 ensure（设计文档约定）。
    # 后台任务同样带 deadline：Redis 不响应时只丢一条告警，不会挂着一个永远跑不完的协程。
    asyncio.create_task(
        run_startup_step(
            "记忆摘要索引预热",
            maybe_ensure_memory_index_on_startup,
            timeout=60,
        ),
        name="startup-memory-index",
    )

    # 企业事件入站：异步派发 Worker（消费 Redis 队列 → 拉起目标 Agent）。
    # 测试可设 EVENT_DISPATCH_WORKER=0 关闭，避免干扰无 Redis / 无路由的用例。
    try:
        from app.services.events.dispatch_worker import start_event_dispatch_worker

        start_event_dispatch_worker()
    except Exception as exc:  # noqa: BLE001 - 旁路，不能拖垮启动
        logging.warning("启动事件派发 Worker 失败（已忽略）: %s", exc)

    # LLM 链路追踪（Langfuse）：配置来自数据库，冷启动读不到时由后台刷新协程在
    # 读到有效配置后自动补建 client。任何异常都只降级，绝不阻塞启动。
    async def _init_observability_step() -> None:
        from app.services.ai.observability.manager import init_observability

        await init_observability()

    await run_startup_step(
        "LLM 链路追踪初始化",
        _init_observability_step,
        timeout=20,
    )

    # 对外访问地址（系统配置 app_public_url → 环境变量 APP_PUBLIC_URL）在启动时
    # 落到 MCP 的 Host/Origin 白名单：FastMCP 在导入期已构造并挂载，只能原地刷新。
    async def _refresh_mcp_public_url_step() -> None:
        from app.services.mcp.public_url import refresh_mcp_public_url

        await refresh_mcp_public_url()

    await run_startup_step(
        "MCP 对外地址白名单刷新",
        _refresh_mcp_public_url_step,
        timeout=10,
    )

    # 邮件群发是进程内后台任务：上一轮进程被杀（热更新 / 重启）后，记录会卡在
    # queued/running —— 前端一直转圈，并发护栏还会一直拒绝新的群发。
    async def _recover_email_broadcast_step() -> None:
        from app.services.portal_email_broadcast_service import (
            PortalEmailBroadcastService,
        )

        await PortalEmailBroadcastService.recover_stale_tasks()

    await run_startup_step(
        "邮件群发中断任务清理",
        _recover_email_broadcast_step,
        timeout=15,
    )

    # Mounted Starlette 子应用不会自动执行自己的 lifespan；显式托管
    # FastMCP 的 session manager，否则首次请求会报 Task group 未初始化。
    async with platform_mcp_lifespan():
        if is_echo_mcp_mounted():
            async with echo_mcp_lifespan():
                yield
        else:
            yield
    # Shutdown
    # 先 flush 追踪（此时数据库/Redis 连接仍在），避免进程退出丢最后一批 span。
    try:
        from app.services.ai.observability.manager import shutdown_observability

        await shutdown_observability()
    except Exception as exc:
        logging.warning("Failed to shutdown Langfuse observability: %s", exc)

    from app.services.ai.runtime.agentscope.workspace import (
        stop_docker_workspace_reaper,
        stop_k8s_workspace_reaper,
    )

    await asyncio.gather(
        stop_docker_workspace_reaper(),
        stop_k8s_workspace_reaper(),
    )
    from app.services.ai.scheduler_service import scheduler_service
    await scheduler_service.stop()
    try:
        from app.services.events.dispatch_worker import stop_event_dispatch_worker

        await stop_event_dispatch_worker()
    except Exception as exc:  # noqa: BLE001
        logging.warning("停止事件派发 Worker 失败（已忽略）: %s", exc)
    await GlobalHttpClient.close()
    await AuditService.stop_worker()
    from app.services.ai.browser.browser_runtime import (
        browser_runtime,
        stop_browser_session_reaper,
    )

    await stop_browser_session_reaper()
    await browser_runtime.shutdown()
    from app.services.pool_manager import DataSourcePoolManager
    await DataSourcePoolManager.close_all_pools()
    # 必须早于 redis.close_redis()：清理自己的实例键要用 Redis
    try:
        from app.services.instance_registry import heartbeat_reporter

        await heartbeat_reporter.stop()
    except Exception as exc:  # noqa: BLE001
        logging.warning("停止实例心跳上报失败（已忽略）: %s", exc)
    try:
        from app.core.request_metrics import loop_lag

        await loop_lag.stop()
    except Exception as exc:  # noqa: BLE001
        logging.warning("停止事件循环延迟采样失败（已忽略）: %s", exc)
    await database.close_db()
    await redis.close_redis()

_API_DESCRIPTION_TEMPLATE = """
## 概述

{platform_brand_name}提供统一的 AI 智能体服务，支持 ChatBI、知识库问答、自动化工作流等能力。
通过对接数据服务平台，为业务人员提供自然语言交互的取数与分析体验。

## 核心特性

- 🤖 **意图识别**：精准识别用户查询、问答或操作意图，自动路由处理
- 📊 **ChatBI**：自然语言查数，自动生成图表与可视化分析结论
- 📚 **RAG 知识库**：基于 SOP 和运维手册，提供智能化的技术支持问答
- 🔒 **安全管控**：仅传递元数据给大模型，真实数据通过 Data API 闭环，确保数据不泄露
- 📝 **完整审计**：详尽的对话与查询日志，支持溯源与分析

## 认证方式

大多数接口需要在请求头中携带 API Key：

```
X-API-Key: your_api_key_here
```

例外：**V1 企业事件**入站与查结局不使用平台 API Key——入站用 HMAC 签名头，查结局用 `Authorization: Bearer <来源密钥>`（密钥在门户「事件工作坊」轮换获取）。

## 响应格式

所有接口统一返回以下格式：

```json
{
  "code": 200,
  "message": "success",
  "data": {
    "primary_chart": { ... },
    "answer_markdown": "...",
    "secondary_widgets": [...]
  },
  "timestamp": "2025-01-01T12:00:00+08:00",
  "trace_id": "..."
}
```

## 联系方式

- **技术支持**：support@yovole.com
- **官网**：https://www.yovole.com
"""

app = FastAPI(
    title=DEFAULT_PLATFORM_BRAND_NAME,
    description=_API_DESCRIPTION_TEMPLATE.replace(
        "{platform_brand_name}", DEFAULT_PLATFORM_BRAND_NAME
    ),
    version="1.0.0",
    contact={
        "name": "智能体平台团队",
        "email": "support@yovole.com",
        "url": "https://www.yovole.com"
    },
    license_info={
        "name": "商业许可",
        "url": "https://www.yovole.com/license"
    },
    openapi_tags=tags_metadata,
    lifespan=lifespan,
    docs_url=None,       # Disable default Docs
    redoc_url=None,      # Disable default ReDoc
    openapi_url=None     # Disable default OpenAPI schema
)


@app.get("/.well-known/nanzi/mcp/{server_id}/jwks.json", include_in_schema=False)
async def get_mcp_user_assertion_jwks(
    server_id: str,
    db: AsyncSession = Depends(get_db_session),
):
    """供自有 MCP 服务发现当前 MCP 实例的签名公钥。"""
    from app.models.mcp import McpServer
    from app.services.mcp.mcp_auth_policy import load_mcp_private_key
    from app.services.mcp.user_context_assertion import public_jwks

    server = (
        await db.execute(select(McpServer).where(McpServer.id == server_id))
    ).scalar_one_or_none()
    if server is None or not server.user_assertion_enabled:
        raise HTTPException(status_code=404, detail="MCP UserContext key not found")
    private_key = load_mcp_private_key(server)
    if private_key is None or not server.user_assertion_key_id:
        raise HTTPException(
            status_code=404,
            detail="MCP UserContext key not configured",
        )
    return public_jwks(
        private_key=private_key,
        key_id=server.user_assertion_key_id,
    )

async def _get_execution_mode() -> str:
    import os
    from app.services.config_service import ConfigService
    env_mode = os.environ.get("SQL_EXECUTION_MODE", "").strip().lower()
    if env_mode in ("local", "remote"):
        return env_mode
    try:
        execution_mode = await ConfigService.get("sql_execution_mode", default="remote")
        execution_mode = execution_mode.strip().lower()
        if execution_mode in ("local", "remote"):
            return execution_mode
    except Exception:
        pass
    return "remote"

# Global Exception Handlers for Resilience
@app.exception_handler(InterfaceError)
@app.exception_handler(OperationalError)
@app.exception_handler(SQLAlchemyOperationalError)
async def database_connection_exception_handler(request: Request, exc: Exception):
    """
    Handle Database Connection Errors.
    Return 503 Service Unavailable with specific business code.
    """
    trace_id = getattr(request.state, "trace_id", str(uuid.uuid4()))
    execution_mode = await _get_execution_mode()
    return JSONResponse(
        status_code=503,
        content={
            "code": ErrorCode.DATABASE_CONNECTION_FAILED,
            "message": "数据库连接失败",
            "detail": "数据库暂时不可用，请稍后重试。" if settings.is_production else str(exc),
            "data": None,
            "timestamp": datetime.datetime.now().isoformat(),
            "trace_id": trace_id,
            "execution_mode": execution_mode
        },
        headers={"Retry-After": "30"}
    )

#: 「新增过列」的表 → 缺列时应提示的迁移脚本。
#:
#: **只对白名单启用**：别的表出现 `Unknown column` 往往是真 SQL bug（代码里写错了列名），
#: 把它引导成「去跑迁移」只会让排查跑偏。加新列时记得在这里登记。
_COLUMN_MIGRATION_HINTS = {
    "ai_file_shares": (
        "db-prod/V234-add-file-share-content-mode-and-viewer-options.sql"
        "（PostgreSQL 为 db-prod-pg/V132）"
    ),
}


def _missing_column_migration_hint(message: str) -> str | None:
    """命中「已知表 + 缺列」时返回该跑的迁移；否则返回 ``None``。

    三种驱动的措辞都要认：
    - MySQL 1054：``Unknown column 'ai_file_shares.content_mode' in 'field list'``
    - PostgreSQL：``column "content_mode" of relation "ai_file_shares" does not exist``
      —— 后半句与「缺表」的 ``relation ... does not exist`` 一模一样，只能靠
      ``column "`` + ``of relation`` 才能区分，否则会被误判成「表不存在」；
    - SQLite（测试库）：``no such column``。
    """
    column_missing = (
        "Unknown column" in message
        or "UndefinedColumn" in message
        or "no such column" in message
        or ('column "' in message and "of relation" in message)
    )
    if not column_missing:
        return None
    for table_name, migration in _COLUMN_MIGRATION_HINTS.items():
        if table_name in message:
            return migration
    return None


@app.exception_handler(ProgrammingError)
async def database_schema_exception_handler(request: Request, exc: Exception):
    """表不存在 / 结构不匹配 —— 几乎总是「迁移没执行」。

    默认行为是把 SQLAlchemy 的原始报错整个吐给前端（一整屏带 SQL 语句的红字），
    对着那坨文字没人能想到去执行迁移。这里只识别「表/列不存在」这一类，其余
    ProgrammingError 仍按 500 抛出——真正的 SQL bug 不该被这张网兜住。
    """
    trace_id = getattr(request.state, "trace_id", str(uuid.uuid4()))
    message = str(exc)

    # 缺列要**先判**：PG 的缺列文本同样含 "does not exist"，放在缺表判断之后就永远走不到这里
    column_migration = _missing_column_migration_hint(message)
    if column_migration:
        hint = f"数据表结构缺少新字段，数据库迁移还没执行。请执行 {column_migration}。"
        logger.error("[Schema] 请求 %s 命中缺失的列：%s", request.url.path, message.splitlines()[0])
        return JSONResponse(
            status_code=503,
            content={
                "code": ErrorCode.DATABASE_CONNECTION_FAILED,
                "message": hint,
                "detail": hint if settings.is_production else message,
                "data": None,
                "timestamp": datetime.datetime.now().isoformat(),
                "trace_id": trace_id,
            },
        )

    is_missing_table = (
        "doesn't exist" in message      # MySQL 1146
        # PostgreSQL 的措辞是 "relation ... does not exist"，不是 doesn't ——
        # 少了这一条，PG 部署下缺表会绕过提示直接抛 500
        or "does not exist" in message
        or "UndefinedTable" in message  # PostgreSQL（异常类名）
        or "no such table" in message   # SQLite（测试库）
    )
    if not is_missing_table:
        raise exc

    table = ""
    for marker in ("Table '", 'relation "', "table "):
        if marker in message:
            tail = message.split(marker, 1)[1]
            table = tail.split("'")[0].split('"')[0].split(" ")[0]
            break
    if "." in table:
        table = table.split(".")[-1]

    hint = (
        f"数据表 {table} 不存在，数据库迁移还没执行。"
        if table
        else "依赖的数据表不存在，数据库迁移还没执行。"
    )
    if table.startswith("sys_secret"):
        hint += "请执行 db-prod/V209-add-credential-center.sql（PostgreSQL 为 db-prod-pg/V109）。"
    else:
        hint += "请检查对应版本的迁移脚本是否已执行。"

    logger.error("[Schema] 请求 %s 命中缺失的表 %s", request.url.path, table or "?")
    return JSONResponse(
        status_code=503,
        content={
            "code": ErrorCode.DATABASE_CONNECTION_FAILED,
            "message": hint,
            "detail": hint if settings.is_production else message,
            "data": None,
            "timestamp": datetime.datetime.now().isoformat(),
            "trace_id": trace_id,
        },
    )


@app.exception_handler(RagFlowError)
async def ragflow_exception_handler(request: Request, exc: RagFlowError):
    """
    Handle RAGFlow failures (upstream knowledge service).

    - timeout / connection failure -> 503 with Retry-After, so the frontend can
      tell the user "knowledge base temporarily unavailable";
    - business error returned by RAGFlow -> 502, surfacing the reason.

    Without this handler an httpx timeout reaches the generic 500 handler, whose
    ``str(exc)`` is empty, leaving the user with an unexplained error.
    """
    trace_id = getattr(request.state, "trace_id", str(uuid.uuid4()))
    execution_mode = await _get_execution_mode()
    status_code = getattr(exc, "status_code", None) or 502
    business_code = int(ErrorCode.SERVICE_UNAVAILABLE) if status_code == 503 else status_code
    return JSONResponse(
        status_code=status_code,
        content={
            "code": business_code,
            "message": str(exc) or "RAGFlow 调用失败",
            "detail": None,
            "data": None,
            "timestamp": datetime.datetime.now().isoformat(),
            "trace_id": trace_id,
            "execution_mode": execution_mode
        },
        headers={"Retry-After": "15"} if status_code == 503 else None
    )

@app.exception_handler(RequestValidationError)
async def validation_exception_handler(request: Request, exc: RequestValidationError):
    """
    Standardize Request Validation Errors (400).
    Convert Pydantic validation errors to standard ErrorResponse format.
    """
    trace_id = getattr(request.state, "trace_id", str(uuid.uuid4()))
    execution_mode = await _get_execution_mode()
    return JSONResponse(
        status_code=400,
        content={
            "code": ErrorCode.INVALID_PARAMETER,
            "message": "参数校验失败",
            "detail": str(exc.errors()), # Or format properly as a list of errors
            "data": None,
            "timestamp": datetime.datetime.now().isoformat(),
            "trace_id": trace_id,
            "execution_mode": execution_mode
        }
    )

@app.exception_handler(HTTPException)
async def http_exception_handler(request: Request, exc: HTTPException):
    """
    Standardize HTTPException responses.
    Map status_code to business code if applicable.
    """
    trace_id = getattr(request.state, "trace_id", str(uuid.uuid4()))
    # Determine business code from status code if not already set
    code = exc.status_code
    if exc.status_code == 401: code = ErrorCode.UNAUTHORIZED
    elif exc.status_code == 403: code = ErrorCode.ACCESS_DENIED
    elif exc.status_code == 404: code = ErrorCode.RESOURCE_NOT_FOUND
    elif exc.status_code == 429: code = ErrorCode.TOO_MANY_REQUESTS

    detail = exc.detail
    if isinstance(detail, dict):
        message = str(detail.get("message") or detail.get("code") or detail)
        data = detail
    else:
        message = str(detail)
        data = None
    
    execution_mode = await _get_execution_mode()
    # HTTPException 自带的响应头必须透传：浏览器环境用 X-Browser-Error:
    # environment_not_ready 让前端区分"环境未就绪"与其他 503，丢掉它会让
    # Playwright/Chromium 安装引导面板无法弹出，只剩一句通用失败提示。
    headers = dict(exc.headers or {})
    return JSONResponse(
        status_code=exc.status_code,
        headers=headers,
        content={
            "code": code,
            "message": message,
            # detail 必须与 message 同步：前端有大量调用点读的是
            # response.data.detail，置为 None 会让它们全部退化成默认文案。
            # dict 形式的结构化 detail 原样保留在 data 中，信息不会丢失。
            "detail": message,
            "data": data,
            "timestamp": datetime.datetime.now().isoformat(),
            "trace_id": trace_id,
            "execution_mode": execution_mode
        }
    )

@app.exception_handler(Exception)
async def general_exception_handler(request: Request, exc: Exception):
    """
    Standardize all other unhandled exceptions (500).
    """
    logging.error(f"Unhandled exception: {exc}", exc_info=True)
    trace_id = getattr(request.state, "trace_id", str(uuid.uuid4()))
    execution_mode = await _get_execution_mode()
    return JSONResponse(
        status_code=500,
        content={
            "code": ErrorCode.INTERNAL_SERVER_ERROR,
            "message": "服务器内部错误",
            "detail": "系统遇到未预期错误，请联系技术支持。" if settings.is_production else str(exc),
            "data": None,
            "timestamp": datetime.datetime.now().isoformat(),
            "trace_id": trace_id,
            "execution_mode": execution_mode
        }
    )

# Middleware
app.add_middleware(GZipMiddleware, minimum_size=1000)
app.add_middleware(AccessLogMiddleware)
app.add_middleware(
    CORSMiddleware,
    allow_origins=resolve_cors_origins(settings.ALLOWED_ORIGINS),
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["Content-Type", "Authorization", "X-API-Key", "Accept", "Origin", "User-Agent", "DNT", "Cache-Control", "X-Requested-With"],
    expose_headers=["Content-Type", "Authorization", "X-API-Key"],
)

# 没许可时在这里拦住：浏览器看到说明页，接口看到同一句话。放在安全头内侧，说明页也带安全头。
from app.core.vendor_license import VendorLicenseMiddleware  # noqa: E402

app.add_middleware(VendorLicenseMiddleware)

# 安全响应头放在最外层：保证所有响应（含 CORS 预检、异常响应与静态文件）都带上。
app.add_middleware(SecurityHeadersMiddleware)

# 请求指标（QPS / P95 / 5xx / 并发）：只给「实例」页做本节点口径，不对外暴露。
# 用纯 ASGI 实现，避免 BaseHTTPMiddleware 缓冲聊天 SSE 的响应体。
from app.core.request_metrics import RequestMetricsMiddleware  # noqa: E402

app.add_middleware(RequestMetricsMiddleware)

# 内置 Echo MCP：非生产默认开放；生产须 ECHO_MCP_ENABLED=true，且传输层要求 Bearer。
if is_echo_mcp_mounted():
    app.mount("/mcp/echo", EchoServerIdMiddleware(echo_mcp_http_app()))
app.mount("/mcp", platform_mcp_http_app())

# Platform MCP 的 OAuth2/OIDC discovery 与授权端点必须位于 SPA catch-all 之前，
# 且不复用现有 /api/portal 的 API Key 鉴权链路。
app.include_router(mcp_platform_router)

# Routers
# 挂载 API V1 路由 (外部集成接口)
app.include_router(v1_router, prefix="/api/v1")

# 挂载流程控制门户路由 (管理控制台)
app.include_router(portal_router, prefix="/api/portal")

# 沙箱/工作区里的脚本回连平台取凭据。走独立前缀是因为它既没有 v1 的 API Key、
# 也没有 portal 的登录态——唯一的门是平台签发的短期票据（`secrets/sandbox_ticket`）。
# 部署侧还要在网关层限制 /internal 只对内网可达，见该模块 docstring。
from app.api.internal.script_credential import router as internal_script_credential_router  # noqa: E402

app.include_router(internal_script_credential_router, prefix="/internal")

# 内置 HTTP 回显（验收 API 工具的凭据注入用）。只在非生产环境挂载：
# 生产里多一个能回显请求头的端点没有任何好处。
if not settings.is_production:
    from app.services.mcp.http_echo import echo_router

    app.include_router(echo_router, prefix="/api/test/echo")


@app.get("/health")
async def health_check():
    return {"status": "ok"}

# --- Documentation Security ---

async def get_current_user_from_cookie(
    portal_session: Optional[str] = Cookie(None),
    db: AsyncSession = Depends(get_db_session)
):
    """Dependency to verify user access via Cookie for Docs (supports both admin and regular users)"""
    if not portal_session:
        # Redirect to login page if no token
        return None
    
    user = await AuthService.verify_api_key(portal_session, db)
    if not user:
        return None
        
    return user

@app.get("/docs", include_in_schema=False)
async def custom_swagger_ui_html(user: Optional[dict] = Depends(get_current_user_from_cookie)):
    if not user:
        return RedirectResponse("/login?next=/docs")
    return get_swagger_ui_html(
        openapi_url="/openapi.json",
        title=app.title + " - Swagger UI",
        oauth2_redirect_url=app.swagger_ui_oauth2_redirect_url,
        swagger_ui_parameters={"persistAuthorization": True}
    )

@app.get("/redoc", include_in_schema=False)
async def redoc_html(user: Optional[dict] = Depends(get_current_user_from_cookie)):
    if not user:
        return RedirectResponse("/login?next=/redoc")
    return get_redoc_html(
        openapi_url="/openapi.json",
        title=app.title + " - ReDoc"
    )

@app.get("/openapi.json", include_in_schema=False)
async def get_open_api_endpoint(user: Optional[dict] = Depends(get_current_user_from_cookie)):
    if not user:
         # For JSON endpoint, returning 401/403 is better than redirect usually, 
         # but to force browser login flow, redirect is okay or let Swagger UI handle it.
         # Actually Swagger UI calls this via AJAX. Redirect might fail CORS or opaque.
         # Let's return 401 if unauthorized for JSON.
         raise HTTPException(status_code=401, detail="Unauthorized")
    return await custom_openapi(app)

# Mount frontend static assets if they exist
base_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
frontend_dist = os.path.join(base_dir, "frontend", "dist")
assets_path = os.path.join(frontend_dist, "assets")

if os.path.exists(assets_path):
    app.mount("/assets", StaticFiles(directory=assets_path), name="assets")

# 确保 data/uploads 持久化文件上传目录存在并挂载静态托管
uploads_dir = os.path.join(base_dir, "data", "uploads")
os.makedirs(uploads_dir, exist_ok=True)
app.mount("/static/uploads", StaticFiles(directory=uploads_dir), name="uploads")

# 确保三个公共只读目录（docs、skills、branding）在首次部署时自动创建
for _public_dir in ("docs", "skills", "branding"):
    os.makedirs(os.path.join(base_dir, "data", _public_dir), exist_ok=True)

branding_dir = os.path.join(base_dir, "data", "branding")
app.mount("/branding", StaticFiles(directory=branding_dir), name="branding")


@app.get("/apple-touch-icon.png", include_in_schema=False)
async def serve_apple_touch_icon():
    """iOS「添加到主屏幕」的桌面图标：品牌自定义时返回上传的合成图，否则回退内置默认图。

    ``index.html`` 里这个路径是硬编码的，iOS 只在用户点「添加到主屏幕」那一刻抓一次，
    不会跟随前端对 ``link[rel="icon"]`` 的运行时改写——所以必须由后端带头做分流，
    否则管理员换了品牌 Logo 之后，新添加到桌面的图标仍是平台默认的那个。

    自定义图只在「品牌已启用 + ``icon_url`` 指向上传文件 + 合成图确实存在」三者同时成立时
    才返回：``icon_url`` 被手填成外链时无法保证满版不透明，宁可回退默认图，也不要把一张
    带透明黑角的图送到桌面上。
    """
    from app.services.branding_settings_service import (
        APPLE_TOUCH_ICON_FILENAME,
        BrandingSettingsService,
    )

    default_icon = os.path.join(frontend_dist, "apple-touch-icon.png")
    custom_icon = os.path.join(branding_dir, APPLE_TOUCH_ICON_FILENAME)

    enabled = False
    icon_url = ""
    try:
        raw = await BrandingSettingsService.get_raw_settings()
        enabled = bool(raw.get("enabled"))
        icon_url = str(raw.get("icon_url") or "")
    except Exception:  # 配置读取异常按默认图标兜底，不要 500 让 iOS 什么都抓不到
        enabled = False

    target = BrandingSettingsService.resolve_apple_touch_icon_path(
        enabled=enabled,
        icon_url=icon_url,
        custom_icon_path=custom_icon,
        default_icon_path=default_icon,
    )
    if not target:
        raise HTTPException(status_code=404, detail="Not Found")
    # no-cache 只做强制回源校验：桌面图标由 iOS 缓存，改图后仍需重新「添加到主屏幕」。
    return FileResponse(target, media_type="image/png", headers={"Cache-Control": "no-cache, must-revalidate"})


@app.get("/manifest.json", include_in_schema=False)
async def serve_web_app_manifest():
    """PWA manifest：iOS 靠它的 scope 判断站内跳转是否还留在全屏容器里。

    ``scope`` 必须是 ``"/"``：只写起始路径时，iOS 会把起始页之外的每个路由都判成
    「站外」，于是从主屏图标进入后再点侧栏菜单就会用 Safari 打开（地址栏 + 底部工具栏
    一起冒出来）。实测「从主屏打开后点任意菜单都掉出全屏」就是缺这份 manifest 导致的。
    另外 Content-Type 必须是 manifest 类型——返回 ``text/html`` 时 iOS 会整份忽略。
    """
    import json as _json

    manifest_file = os.path.join(frontend_dist, "manifest.json")
    if not os.path.exists(manifest_file):
        raise HTTPException(status_code=404, detail="Not Found")

    try:
        with open(manifest_file, "r", encoding="utf-8") as fh:
            manifest_data = _json.load(fh)
    except Exception:
        return FileResponse(
            manifest_file,
            media_type="application/manifest+json",
            headers={"Cache-Control": "no-store, no-cache, must-revalidate, max-age=0"},
        )

    # 开启自定义品牌时动态同步主屏应用名与品牌图标，与 /apple-touch-icon.png 保持一致
    try:
        raw = await BrandingSettingsService.get_raw_settings()
        if bool(raw.get("enabled")):
            product_name = str(raw.get("product_name") or "").strip()
            if product_name:
                manifest_data["name"] = product_name
                manifest_data["short_name"] = product_name[:12]
            icon_url = str(raw.get("icon_url") or "").strip()
            if icon_url.startswith("/branding/"):
                lower_url = icon_url.split("?", 1)[0].lower()
                if lower_url.endswith(".svg"):
                    icon_type, icon_sizes = "image/svg+xml", "any"
                elif lower_url.endswith(".webp"):
                    icon_type, icon_sizes = "image/webp", "512x512"
                elif lower_url.endswith((".jpg", ".jpeg")):
                    icon_type, icon_sizes = "image/jpeg", "512x512"
                else:
                    icon_type, icon_sizes = "image/png", "512x512"
                manifest_data["icons"] = [
                    {
                        "src": "/apple-touch-icon.png",
                        "sizes": "180x180",
                        "type": "image/png",
                        "purpose": "any",
                    },
                    {
                        "src": "/icon-192.png",
                        "sizes": "192x192",
                        "type": "image/png",
                        "purpose": "any",
                    },
                    {
                        "src": icon_url,
                        "sizes": icon_sizes,
                        "type": icon_type,
                        "purpose": "any",
                    },
                ]
    except Exception:
        pass

    # no-store：改了 scope 或品牌要能立刻生效，否则 iOS 会继续用旧行为。
    return Response(
        content=_json.dumps(manifest_data, ensure_ascii=False),
        media_type="application/manifest+json",
        headers={"Cache-Control": "no-store, no-cache, must-revalidate, max-age=0"},
    )


def _resolve_dist_file(full_path: str) -> Optional[str]:
    """把请求路径解析成 ``frontend_dist`` 内的真实文件；越界或非普通文件一律返回 None。

    ``full_path`` 来自 ``{full_path:path}``，可以带 ``..``：直接 ``os.path.join`` 之后
    再判 ``exists``，``..`` 会被文件系统解析掉，于是这个**没有登录依赖**的路由就等于
    开放了未认证的任意文件读取（例如 ``/..%2f..%2fetc%2fpasswd``）。
    ``realpath`` 同时消掉 ``..`` 与符号链接，再要求结果仍以 ``frontend_dist`` 开头，
    才能拦得住「dist 里放一个指向外部的软链」这种绕过。
    """
    if "\x00" in full_path:
        return None
    dist_real = os.path.realpath(frontend_dist)
    try:
        candidate = os.path.realpath(os.path.join(dist_real, full_path))
    except ValueError:
        return None
    if not candidate.startswith(dist_real + os.sep):
        return None
    return candidate if os.path.isfile(candidate) else None


@app.get("/{full_path:path}")
async def serve_spa(full_path: str):
    # Skip API routes (handled above)
    if full_path.startswith("api"):
         raise HTTPException(status_code=404, detail="API Not Found")

    # 只放行 frontend_dist 内的真实文件（favicon.png / manifest.json 之类），
    # 越界路径一律落到下面的 SPA fallback，见 _resolve_dist_file 的注释。
    file_path = _resolve_dist_file(full_path)
    if file_path:
        return FileResponse(file_path)

    # Serve index.html for all other routes (SPA)
    index_file = os.path.join(frontend_dist, "index.html")
    if os.path.exists(index_file):
        spa_headers = {
            "Cache-Control": "no-store, no-cache, must-revalidate, max-age=0",
            "Pragma": "no-cache",
            "Expires": "0",
        }
        # 公开分享落地页（/share/:id 与 /s/:id）禁止搜索引擎收录宿主页面正文
        normalized_path = full_path.strip("/")
        if (
            normalized_path == "share"
            or normalized_path.startswith("share/")
            or normalized_path.startswith("s/")
        ):
            spa_headers["X-Robots-Tag"] = "noindex, nofollow"
        return FileResponse(index_file, headers=spa_headers)
    
    return {"message": "Admin Portal is being built. Please run `cd frontend && npm run build`."}
