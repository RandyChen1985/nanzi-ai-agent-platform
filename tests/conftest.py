import pytest
import asyncio
import logging
import os
import sys
import time
from dataclasses import dataclass
from httpx import AsyncClient, ASGITransport
from app.main import app
from app.core import database, redis
from sqlalchemy import Delete, delete, event, select
from sqlalchemy.orm import Session
from sqlalchemy.sql.elements import TextClause
from app.models.user import User
from app.core.orm import AsyncSessionLocal
from app.services.audit_service import AuditService
from app.utils.encryption import get_api_key_manager
from unittest.mock import AsyncMock, patch

# event_loop fixture removed to let pytest-asyncio handle it automatically

logger = logging.getLogger(__name__)


# --------------------------------------------------------------------------- #
# 护栏：禁止测试执行「不带 WHERE 的批量删除」
#
# 本项目测试连的是**真实开发库**（下面 db_session 用的就是 AsyncSessionLocal），
# 没有任何库级隔离。历史上因此出过两次真实数据丢失：
#   - tests/api/portal/test_notifications.py 里 delete(UserNotificationConfig)
#     无 WHERE，每跑一次测试就清空所有用户配好的钉钉/飞书/企微群；
#   - tests/services/test_scheduler_service.py 的 cleanup_tasks 里
#     delete(AgentScheduledTask) 无 WHERE，清空所有人的定时任务。
# 两者都立即 commit，删掉就回不来。靠「记得别这么写」不够 —— 这里直接拦。
#
# 需要跨用例清场时，用 user_id / name 前缀过滤限定到测试自己造的数据。
# --------------------------------------------------------------------------- #

_FORBIDDEN_BULK_SQL = "DELETE FROM"


def _describe_statement(statement) -> str:
    table = getattr(statement, "table", None)
    name = getattr(table, "name", None) or str(statement)[:80]
    return str(name)


@event.listens_for(Session, "do_orm_execute")
def _forbid_unscoped_delete(execute_state) -> None:  # pragma: no cover - 触发即失败
    statement = execute_state.statement

    if isinstance(statement, Delete) and statement.whereclause is None:
        raise RuntimeError(
            "测试试图执行不带 WHERE 的批量删除：delete(%s)。"
            "测试连的是真实数据库，这会清空真实用户数据。"
            "请用 where(...) 限定到本测试自己造的数据。"
            % _describe_statement(statement)
        )

    if isinstance(statement, TextClause):
        sql = " ".join(str(statement).split()).upper()
        if sql.startswith(_FORBIDDEN_BULK_SQL) and " WHERE " not in sql:
            raise RuntimeError(
                "测试试图执行不带 WHERE 的批量删除 SQL：%s。"
                "测试连的是真实数据库，这会清空真实用户数据。"
                % str(statement)[:120]
            )
        if sql.startswith("TRUNCATE"):
            raise RuntimeError(
                "测试禁止执行 TRUNCATE（会清空真实表）：%s" % str(statement)[:120]
            )


def _should_flush_redis_for_tests() -> bool:
    """仅当显式开启时才 FLUSHDB，避免误清本机/共享 Redis 里的记忆索引等数据。

    CI 或隔离测试库可设：TEST_REDIS_FLUSH=1
    """
    return str(os.environ.get("TEST_REDIS_FLUSH", "")).strip().lower() in {
        "1",
        "true",
        "yes",
        "on",
    }


@pytest.fixture(scope="session", autouse=True)
async def init_infrastructure():
    """整个测试会话初始化一次 DB 与 Redis。

    以前是 ``scope="function"``：每个用例前都 ``engine.dispose()`` + ``init_db()``
    + ``init_redis()``，结束时再关一遍。原因是默认的 function 级 event loop 每个
    用例都换一个，而 async engine 的连接绑在创建它的 loop 上，不重建就会在下一个
    loop 里报 "attached to a different loop"。

    现在 pytest.ini 把 fixture / test 的 loop 都提到 session 级，loop 不再变，
    于是只需要初始化一次：全量跑从「每用例 2 次 dispose + 1 次握手」降到一次。
    之前那种写法一次全量测试要向 MySQL 建 8000+ 个连接，纯属无谓负载。

    ``no_infrastructure`` 标记原本用于跳过按用例的初始化；session 级无法按用例
    判断，改为无条件初始化——被标记的用例本来就不访问 DB，多一个空闲连接无影响。
    """
    # 会话开始时保险起见先 dispose 一次：上一轮进程可能留下半开连接。
    await database.close_db()

    await database.init_db()
    await redis.init_redis()
    
    # 默认不再 FLUSHDB：开发者本机 Redis 常与业务共用，flush 会删掉记忆索引等。
    # 需要隔离环境时可 export TEST_REDIS_FLUSH=1
    r = await redis.get_redis()
    if r:
        if _should_flush_redis_for_tests():
            await r.flushdb()
        else:
            logger.warning(
                "Skip Redis FLUSHDB (set TEST_REDIS_FLUSH=1 to enable). "
                "Shared Redis data such as memory indexes will be preserved."
            )

    # Seed a default model for tests that need LLM
    from app.models.ai_model import AIModel
    from app.services.config_service import ConfigService
    async with AsyncSessionLocal() as session:
        # 1. Seed LLM Model
        from sqlalchemy import select
        res = await session.execute(select(AIModel).where(AIModel.model_id == "deepseek-chat"))
        if not res.scalar_one_or_none():
            session.add(AIModel(
                id="test-model-uuid",
                name="DeepSeek Default",
                model_id="deepseek-chat",
                provider="openai",
                type="llm",
                api_key="sk-test-key",
                api_base_url="https://api.deepseek.com/v1",
                is_active=True
            ))
            await session.commit()
            
    yield

    # 泄漏检测：dispose 不会关闭已 checkout 的连接。会话结束时若仍有连接未归还，
    # 说明有 session / 异步生成器 / 后台任务没释放。
    try:
        leaked = database.engine.pool.checkedout()
    except Exception:  # pragma: no cover - 防御：engine 被替换时不做判定
        leaked = 0
    if leaked:
        logger.warning(
            "测试会话结束时仍有 %s 个数据库连接未归还（疑似 session/生成器泄漏）",
            leaked,
        )

    await database.close_db()
    await redis.close_redis()


@pytest.fixture(scope="function", autouse=True)
def _release_loop_bound_singletons():
    """兜底清理：任何测试结束后都丢弃绑定本轮 event loop 的全局 Redis 客户端。

    ``no_infrastructure`` 测试会跳过 ``init_infrastructure``（既不初始化也不清理），但
    它们仍可能执行真实业务代码路径、惰性创建全局 Redis 客户端；该连接绑定当轮 event
    loop，若留到下一个测试（新 loop）就会报 ``Event loop is closed`` /
    ``got Future attached to a different loop``。

    这里**只把全局引用置空，绝不 await 关闭**：pytest-asyncio 的异步夹具 finalizer 运行
    在**另一个新建的 loop** 里（``runner.run(async_finalizer())``），此时对绑定旧 loop 的
    连接调用 ``aclose()`` 会立刻抛 ``RuntimeError: Event loop is closed``——本夹具最初就是
    这么写的，结果给 ``test_session_status.py`` 引入了 7 个 teardown error。置空后下一个
    测试会用新 loop 惰性重建连接，旧连接随 GC 回收。
    """
    yield
    redis.redis_client = None
    redis.redis_client_binary = None


@pytest.fixture(scope="function", autouse=True)
def _reset_agent_context():
    """兜底清理全局 agent 上下文。

    不少用例直接调 ``set_agent_context(...)`` 注入上下文却不恢复，而 ``ContextVar``
    在同步测试里是整条线程共享的，于是上一个测试的 ``agent_id`` 会留到下一个测试里。
    真实踩到：``tests/ai/test_knowledge_utils.py`` 注入 ``agent_id="kb"`` 之后，
    ``tests/services`` 里的纯函数断言 ``_scoped_cache_key("42")`` 拿到 ``"42|kb"``
    而不是 ``"42|-"``——单独跑每条都过，整目录一起跑就红，属于典型的顺序依赖。
    """
    yield
    from app.core import context as agent_context_module

    agent_context_module.set_agent_context(None)


@pytest.fixture(autouse=True)
async def mock_audit_manager():
    """Global mock for AuditManager."""
    async def noop_coro(*args, **kwargs):
        pass

    with patch("app.services.ai.agent_service.AuditManager") as mock_audit:
        mock_audit.save_trace_logs = AsyncMock(side_effect=noop_coro)
        mock_audit.save_history = AsyncMock(side_effect=noop_coro)
        mock_audit.log_transaction = AsyncMock(side_effect=noop_coro)
        yield mock_audit

@pytest.fixture
async def seed_data():
    """Seed test users with idempotency. Concurrent-safe for shared DB environments."""
    manager = get_api_key_manager()
    admin_key = "TestAdmin_4wMogHLKDhTDmdwaYFs2ubNDVLXq6Fp4egn0uQ"
    user_key = "TestUser_yf4wflfNQiggz3HD2Px5o2dJEVl6rcgLoiDJa8I"
    
    admin_hash = manager.hash_api_key(admin_key)
    user_hash = manager.hash_api_key(user_key)
    admin_encrypted = manager.encrypt_api_key(admin_key)
    user_encrypted = manager.encrypt_api_key(user_key)

    async with AsyncSessionLocal() as session:
        from sqlalchemy import select
        from sqlalchemy.exc import IntegrityError
        
        for uname, urole, uhash, uenc in [
            ("test_admin", "admin", admin_hash, admin_encrypted),
            ("test_user", "user", user_hash, user_encrypted)
        ]:
            try:
                # 1. Try to find
                res = await session.execute(select(User).where(User.user_name == uname))
                existing = res.scalar_one_or_none()
                
                if existing:
                    # 2. Update existing to ensure correct state
                    existing.api_key_hash = uhash
                    existing.api_key_encrypted = uenc
                    existing.role = urole
                    existing.status = 1
                else:
                    # 3. Try to insert
                    session.add(User(
                        user_name=uname,
                        api_key_hash=uhash,
                        api_key_encrypted=uenc,
                        role=urole,
                        status=1
                    ))
                await session.commit()
            except IntegrityError:
                # Concurrent insert happened, just rollback and continue
                await session.rollback()
                # Re-verify/Update
                async with AsyncSessionLocal() as retry_session:
                    res = await retry_session.execute(select(User).where(User.user_name == uname))
                    existing = res.scalar_one_or_none()
                    if existing:
                        existing.api_key_hash = uhash
                        existing.api_key_encrypted = uenc
                        existing.role = urole
                        existing.status = 1
                        await retry_session.commit()
            except Exception as e:
                await session.rollback()
                print(f"Warning: Unexpected error seeding {uname}: {e}")

    # 我们刚把这两个 API Key 的 api_key_hash 重写到了（可能已被删过重建的）用户行上，
    # 但 Redis 里旧的鉴权缓存仍可能指向重建前的 user_id。不清掉它，后续用固定 Key
    # 的用例会拿到不存在的旧 id（典型受害者：test_api_tool_list_binding_status）。
    try:
        redis_client = await redis.get_redis()
        if redis_client:
            await redis_client.delete(
                f"auth:api_key:{admin_hash}", f"auth:api_key:{user_hash}"
            )
    except Exception as e:
        print(f"Warning: Failed to clear auth cache after seeding: {e}")

    yield
    # No cleanup here to prevent interfering with other concurrent tests in shared DB environment.
    # The data is small and static (test_admin/test_user), so leaving it is safer than deleting it while others use it.

@pytest.fixture
async def db_session():
    """Returns an async session."""
    async with AsyncSessionLocal() as session:
        yield session
        # No commit here, let individual tests handle commit/rollback
        # Or rollback to keep clean state
        # await session.rollback() # Optional
        await session.close()

@pytest.fixture
async def client(seed_data) -> AsyncClient:
    """Async client for testing."""
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver") as ac:
        yield ac

@pytest.fixture
def valid_api_key() -> str:
    return "TestUser_yf4wflfNQiggz3HD2Px5o2dJEVl6rcgLoiDJa8I"

@pytest.fixture
def admin_api_key() -> str:
    return "TestAdmin_4wMogHLKDhTDmdwaYFs2ubNDVLXq6Fp4egn0uQ"


# --------------------------------------------------------------------------- #
# 注册开关与测试账号清理
#
# 原先定义在 tests/test_user_registration.py 模块内。加邮箱字段时出现了第二个
# 需要它们的测试文件，而 tests/ 不是 package（没有 __init__.py），测试模块之间
# 无法 import 彼此的辅助代码——所以上移到 conftest，由 pytest 自动发现。
# --------------------------------------------------------------------------- #

async def clear_register_limits() -> None:
    """清空注册相关的限流计数（账号名、来源地址与预检三套键共用同一前缀）。"""
    redis_client = await redis.get_redis()
    if not redis_client:
        return
    keys = []
    async for key in redis_client.scan_iter(match="auth:register:*"):
        keys.append(key)
    if keys:
        await redis_client.delete(*keys)


async def _toggle_registration(value: str) -> None:
    from app.services.config_service import (
        USER_REGISTRATION_ENABLED_KEY,
        ConfigService,
    )
    await ConfigService.set_config(
        USER_REGISTRATION_ENABLED_KEY, value, category="general", changed_by="pytest"
    )


async def _current_registration() -> str:
    from app.services.config_service import (
        USER_REGISTRATION_ENABLED_KEY,
        ConfigService,
    )
    return await ConfigService.get(USER_REGISTRATION_ENABLED_KEY) or "false"


@pytest.fixture
async def registration_on():
    """开启注册开关，并在用例结束后还原、清理限流计数。"""
    # 必须在改之前捕获原值：teardown 时再读拿到的已经是被改过的值，
    # 那样「还原」会变成永远写回 false，污染后续用例。
    previous = await _current_registration()
    await _toggle_registration("true")
    await clear_register_limits()
    yield
    await _toggle_registration(previous)
    await clear_register_limits()


@pytest.fixture
async def registration_off():
    """显式关闭注册开关，并在用例结束后还原。"""
    previous = await _current_registration()
    await _toggle_registration("false")
    await clear_register_limits()
    yield
    await _toggle_registration(previous)
    await clear_register_limits()


@pytest.fixture
async def cleanup_registered():
    """收集并清理本用例创建的账号（含角色关联）。用例把账号名 append 进来即可。"""
    from app.models.permission import UserRoleRelation

    names: list[str] = []
    yield names
    if not names:
        return
    async with AsyncSessionLocal() as session:
        ids = (
            await session.execute(select(User.id).where(User.user_name.in_(names)))
        ).scalars().all()
        if ids:
            await session.execute(
                delete(UserRoleRelation).where(UserRoleRelation.user_id.in_(ids))
            )
        await session.execute(delete(User).where(User.user_name.in_(names)))
        await session.commit()


# --------------------------------------------------------------------------- #
# 测试数据自清理（兜底 teardown）
#
# 背景：tests/api/portal/ 下的接口测试直连开发库，并通过真实 API 造数据
# （`AuthService.generate_api_key("dup_admin_xxx")` + `POST /api/portal/agents/`），
# 但没有任何 teardown，数据就永久留在库里——历史上累积出 2416 个测试智能体
# 和 6884 个测试账号，把「智能体中心」拖到 2422 条、列表打开极慢。
#
# 这里给每个用例加一道兜底：用例开始前对 ai_agents / ai_agent_users 拍 id 快照，
# 结束后删除快照之后新增的行。**快照之前就存在的行一律不动**，真实业务智能体
# 因此天然安全。seed 账号（test_admin / test_user）是跨用例共用的测试基础设施，
# 白名单放行，避免被反复建删。
# --------------------------------------------------------------------------- #

TEST_DATA_KEEP_USER_NAMES = frozenset({"test_admin", "test_user"})

# 以 agent_id 指向智能体主键的附属表：主表删行后这些表会留下孤儿，需一并清理。
# （ai_agent_versions 另有 ON DELETE CASCADE 外键兜底，显式删除是为顺序明确。）
AGENT_DEPENDENT_TABLES = (
    "ai_agent_versions",
    "ai_agent_scenario_instances",
    "ai_agent_scenario_install_runs",
    "ai_agent_scheduled_tasks",
    "ai_agent_resource_permissions",
    "ai_agent_eval_runs",
    "ai_agent_eval_sets",
    "ai_chatbi_examples",
)


@dataclass(frozen=True)
class TestDataSnapshot:
    """用例开始前既有的行 id 集合。"""

    agent_ids: frozenset
    user_ids: frozenset
    model_ids: frozenset
    role_ids: frozenset


async def take_test_data_snapshot() -> TestDataSnapshot:
    """记录当前 ai_agents / ai_agent_users / ai_models / ai_agent_roles 的全部 id。"""
    from app.models.agent import AIAgent
    from app.models.ai_model import AIModel
    from app.models.permission import Role
    from app.models.user import User

    async with AsyncSessionLocal() as session:
        agent_ids = set((await session.execute(select(AIAgent.id))).scalars().all())
        user_ids = set((await session.execute(select(User.id))).scalars().all())
        model_ids = set((await session.execute(select(AIModel.id))).scalars().all())
        role_ids = set((await session.execute(select(Role.id))).scalars().all())
    return TestDataSnapshot(
        agent_ids=frozenset(agent_ids),
        user_ids=frozenset(user_ids),
        model_ids=frozenset(model_ids),
        role_ids=frozenset(role_ids),
    )


_GUARD_STATE = sys.modules.setdefault(
    "_nanzi_test_data_guard_state",
    {
        "hooked": False,
        "pending": [],
        "agents": set(),
        "users": set(),
        "models": set(),
        "roles": set(),
    },
)


def infrastructure_is_real() -> bool:
    """本用例是否真的初始化了基础设施（而不是被纯单元测试 patch 掉）。

    有若干单元测试文件用同名 fixture 覆盖了 conftest 的 ``init_infrastructure``，
    并把 ``AsyncSessionLocal`` / ``init_db`` / ``close_db`` 一并 patch 成 mock——它们
    刻意不碰数据库。此时 guard 既无意义又有害：conftest 顶层的
    ``from app.core.orm import AsyncSessionLocal`` 是绑定引用，patch 不到它，于是
    guard 会绕过被 mock 的连接池直接连真实库；而覆盖版 fixture 没有执行
    「Force reset engine pool」那步，池里留着上一轮 loop 的连接，checkout 时的
    pool_pre_ping 就会抛 ``got Future attached to a different loop``。

    这里按属性查找（而非绑定引用）判断，才能看见 patch。
    """
    from sqlalchemy.ext.asyncio import async_sessionmaker

    from app.core import orm

    return isinstance(orm.AsyncSessionLocal, async_sessionmaker)


def _install_row_tracker() -> None:
    """追踪「本进程经 ORM 新建的行」，teardown 时据此精确清理。

    为什么不按「整表差集」清理：开发时经常有两个 pytest 进程共用一个开发库，
    差集会把对方刚建的行一起删掉，表现为 POST 返回 200、紧接着 PUT 404 或
    `StaleDataError: UPDATE ... 0 were matched` 这类幽灵失败。按主键追踪后，
    各进程只删自己造的数据，天然互不干扰。
    """
    if _GUARD_STATE["hooked"]:
        return

    from sqlalchemy import event
    from sqlalchemy.orm import Session as SyncSession

    @event.listens_for(SyncSession, "before_flush")
    def _remember_new_rows(session, flush_context, instances):
        _GUARD_STATE["pending"] = list(session.new)

    @event.listens_for(SyncSession, "after_flush")
    def _collect_new_rows(session, flush_context):
        pending, _GUARD_STATE["pending"] = _GUARD_STATE["pending"], []
        if not pending:
            return

        from app.models.agent import AIAgent
        from app.models.ai_model import AIModel
        from app.models.permission import Role
        from app.models.user import User

        for obj in pending:
            pk = getattr(obj, "id", None)
            if pk is None:
                continue
            if isinstance(obj, AIModel):
                _GUARD_STATE["models"].add(pk)
            elif isinstance(obj, AIAgent):
                _GUARD_STATE["agents"].add(pk)
            elif isinstance(obj, Role):
                _GUARD_STATE["roles"].add(int(pk))
            elif isinstance(obj, User):
                _GUARD_STATE["users"].add(int(pk))

    _GUARD_STATE["hooked"] = True


def _reset_tracked_rows() -> None:
    """丢弃 setup 阶段（如 seed）产生的记录，只留用例执行期间新建的行。"""
    _GUARD_STATE["pending"] = []
    for key in ("agents", "users", "models", "roles"):
        _GUARD_STATE[key].clear()


async def purge_test_data_since(snapshot: TestDataSnapshot) -> dict:
    """删除本进程在本用例中新造、且不在快照内的智能体/用户/模型及其附属行。"""
    from sqlalchemy import bindparam, text

    def _by_ids(sql: str):
        return text(sql).bindparams(bindparam("ids", expanding=True))

    agent_ids = [i for i in _GUARD_STATE["agents"] if i not in snapshot.agent_ids]
    candidate_user_ids = [i for i in _GUARD_STATE["users"] if i not in snapshot.user_ids]
    model_ids = [i for i in _GUARD_STATE["models"] if i not in snapshot.model_ids]
    candidate_role_ids = [i for i in _GUARD_STATE["roles"] if i not in snapshot.role_ids]
    _reset_tracked_rows()

    stats = {"agents": 0, "users": 0, "models": 0, "roles": 0}

    async with AsyncSessionLocal() as session:
        if agent_ids:
            for table in AGENT_DEPENDENT_TABLES:
                await session.execute(
                    _by_ids(f"DELETE FROM {table} WHERE agent_id IN :ids"),
                    {"ids": agent_ids},
                )
            result = await session.execute(
                _by_ids("DELETE FROM ai_agents WHERE id IN :ids"), {"ids": agent_ids}
            )
            stats["agents"] = result.rowcount or 0

        user_ids = []
        if candidate_user_ids:
            rows = (
                await session.execute(
                    _by_ids("SELECT id, user_name FROM ai_agent_users WHERE id IN :ids"),
                    {"ids": candidate_user_ids},
                )
            ).all()
            user_ids = [
                r.id for r in rows if r.user_name not in TEST_DATA_KEEP_USER_NAMES
            ]
        if user_ids:
            # 权限表以 user_id / role_id 为主体，而 ORM 刻意不映射 agent_id —— 智能体级限制
            # 只能用原生 SQL 写，因此 before_flush 追踪看不到它们，主表删完就留下孤儿。
            # 此前只清 ai_agent_user_role_relations，于是每跑一轮测试就往该表沉淀一批
            # 指向已删账号/角色的行。
            await session.execute(
                _by_ids("DELETE FROM ai_agent_resource_permissions WHERE user_id IN :ids"),
                {"ids": user_ids},
            )
            await session.execute(
                _by_ids("DELETE FROM ai_agent_user_role_relations WHERE user_id IN :ids"),
                {"ids": user_ids},
            )
            result = await session.execute(
                _by_ids("DELETE FROM ai_agent_users WHERE id IN :ids"), {"ids": user_ids}
            )
            stats["users"] = result.rowcount or 0

        # 角色：测试会用 _make_role 造角色来验证角色维度的智能体级限制。
        # 快照内的既有角色一律不动（真实角色天然安全）。
        if candidate_role_ids:
            existing_role_ids = [
                r.id
                for r in (
                    await session.execute(
                        _by_ids("SELECT id FROM ai_agent_roles WHERE id IN :ids"),
                        {"ids": candidate_role_ids},
                    )
                ).all()
            ]
            if existing_role_ids:
                for sql in (
                    "DELETE FROM ai_agent_resource_permissions WHERE role_id IN :ids",
                    "DELETE FROM ai_agent_user_role_relations WHERE role_id IN :ids",
                ):
                    await session.execute(_by_ids(sql), {"ids": existing_role_ids})
                result = await session.execute(
                    _by_ids("DELETE FROM ai_agent_roles WHERE id IN :ids"),
                    {"ids": existing_role_ids},
                )
                stats["roles"] = result.rowcount or 0

        # 模型：测试会批量造 provider/thinking/token-limit 之类的探针模型，
        # 不清就会像智能体中心一样把「模型管理」页塞满（历史上积到 944 条）。
        if model_ids:
            result = await session.execute(
                _by_ids("DELETE FROM ai_models WHERE id IN :ids"), {"ids": model_ids}
            )
            stats["models"] = result.rowcount or 0

        await session.commit()

    if user_ids:
        stats["sessions"] = await _revoke_sessions_for_deleted_users(user_ids)

    return stats


async def _revoke_sessions_for_deleted_users(user_ids: list) -> int:
    """摘掉被删账号在 Redis 里的会话索引与会话键。

    账号没了、认证缓存还在的话，认证层会继续按旧 user_id 返回身份；此时写带外键
    的配置表就会 500，读自己的 API Key 会 404（真实事故见
    tests/test_test_data_teardown_guard.py 的会话索引用例）。
    """
    from app.core.redis import get_redis
    from app.services.auth_service import AuthService

    redis_client = await get_redis()
    if redis_client is None:
        return 0

    removed = 0
    for user_id in user_ids:
        try:
            removed += await AuthService.revoke_sessions_for_user(
                user_id, redis=redis_client
            )
        except Exception as exc:  # 缓存清理失败不应把用例 teardown 变成 error
            logger.warning("清理测试账号 %s 的会话缓存失败: %s", user_id, exc)
    return removed


@pytest.fixture(scope="function", autouse=True)
async def purge_test_data(request, init_infrastructure):
    """用例级兜底清理：只删本用例新造的数据，既有数据一律不动。

    显式依赖 ``init_infrastructure``，保证 teardown 时数据库连接仍可用
    （依赖方的 finalizer 先于被依赖方执行）。

    这是**兜底**设施：任何失败都只记警告，绝不把用例变成 error。部分单元测试文件
    用同名 fixture 覆盖了 ``init_infrastructure``（连带把 DB 初始化 patch 成 mock，
    于是「Force reset engine pool to bind to current loop」那步不再执行），连接池
    会留着上一轮 loop 的连接，guard 一查询就抛
    ``got Future attached to a different loop``——实测曾给
    tests/ai/test_chatbi_result_stack.py 制造 9 个、tests/services/ai/test_memory_service.py
    制造 12 个 teardown/setup error。
    """
    if request.node.get_closest_marker("no_infrastructure") or not infrastructure_is_real():
        yield
        return

    _install_row_tracker()
    try:
        snapshot = await take_test_data_snapshot()
    except Exception as exc:
        logger.warning("测试数据快照失败，本用例跳过自动清理: %s", exc)
        yield
        return

    _reset_tracked_rows()  # seed 等 setup 阶段的插入不算本用例的产出
    yield
    try:
        await purge_test_data_since(snapshot)
    except Exception as exc:
        logger.warning("测试数据清理失败（不影响用例结果）: %s", exc)


@pytest.fixture
def wait_for_access_log():
    """等待审计日志落库，返回该 trace_id 的记录（超时返回 None）。

    审计日志由中间件挂在响应的 `BackgroundTask` 上，**在响应返回之后**才入队；
    而 `AuditService.flush()` 只排空进程内队列。若 background 尚未执行，flush 就是
    空转，随后立刻查库会读到"还没写入"——这正是既有测试随机失败的原因（非功能缺陷）。

    这里改为轮询等待；超时仍返回 None，因此调用方的 `assert row is not None`
    强度不变，真正写不进去时依旧会失败。
    """
    async def _wait(trace_id: str, timeout: float = 5.0):
        from sqlalchemy import text

        deadline = time.monotonic() + timeout
        while True:
            await AuditService.flush()
            async with AsyncSessionLocal() as session:
                result = await session.execute(
                    text(
                        "SELECT request_params, user_name, status_code "
                        "FROM ai_agent_access_logs WHERE trace_id = :trace_id"
                    ),
                    {"trace_id": trace_id},
                )
                row = result.fetchone()
            if row is not None:
                return {
                    "request_params": row[0],
                    "user_name": row[1],
                    "status_code": row[2],
                }
            if time.monotonic() >= deadline:
                return None
            await asyncio.sleep(0.05)

    return _wait


# ---------------------------------------------------------------------------
# 已知失败基线（known failures baseline）
# ---------------------------------------------------------------------------
# 目的：把"长期存在的失败"与"本次改动引入的回归"区分开。
#
# 命中 tests/known_failures.txt 的用例默认被标记为 xfail —— 全仓因此保持绿色，
# 而任何**不在**清单中的失败都会照常报红，那才是回归信号。
#
#   pytest tests/                          默认：清单内 xfail，清单外报红
#   pytest tests/ --run-known-failures     照常运行清单内用例（看真实修没修好）
#   pytest tests/ --strict-known-failures  清单内用例已修好则报错（督促清理清单）
#
# 清单格式与维护规则见 tests/known_failures.txt 顶部注释。

import importlib.util as _importlib_util
import warnings as _warnings
from pathlib import Path as _Path

_KF_PATH = _Path(__file__).parent / "known_failures.py"
_kf_spec = _importlib_util.spec_from_file_location("_tests_known_failures", _KF_PATH)
known_failures = _importlib_util.module_from_spec(_kf_spec)
_kf_spec.loader.exec_module(known_failures)


def pytest_addoption(parser):
    group = parser.getgroup("known-failures", "已知失败基线")
    group.addoption(
        "--run-known-failures",
        action="store_true",
        default=False,
        help="照常运行已知失败用例（默认它们被标记为 xfail，不阻塞运行）",
    )
    group.addoption(
        "--strict-known-failures",
        action="store_true",
        default=False,
        help="要求清单中的用例仍然失败；已修复却未从清单移除时让运行失败",
    )


def pytest_collection_modifyitems(config, items):
    known = known_failures.load_known_failures()
    if not known:
        return

    gone = known_failures.stale_entries(known, {item.nodeid for item in items})
    if gone:
        preview = "、".join(gone[:5]) + (" ..." if len(gone) > 5 else "")
        _warnings.warn(
            f"known_failures.txt 中有 {len(gone)} 条找不到对应用例"
            f"（拼写错误，或测试已改名/删除）：{preview}",
            pytest.PytestConfigWarning,
        )

    if config.getoption("--run-known-failures"):
        return

    known_failures.mark_known_failures(
        items, known, strict=config.getoption("--strict-known-failures")
    )


@pytest.fixture(autouse=True)
def _isolate_delegation_session_store(monkeypatch):
    """默认不让单测把子代理会话缓存写进真实 Redis。

    开发机 Redis 与业务共用且默认不 FLUSHDB，而委派用例普遍带 user_id /
    conversation_id，不隔离就会：① 把测试对话内容写进真实 Redis；
    ② 不同用例用相同硬编码会话 id 时互相读到彼此的缓存，出现「明明是新 ctx
    却读到 6 条历史」这种假象。需要真实缓存语义的用例自己 patch ``from_runtime``
    （参考 tests/ai/tools/test_delegation_session_store.py 里的 FakeRedis）。
    """
    from app.services.ai.delegation_session_store import DelegationSessionStore

    async def _no_redis(cls):
        return cls(None)

    monkeypatch.setattr(
        DelegationSessionStore, "from_runtime", classmethod(_no_redis)
    )
    yield


@pytest.fixture(autouse=True)
def _isolate_agent_workspace_root(monkeypatch):
    """不让单测把 AI 工作区写进代码仓库的**单一**防线。

    历史事故：``tests/services/ai/test_agent_service_history_alignment.py`` 把
    ``ConfigService.get`` 一刀切成 ``AsyncMock(return_value="20")``（本意只是想给
    ``max_history_messages`` 一个值），而 ``resolve_workspace_root()`` 当时对配置值
    没有任何校验，``os.path.abspath("20")`` 就把工作区根算成了 ``<仓库>/20``；
    紧随其后的会话技能播种（``_preseed_session_skills``，该链路现已整体下线）又把 42 份
    平台技能 copytree 进去，最终在仓库根留下
    ``./20/admin__1/sessions/conversation-1/skills/.seed``。

    真正的修复在 ``workspace_root_config_error()``：``resolve_workspace_root()``
    读到非法配置值（相对路径、系统根、代码根）时会拒绝并回退到
    ``default_workspace_root()``，而后者不读配置。这里只做一件事——把配置伪装成
    那个事故值，验证防线确实挡住了它，顺便保证用例不会真的写出仓库。

    这里**不再**重定向 ``default_workspace_root`` / ``resolve_workspace_root``：
    那会让「写路径」落在系统 tmp、「校验路径」仍按 ``data/`` 计算，
    fs 浏览器与工作区相关用例会集体变成 403/404（隔离根不在允许根之内）。
    """
    from app.services.ai.runtime.agentscope import workspace as workspace_module

    illegal_root = "20"
    assert workspace_module.workspace_root_config_error(illegal_root) is not None, (
        "工作区根校验必须拦住相对路径配置值，否则会在仓库根生成 ./20"
    )

    # 事故值只用于断言校验函数；不真的写进任何 ConfigService 的返回值。
    monkeypatch.setattr(
        workspace_module,
        "_WARNED_BAD_WORKSPACE_ROOTS",
        set(),
        raising=False,
    )
    yield
