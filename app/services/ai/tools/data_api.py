import logging
import httpx
import json
from typing import Any, Optional
from app.services.ai.tools.tool_compat import tool
from app.core.config import settings
import re
import asyncio

logger = logging.getLogger(__name__)

MAX_LOCAL_SQL_ROWS = 1000
MAX_LOCAL_RESULT_BYTES = 2 * 1024 * 1024
# 明细导出专用行数上限：远大于 AI 分析抽样上限，但仍设硬顶防全表爆炸。
MAX_EXPORT_SQL_ROWS = 100000

import sqlglot
from sqlglot.errors import ParseError
from sqlglot import exp

def validate_sql(sql: str, dialect: str = "clickhouse") -> Optional[str]:
    """
    Validates the input SQL string for safety and policy compliance.
    Uses sqlglot for robust syntax checking.
    Allows read-only statements: SELECT, WITH...SELECT, EXPLAIN, SHOW, DESCRIBE/DESC.
    """
    # Normalize
    sql_clean = sql.strip()
    if not sql_clean:
        return "Empty SQL query."

    # MySQL 会执行 /*!50000 ... */ 里的 SQL，而 sqlglot/静态门禁把它当注释。
    # 在执行前直接拒绝，避免“看起来是 SELECT 1、实际读任意表”的注入。
    if "/*!" in sql_clean:
        return "MySQL version comments (/*! ... */) are not allowed."

    # Strip leading SQL comments (/* ... */ block and -- line) before keyword check
    sql_for_check = re.sub(
        r'^(\s*/\*.*?\*/|\s*--[^\n]*\n)*\s*', '', sql_clean, flags=re.DOTALL
    )
    if not re.match(r"^(SELECT|WITH|EXPLAIN|SHOW|DESC(?:RIBE)?)\b", sql_for_check, re.IGNORECASE):
        return "Only read-only queries (SELECT, EXPLAIN, SHOW, DESCRIBE) are allowed."

    try:
        from app.services.sql_query_execution_service import to_sqlglot_dialect

        # Syntax & Structure Validation via SQLGlot
        parsed = sqlglot.parse(sql_clean, read=to_sqlglot_dialect(dialect))

        # Ensure it's not multiple statements
        if len(parsed) > 1:
            return "Multi-statement queries are prohibited."

        expression = parsed[0]

        # Block known write/DDL operation types (blacklist approach)
        _WRITE_TYPE_NAMES = ("Insert", "Update", "Delete", "Drop", "Create", "AlterTable", "Merge")
        _WRITE_TYPES = tuple(getattr(exp, n) for n in _WRITE_TYPE_NAMES if hasattr(exp, n))
        if isinstance(expression, _WRITE_TYPES):
            return "Write/DDL operations are not allowed."

        # 只读语义：行锁会持有写锁并可能长期阻塞业务库。
        lock_type = getattr(exp, "Lock", None)
        if isinstance(lock_type, type) and expression.find(lock_type):
            return "Locking clauses (FOR UPDATE / LOCK IN SHARE MODE) are not allowed."

        # 资源型函数：SQL 只读不代表无副作用（SLEEP/BENCHMARK 可拖垮数据源）。
        _DANGEROUS_FUNCTIONS = {
            "sleep",
            "benchmark",
            "load_file",
            "get_lock",
            "release_lock",
        }
        for node in expression.find_all(exp.Anonymous):
            fn_name = str(getattr(node, "name", "") or "").strip().lower()
            if fn_name in _DANGEROUS_FUNCTIONS:
                return f"Dangerous function is not allowed: {fn_name}"

        # Deep check for dangerous commands in AST
        # Allow safe read-only commands; block system commands like OPTIMIZE, KILL, etc.
        _SAFE_COMMANDS = {"EXPLAIN", "SHOW", "DESCRIBE", "DESC"}
        for node in expression.find_all(exp.Command):
            cmd_name = str(getattr(node, "this", "")).strip().upper()
            if cmd_name not in _SAFE_COMMANDS:
                return f"System command or dangerous keyword detected: {node}"

    except ParseError as e:
        # sqlglot ParseError might have different structures depending on version
        msg = str(e)
        if e.errors:
            error = e.errors[0]
            if isinstance(error, dict):
                msg = error.get("message") or error.get("description") or str(e)
        return f"{dialect.capitalize()} SQL Syntax Error: {msg}"
    except Exception as e:
        return f"SQL Validation Failed: {str(e)}"

    return None


def _clamp_select_row_limit(sql: str, *, dialect: str, max_rows: int) -> str:
    """在 AST 上给 SELECT 设置/收紧行数上限。

    远程模式此前只在导出时加 LIMIT，AI 分析可拉全表；用 AST 而不是正则，
    避免注释或子查询里的 LIMIT 顶掉外层上限。
    """
    from app.services.ai.sql_dialect_limit import strip_trailing_comment_and_terminator
    from app.services.sql_query_execution_service import to_sqlglot_dialect

    read_dialect = to_sqlglot_dialect(dialect)
    # 末尾为 `; -- 注释` 时 sqlglot 会解析成 Block（多语句容器），此前会落到
    # 「不是 SELECT 就原样返回」的分支 —— 等于一条行数上限都没加。先剥掉再解析。
    expression = sqlglot.parse_one(
        strip_trailing_comment_and_terminator(sql), read=read_dialect
    )
    set_operation = getattr(exp, "SetOperation", None)
    limited_types = (exp.Select,) + ((set_operation,) if isinstance(set_operation, type) else ())
    block_type = getattr(exp, "Block", None)
    if isinstance(block_type, type) and isinstance(expression, block_type):
        statements = [stmt for stmt in expression.expressions if isinstance(stmt, limited_types)]
        if len(statements) != 1:
            return sql
        expression = statements[0]
    if not isinstance(expression, limited_types):
        return sql
    limit_node = expression.args.get("limit")
    if limit_node is not None:
        try:
            raw_limit = getattr(limit_node, "expression", None)
            current = int(str(getattr(raw_limit, "name", raw_limit)))
            if current <= max_rows:
                return sql
        except (TypeError, ValueError):
            pass
    return expression.limit(max_rows).sql(dialect=read_dialect)


def _result_rows(payload: Any) -> list[Any]:
    """从本地适配器或远程 API 的常见响应结构中取出返回行。"""
    if isinstance(payload, list):
        return payload
    if not isinstance(payload, dict):
        return []
    for key in ("items", "rows", "records", "list", "result"):
        value = payload.get(key)
        if isinstance(value, list):
            return value
        if isinstance(value, dict):
            nested_rows = _result_rows(value)
            if nested_rows:
                return nested_rows
    data = payload.get("data")
    if isinstance(data, (dict, list)):
        return _result_rows(data)
    return []


def _count_from_payload(payload: Any) -> Optional[int]:
    """兼容 COUNT 查询返回的标量、单行单列和常见包装结构。"""
    if isinstance(payload, bool):
        return None
    if isinstance(payload, int):
        return payload
    if isinstance(payload, float) and payload.is_integer():
        return int(payload)
    if isinstance(payload, dict):
        for key in ("_total_count", "total_count", "count", "COUNT(*)", "count(*)"):
            if key in payload:
                return _count_from_payload(payload[key])
        for key in ("data", "result", "rows", "items", "records", "list"):
            if key in payload:
                count = _count_from_payload(payload[key])
                if count is not None:
                    return count
        return None
    if isinstance(payload, (list, tuple)) and payload:
        first = payload[0]
        if isinstance(first, dict):
            for value in first.values():
                count = _count_from_payload(value)
                if count is not None:
                    return count
            return None
        if isinstance(first, (list, tuple)) and first:
            return _count_from_payload(first[0])
        return _count_from_payload(first)
    return None


def _count_error_category(error: Exception) -> str:
    if isinstance(error, asyncio.TimeoutError):
        return "timeout"
    if isinstance(error, (ParseError, ValueError)):
        return "invalid_count_sql"
    return "execution_error"


def _attach_count_metadata(
    detail_payload: Any,
    *,
    total_count: Optional[int],
    count_status: str,
    count_error: Optional[str] = None,
) -> dict[str, Any]:
    if isinstance(detail_payload, dict):
        payload = dict(detail_payload)
    else:
        payload = {"rows": detail_payload if isinstance(detail_payload, list) else []}

    returned_count = len(_result_rows(payload))
    payload.update(
        {
            "total_count": total_count,
            "returned_count": returned_count,
            "truncated": returned_count < total_count if total_count is not None else None,
            "count_status": count_status,
        }
    )
    if count_error:
        payload["count_error"] = count_error
    return payload


async def call_external_sql_api(
    sql: str,
    data_source: Optional[str] = None,
    cache_scope: Optional[str] = None,
    include_total: bool = False,
    for_export: bool = False,
) -> str:
    """
    执行物理 SQL 查询的统一入口：支持本地 Adapter 直连与远程 API 调用的双层分流控制。

    cache_scope: 结果缓存的隔离作用域（通常为执行用户 id）。**缺失时不读也不写缓存**：
        早期缺省会退化成共享的 "anon" 桶，不同用户在行级权限场景下会复用到彼此的
        查询结果。需要复用的调用方必须显式传入作用域。
    include_total: 是否额外执行不带 LIMIT 的 COUNT 查询并返回精确总数。
        ChatBI 主链路开启；沙箱预检和其他只需要样例行的调用保持关闭。
    for_export: 是否为「完整明细导出」通道（AI 分析口径为 False）。
        开启后行数上限放宽到 MAX_EXPORT_SQL_ROWS（10 万行），并跳过 2MB 返回体
        硬限制（导出大明细可能超过该值）；缓存变体与本链路隔离（export_full），
        仍遵循 cache_scope 的存在性约束。仅由直链导出端点（chatbi_export）调用，
        AI 工具链路保持 False。
    """
    # Dynamic Config
    from app.services.config_service import ConfigService
    from app.core.redis import get_redis
    import hashlib
    import os

    # Use provided data_source or fetch from config, fallback to 'default_clickhouse'
    if not data_source:
        data_source = await ConfigService.get("external_sql_data_source", default="default_clickhouse")

    # 远程调用和本地适配器都统一接收 PostgreSQL 兼容 SQL，覆盖绕过 execute_sql_query_core 的历史调用方。
    from app.services.sql_query_execution_service import (
        dialect_from_data_source,
        to_sqlglot_dialect,
    )

    if dialect_from_data_source(data_source) == "postgres":
        from app.services.data_adapter.postgresql import normalize_postgresql_sql

        original_sql = sql
        sql = normalize_postgresql_sql(sql)
        if sql != original_sql:
            logger.info("[Agent SQL] 已在统一执行入口转换 PostgreSQL 指标 SQL 方言")

    # 1. 分流执行判定
    # 优先检测系统环境变量 SQL_EXECUTION_MODE (强制控制)
    env_mode = os.environ.get("SQL_EXECUTION_MODE", "").strip().lower()
    if env_mode in ("local", "remote"):
        execution_mode = env_mode
    else:
        # 环境变量未指定时，读取数据库动态配置 sql_execution_mode
        try:
            execution_mode = await ConfigService.get("sql_execution_mode", default="remote")
            execution_mode = execution_mode.strip().lower()
        except Exception:
            execution_mode = "remote"

        if execution_mode not in ("local", "remote"):
            execution_mode = "remote"

    timeout_str = await ConfigService.get("data_api_timeout_seconds")
    timeout = float(timeout_str) if timeout_str else 60.0

    # 2. Check Cache (TTL 60s)
    # Cache Key 必须包含执行模式（避免 local/remote 切换复用）与用户作用域（避免跨用户复用行级结果）。
    # 作用域缺失时**不读也不写缓存**：早期退化成共享的 "anon" 桶，会让身份缺失的调用互相
    # 命中结果（行级权限不同的两个调用拿到同一份数据）。宁可多打一次库，也不写这个桶。
    scope_raw = str(cache_scope).strip() if cache_scope is not None else ""
    cache_enabled = bool(scope_raw)
    scope = scope_raw or "anon"
    cache_variant = "with_total" if include_total else "rows_only"
    if for_export:
        cache_variant = "export_full"
    cache_digest = hashlib.md5(
        (cache_variant + "|" + scope + "|" + sql + "|" + (data_source or "")).encode()
    ).hexdigest()
    cache_key = f"sql_result:v2:{execution_mode}:{cache_variant}:{scope}:{cache_digest}"
    redis_client = await get_redis()

    if cache_enabled and redis_client:
        cached_res = await redis_client.get(cache_key)
        if cached_res:
            logger.info(f"[Agent Debug] Cache HIT for SQL: {cache_key}")
            return cached_res

    # 3. 本地直连模式分支
    if execution_mode == "local":
        logger.info(f"[Agent Local] 开始本地直连执行 SQL (数据源: {data_source})")
        try:
            from app.services.data_adapter.factory import get_adapter
            adapter = await get_adapter(data_source)
        except ValueError as e:
            return f"[TOOL_ERROR] 本地执行错误：未找到对应的数据源配置: '{data_source}'。请检查数据源管理命名或配置是否一致。\n\n[Executed SQL]:\n{sql}"
        except Exception as e:
            return f"[TOOL_ERROR] 本地执行错误：初始化适配器失败: {str(e)}\n\n[Executed SQL]:\n{sql}"

        # SQL 安全校验拦截
        try:
            adapter._validate_sql_safety(sql)
        except Exception as e:
            return f"[TOOL_ERROR] 安全策略违规：{str(e)}\n\n[Executed SQL]:\n{sql}"

        # 强制行数限制：AI 分析口径 1000 行；完整导出口径放宽到 10 万行。
        # 根据数据库类型转换方言。
        from app.services.ai.sql_dialect_limit import (
            apply_dialect_row_limit,
            strip_trailing_comment_and_terminator,
        )
        from app.services.data_adapter.oracle import OracleAdapter
        from app.services.data_adapter.dameng import DamengAdapter
        from app.services.data_adapter.sqlserver import SQLServerAdapter

        row_limit = MAX_EXPORT_SQL_ROWS if for_export else MAX_LOCAL_SQL_ROWS
        adapter_db_type = getattr(adapter, "db_type", None)
        local_dialect = dialect_from_data_source(
            adapter_db_type
            if isinstance(adapter_db_type, str) and adapter_db_type.strip()
            else data_source
        )

        if isinstance(adapter, (OracleAdapter, DamengAdapter)):
            # 统一交给 apply_dialect_row_limit：它一律在外层套 ROWNUM，内层子查询里
            # 的 ROWNUM/FETCH 不会再被当成外层上限，从而整条跳过封顶（那会退化成
            # 全表拉取）；末尾 `--` 注释也会先剥掉，避免包装的 `)` 被注释吞掉。
            sql_limited = apply_dialect_row_limit(
                sql,
                dialect="oracle",
                limit=row_limit,
                max_limit=row_limit,
            )
        elif isinstance(adapter, SQLServerAdapter):
            sql_limited = apply_dialect_row_limit(
                sql,
                dialect="tsql",
                limit=row_limit,
                max_limit=row_limit,
            )
        else:
            # MySQL / ClickHouse 使用 LIMIT。
            # 统一交给 apply_dialect_row_limit：它只认 AST 最外层 LIMIT（注释/字符串/
            # 子查询里的 LIMIT 不再顶掉外层上限），并且会先剥掉末尾行注释、
            # 换行后再拼 LIMIT，避免被注释吞掉。
            clean_sql = strip_trailing_comment_and_terminator(sql)
            try:
                parsed_sql = sqlglot.parse_one(
                    clean_sql,
                    read=to_sqlglot_dialect(local_dialect),
                )
            except Exception:
                parsed_sql = None
            if isinstance(parsed_sql, exp.Select) or isinstance(
                parsed_sql, getattr(exp, "SetOperation", ())
            ):
                sql_limited = apply_dialect_row_limit(
                    clean_sql,
                    dialect=local_dialect,
                    limit=row_limit,
                    max_limit=row_limit,
                )
            else:
                # SHOW / DESCRIBE 等元数据语句没有行集可包，保持原样。
                sql_limited = clean_sql

        count_sql: Optional[str] = None
        count_status = "not_requested"
        count_error: Optional[str] = None
        total_count: Optional[int] = None
        if include_total:
            try:
                from app.services.sql_query_execution_service import (
                    build_unbounded_count_sql,
                    dialect_from_data_source,
                )

                count_sql = build_unbounded_count_sql(
                    sql,
                    local_dialect,
                )
            except Exception as error:
                count_status = "unknown"
                count_error = _count_error_category(error)

        # 物理执行与超时保护
        try:
            if include_total and count_sql:
                try:
                    count_data = await asyncio.wait_for(adapter.execute_sql(count_sql), timeout=timeout)
                    total_count = _count_from_payload(count_data)
                    if total_count is None or total_count < 0:
                        count_status = "unknown"
                        count_error = "invalid_count_result"
                    else:
                        count_status = "exact"
                except Exception as error:
                    count_status = "unknown"
                    count_error = _count_error_category(error)

            res_data = await asyncio.wait_for(adapter.execute_sql(sql_limited), timeout=timeout)
            if include_total:
                res_data = _attach_count_metadata(
                    res_data,
                    total_count=total_count,
                    count_status=count_status,
                    count_error=count_error,
                )
            result_json = json.dumps(res_data, ensure_ascii=False)
            if not for_export and len(result_json.encode("utf-8")) > MAX_LOCAL_RESULT_BYTES:
                return f"[TOOL_ERROR] 本地执行结果超过最大返回体限制 ({MAX_LOCAL_RESULT_BYTES} bytes)，请缩小查询字段或过滤条件。\n\n[Executed SQL]:\n{sql}"

            # 设置缓存
            if cache_enabled and redis_client:
                await redis_client.set(cache_key, result_json, ex=60)

            return result_json
        except asyncio.TimeoutError:
            return f"[TOOL_ERROR] SQL 执行超时，最大允许时间: {timeout} 秒。\n\n[Executed SQL]:\n{sql}"
        except Exception as e:
            return f"[TOOL_ERROR] 本地执行 SQL 失败，错误信息: {str(e)}\n\n[Executed SQL]:\n{sql}"

    # 4. 远程 API 调用模式分支
    from app.core.http_client import GlobalHttpClient
    api_url = await ConfigService.get("external_sql_api_url")
    api_key = await ConfigService.get("external_sql_api_key")

    headers = {
        "Content-Type": "application/json",
        "X-API-Key": api_key,
    }
    payload = {"data_source": data_source, "sql": sql, "params": {}}

    logger.info(f"[Agent Remote] Calling External SQL API: {api_url} (Cached: False)")

    count_sql: Optional[str] = None
    count_status = "not_requested"
    count_error: Optional[str] = None
    total_count: Optional[int] = None
    if include_total:
        try:
            from app.services.sql_query_execution_service import (
                build_unbounded_count_sql,
                dialect_from_data_source,
            )

            count_sql = build_unbounded_count_sql(sql, dialect_from_data_source(data_source))
        except Exception as error:
            count_status = "unknown"
            count_error = _count_error_category(error)

    try:
        client = await GlobalHttpClient.get_client()

        if include_total and count_sql:
            count_payload = {**payload, "sql": count_sql}
            try:
                count_response = await client.post(
                    api_url,
                    headers=headers,
                    json=count_payload,
                    timeout=timeout,
                )
                if count_response.is_error:
                    raise RuntimeError(f"remote_http_{count_response.status_code}")
                count_response_data = count_response.json()
                if count_response_data.get("code") != 200:
                    raise RuntimeError("remote_api_error")
                total_count = _count_from_payload(count_response_data.get("data"))
                if total_count is None or total_count < 0:
                    count_status = "unknown"
                    count_error = "invalid_count_result"
                else:
                    count_status = "exact"
            except Exception as error:
                count_status = "unknown"
                count_error = _count_error_category(error)

        # 远程模式：导出用 10 万行上限；AI 分析也必须收紧到 1000 行，
        # 否则远程服务端不默认限制时会把全表读进平台内存/模型上下文。
        detail_sql = sql
        if for_export:
            try:
                detail_sql = _clamp_select_row_limit(
                    sql,
                    dialect=dialect_from_data_source(data_source),
                    max_rows=MAX_EXPORT_SQL_ROWS,
                )
            except Exception as limit_err:
                return (
                    "[TOOL_ERROR] 导出行数限制应用失败，已拒绝执行以避免全表导出: "
                    f"{limit_err}\n\n[Executed SQL]:\n{sql}"
                )
        else:
            try:
                detail_sql = _clamp_select_row_limit(
                    sql,
                    dialect=dialect_from_data_source(data_source),
                    max_rows=MAX_LOCAL_SQL_ROWS,
                )
            except Exception as limit_err:
                return (
                    "[TOOL_ERROR] 远程查询行数上限应用失败，已拒绝执行: "
                    f"{limit_err}\n\n[Executed SQL]:\n{sql}"
                )
        detail_payload = {**payload, "sql": detail_sql}
        response = await client.post(api_url, headers=headers, json=detail_payload, timeout=timeout)

        if response.is_error:
            error_detail = response.text
            try:
                error_json = response.json()
                error_detail = error_json.get("message") or error_detail
            except:
                pass
            return f"[TOOL_ERROR] External API Error ({response.status_code}): {error_detail}\n\n[Executed SQL]:\n{sql}"

        resp_data = response.json()
        if resp_data.get("code") != 200:
            return f"[TOOL_ERROR] Error from API: {resp_data.get('message')}\n\n[Executed SQL]:\n{sql}"

        result_data = resp_data.get("data")
        if include_total:
            result_data = _attach_count_metadata(
                result_data,
                total_count=total_count,
                count_status=count_status,
                count_error=count_error,
            )
        result_json = json.dumps(result_data, ensure_ascii=False)
        if not for_export and len(result_json.encode("utf-8")) > MAX_LOCAL_RESULT_BYTES:
            return (
                "[TOOL_ERROR] 远程执行结果超过最大返回体限制 "
                f"({MAX_LOCAL_RESULT_BYTES} bytes)，请缩小查询字段或过滤条件。"
                f"\n\n[Executed SQL]:\n{sql}"
            )

        if cache_enabled and redis_client:
            await redis_client.set(cache_key, result_json, ex=60)

        return result_json

    except httpx.HTTPStatusError as e:
        return f"[TOOL_ERROR] HTTP Error: {e.response.text}\n\n[Executed SQL]:\n{sql}"
    except Exception as e:
        return f"[TOOL_ERROR] Failed to execute SQL via External API: {str(e)}\n\n[Executed SQL]:\n{sql}"

async def call_ragflow_api(query: str, dataset_ids: list[str]) -> str:
    """
    Call RAGFlow Retrieval API to get knowledge chunks.
    API Docs: POST /api/v1/retrieval
    """
    from app.services.config_service import ConfigService
    base_url = await ConfigService.get("ragflow_api_url")
    api_key = await ConfigService.get("ragflow_api_key")

    if not base_url or not api_key:
        return "[System Config Error] RAGFlow API URL or API Key is missing."

    # Normalize URL (remove trailing slash)
    base_url = base_url.rstrip("/")
    endpoint = f"{base_url}/api/v1/retrieval"

    headers = {
        "Content-Type": "application/json",
        "Authorization": f"Bearer {api_key}"
    }

    payload = {
        "question": query,
        "dataset_ids": dataset_ids,
        "top_k": 5, # Default to top 5 chunks
        "vector_similarity_weight": 0.5
    }

    logger.info(f"[RAGFlow] Retrieving from {dataset_ids} for query: {query}")

    # [Debug Logging]
    masked_key = api_key[:4] + "***" if api_key and len(api_key) > 4 else "***"
    logger.info(f"[Agent Debug] RAGFlow Endpoint: {endpoint}")
    logger.info(f"[Agent Debug] RAGFlow Headers: Authorization=Bearer {masked_key}")
    logger.info(f"[Agent Debug] RAGFlow Payload: {json.dumps(payload, ensure_ascii=False)}")

    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            response = await client.post(endpoint, headers=headers, json=payload)

            if response.status_code != 200:
                 return f"[RAG Error] API returned {response.status_code}: {response.text}"

            res_json = response.json()
            if res_json.get("code") != 0: # RAGFlow usually uses 0 for success
                 return f"[RAG Error] Service message: {res_json.get('message')}"

            # Parse chunks (Defensive Handling)
            # Structure might be { "data": { "chunks": [...] } } OR { "data": [...] }
            data = res_json.get("data", {})
            chunks = []

            if isinstance(data, list):
                chunks = data
            elif isinstance(data, dict):
                chunks = data.get("chunks", [])

            if not chunks:
                return "No relevant knowledge found in knowledge base."

            formatted_chunks = []
            for i, chunk in enumerate(chunks, 1):
                content = chunk.get("content_with_weight") or chunk.get("content") or str(chunk)
                similarity = chunk.get('similarity', 0)
                # 在每个 Source 块前面加上相似度标识
                formatted_chunks.append(f"[置信度: {similarity:.2f}]\n{content}")

            return "\n\n".join(formatted_chunks)
    except Exception as e:
        logger.error(f"[RAGFlow] Exception: {e}")
        return f"[RAG Connection Error] {str(e)}"

def _normalize_metadata_dataset_ids(raw: Any) -> Optional[list[int]]:
    """绑定值 → 有效数据集 ID 列表；非法/名称项丢弃（与列表接口统计口径共用一份规则）。"""
    if raw is None:
        return None
    from app.services.ai.metadata_dataset_scope import normalize_bound_dataset_ids

    normalized = [int(value) for value in normalize_bound_dataset_ids(raw)]
    return normalized or None


@tool
async def get_dataset_schema(keywords: Optional[str] = None, metadata_dataset_ids: Optional[Any] = None) -> str:
    """
    Retrieves the table schema, columns, and metric definitions for available datasets.
    Call this to understand which data is available and how to query it.

    Args:
        keywords: Optional. A search term or topic (e.g., "sales", "user behavior") to find relevant data.
                 In Local Mode, this is used for local vector metadata search.
                 In RAGFlow Mode, this is used as the semantic search query.
        metadata_dataset_ids: Optional. Platform-injected dataset IDs from tool runtime config.
                 Use this only when the agent has configured get_dataset_schema to a fixed metadata dataset scope.
    """
    try:
        from app.core.orm import AsyncSessionLocal
        from app.core.context import get_current_agent_context
        from app.services.chatbi_dataset_schema_service import fetch_dataset_schema_core

        ctx = get_current_agent_context()
        user_id = ctx.user_id if ctx else None
        is_admin = ctx.is_admin if ctx else False
        api_key = ctx.api_key if ctx else None
        authorized_dataset_ids = _normalize_metadata_dataset_ids(metadata_dataset_ids)
        if authorized_dataset_ids is None and metadata_dataset_ids:
            # 本轮手选可能以数据集名称/名称列表传入，纯数字归一化会把它们全部丢掉，
            # 于是范围又变回「全部有权限的数据集」。下游 fetch_dataset_schema_core
            # 支持 id / name / display_name / rag_dataset_id 多字段匹配，这里原样透传。
            raw_items = (
                metadata_dataset_ids
                if isinstance(metadata_dataset_ids, (list, tuple, set))
                else [metadata_dataset_ids]
            )
            authorized_dataset_ids = [
                str(item).strip() for item in raw_items if str(item).strip()
            ] or None

        trace_buffer = ctx.trace_buffer if ctx else None
        if trace_buffer is not None:
            from app.services.ai.runtime.agentscope.trace_context import TraceSpanContext
            async with TraceSpanContext(
                trace_buffer=trace_buffer,
                event_type="tool_call",
                span_name="get_dataset_schema",
                tool_name="get_dataset_schema",
                tool_input={"keywords": keywords}
            ) as span:
                async with AsyncSessionLocal() as session:
                    res = await fetch_dataset_schema_core(
                        session,
                        keywords=keywords,
                        user_id=user_id,
                        is_admin=is_admin,
                        api_key=api_key,
                        authorized_dataset_ids=authorized_dataset_ids,
                    )
                    span.set_output(res)
                    return res
        else:
            async with AsyncSessionLocal() as session:
                return await fetch_dataset_schema_core(
                    session,
                    keywords=keywords,
                    user_id=user_id,
                    is_admin=is_admin,
                    api_key=api_key,
                    authorized_dataset_ids=authorized_dataset_ids,
                )

    except Exception as e:
        logger.error(f"[Tool Error] Schema Retrieval Failed: {e}", exc_info=True)
        return f"[Tool Error] Failed to retrieve metadata: {str(e)}"

async def _ensure_dataset_in_mounted_scope(
    session: Any,
    *,
    dataset_name: str,
    mounted: list[str],
) -> Optional[str]:
    """本轮手选了数据集时，只允许查这些数据集。

    ``mounted`` 里可能是 ID，也可能是名称（前端两种都传过），所以要先把 ID 解析成名称
    再比对；没有挂载（用户没选）时不做限制，保持历史行为。
    """
    if not mounted:
        return None

    from sqlalchemy import func, or_, select

    from app.models.metadata import MetaDataset

    wanted_ids: list[int] = []
    wanted_names: set[str] = set()
    for item in mounted:
        text_value = str(item).strip()
        if not text_value:
            continue
        if text_value.isdigit():
            wanted_ids.append(int(text_value))
        else:
            wanted_names.add(text_value.lower())
    if not wanted_ids and not wanted_names:
        return None

    conditions = []
    if wanted_ids:
        conditions.append(MetaDataset.id.in_(wanted_ids))
    if wanted_names:
        conditions.append(func.lower(MetaDataset.name).in_(sorted(wanted_names)))
    rows = (
        await session.execute(
            select(MetaDataset.id, MetaDataset.name, MetaDataset.display_name).where(or_(*conditions))
        )
    ).all()
    if not rows:
        # 挂载的 ID 解析不出数据集：多半是刚被删除，按不放行处理更安全
        return (
            "[Permission Denied] 本次会话限定的数据集已不存在，无法执行查询。"
            "请重新选择数据集后再试。"
        )

    allowed = {str(row[1]).lower() for row in rows if row[1]}
    allowed |= {str(row[2]).lower() for row in rows if row[2]}
    if str(dataset_name).strip().lower() in allowed:
        return None

    readable = "、".join(
        sorted({str(row[2] or row[1]) for row in rows if (row[2] or row[1])})
    )
    return (
        f"[Permission Denied] 本次会话已限定数据集范围（{readable}），"
        f"不能查询数据集 '{dataset_name}'。请让用户在该范围内重新选择数据集。"
    )


@tool
async def execute_sql_query(
    sql: str,
    data_source: str,
    dataset_name: str,
    query_role: str = "final",
) -> str:
    """
    针对指定的数据源执行只读的 SQL SELECT 查询，并在指定的数据集权限范围内进行校验。

    Args:
        sql: 要执行的 SQL SELECT 查询语句。
        data_source: 数据源标识符（如 'mysql_oa'），用于决定数据库连接和 SQL 方言。
        dataset_name: 数据集名称（如 'energy_usage'），用于权限校验。
        query_role: 查询角色。'final'（默认）表示用于回答的最终业务查询；
            'probe' 表示仅用于取候选值、验证筛选条件或分段定位的诊断查询，
            其结果不能直接作为最终结论。
    """
    from app.core.context import get_current_agent_context
    from app.core.orm import AsyncSessionLocal
    from app.services.sql_query_execution_service import (
        attach_permission_notice_to_json_result,
        execute_sql_query_core,
    )

    ctx = get_current_agent_context()
    user_id = ctx.user_id if ctx else None
    is_admin = bool(ctx and getattr(ctx, "is_admin", False))
    permission_notice: dict[str, Any] = {}
    from app.services.ai.metadata_dataset_scope import resolve_mounted_dataset_scope_ids

    mounted_dataset_ids = resolve_mounted_dataset_scope_ids()

    async def _run_query(session):
        # 检索阶段被限定住还不够：模型凭记忆写下别的 dataset_name 时照样能过，
        # 而那张表可能恰好注册在另一个「用户有权限」的数据集里，等于绕开手选。
        scope_err = await _ensure_dataset_in_mounted_scope(
            session, dataset_name=dataset_name, mounted=mounted_dataset_ids
        )
        if scope_err:
            return scope_err

        res = await execute_sql_query_core(
            session,
            sql=sql,
            data_source=data_source,
            dataset_name=dataset_name,
            user_id=user_id,
            user_dimensions=(ctx.user_dimensions if ctx else None) or None,
            trace_logs=None,
            api_key=ctx.api_key if ctx else None,
            agent_context=ctx,
            dry_run=None,
            is_admin=is_admin,
            permission_notice=permission_notice,
        )
        return attach_permission_notice_to_json_result(res, permission_notice)

    trace_buffer = ctx.trace_buffer if ctx else None
    if trace_buffer is not None:
        from app.services.ai.runtime.agentscope.trace_context import TraceSpanContext
        async with TraceSpanContext(
            trace_buffer=trace_buffer,
            event_type="tool_call",
            span_name="execute_sql_query",
            tool_name="execute_sql_query",
            tool_input={
                "sql": sql,
                "data_source": data_source,
                "dataset_name": dataset_name,
                "query_role": query_role,
            }
        ) as span:
            async with AsyncSessionLocal() as session:
                res = await _run_query(session)
                span.set_output(res)
                return res
    else:
        async with AsyncSessionLocal() as session:
            return await _run_query(session)
