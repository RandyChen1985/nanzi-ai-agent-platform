"""达梦数据库（DM）适配器与连接池。

达梦数据库兼容 Oracle 的大部分语法与系统视图，因此这里复用 Oracle 的
ROWNUM 分页、USER_* 元数据视图与 DBMS_METADATA 取 DDL 的写法。
达梦官方 Python 驱动 dmPython 是同步驱动，这里通过线程池包装为异步接口，
不阻塞事件循环；未安装驱动时给出明确提示，而不是导入期直接崩溃。
"""

from typing import Any, Dict, List, Mapping, Optional, Tuple
import asyncio
import logging
import threading
import time

from app.services.ai.sql_dialect_limit import (
    apply_dialect_row_limit,
    strip_trailing_comment_and_terminator,
)

from .base import DataSourceAdapter, SQLSafetyError, materialize_db_value, standardize_items
from .models import LogicalQuery, ResultSet
from .sql_template import render_sql_template

logger = logging.getLogger(__name__)

DAMENG_TYPE_ALIASES = ("dameng", "dm", "dm8")


def normalize_dameng_type(db_type: str) -> bool:
    return str(db_type or "").strip().lower() in DAMENG_TYPE_ALIASES


def get_dameng_object_name_candidates(table_name: str) -> Tuple[str, ...]:
    """返回达梦对象名的精确匹配候选。

    默认 CASE_SENSITIVE=Y 时，未加引号创建的小写表名会存成大写；带引号的
    混合大小写对象则保留原样。查询时先精确匹配，未命中再尝试大写回退。
    """
    raw = str(table_name or "").strip()
    if not raw:
        return ()
    upper = raw.upper()
    return (raw,) if upper == raw else (raw, upper)


def build_dameng_connect_kwargs(config: Dict[str, Any]) -> Dict[str, Any]:
    """统一从数据源配置 / 导入配置构造 dmPython.connect 参数。"""
    return {
        "user": config.get("user") or config.get("db_user") or "",
        "password": config.get("password") or "",
        "server": config.get("host") or "",
        "port": int(config.get("port") or 5236),
    }


def _require_dm_python():
    try:
        import dmPython  # type: ignore
    except ImportError as exc:  # pragma: no cover - 依赖缺失时给出可操作提示
        raise ImportError(
            "未安装达梦 Python 驱动 dmPython，请先按达梦客户端环境安装 dmPython 后再使用达梦数据源。"
        ) from exc
    return dmPython


def _normalize_qmark_params(params: Any) -> Optional[Tuple[Any, ...]]:
    """把调用方参数统一成 dmPython 的 qmark 位置参数。

    dmPython 的 paramstyle 是 qmark，只支持 ``?`` 占位符和序列参数。mapping
    的 key 与占位符没有顺序对应关系，按 values 猜测会静默错绑，因此明确拒绝。
    """
    if not params:
        return None
    if isinstance(params, Mapping):
        raise TypeError("dmPython 只支持 qmark 位置参数，请传有序序列，不要传 mapping")
    if isinstance(params, (str, bytes, bytearray)):
        raise TypeError("dmPython 参数必须是 non-string 的有序序列")
    return tuple(params)


def _quote_identifier(name: str) -> str:
    return '"' + str(name).replace('"', '""') + '"'


def _sql_literal(value: str) -> str:
    return "'" + str(value).replace("'", "''") + "'"


def _close_cursor(cursor: Any) -> None:
    try:
        cursor.close()
    except Exception:
        pass


def _apply_schema(conn: Any, schema: Optional[str]) -> Optional[str]:
    """界面填写的「数据库/库名」对达梦来说即模式名，连接后切换当前模式。

    返回实际切换用的模式名；未配置时返回 None。
    """
    if not schema:
        return None
    raw = str(schema).strip()
    if not raw:
        return None
    cursor = conn.cursor()
    try:
        try:
            cursor.execute(f"SET SCHEMA {_quote_identifier(raw)}")
            return raw
        except Exception:
            upper = raw.upper()
            if upper != raw:
                cursor.execute(f"SET SCHEMA {_quote_identifier(upper)}")
                return upper
            raise
    finally:
        _close_cursor(cursor)


def get_dameng_current_schema(conn: Any, fallback: Optional[str] = None) -> Optional[str]:
    """读取当前会话模式；失败时回退到配置中填写的模式名。"""
    cursor = conn.cursor()
    try:
        try:
            cursor.execute("SELECT SYS_CONTEXT('USERENV', 'CURRENT_SCHEMA') FROM DUAL")
            row = cursor.fetchone()
            if row and row[0]:
                return str(row[0]).strip()
        except Exception:
            pass
    finally:
        _close_cursor(cursor)
    raw = str(fallback or "").strip()
    return raw or None


def open_dameng_connection(config: Dict[str, Any]):
    """建立一条 dmPython 同步连接，并切到配置指定的模式（若填写）。"""
    dm_python = _require_dm_python()
    conn = dm_python.connect(**build_dameng_connect_kwargs(config))
    try:
        # dmPython 连接对象支持 autoCommit 属性；只读查询也应避免留下未结束事务。
        try:
            conn.autoCommit = True
        except Exception:
            pass
        _apply_schema(conn, config.get("database") or config.get("database_name"))
    except Exception:
        _safe_close_connection(conn)
        raise
    return conn


def _safe_close_connection(conn: Any) -> None:
    try:
        conn.close()
    except Exception:
        pass


def fetch_dameng_table_ddl(
    conn: Any,
    table_name: str,
    table_type: str = "table",
    schema: Optional[str] = None,
) -> str:
    """抓取指定模式内单张表/视图 DDL。优先 DBMS_METADATA，失败时按 ALL_* 视图拼装。"""
    # 达梦默认不区分未加引号标识符的大小写，但双引号对象会保留原始大小写。
    # 精确名字优先；未命中时回退到默认大写对象名。
    candidates = get_dameng_object_name_candidates(table_name) or ("",)
    owner = str(schema).strip() if schema else get_dameng_current_schema(conn)
    obj_type = "VIEW" if str(table_type).lower() == "view" else "TABLE"
    cursor = conn.cursor()
    try:
        matched_name: Optional[str] = None
        for candidate in candidates:
            try:
                if owner:
                    cursor.execute(
                        "SELECT TABLE_TYPE FROM ALL_TAB_COMMENTS WHERE OWNER = ? AND TABLE_NAME = ?",
                        (owner, candidate),
                    )
                else:
                    cursor.execute(
                        "SELECT TABLE_TYPE FROM USER_TAB_COMMENTS WHERE TABLE_NAME = ?",
                        (candidate,),
                    )
                type_row = cursor.fetchone()
            except Exception:
                continue
            if type_row:
                matched_name = candidate
                if type_row[0]:
                    detected = str(type_row[0]).upper()
                    if detected in ("TABLE", "VIEW"):
                        obj_type = detected
                break

        ordered_names = list(candidates)
        if matched_name:
            ordered_names = [matched_name] + [
                name for name in candidates if name != matched_name
            ]
        for object_name in ordered_names:
            try:
                if owner:
                    cursor.execute(
                        "SELECT DBMS_METADATA.GET_DDL(?, ?, ?) FROM DUAL",
                        (obj_type, object_name, owner),
                    )
                else:
                    cursor.execute(
                        "SELECT DBMS_METADATA.GET_DDL(?, ?) FROM DUAL",
                        (obj_type, object_name),
                    )
                row = cursor.fetchone()
                if row and row[0]:
                    return str(row[0]).strip()
            except Exception as metadata_err:
                logger.warning(
                    "[Dameng] DBMS_METADATA.GET_DDL 获取 %s.%s 失败，回退手工拼装 DDL: %s",
                    owner or "",
                    object_name,
                    metadata_err,
                )
            try:
                ddl = _build_dameng_ddl_fallback(cursor, object_name, obj_type, owner)
            except Exception as fallback_err:
                logger.warning(
                    "[Dameng] 手工拼装 %s.%s DDL 失败: %s",
                    owner or "",
                    object_name,
                    fallback_err,
                )
                ddl = ""
            if ddl:
                return ddl
        return ""
    finally:
        _close_cursor(cursor)


def _format_dameng_column_type(row: Tuple[Any, ...]) -> str:
    data_type = str(row[1] or "").upper()
    data_length = row[2]
    precision = row[3]
    scale = row[4]
    if data_type in ("VARCHAR", "VARCHAR2", "CHAR", "NVARCHAR", "NVARCHAR2", "NCHAR") and data_length:
        return f"{data_type}({int(data_length)})"
    if data_type in ("NUMBER", "NUMERIC", "DECIMAL") and precision is not None:
        if scale is not None:
            return f"{data_type}({int(precision)},{int(scale)})"
        return f"{data_type}({int(precision)})"
    return data_type or "VARCHAR"


def _build_dameng_ddl_fallback(
    cursor: Any,
    object_name: str,
    obj_type: str,
    owner: Optional[str] = None,
) -> str:
    if obj_type == "VIEW":
        try:
            if owner:
                cursor.execute(
                    "SELECT TEXT FROM ALL_VIEWS WHERE OWNER = ? AND VIEW_NAME = ?",
                    (owner, object_name),
                )
            else:
                cursor.execute("SELECT TEXT FROM USER_VIEWS WHERE VIEW_NAME = ?", (object_name,))
            row = cursor.fetchone()
            if row and row[0]:
                qualified = f"{_quote_identifier(owner)}.{_quote_identifier(object_name)}" if owner else _quote_identifier(object_name)
                return f"CREATE VIEW {qualified} AS\n{str(row[0]).strip()};"
        except Exception as exc:
            logger.warning("[Dameng] 读取视图 %s 定义失败: %s", object_name, exc)
        return ""

    if owner:
        cursor.execute(
            """
            SELECT c.COLUMN_NAME, c.DATA_TYPE, c.DATA_LENGTH,
                   c.DATA_PRECISION, c.DATA_SCALE, c.NULLABLE, c.DATA_DEFAULT
            FROM ALL_TAB_COLUMNS c
            WHERE c.OWNER = ? AND c.TABLE_NAME = ?
            ORDER BY c.COLUMN_ID
            """,
            (owner, object_name),
        )
    else:
        cursor.execute(
            """
            SELECT c.COLUMN_NAME, c.DATA_TYPE, c.DATA_LENGTH,
                   c.DATA_PRECISION, c.DATA_SCALE, c.NULLABLE, c.DATA_DEFAULT
            FROM USER_TAB_COLUMNS c
            WHERE c.TABLE_NAME = ?
            ORDER BY c.COLUMN_ID
            """,
            (object_name,),
        )
    columns = cursor.fetchall() or []
    if not columns:
        return ""

    col_defs: List[str] = []
    for col in columns:
        col_name = _quote_identifier(col[0])
        col_type = _format_dameng_column_type(col)
        nullable = "" if str(col[5] or "").upper() == "N" else " NULL"
        default = ""
        if col[6] is not None and str(col[6]).strip():
            default = f" DEFAULT {str(col[6]).strip()}"
        col_defs.append(f"    {col_name} {col_type}{default}{nullable}")
    qualified_table = (
        f"{_quote_identifier(owner)}.{_quote_identifier(object_name)}"
        if owner else _quote_identifier(object_name)
    )
    ddl_parts = [f"CREATE TABLE {qualified_table} (\n" + ",\n".join(col_defs) + "\n);"]

    try:
        if owner:
            cursor.execute(
                "SELECT COMMENTS FROM ALL_TAB_COMMENTS WHERE OWNER = ? AND TABLE_NAME = ?",
                (owner, object_name),
            )
        else:
            cursor.execute(
                "SELECT COMMENTS FROM USER_TAB_COMMENTS WHERE TABLE_NAME = ?",
                (object_name,),
            )
        table_comment_row = cursor.fetchone()
        if table_comment_row and table_comment_row[0]:
            ddl_parts.append(
                f"COMMENT ON TABLE {qualified_table} IS "
                f"{_sql_literal(table_comment_row[0])};"
            )
    except Exception:
        pass

    try:
        if owner:
            cursor.execute(
                """
                SELECT COLUMN_NAME, COMMENTS FROM ALL_COL_COMMENTS
                WHERE OWNER = ? AND TABLE_NAME = ?
                """,
                (owner, object_name),
            )
        else:
            cursor.execute(
                """
                SELECT COLUMN_NAME, COMMENTS FROM USER_COL_COMMENTS
                WHERE TABLE_NAME = ?
                """,
                (object_name,),
            )
        for comment_row in cursor.fetchall() or []:
            if comment_row and len(comment_row) > 1 and comment_row[1]:
                ddl_parts.append(
                    f"COMMENT ON COLUMN {qualified_table}."
                    f"{_quote_identifier(comment_row[0])} IS {_sql_literal(comment_row[1])};"
                )
    except Exception:
        pass
    return "\n\n".join(ddl_parts)


class DamengConnectionPool:
    """dmPython 同步驱动的轻量连接池，通过 asyncio.to_thread 暴露异步执行入口。"""

    def __init__(
        self,
        config: Dict[str, Any],
        max_size: int = 20,
        acquire_timeout: float = 30.0,
    ):
        self._config = dict(config)
        self._max_size = max(1, int(max_size))
        self._acquire_timeout = max(0.01, float(acquire_timeout))
        self._idle: List[Any] = []
        self._lock = threading.Lock()
        self._condition = threading.Condition(self._lock)
        self._in_use = 0
        self._closed = False

    def _new_connection(self):
        return open_dameng_connection(self._config)

    def _acquire_connection_sync(self, *, skip_idle: bool = False) -> Tuple[Any, bool]:
        deadline = time.monotonic() + self._acquire_timeout
        with self._condition:
            while not self._closed and self._in_use >= self._max_size:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise TimeoutError(
                        f"达梦连接池等待空闲连接超时（{self._acquire_timeout:g} 秒）"
                    )
                self._condition.wait(remaining)
            if self._closed:
                raise RuntimeError("达梦连接池已关闭")
            self._in_use += 1
            if not skip_idle and self._idle:
                return self._idle.pop(), True
        try:
            return self._new_connection(), False
        except Exception:
            with self._condition:
                self._in_use -= 1
                self._condition.notify()
            raise

    def _acquire_sync(self):
        return self._acquire_connection_sync()[0]

    def _release_sync(self, conn: Any, *, discard: bool = False) -> None:
        if conn is None:
            return
        close_after = False
        with self._condition:
            if not discard and not self._closed and len(self._idle) < self._max_size:
                self._idle.append(conn)
            else:
                close_after = True
            self._in_use -= 1
            self._condition.notify()
        if close_after:
            _safe_close_connection(conn)

    @staticmethod
    def _is_connection_error(exc: Exception) -> bool:
        """识别可丢弃连接后重试一次的断连类错误，不重试 SQL/参数错误。"""
        if isinstance(exc, ConnectionError):
            return True
        sqlstate = str(getattr(exc, "sqlstate", "") or "")
        if sqlstate.startswith("08"):
            return True
        text = str(exc).lower()
        return any(
            token in text
            for token in (
                "connection reset",
                "connection closed",
                "connection is closed",
                "connection lost",
                "lost connection",
                "connection timed out",
                "connection timeout",
                "connection refused",
                "connection aborted",
                "broken pipe",
                "socket closed",
                "socket is closed",
                "socket reset",
                "network is unreachable",
                "network is down",
                "network error",
                "server closed the connection",
                "communication link failure",
                "通信异常",
                "通信错误",
                "通信失败",
                "通信中断",
                "网络通信错误",
                "网络错误",
                "网络异常",
                "网络不可达",
                "连接已断开",
                "连接断开",
                "连接已关闭",
                "连接关闭",
                "连接超时",
                "连接重置",
                "连接被重置",
                "连接失效",
                "连接失败",
                "会话已关闭",
                "会话断开",
                "对端关闭",
            )
        )

    def _drop_idle_connections(self) -> None:
        """丢弃已证明失效的空闲连接，避免后续请求继续拿到同一批僵尸连接。"""
        with self._condition:
            conns, self._idle = self._idle, []
        for conn in conns:
            _safe_close_connection(conn)

    def _run_sync(self, fn):
        retried = False
        while True:
            conn, from_idle = self._acquire_connection_sync(skip_idle=retried)
            try:
                result = fn(conn)
            except Exception as exc:
                connection_lost = self._is_connection_error(exc)
                # 断连类错误才丢弃连接；普通 SQL 错误不误伤健康连接。
                self._release_sync(conn, discard=connection_lost)
                if retried or not from_idle or not connection_lost:
                    raise
                retried = True
                logger.warning("[Dameng] 连接疑似失效，丢弃后重试一次: %s", exc)
                self._drop_idle_connections()
                continue
            self._release_sync(conn)
            return result

    async def run(self, fn):
        """在线程里执行 fn(conn)，自动获取并归还连接。"""
        return await asyncio.to_thread(self._run_sync, fn)

    def close(self) -> None:
        with self._condition:
            self._closed = True
            conns, self._idle = self._idle, []
            self._condition.notify_all()
        for conn in conns:
            _safe_close_connection(conn)

    async def wait_closed(self) -> None:
        return None


class DamengAdapter(DataSourceAdapter):
    """达梦数据库适配器：基于 dmPython 连接池的只读查询、结构探测与安全限制。"""

    db_type = "dameng"

    def __init__(self, source_id: int):
        self.source_id = source_id

    async def execute(self, query: LogicalQuery) -> ResultSet:
        raise NotImplementedError("本地适配器在智能体平台中仅供执行只读物理 SQL，暂不支持逻辑查询 execute 方法。")

    async def execute_summary(self, query: LogicalQuery, agg_fields: List[str] = None) -> Dict[str, Any]:
        raise NotImplementedError("本地适配器在智能体平台中仅供执行只读物理 SQL，暂不支持逻辑查询 execute_summary 方法。")

    async def _run_query_internal(
        self,
        sql: str,
        params: Optional[Any] = None,
        fetch_all: bool = True,
    ) -> Tuple[List[Any], Any]:
        from app.services.pool_manager import DataSourcePoolManager

        pool = await DataSourcePoolManager.get_pool(self.source_id)
        params = _normalize_qmark_params(params)

        def op(conn):
            cursor = conn.cursor()
            try:
                if params is not None:
                    cursor.execute(sql, params)
                else:
                    cursor.execute(sql)
                rows = cursor.fetchall() if fetch_all else []
                materialized = [[materialize_db_value(v) for v in row] for row in (rows or [])]
                desc = [list(d) for d in cursor.description] if cursor.description else None
                return materialized, desc
            finally:
                _close_cursor(cursor)

        return await pool.run(op)

    async def _get_current_schema(self) -> Optional[str]:
        try:
            rows, _ = await self._run_query_internal(
                "SELECT SYS_CONTEXT('USERENV', 'CURRENT_SCHEMA') FROM DUAL"
            )
            if rows and rows[0] and rows[0][0]:
                return str(rows[0][0]).strip()
        except Exception:
            logger.warning("[Dameng] 获取当前模式失败，将回退到 USER_* 视图", exc_info=True)
        return None

    async def get_tables(self) -> List[Dict[str, str]]:
        """获取当前模式下的表和视图名称（含中文备注）。"""
        schema = await self._get_current_schema()
        if schema:
            sql = """
                SELECT TABLE_NAME, COMMENTS, TABLE_TYPE
                FROM ALL_TAB_COMMENTS
                WHERE OWNER = ? AND TABLE_TYPE IN ('TABLE', 'VIEW')
                ORDER BY TABLE_TYPE, TABLE_NAME
            """
            rows, _ = await self._run_query_internal(sql, (schema,))
        else:
            sql = """
                SELECT TABLE_NAME, COMMENTS, TABLE_TYPE
                FROM USER_TAB_COMMENTS
                WHERE TABLE_TYPE IN ('TABLE', 'VIEW')
                ORDER BY TABLE_TYPE, TABLE_NAME
            """
            rows, _ = await self._run_query_internal(sql)
        return [
            {"name": row[0], "comment": row[1] or "", "type": str(row[2] or "TABLE").upper()}
            for row in rows
        ]

    async def get_columns(
        self,
        table_name: Optional[str] = None,
        custom_sql: Optional[str] = None,
        params: Optional[Dict[str, Any]] = None,
    ) -> List[Dict[str, str]]:
        """获取表或自定义查询 SQL 的字段列定义。"""
        if custom_sql:
            raw_sql = custom_sql.strip().rstrip(";")
            try:
                sql = render_sql_template(raw_sql, params, self._validate_sql_safety)
            except SQLSafetyError as e:
                raise ValueError(str(e))
            except Exception:
                sql = raw_sql
            sql = strip_trailing_comment_and_terminator(sql)
            # 换行包裹：即使 tokenizer 失败的降级路径残留了行注释，也不会吞掉右括号。
            final_sql = f"SELECT * FROM (\n{sql}\n) t WHERE ROWNUM <= 0"
            try:
                self._validate_sql_safety(final_sql)
            except SQLSafetyError as e:
                raise ValueError(str(e))
            _, description = await self._run_query_internal(final_sql)
            return [{"name": desc[0], "type": str(desc[1]), "comment": ""} for desc in (description or [])]

        schema = await self._get_current_schema()
        if schema:
            sql = """
                SELECT c.COLUMN_NAME, c.DATA_TYPE, cm.COMMENTS
                FROM ALL_TAB_COLUMNS c
                LEFT JOIN ALL_COL_COMMENTS cm
                    ON cm.OWNER = c.OWNER
                    AND cm.TABLE_NAME = c.TABLE_NAME
                    AND cm.COLUMN_NAME = c.COLUMN_NAME
                WHERE c.OWNER = ? AND c.TABLE_NAME = ?
                ORDER BY c.COLUMN_ID
            """
        else:
            sql = """
                SELECT c.COLUMN_NAME, c.DATA_TYPE, cm.COMMENTS
                FROM USER_TAB_COLUMNS c
                LEFT JOIN USER_COL_COMMENTS cm
                    ON cm.TABLE_NAME = c.TABLE_NAME AND cm.COLUMN_NAME = c.COLUMN_NAME
                WHERE c.TABLE_NAME = ?
                ORDER BY c.COLUMN_ID
            """

        rows: List[List[Any]] = []
        for candidate in get_dameng_object_name_candidates(table_name):
            params = (schema, candidate) if schema else (candidate,)
            rows, _ = await self._run_query_internal(sql, params)
            if rows:
                break
        return [{"name": row[0], "type": row[1] or "String", "comment": row[2] or ""} for row in rows]

    async def execute_sql(self, sql: str, params: Optional[Any] = None) -> Dict[str, Any]:
        """执行物理只读 SQL 并返回统一结果格式。

        dmPython 使用 qmark 位置参数：params 只接受有序序列（tuple/list），
        不接受 mapping 或 Oracle 风格的 ``:name`` 命名绑定。
        """
        try:
            self._validate_sql_safety(sql)
        except SQLSafetyError as e:
            raise ValueError(str(e))

        rows, description = await self._run_query_internal(sql, params or None)
        columns = [{"name": desc[0], "type": str(desc[1])} for desc in description] if description else []
        return {"columns": columns, "items": standardize_items([list(row) for row in rows])}

    async def preview(
        self,
        sql: str,
        limit: int = 100,
        params: Dict[str, Any] = None,
        offset: int = 0,
        include_total: bool = False,
    ) -> Dict[str, Any]:
        """Preview 接口：强制行数上限、只读拦截，ROWNUM 写法兼容达梦/Oracle。"""
        params = params or {}
        limit = min(max(int(limit or 100), 1), 1000)

        try:
            self._validate_sql_safety(sql)
        except SQLSafetyError as e:
            raise ValueError(str(e))

        try:
            rendered_sql = render_sql_template(sql, params, self._validate_sql_safety)
        except SQLSafetyError as e:
            raise ValueError(str(e))
        except Exception as e:
            raise ValueError(f"Jinja2 模板渲染失败: {e}")

        # 不解析/改写用户 SQL 里的具体 ROWNUM/FETCH 文本：始终在最外层再套一层
        # ROWNUM。这样字符串、注释或子查询中的“ROWNUM <= N”不会被误当成上限。
        final_sql = apply_dialect_row_limit(
            rendered_sql,
            dialect="oracle",
            limit=limit,
            max_limit=limit,
        )

        start_time = time.perf_counter()
        # params 仅用于 Jinja 模板渲染；渲染后的 SQL 已经不含绑定占位符。
        rows, description = await self._run_query_internal(final_sql)
        columns = [{"name": desc[0], "type": str(desc[1])} for desc in description] if description else []

        return {
            "columns": columns,
            "rows": standardize_items([list(row) for row in rows]),
            "execution_time_ms": (time.perf_counter() - start_time) * 1000,
            "scanned_rows": 0,
            "offset": offset,
            "limit": limit,
        }
