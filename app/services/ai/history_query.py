"""会话历史查询构建。

把多维度筛选条件收敛为可独立单测的纯函数，避免在 endpoint 内联拼装查询时
遗漏语义分层：会话级属性（来源 / 智能体 / 时间）过滤分组代表行，轮次级属性
（关键词 / 状态）需判定「会话内是否存在满足条件的轮次」。
"""

from datetime import datetime
from typing import Optional, Tuple

from sqlalchemy import Select, and_, case, func, not_, or_, select
from sqlalchemy.orm import aliased
from sqlalchemy.sql.elements import ColumnElement

from app.models.agent import AIAgent
from app.models.audit import AgentExecutionHistory as History
from app.models.user import User


TASK_CONVERSATION_PREFIX = "task_conv_"
# 事件中心派发：dispatch_worker 新建的会话编号。不是用户在聊天页发起的对话。
EVENT_CONVERSATION_PREFIX = "event_"
VALID_SCOPES = ("all", "task", "chat")

#: 「按用户」视图支持的排序键。空值与非法值一律回落最近活跃（前端下拉的默认值）。
USER_SUMMARY_SORTS = ("recent", "sessions", "errors", "name")


def agent_name_matching_clause(pattern: str, model=History) -> ColumnElement:
    """关键词命中智能体名称的会话：``agent_id IN (SELECT ...)``。

    历史列表里每行只展示首条提问与时间，用户经常按「哪个专家跑的」来回忆会话
    （例如搜「周报助手」），而提问正文里未必出现智能体名。因此关键词同时匹配
    ``ai_agents.name`` / ``display_name``，仍然走子查询，不改变分组语义。
    """
    return model.agent_id.in_(
        select(AIAgent.id).where(
            or_(AIAgent.name.like(pattern), AIAgent.display_name.like(pattern))
        )
    )


def normalize_scope(scope: Optional[str]) -> str:
    """把空值与非法取值统一降级为 all，避免前端灰度期出现硬失败。"""
    value = str(scope or "").strip().lower()
    return value if value in VALID_SCOPES else "all"


def conversation_key(model=History) -> ColumnElement:
    """会话分组键。

    必须与分组使用的键完全一致；``trace_id`` 为 NOT NULL，因此该表达式
    永不为 NULL，可安全用于 ``IN`` 子查询而不受 SQL 三值逻辑影响。
    """
    return func.coalesce(model.conversation_id, model.trace_id)


def _exclude_conversation_prefix(prefix: str) -> ColumnElement:
    """排除指定前缀的会话，同时保留 conversation_id 为空的行。

    SQL 里 ``NULL NOT LIKE 'x'`` 的结果是 NULL，不是真，必须显式 OR IS NULL。
    """
    return or_(
        History.conversation_id.is_(None),
        not_(History.conversation_id.like(f"{prefix}%")),
    )


def scope_condition(scope: Optional[str]) -> Optional[ColumnElement]:
    """会话来源过滤，属于会话级属性，可安全用于分组代表行。"""
    normalized = normalize_scope(scope)
    if normalized == "task":
        return History.conversation_id.like(f"{TASK_CONVERSATION_PREFIX}%")
    if normalized == "chat":
        # 普通对话：定时任务和事件派发都不是用户在聊天页发起的会话。
        return and_(
            _exclude_conversation_prefix(TASK_CONVERSATION_PREFIX),
            _exclude_conversation_prefix(EVENT_CONVERSATION_PREFIX),
        )
    return None


def turn_level_conversation_keys(
    *,
    user_id: Optional[str] = None,
    username: Optional[str] = None,
    user_key: Optional[str] = None,
    keyword: Optional[str] = None,
    status: Optional[str] = None,
) -> Select:
    """返回「存在满足条件轮次」的会话键集合。

    关键词与状态被合并进同一个子查询，因此语义是「同一会话内存在同时满足
    两者的轮次」，而不是「某轮命中关键词」且「另一轮失败」。

    用户约束基于子查询自身的表别名重建：子查询与外层引用同一张表，直接复用
    外层实体表达式会产生同表引用歧义。

    ``user_key`` 必须一起传进来：审计视图允许不同用户共享同一个
    ``conversation_id``（历史遗留的串号会话真实存在），只在外层按 key 收窄时，
    子查询会退化成「任意用户命中关键词/状态即算该会话命中」，把这个人没有命中
    轮次的会话也列出来——页面头部「N 个会话」会比用户卡上的数字多。
    """
    turn = aliased(History)
    conditions = []
    if user_key:
        conditions.append(user_key_condition(user_key, turn))
    elif user_id is not None:
        conditions.append(turn.user_id == user_id)
    elif username:
        conditions.append(turn.username == username)
    if keyword:
        pattern = f"%{keyword}%"
        conditions.append(
            or_(
                turn.query.like(pattern),
                turn.summary.like(pattern),
                agent_name_matching_clause(pattern, turn),
            )
        )
    if status:
        conditions.append(turn.status == status)
    return select(conversation_key(turn)).where(*conditions).distinct()


def build_history_query(
    *,
    page: int = 1,
    page_size: int = 20,
    user_id: Optional[str] = None,
    username: Optional[str] = None,
    user_key: Optional[str] = None,
    agent_id: Optional[str] = None,
    conversation_id: Optional[str] = None,
    keyword: Optional[str] = None,
    status: Optional[str] = None,
    start_dt: Optional[datetime] = None,
    end_dt: Optional[datetime] = None,
    scope: Optional[str] = None,
    group_by_conversation: bool = False,
    include_event_dispatch: bool = False,
) -> Tuple[Select, Select]:
    """构建历史列表查询与总数查询。

    返回 ``(rows_query, count_query)``；``count_query`` 在分页之前构建，
    因此总数统计不受 offset / limit 影响。

    ``user_key`` 是「按用户」视图的聚合键（见 :func:`user_key`）：审计页点开某个
    用户时要能看到**这个人名下全部行**，而单用 ``username`` 等值过滤会漏掉
    ``username`` 为空串、只有 ``user_id`` 的历史行——那些行在用户卡上已经算进了
    这个人的会话数，点进去却少几条。自带 user_key 的过滤只用于审计视图。
    """
    session_filters = []
    if user_key:
        session_filters.append(user_key_condition(user_key))
    elif user_id is not None:
        session_filters.append(History.user_id == user_id)
    elif username:
        session_filters.append(History.username == username)

    source = scope_condition(scope)
    if source is not None:
        session_filters.append(source)
    elif not include_event_dispatch and not conversation_id:
        # 默认「全部」仍含定时任务（可再筛「任务会话」），但不含事件派发。
        # 点名 conversation_id 时不过滤，已经打开的事件会话仍能读出正文。
        # 审计列表传 include_event_dispatch=True，聊天日志里仍看得到这些执行。
        session_filters.append(_exclude_conversation_prefix(EVENT_CONVERSATION_PREFIX))

    if group_by_conversation:
        grouped = (
            select(
                func.max(History.id).label("max_id"),
                func.count(History.id).label("turn_count"),
            )
            .where(*session_filters)
            .group_by(conversation_key())
            .subquery()
        )
        query = select(History, grouped.c.turn_count).join(
            grouped, History.id == grouped.c.max_id
        )
    else:
        query = select(History)

    if session_filters:
        query = query.where(*session_filters)

    if agent_id:
        query = query.where(History.agent_id == agent_id)
    if conversation_id:
        query = query.where(History.conversation_id == conversation_id)
    if start_dt:
        query = query.where(History.created_at >= start_dt)
    if end_dt:
        query = query.where(History.created_at <= end_dt)

    if group_by_conversation:
        # 轮次级条件：代表行的会话键命中即等价于该会话存在匹配轮次，
        # 因为同一会话的所有行共享同一会话键。
        if keyword or status:
            query = query.where(
                conversation_key().in_(
                    turn_level_conversation_keys(
                        user_id=user_id,
                        username=username,
                        user_key=user_key,
                        keyword=keyword,
                        status=status,
                    )
                )
            )
    else:
        # 非分组模式每行即一轮，直接过滤当前行，不套用会话级存在性判定。
        if keyword:
            pattern = f"%{keyword}%"
            query = query.where(
                or_(
                    History.query.like(pattern),
                    History.summary.like(pattern),
                    agent_name_matching_clause(pattern),
                )
            )
        if status:
            query = query.where(History.status == status)

    count_query = select(func.count()).select_from(query.subquery())
    query = (
        query.order_by(History.id.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    )
    return query, count_query


def user_key(model=History) -> ColumnElement:
    """用户聚合键：优先 ``username``，缺省（NULL 或空串）才回落 ``user_id``。

    为什么不是 ``COALESCE(user_id, username)``：历史行里 ``user_id`` 是后来才落库的，
    早期行只有 ``username``。以 user_id 优先会让同一个账号被拆成两组（`demo2` 和
    `1`），审计页看到「同一个人两行、数字各算一半」。username 才是贯穿新老行的稳定键
    （写入时一定带上），所以以它为主。

    反过来，``username`` 存空串的历史行不能直接参与 coalesce（空串不是 NULL，
    ``COALESCE('', '1')`` 返回空串，会生成一个 key='' 的组），因此配合 ``NULLIF``
    先把空串折成 NULL。两者都为空的行由 ``build_user_summary_query`` 的 ownership
    条件统一排除——没有归属人的统计没有意义。

    已知限制（记录在此避免下一个接手的人误以为已覆盖）：
    - 账号**改名**后同一 id 会裂成两张卡（历史行按当时的 username 分组）；
    - 本函数的 ``user_key`` 与工作区路径里的 ``user_key``
      （见 ``resolve_workspace_user_key``，指用户的目录键）同名不同义。
    """
    return func.coalesce(func.nullif(model.username, ""), model.user_id)


def user_key_condition(key: str, model=History) -> ColumnElement:
    """按聚合键过滤历史行（「按用户」视图进入某个用户时使用）。"""
    return user_key(model) == key


def build_user_summary_query(
    *,
    page: int = 1,
    page_size: int = 20,
    keyword: Optional[str] = None,
    status: Optional[str] = None,
    agent_id: Optional[str] = None,
    start_dt: Optional[datetime] = None,
    end_dt: Optional[datetime] = None,
    scope: Optional[str] = None,
    sort: Optional[str] = None,
) -> Tuple[Select, Select]:
    """「按用户」视图：按归属人聚合会话数 / 轮次数 / 异常数 / 最近活跃时间。

    返回 ``(rows_query, count_query)``，分页作用于用户行，``count_query`` 不受
    offset / limit 影响（与 ``build_history_query`` 同一套约定）。

    口径刻意与会话列表对齐：
    - 会话数用 ``COUNT(DISTINCT conversation_key())``，与「按会话」视图的会话定义
      完全一致（``conversation_id`` 为空时退化为 ``trace_id``），否则同一批数据在
      两个 tab 下的数字对不上；
    - 异常数只认 ``status == 'error'``，与前端 ``getChatLogStatusMeta`` 的 tone 一致
      （``cancelled`` / ``interrupted`` 属于「已取消」而不是异常）；
    - 关键词在用户视图下**只匹配人**（用户名 / 真实姓名），不匹配消息正文——这个 tab
      的用途是「找谁」，搜消息内容请用「按会话」。

    展示信息（真实姓名 / 头像 / 角色）走 LEFT JOIN ``ai_agent_users``，join 键用
    ``user_name``（唯一键）而不是 ``user_id``：历史行的 ``user_id`` 可能是空串或
    非数字字符串，用用户名关联对存量数据更稳。
    """
    ownership = or_(
        and_(History.user_id.isnot(None), History.user_id != ""),
        and_(History.username.isnot(None), History.username != ""),
    )

    conditions: list[ColumnElement] = [ownership]
    if agent_id:
        conditions.append(History.agent_id == agent_id)
    if status:
        conditions.append(History.status == status)
    if start_dt:
        conditions.append(History.created_at >= start_dt)
    if end_dt:
        conditions.append(History.created_at <= end_dt)
    source = scope_condition(scope)
    if source is not None:
        conditions.append(source)
    if keyword:
        # 大小写不敏感：MySQL 的默认 collation 本来就 ci，PG 的 LIKE 却是大小写敏感，
        # 不统一就会出现「同一份代码在 MySQL 搜得到、在 PG 搜不到」。
        # 已知限制：账号信息来自 `ON user_name = username` 的 join，所以 `username`
        # 为空串的历史行按「真实姓名」搜不到（这类行只能按用户名 / 状态 / 时间筛）。
        # 端点会按 user_id 反查补出展示名，界面上不会露成「匿名」。
        pattern = f"%{keyword.lower()}%"
        conditions.append(
            or_(
                func.lower(History.username).like(pattern),
                func.lower(User.real_name).like(pattern),
            )
        )

    # MySQL 的 ONLY_FULL_GROUP_BY 下，SELECT 里的非聚合列必须出现在 GROUP BY 中；
    # 这里用 MAX() 包住「同一个用户内恒定」的展示列，既满足严格模式，也让 PG 结果确定。
    #
    # ``user_key()`` 只能构造**一次**：它内部的 ``NULLIF(username, '')`` 带一个字面量，
    # 每调用一次就会生成一个新的绑定参数。若 SELECT 与 GROUP BY 各调一次，编译结果是
    # ``SELECT coalesce(nullif(username, %(nullif_1)s), user_id) ... GROUP BY
    # coalesce(nullif(username, %(nullif_2)s), user_id)``——PostgreSQL 按**表达式结构**
    # 严格匹配 GROUP BY，即便两个参数的值都是空串也会判定不等价，抛出
    # ``column "ai_agent_execution_history.username" must appear in the GROUP BY
    # clause or be used in an aggregate function``。MySQL 的判定宽松，所以这条路径
    # 只在 PG 上炸。共用同一个对象即可让两处引用同一个占位参数。
    aggregate_key = user_key()
    grouped_select = (
        select(
            aggregate_key.label("user_key"),
            func.max(History.username).label("username"),
            func.max(User.real_name).label("real_name"),
            func.max(User.avatar_url).label("avatar_url"),
            func.max(User.role).label("role"),
            func.count(func.distinct(conversation_key())).label("session_count"),
            func.count(History.id).label("turn_count"),
            func.sum(case((History.status == "error", 1), else_=0)).label("error_count"),
            func.max(History.created_at).label("last_active_at"),
        )
        .select_from(History)
        .outerjoin(User, User.user_name == History.username)
        .where(*conditions)
        .group_by(aggregate_key)
    )

    grouped = grouped_select.subquery()
    query = select(grouped)
    normalized_sort = str(sort or "").strip().lower()
    if normalized_sort not in USER_SUMMARY_SORTS:
        # 非法/缺省值统一回落「最近活跃」：前端下拉的默认项，也是审计时最常看的排序。
        normalized_sort = "recent"
    if normalized_sort == "sessions":
        query = query.order_by(
            grouped.c.session_count.desc(), grouped.c.last_active_at.desc()
        )
    elif normalized_sort == "errors":
        query = query.order_by(
            grouped.c.error_count.desc(), grouped.c.last_active_at.desc()
        )
    elif normalized_sort == "name":
        # 真实姓名缺失（含空串）的账号按用户名/user_key 排，避免空串排在最前面以及
        # NULL 在 MySQL / PG 下的排序位置差异。
        query = query.order_by(
            func.coalesce(func.nullif(grouped.c.real_name, ""), grouped.c.user_key).asc()
        )
    else:
        query = query.order_by(
            grouped.c.last_active_at.desc(), grouped.c.session_count.desc()
        )

    if keyword:
        # 有关键词时必须复用同一份（带 join 账号表的）聚合结果，否则组数可能与列表不一致。
        count_query = select(func.count()).select_from(grouped_select.subquery())
    else:
        # 没有关键词时不需要 join：直接数分组键的个数就是用户数，
        # 免得每翻一页都对整张历史表再做一次 GROUP BY + 临时表。
        count_query = select(func.count(func.distinct(user_key()))).where(*conditions)

    query = query.offset((page - 1) * page_size).limit(page_size)
    return query, count_query
