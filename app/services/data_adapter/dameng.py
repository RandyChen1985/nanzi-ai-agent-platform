"""达梦数据库（DM）适配器与连接池。

达梦数据库兼容 Oracle 的大部分语法与系统视图，因此这里复用 Oracle 的
ROWNUM 分页、USER_* 元数据视图与 DBMS_METADATA 取 DDL 的写法。
达梦官方 Python 驱动 dmPython 是同步驱动，这里通过线程池包装为异步接口，
不阻塞事件循环；未安装驱动时给出明确提示，而不是导入期直接崩溃。
"""

from typing import Any, Dict, List, Optional, Tuple
import asyncio
import inspect
import logging
import re
import threading
import time

from .base import DataSourceAdapter, SQLSafetyError, materialize_db_value, standardize_items
from .models import LogicalQuery, ResultSet
from .sql_template import render_sql_template

logger = logging.getLogger(__name__)

DAMENG_TYPE_ALIASES = ("dameng", "dm", "dm8")


def normalize_dameng_type(db_type: str) -> bool:
    return str(db_type or "").strip().lower() in DAMENG_TYPE_ALIASES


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
    # dmPython 连接对象支持 autoCommit 属性；只读查询也应避免留下未结束事务。
    try:
        conn.autoCommit = True
    except Exception:
        pass
    _apply_schema(conn, config.get("database") or config.get("database_name"))
    return conn


def _safe_close_connection(conn: Any) -> None:
    try:
        conn.close()
    except Exception:
        pass


def _cursor_rows(cursor: Any) -> Tuple[List[List[Any]], Any]:
    rows = cursor.fetchall() or []
    materialized = [[materialize_db_value(v) for v in row] for row in rows]
    return materialized, cursor.description


def fetch_dameng_table_ddl(
    conn: Any,
    table_name: str,
    table_type: str = "table",
    schema: Optional[str] = None,
) -> str:
    """抓取指定模式内单张表/视图 DDL。优先 DBMS_METADATA，失败时按 ALL_* 视图拼装。"""
    upper_name = str(table_name).upper()
    owner = str(schema).strip() if schema else get_dameng_current_schema(conn)
    obj_type = "VIEW" if str(table_type).lower() == "view" else "TABLE"
    cursor = conn.cursor()
    try:
        try:
            if owner:
                cursor.execute(
                    "SELECT TABLE_TYPE FROM ALL_TAB_COMMENTS WHERE OWNER = ? AND TABLE_NAME = ?",
                    (owner, upper_name),
                )
            else:
                cursor.execute(
                    "SELECT TABLE_TYPE FROM USER_TAB_COMMENTS WHERE TABLE_NAME = ?",
                    (upper_name,),
                )
            type_row = cursor.fetchone()
            if type_row and type_row[0]:
                detected = str(type_row[0]).upper()
                if detected in ("TABLE", "VIEW"):
                    obj_type = detected
        except Exception:
            pass

        try:
            if owner:
                cursor.execute(
                    "SELECT DBMS_METADATA.GET_DDL(?, ?, ?) FROM DUAL",
                    (obj_type, upper_name, owner),
                )
            else:
                cursor.execute(
                    "SELECT DBMS_METADATA.GET_DDL(?, ?) FROM DUAL",
                    (obj_type, upper_name),
                )
            row = cursor.fetchone()
            if row and row[0]:
                return str(row[0]).strip()
        except Exception as metadata_err:
            logger.warning(
                "[Dameng] DBMS_METADATA.GET_DDL 获取 %s.%s 失败，回退手工拼装 DDL: %s",
                owner or "",
                upper_name,
                metadata_err,
            )

        return _build_dameng_ddl_fallback(cursor, upper_name, obj_type, owner)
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
    upper_name: str,
    obj_type: str,
    owner: Optional[str] = None,
) -> str:
    if obj_type == "VIEW":
        try:
            if owner:
                cursor.execute(
                    "SELECT TEXT FROM ALL_VIEWS WHERE OWNER = ? AND VIEW_NAME = ?",
                    (owner, upper_name),
                )
            else:
                cursor.execute("SELECT TEXT FROM USER_VIEWS WHERE VIEW_NAME = ?", (upper_name,))
            row = cursor.fetchone()
            if row and row[0]:
                qualified = f"{_quote_identifier(owner)}.{_quote_identifier(upper_name)}" if owner else _quote_identifier(upper_name)
                return f"CREATE VIEW {qualified} AS\n{str(row[0]).strip()};"
        except Exception as exc:
            logger.warning("[Dameng] 读取视图 %s 定义失败: %s", upper_name, exc)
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
            (owner, upper_name),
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
            (upper_name,),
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
        f"{_quote_identifier(owner)}.{_quote_identifier(upper_name)}"
        if owner else _quote_identifier(upper_name)
    )
    ddl_parts = [f"CREATE TABLE {qualified_table} (\n" + ",\n".join(col_defs) + "\n);"]

    try:
        if owner:
            cursor.execute(
                "SELECT COMMENTS FROM ALL_TAB_COMMENTS WHERE OWNER = ? AND TABLE_NAME = ?",
                (owner, upper_name),
            )
        else:
            cursor.execute(
                "SELECT COMMENTS FROM USER_TAB_COMMENTS WHERE TABLE_NAME = ?",
                (upper_name,),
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
                (owner, upper_name),
            )
        else:
            cursor.execute(
                """
                SELECT COLUMN_NAME, COMMENTS FROM USER_COL_COMMENTS
                WHERE TABLE_NAME = ?
                """,
                (upper_name,),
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

    def __init__(self, config: Dict[str, Any], max_size: int = 20):
        self._config = dict(config)
        self._max_size = max(1, int(max_size))
        self._idle: List[Any] = []
        self._lock = threading.Lock()
        self._closed = False

    def _new_connection(self):
        return open_dameng_connection(self._config)

    def _acquire_sync(self):
        with self._lock:
            if self._closed:
                raise RuntimeError("达梦连接池已关闭")
            if self._idle:
                return self._idle.pop()
        return self._new_connection()

    def _release_sync(self, conn: Any) -> None:
        if conn is None:
            return
        with self._lock:
            if not self._closed and len(self._idle) < self._max_size:
                self._idle.append(conn)
                return
        _safe_close_connection(conn)

    def _run_sync(self, fn):
        conn = self._acquire_sync()
        try:
            result = fn(conn)
        except Exception:
            # 连接可能已损坏，直接关闭而不是还回空闲池
            _safe_close_connection(conn)
            raise
        self._release_sync(conn)
        return result

    async def run(self, fn):
        """在线程里执行 fn(conn)，自动获取并归还连接。"""
        return await asyncio.to_thread(self._run_sync, fn)

    def close(self) -> None:
        with self._lock:
            self._closed = True
            conns, self._idle = self._idle, []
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

        def op(conn):
            cursor = conn.cursor()
            try:
                if params:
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
            final_sql = f'SELECT * FROM ({sql}) t WHERE ROWNUM <= 0'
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
            rows, _ = await self._run_query_internal(
                sql, (schema, str(table_name or "").upper())
            )
        else:
            sql = """
                SELECT c.COLUMN_NAME, c.DATA_TYPE, cm.COMMENTS
                FROM USER_TAB_COLUMNS c
                LEFT JOIN USER_COL_COMMENTS cm
                    ON cm.TABLE_NAME = c.TABLE_NAME AND cm.COLUMN_NAME = c.COLUMN_NAME
                WHERE c.TABLE_NAME = ?
                ORDER BY c.COLUMN_ID
            """
            rows, _ = await self._run_query_internal(sql, (str(table_name or "").upper(),))
        return [{"name": row[0], "type": row[1] or "String", "comment": row[2] or ""} for row in rows]

    async def execute_sql(self, sql: str, params: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """执行物理只读 SQL 并返回统一结果格式。"""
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

        clean_sql = rendered_sql.strip().rstrip(";")
        sql_upper = clean_sql.upper()
        rownum_match = re.search(r"\bROWNUM\s*(<=|<)\s*(\d+)", sql_upper)
        fetch_match = re.search(r"\bFETCH\s+FIRST\s+(\d+)\s+ROWS", sql_upper)
        if rownum_match:
            limit_val = int(rownum_match.group(2))
            final_sql = (
                clean_sql[:rownum_match.start(2)] + str(min(limit_val, limit)) + clean_sql[rownum_match.end(2):]
            )
        elif fetch_match:
            limit_val = int(fetch_match.group(1))
            final_sql = (
                clean_sql[:fetch_match.start(1)] + str(min(limit_val, limit)) + clean_sql[fetch_match.end(1):]
            )
        else:
            final_sql = f"SELECT * FROM ({clean_sql}) WHERE ROWNUM <= {limit}"

        start_time = time.perf_counter()
        execute_params = params if ":" in final_sql else None
        rows, description = await self._run_query_internal(final_sql, execute_params)
        columns = [{"name": desc[0], "type": str(desc[1])} for desc in description] if description else []

        return {
            "columns": columns,
            "rows": standardize_items([list(row) for row in rows]),
            "execution_time_ms": (time.perf_counter() - start_time) * 1000,
            "scanned_rows": 0,
            "offset": offset,
            "limit": limit,
        }
