import logging
import os
from pydantic_settings import BaseSettings, SettingsConfigDict
from functools import lru_cache
from typing import List, Optional
from sqlalchemy.engine.url import URL

logger = logging.getLogger(__name__)


def resolve_cors_origins(configured: Optional[List[str]]) -> List[str]:
    """解析 CORS 白名单，并把危险配置显式暴露出来。

    服务端启用了 allow_credentials=True，而浏览器不接受
    `Access-Control-Allow-Origin: *` 与凭据共存，因此通配符配置在跨域场景下
    会让带凭据的请求被直接拒绝。这里不擅自收紧（避免打断既有部署），
    只保留原行为并记录告警，便于按真实域名收敛。
    """
    origins = [
        origin.strip()
        for origin in (configured or [])
        if isinstance(origin, str) and origin.strip()
    ]

    if not origins:
        logger.warning(
            "ALLOWED_ORIGINS 未配置，已回退为通配符 '*'。由于服务端启用了 "
            "allow_credentials，跨域携带凭据的请求会被浏览器拒绝，"
            "请在 .env 中配置实际访问域名。"
        )
        return ["*"]

    if "*" in origins:
        logger.warning(
            "ALLOWED_ORIGINS 包含通配符 '*'，与 allow_credentials=True 冲突："
            "跨域携带凭据的请求会被浏览器拒绝。请收敛为实际访问域名。"
        )

    return origins


_SKILLS_DIR_FALLBACK_WARNED = False


class Settings(BaseSettings):
    API_SERVICE_ENV: str = "dev"
    # 厂商许可证。生产环境必须是厂商签发的一行；开发环境留空即可。
    # 私钥不进仓库。缺证时进程仍监听，页面和接口说明原因。
    MOZI_LICENSE: Optional[str] = None
    API_SERVICE_PORT: int = 8001
    LOG_LEVEL: str = "INFO"  # Aligned with .env
    # 实例 ID（多实例部署时用来区分「这条心跳是哪个节点」）。
    # 留空 = 回退 hostname（容器里通常是随机容器 ID / Pod 名，页面上一堆难分辨的名字）。
    # 它同时是 Redis 键 nanzi:instance:{id} 的组成部分：改动它等于换一个实例身份，
    # 旧键会在心跳 TTL（45s）后自然过期，不会残留幽灵节点。
    # 之所以做成 Settings 字段而不是只读 os.environ：.env 里的值不会进进程环境变量。
    NODE_ID: Optional[str] = None
    ALLOWED_ORIGINS: List[str] = ["*"]
    APP_PUBLIC_URL: Optional[str] = None

    # Echo MCP（/mcp/echo）入站：生产默认不挂载，须显式开启；开启后传输层要求 Bearer。
    ECHO_MCP_ENABLED: bool = False
    # 可选运维密钥；与 Echo 固定 Token、Platform OAuth 并列放行，便于探活与自动化。
    ECHO_MCP_INTERNAL_BEARER: Optional[str] = None

    # 沙箱镜像**构建期**的镜像源（由 docker_template_patch 读取，不影响运行时）。
    # 不填 = 用内置默认（国内走清华）；显式填 off = 退回官方 apt 源 / PyPI。
    # 做成配置项而不是只认进程环境变量：本项目习惯把配置写 .env，而
    # pydantic-settings 只把 .env 读进 Settings 对象、并不会注入 os.environ，
    # 只读 os.environ 会让 .env 里的设置静默失效。
    SANDBOX_BUILD_PIP_INDEX: Optional[str] = None
    SANDBOX_BUILD_APT_MIRROR: Optional[str] = None

    # 仅建议在一个节点开启，避免多节点部署重复启动 APScheduler。
    TASK_SCHEDULER_ENABLED: bool = True

    # 门户会话令牌：浏览器只持有不透明随机令牌（sess_...），真实 API Key 不再下发到前端。
    # 令牌写入 auth:api_key 缓存键，现有校验链无需分支即可接受；滑动续期 24h。
    # 置 false 可在 Redis 异常等场景快速回退到"cookie 直存真实 API Key"的旧行为。
    PORTAL_SESSION_TOKEN_ENABLED: bool = True

    # 应用中心：费用分析只读样板绑定的已发布 Agent id（通道②）。
    # 也可用环境变量 APP_CENTER_EXPENSE_AGENT_ID；未配置则 invoke 返回 agent_unbound。
    APP_CENTER_EXPENSE_AGENT_ID: Optional[str] = None
    # 通道② invoke 超时（秒）；详见 2026-11-22 详细设计 I1。
    APP_CENTER_INVOKE_TIMEOUT_SECONDS: int = 25
    # 方案 B：invoke 结果 Redis/内存 TTL；catalog 多实例短缓存 TTL
    APP_CENTER_INVOKE_RESULT_TTL_SECONDS: int = 3600
    APP_CENTER_CATALOG_CACHE_TTL_SECONDS: int = 8

    # Main database type: mysql (default) / postgresql
    DATABASE_TYPE: str = "mysql"

    # MySQL
    MYSQL_HOST: Optional[str] = None
    MYSQL_PORT: int = 3306
    MYSQL_DB: Optional[str] = None
    MYSQL_USER: Optional[str] = None
    MYSQL_PASSWORD: Optional[str] = None
    MYSQL_POOL_SIZE: int = 20
    MYSQL_MAX_OVERFLOW: int = 50
    MYSQL_POOL_RECYCLE: int = 3600

    # 从连接池取连接的最长等待（秒）。不设时 SQLAlchemy 默认 30s，池耗尽会让所有
    # DB 请求一起排队半分钟；显式给更短的值，失败得更早、日志也更好定位。
    DATABASE_POOL_TIMEOUT: int = 10
    # 建立 TCP 连接的超时（秒），MySQL(aiomysql) 与 PostgreSQL(psycopg) 都支持。
    DATABASE_CONNECT_TIMEOUT: int = 10
    # 同步阻塞驱动（pymysql/psycopg 阻塞连接，如 APScheduler 的 SQLAlchemyJobStore）
    # 单条语句的读/写超时（秒）。异步链路的等价保护是 TCP keepalive + 事件循环，
    # 同步链路没有事件循环可打断，只能由驱动自己设超时：表被元数据锁挡住时（迁移脚本
    # 的 ALTER 未提交），靠它把「无限期挂起」变成 N 秒后报错，由上层降级处理。
    # 注意 libpq（PostgreSQL）没有 statement 级超时参数，pg 侧仅 connect_timeout 生效。
    DATABASE_SYNC_READ_TIMEOUT: int = 15
    # TCP keepalive：aiomysql 0.3.x 的 connect() 没有 read_timeout 参数（那是
    # pymysql 的 API），半开连接无法靠「读超时」回收，只能让内核探测后断开。
    # 空闲 60s 开始探测，间隔 10s，连续 3 次无响应即关闭 socket；客户端 read 随即
    # 报错，SQLAlchemy 丢弃该连接并重建，池不会一直被「借出且不返回」的连接占死。
    DATABASE_TCP_KEEPALIVE_IDLE: int = 60
    DATABASE_TCP_KEEPALIVE_INTERVAL: int = 10
    DATABASE_TCP_KEEPALIVE_COUNT: int = 3

    # PostgreSQL (used when DATABASE_TYPE=postgresql)
    POSTGRES_HOST: str = "localhost"
    POSTGRES_PORT: int = 5432
    POSTGRES_DB: Optional[str] = None
    POSTGRES_USER: Optional[str] = None
    POSTGRES_PASSWORD: Optional[str] = None

    # Redis
    REDIS_HOST: str
    REDIS_PORT: int = 6379
    REDIS_DB: int = 0
    REDIS_PASSWORD: Optional[str] = None  # 改为 Optional 且默认为 None
    REDIS_ENABLE: bool = True
    # 审计日志走 Redis 共享队列（多节点一致、崩溃不丢、落库失败可重试）。
    # 关闭时回退进程内队列（单机可用）；Redis 连接不可用时也自动回退，不丢审计。
    AUDIT_USE_REDIS_QUEUE: bool = True
    MCP_RATE_LIMIT_CLIENT_PER_MINUTE: int = 120
    MCP_RATE_LIMIT_USER_PER_MINUTE: int = 60
    # 默认拒绝 MCP 出站连内网/回环；内网一体部署时显式打开。
    MCP_OUTBOUND_ALLOW_PRIVATE_NETWORK: bool = False
    # `/internal` 仅接受本机或私网来源（127.0.0.1 永远放行）。
    INTERNAL_ALLOW_PRIVATE_ONLY: bool = True
    # 非生产可选：沙箱 helper 请求须带 X-Nanzi-Internal-Gate 与此值一致。
    INTERNAL_GATE_SECRET: Optional[str] = None

    # ChatBI sql/checkauth：默认要求登录/API Key，关闭后仅限内网兼容（仍有限流 + 统一拒绝）。
    CHATBI_CHECKAUTH_REQUIRE_AUTH: bool = True
    CHATBI_CHECKAUTH_RATE_LIMIT_PER_MINUTE: int = 30

    # 工作空间「上传到此目录」单文件上限（MB）。
    # 调大前需同步确认磁盘配额；若前置了反向代理，还需对齐其 body 上限。
    WORKSPACE_UPLOAD_MAX_MB: int = 200

    # 工作空间「解压压缩包」上限：解压后总字节数（MB）与文件个数（目录累计口径）。
    # 文件个数默认值与技能目录共用 app.core.upload_limits.MAX_FILES_PER_DIRECTORY；
    # 压缩炸弹防护：两者任一超限即中止并回滚本次已写出的文件。
    WORKSPACE_EXTRACT_MAX_MB: int = 1024
    WORKSPACE_EXTRACT_MAX_ENTRIES: int = 200_000

    # Security - API Key Encryption
    # Fernet Key (32 url-safe base64-encoded bytes)
    ENCRYPTION_KEY: str

    # 产物下载 token 的签名密钥（可选）。
    # 未配置时回退 ENCRYPTION_KEY —— 单机/开发环境无需额外配置。
    # 说明：签名 token 由本密钥确定性派生（artifact_id + expires_at），同一产物在同一
    # 过期时间内 token 恒定，因此产物列表接口可以重算而不写库，也不会吊销已经分发到
    # 消息正文里的链接。轮换本密钥会使所有已分发链接失效。
    ARTIFACT_TOKEN_SECRET: Optional[str] = None

    # LLM Gateway
    LLM_BASE_URL: Optional[str] = None
    LLM_API_KEY: Optional[str] = None
    LLM_MODEL_NAME: Optional[str] = None
    LLM_TEMPERATURE: Optional[float] = None

    # External SQL API
    EXTERNAL_SQL_API_URL: Optional[str] = None
    EXTERNAL_SQL_API_KEY: Optional[str] = None

    # 智能审批后端：auto | weaver | stub（见 app/services/approval/domain/factory.py）
    SMART_APPROVAL_BACKEND: str = "auto"
    # 泛微 / 流程中心 Portal（智能审批 Weaver 适配；与 Mozi KSYUN_OA_* 对齐）
    # 缺省为空：模块可 import；真正发请求时由 WeaverPortalClient 校验并抛清错。
    KSYUN_OA_AUTH_TOKEN: str = ""
    KSYUN_OA_COMPANY_CODE: str = ""
    KSYUN_OA_PCC_APP_ID: str = ""
    KSYUN_OA_PCC_APP_SECRET: str = ""
    KSYUN_OA_SSO_APP_ID: str = ""
    KSYUN_OA_SSO_APP_SECRET: str = ""
    KSYUN_OA_SSO_TRUSTED_HOSTS: str = ""  # 逗号分隔；空则 oa.ksyun.com,oa-test.ksyun.com
    KSYUN_OA_PORTAL_BASE_URL: str = ""
    KSYUN_OA_TODO_URL: str = ""
    KSYUN_OA_TODO_LIST_URL: str = ""  # 兼容别名
    KSYUN_OA_APPROVE_URL: str = ""
    KSYUN_OA_REJECT_URL: str = ""
    KSYUN_OA_DETAIL_URL: str = ""
    KSYUN_OA_HTTP_TIMEOUT: float = 30.0
    KSYUN_OA_TIMEOUT: float = 30.0  # 兼容别名
    # 个人 OIDC 联调兜底（生产由 picc 每请求带 Header Oidc-Authorization）
    KSYUN_OA_PORTAL_OIDC_AUTH: str = ""
    KSYUN_OA_PORTAL_OIDC_MODE: str = "public"
    # picc 外链（应用中心 approval）
    PICC_EXTERNAL_URL: str = "http://localhost:5188"
    # picc 后台 worker 调内部预审专用 Key；留空时内部预审接口返回 503
    PICC_INTEGRATION_API_KEY: Optional[str] = None

    # Metadata & RAG
    METADATA_PROVIDER: str = "local" # local / ragflow
    RAGFLOW_API_URL: Optional[str] = None
    RAGFLOW_API_KEY: Optional[str] = None

    # Ebbinghaus Memory Configs
    MEMORY_BASE_HALF_LIFE: float = 7.0
    MEMORY_CONSOLIDATION_THRESHOLD: float = 0.82

    # SSO Configuration
    SSO_API_URL: str = "https://yovole.net/api/v1/user/check/login"
    SSO_ACCESS_TOKEN: str = ""
    SSO_TLS_VERIFY: bool = True
    SSO_REQUEST_SYSTEM: str = "NANZI_AI_AGENT_PLATFORM"
    SSO_REQUEST_BUSINESS: str = "USER-LOGIN"
    SSO_TIMEOUT: int = 30
    # portal-web 的 check/login 要求 loginType 必传（local / ad），不传会被它的参数
    # 校验拒成 code=500。默认 ad 是历史等价：该接口早先只做 AD 认证，平台从未传过这个
    # 字段。现场若用平台自己的本地密码登录，把它配成 local。
    SSO_LOGIN_DEFAULT_TYPE: str = "ad"
    # 两种登录方式的开关（on / off）。关掉的方式在登录页显示为「禁用」且不可选；
    # 后端也会直接拒绝该方式的请求——开关是策略，不能只靠前端置灰。
    # 两个都关等于「本部署不提供 SSO 登录」：登录页输入框和按钮都会禁用并给出提示。
    SSO_LOGIN_AD: str = "on"
    SSO_LOGIN_LOCAL: str = "on"

    @property
    def SKILLS_DIR(self) -> str:
        container_path = "/app/data/skills"
        if os.path.exists(container_path):
            return container_path
        host_path = os.path.expanduser("~/.agents/skills")
        os.makedirs(host_path, exist_ok=True)
        # 回退是"静默"的：容器里 /app/data/skills 没挂上时，公共技能库会变成一个
        # 空目录且毫无提示（表现为"公共技能莫名为空"）。每个进程只告警一次。
        global _SKILLS_DIR_FALLBACK_WARNED
        if not _SKILLS_DIR_FALLBACK_WARNED:
            _SKILLS_DIR_FALLBACK_WARNED = True
            logging.getLogger(__name__).warning(
                "公共技能目录 %s 不存在，SKILLS_DIR 回退到 %s；"
                "若这是生产环境，请检查 data/skills 是否已正确挂载（否则公共技能库为空）",
                container_path,
                host_path,
            )
        return host_path

    def build_mysql_url(self, driver: str = "mysql+aiomysql") -> URL:
        """构建 SQLAlchemy MySQL URL（自动对 user/password 中的 @:#/ 等特殊字符做编码）。"""
        missing = [
            name for name, value in (
                ("MYSQL_HOST", self.MYSQL_HOST),
                ("MYSQL_DB", self.MYSQL_DB),
                ("MYSQL_USER", self.MYSQL_USER),
                ("MYSQL_PASSWORD", self.MYSQL_PASSWORD),
            )
            if not value
        ]
        if missing:
            raise ValueError(
                "MySQL database configuration is incomplete; "
                f"missing: {', '.join(missing)}"
            )
        return URL.create(
            drivername=driver,
            username=self.MYSQL_USER,
            password=self.MYSQL_PASSWORD,
            host=self.MYSQL_HOST,
            port=self.MYSQL_PORT,
            database=self.MYSQL_DB,
        )

    def build_postgresql_url(self, driver: str = "postgresql+psycopg") -> URL:
        """构建 SQLAlchemy PostgreSQL URL，并对凭据中的特殊字符做编码。"""
        missing = [
            name for name, value in (
                ("POSTGRES_DB", self.POSTGRES_DB),
                ("POSTGRES_USER", self.POSTGRES_USER),
                ("POSTGRES_PASSWORD", self.POSTGRES_PASSWORD),
            )
            if not value
        ]
        if missing:
            raise ValueError(
                "PostgreSQL database configuration is incomplete; "
                f"missing: {', '.join(missing)}"
            )
        return URL.create(
            drivername=driver,
            username=self.POSTGRES_USER,
            password=self.POSTGRES_PASSWORD,
            host=self.POSTGRES_HOST,
            port=self.POSTGRES_PORT,
            database=self.POSTGRES_DB,
        )

    @property
    def normalized_database_type(self) -> str:
        database_type = self.DATABASE_TYPE.strip().lower()
        if database_type == "mysql":
            return "mysql"
        if database_type in {"postgres", "postgresql", "pg"}:
            return "postgresql"
        raise ValueError(f"Unsupported DATABASE_TYPE: {self.DATABASE_TYPE}")

    @property
    def is_production(self) -> bool:
        """是否生产模式：决定要不要对外隐藏内部错误详情、要不要挂调试端点。

        这里必须做归一化（strip + lower，并接受 ``prod`` / ``prd`` 简写）：
        判断处原先写的是 ``API_SERVICE_ENV != "production"`` 严格相等，而模板/K8s
        configmap 里给的是 ``prod``——于是「生产部署实际一直处于调试模式」，
        500 响应带着异常原文、`/api/test/echo` 也一直挂着。
        归一只做在读取侧，字段本身保留原值，便于日志与诊断按原样排查。
        """
        return self.API_SERVICE_ENV.strip().lower() in {"production", "prod", "prd"}

    @property
    def DATABASE_ASYNC_URL(self) -> URL:
        if self.normalized_database_type == "postgresql":
            return self.build_postgresql_url("postgresql+psycopg")
        return self.MYSQL_ASYNC_URL

    @property
    def DATABASE_SYNC_URL(self) -> str:
        if self.normalized_database_type == "postgresql":
            return self.build_postgresql_url("postgresql+psycopg").render_as_string(hide_password=False)
        return self.MYSQL_SYNC_URL

    @property
    def MYSQL_ASYNC_URL(self) -> URL:
        return self.build_mysql_url("mysql+aiomysql")

    @property
    def MYSQL_SYNC_URL(self) -> str:
        # APScheduler 等同步组件需要字符串 URL；render 时保留已编码的密码
        return self.build_mysql_url("mysql+pymysql").render_as_string(hide_password=False)

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")


def _warn_sso_access_token_in_production(settings_obj: Settings) -> None:
    if not settings_obj.is_production:
        return
    if (settings_obj.SSO_ACCESS_TOKEN or "").strip():
        return
    ad_on = (settings_obj.SSO_LOGIN_AD or "").strip().lower() != "off"
    local_on = (settings_obj.SSO_LOGIN_LOCAL or "").strip().lower() != "off"
    if ad_on or local_on:
        logger.error(
            "生产环境已开启 SSO 登录方式，但 SSO_ACCESS_TOKEN 未配置；"
            "请在环境变量中设置 SSO_ACCESS_TOKEN"
        )


@lru_cache()
def get_settings():
    settings_obj = Settings()
    _warn_sso_access_token_in_production(settings_obj)
    return settings_obj

settings = get_settings()
