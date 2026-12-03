"""通用命名只读 SQL 工具：仅执行查询包内预置 SELECT，凭据走 Secrets / env。"""
from __future__ import annotations

import json
import logging
import os
import re
from pathlib import Path
from typing import Any

from app.services.ai.sql_query_packages import (
    SqlPackageError,
    load_package,
    pick_lookup_column,
    resolve_named_sql,
    validate_flow_id,
    wrap_lookup_sql,
)
from app.services.ai.tools.tool_compat import tool

logger = logging.getLogger(__name__)

DEFAULT_FEE_SECRET_KEY = "fee-control-mysql-readonly"
DEFAULT_ECOLOGY_SECRET_KEY = "ecology-mysql-readonly"
_ROW_LIMIT = 500


#: 会话工作区相对路径：取数完整 JSON 落盘，供技能脚本短命令读取（不做规则）。
NAMED_SQL_SCRIPT_INPUT_REL = ".nanzi/named_sql_last.json"


def _result(
    *,
    ok: bool,
    rows: list[dict[str, Any]] | None = None,
    datasets: dict[str, Any] | None = None,
    error: str | None = None,
    meta: dict[str, Any] | None = None,
) -> str:
    out: dict[str, Any] = {"ok": ok}
    if rows is not None:
        out["rows"] = rows
        out["row_count"] = len(rows)
    if datasets is not None:
        out["datasets"] = datasets
    if meta:
        out["meta"] = meta
    if error:
        out["error"] = error
    return json.dumps(out, ensure_ascii=False, default=str)


def _dataset_counts(datasets: dict[str, Any] | None) -> dict[str, int]:
    if not isinstance(datasets, dict):
        return {}
    out: dict[str, int] = {}
    for key, value in datasets.items():
        if isinstance(value, list):
            out[str(key)] = len(value)
    return out


def _purpose_preview(datasets: dict[str, Any] | None) -> str:
    if not isinstance(datasets, dict):
        return ""
    main = datasets.get("travel_main")
    if not isinstance(main, list) or not main:
        return ""
    row = main[0] if isinstance(main[0], dict) else {}
    return str(row.get("purpose") or row.get("reason") or "").strip()[:240]


async def _persist_named_sql_payload_async(payload: dict[str, Any]) -> str | None:
    """把完整取数 JSON 落到当前会话工作区，返回供 Bash 使用的相对路径。

    只做数据交接，不跑规则。失败时返回 None，调用方回退为把 datasets 直接回给模型。
    """
    try:
        from app.core.context import get_current_agent_context
        from app.services.ai.runtime.agentscope.workspace import (
            resolve_session_workdir,
            resolve_workspace_root,
        )
        from app.utils.context import current_user_info

        ctx = get_current_agent_context()
        user_info = current_user_info.get() or {}
        conversation_id = str(getattr(ctx, "conversation_id", None) or "").strip()
        if not conversation_id:
            return None
        user_id = getattr(ctx, "user_id", None) if ctx else None
        if user_id is None:
            user_id = user_info.get("user_id") or user_info.get("id")
        dimensions = dict(getattr(ctx, "user_dimensions", None) or {}) if ctx else {}
        user_name = dimensions.get("user_name") or user_info.get("user_name")
        root = await resolve_workspace_root()
        workdir = resolve_session_workdir(
            root=str(root),
            user_id=user_id,
            conversation_id=conversation_id,
            user_name=user_name,
        )
        target = Path(workdir) / NAMED_SQL_SCRIPT_INPUT_REL
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(
            json.dumps(payload, ensure_ascii=False, default=str),
            encoding="utf-8",
        )
        return NAMED_SQL_SCRIPT_INPUT_REL
    except Exception as exc:  # noqa: BLE001
        logger.warning("named_sql persist script input failed: %s", exc)
        return None


def _parse_params(params: Any) -> dict[str, Any]:
    if params is None or params == "":
        return {}
    if isinstance(params, dict):
        return dict(params)
    text = str(params).strip()
    if not text:
        return {}
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise SqlPackageError(f"params 须为 JSON 对象：{exc}") from exc
    if not isinstance(data, dict):
        raise SqlPackageError("params 须为 JSON 对象")
    return data


def _mysql_conn_from_plain(plain: str) -> dict[str, Any]:
    text = (plain or "").strip()
    if not text:
        raise SqlPackageError("MySQL 凭据为空")
    if text.startswith("{"):
        data = json.loads(text)
        if not isinstance(data, dict):
            raise SqlPackageError("MySQL 凭据 JSON 须为对象")
        host = str(
            data.get("host") or data.get("hostname") or data.get("HOST") or ""
        ).strip()
        port = int(data.get("port") or data.get("PORT") or 3306)
        user = str(
            data.get("username")
            or data.get("user")
            or data.get("USER")
            or ""
        ).strip()
        password = str(data.get("password") or data.get("PASSWORD") or "")
        database = str(data.get("database") or data.get("db") or "" or "").strip()
    else:
        raise SqlPackageError("MySQL 凭据须为 JSON（host/port/username/password/database）")
    if not host or not user:
        raise SqlPackageError("MySQL 凭据缺少 host 或 username")
    return {
        "host": host,
        "port": port,
        "user": user,
        "password": password,
        "db": database or None,
    }


def _mysql_conn_from_env_prefix(prefix: str) -> dict[str, Any] | None:
    host = str(os.environ.get(f"{prefix}_HOST") or "").strip()
    user = str(os.environ.get(f"{prefix}_USER") or "").strip()
    if not host or not user:
        return None
    port_raw = str(os.environ.get(f"{prefix}_PORT") or "3306").strip()
    try:
        port = int(port_raw or "3306")
    except ValueError:
        port = 3306
    return {
        "host": host,
        "port": port,
        "user": user,
        "password": str(os.environ.get(f"{prefix}_PASSWORD") or ""),
        "db": str(os.environ.get(f"{prefix}_DATABASE") or "").strip() or None,
    }


def _mysql_conn_from_env() -> dict[str, Any] | None:
    return _mysql_conn_from_env_prefix("FEE_CONTROL_MYSQL")


def _ecology_conn_from_env() -> dict[str, Any] | None:
    return _mysql_conn_from_env_prefix("ECOLOGY_MYSQL")


async def _resolve_mysql_conn(
    *,
    secret_key: str,
    env_fallback: dict[str, Any] | None = None,
    required: bool = True,
) -> dict[str, Any] | None:
    from app.core.context import get_current_agent_context
    from app.services.secrets.policy import SCENE_AGENT, SCENE_API_TOOL
    from app.services.secrets.resolver import secret_resolver
    from app.utils.context import current_user_info

    ctx = get_current_agent_context()
    user_info = current_user_info.get() or {}
    user_id = None
    if ctx and ctx.user_id is not None:
        user_id = str(ctx.user_id)
    if not user_id:
        user_id = str(user_info.get("user_id") or user_info.get("id") or "").strip() or None

    key = str(secret_key or DEFAULT_FEE_SECRET_KEY).strip() or DEFAULT_FEE_SECRET_KEY
    if user_id:
        for scene in (SCENE_AGENT, SCENE_API_TOOL):
            try:
                result = await secret_resolver.resolve_by_key(
                    user_id=str(user_id),
                    secret_key=key,
                    scene=scene,
                )
            except Exception as exc:  # noqa: BLE001
                logger.warning("resolve mysql secret %s scene=%s: %s", key, scene, exc)
                continue
            if result.ok and result.value is not None:
                return _mysql_conn_from_plain(result.value.reveal())

    env_conn = env_fallback if env_fallback is not None else _mysql_conn_from_env()
    if env_conn:
        return env_conn
    if not required:
        return None
    raise SqlPackageError(
        f"未找到 MySQL 凭据（secret_key={key} 或对应 *_MYSQL_* env）；"
        "请在凭据中心配置 fee-control-mysql-readonly / ecology-mysql-readonly"
    )


_AIOMYSQL_PARAM_RE = re.compile(r"(?<!%)%s\b")


def _sql_for_readonly_validate(sql: str) -> str:
    """校验前把 aiomysql ``%s`` 换成字面量，避免 sqlglot 把 ``%`` 解析成 Mod。"""
    return _AIOMYSQL_PARAM_RE.sub("NULL", sql)


def _assert_readonly(sql: str) -> str:
    from app.services.ai.tools.data_api import validate_sql

    err = validate_sql(_sql_for_readonly_validate(sql), dialect="mysql")
    if err:
        raise SqlPackageError(f"只读校验失败：{err}")
    return sql


async def _execute_select(
    conn_cfg: dict[str, Any],
    sql: str,
    params: list[Any],
) -> list[dict[str, Any]]:
    import aiomysql

    checked = _assert_readonly(sql)
    pool_kwargs: dict[str, Any] = {
        "host": conn_cfg["host"],
        "port": int(conn_cfg["port"]),
        "user": conn_cfg["user"],
        "password": conn_cfg["password"],
        "minsize": 1,
        "maxsize": 2,
        "autocommit": True,
        "charset": "utf8mb4",
    }
    db_name = conn_cfg.get("db")
    if db_name:
        pool_kwargs["db"] = db_name
    pool = await aiomysql.create_pool(**pool_kwargs)
    try:
        async with pool.acquire() as conn:
            async with conn.cursor(aiomysql.DictCursor) as cur:
                await cur.execute(checked, params)
                rows = await cur.fetchmany(_ROW_LIMIT)
                return [dict(r) for r in (rows or [])]
    finally:
        pool.close()
        await pool.wait_closed()


async def _run_fee_named(
    *,
    package_id: str,
    query: str,
    flow_id: str,
    secret_key: str,
) -> dict[str, Any]:
    base_sql, qmeta = resolve_named_sql(package_id, query)
    if qmeta.get("kind") == "bundle":
        raise SqlPackageError("内部错误：bundle 应走专用路径")
    lookup_col = pick_lookup_column(flow_id)
    wrapped = wrap_lookup_sql(base_sql, lookup_column=lookup_col)
    key = (
        str(secret_key or "").strip()
        or str(qmeta.get("default_secret_key") or "").strip()
        or DEFAULT_FEE_SECRET_KEY
    )
    conn = await _resolve_mysql_conn(secret_key=key)
    rows = await _execute_select(conn, wrapped, [validate_flow_id(flow_id)])
    return {
        "rows": rows,
        "meta": {
            "package": package_id,
            "query": query,
            "lookup_column": lookup_col,
            "flow_id": validate_flow_id(flow_id),
            "secret_key": key,
        },
    }


async def _run_fee_bundle(
    *,
    package_id: str,
    flow_id: str,
    secret_key: str,
) -> dict[str, Any]:
    pkg = load_package(package_id)
    meta = pkg["meta"] if isinstance(pkg["meta"], dict) else {}
    datasets = list(meta.get("bundle_datasets") or [])
    if not datasets:
        fee = pkg["catalog"].get("fee") if isinstance(pkg["catalog"], dict) else {}
        datasets = sorted(fee.keys()) if isinstance(fee, dict) else []
    key = (
        str(secret_key or "").strip()
        or str(meta.get("default_secret_key") or "").strip()
        or DEFAULT_FEE_SECRET_KEY
    )
    fid = validate_flow_id(flow_id)
    lookup_col = pick_lookup_column(fid)
    out: dict[str, Any] = {}
    dataset_errors: dict[str, str] = {}
    conn = await _resolve_mysql_conn(secret_key=key)
    for name in datasets:
        try:
            base_sql, _ = resolve_named_sql(package_id, name)
            wrapped = wrap_lookup_sql(base_sql, lookup_column=lookup_col)
            out[name] = await _execute_select(conn, wrapped, [fid])
        except Exception as exc:  # noqa: BLE001
            out[name] = []
            dataset_errors[str(name)] = str(exc)[:500]
            logger.warning(
                "fee bundle dataset %s failed for flow_id=%s: %s", name, fid, exc
            )
    main = out.get("travel_main") or []
    if len(main) == 0:
        detail = dataset_errors.get("travel_main") or "无行"
        raise SqlPackageError(f"费控未命中主表：flow_id={fid}（{detail}）")
    if len(main) > 1:
        raise SqlPackageError(f"费控主表命中多行（{len(main)}），flow_id={fid} 须唯一")

    ctrip_meta = await _attach_ctrip_train_orders(
        package_id=package_id,
        datasets=out,
        catalog=pkg["catalog"] if isinstance(pkg["catalog"], dict) else {},
    )

    meta_out: dict[str, Any] = {
        "package": package_id,
        "query": "travel_claim",
        "lookup_column": lookup_col,
        "flow_id": fid,
        "secret_key": key,
    }
    if dataset_errors:
        meta_out["dataset_errors"] = dataset_errors
    if ctrip_meta:
        meta_out["ctrip_train"] = ctrip_meta
    return {"datasets": out, "meta": meta_out}


async def _attach_ctrip_train_orders(
    *,
    package_id: str,
    datasets: dict[str, Any],
    catalog: dict[str, Any],
) -> dict[str, Any]:
    """可选：有 ecology 凭据时按出差申请单号拉商旅火车订单（B04-CTRIP-TRAIN）。"""
    apps = datasets.get("travel_applications") if isinstance(datasets.get("travel_applications"), list) else []
    codes = [
        str(a.get("number") or "").strip()
        for a in apps
        if isinstance(a, dict) and str(a.get("number") or "").strip()
    ]
    cutoff = str(catalog.get("ctrip_train_dup_cutoff") or "2026-12-01").strip() or "2026-12-01"
    if not codes:
        datasets["travel_ctrip_train"] = []
        return {
            "application_numbers": [],
            "dup_cutoff": cutoff,
            "skipped_reason": "无关联出差申请单号，跳过商旅火车取数",
        }

    eco_conn = await _resolve_mysql_conn(
        secret_key=DEFAULT_ECOLOGY_SECRET_KEY,
        env_fallback=_ecology_conn_from_env(),
        required=False,
    )
    if eco_conn is None:
        datasets["travel_ctrip_train"] = []
        return {
            "application_numbers": codes,
            "dup_cutoff": cutoff,
            "skipped_reason": (
                "未配置 ecology-mysql-readonly / ECOLOGY_MYSQL_*"
                "（对齐 Mozi「商旅订单只读库」），火车查重跳过"
            ),
        }

    try:
        base_sql, _ = resolve_named_sql(package_id, "ecology.travel_ctrip_train")
    except SqlPackageError as exc:
        datasets["travel_ctrip_train"] = []
        return {
            "application_numbers": codes,
            "dup_cutoff": cutoff,
            "query_error": str(exc)[:220],
        }

    orders: list[dict[str, Any]] = []
    seen: set[tuple[str, str, str, str]] = set()
    try:
        for code in codes:
            for column in ("pre_approval_no", "journey_id"):
                # 包内 SQL 无占位符；外层按列等值过滤
                sql = f"SELECT * FROM ({base_sql.rstrip().rstrip(';')}) AS eco_q WHERE eco_q.`{column}` = %s"
                rows = await _execute_select(eco_conn, sql, [code])
                for row in rows:
                    key = (
                        str(row.get("order_id") or ""),
                        str(row.get("departure_date") or "")[:10],
                        str(row.get("passenger_name") or ""),
                        str(row.get("train_name") or ""),
                    )
                    if key in seen:
                        continue
                    seen.add(key)
                    item = dict(row)
                    item["matched_application_number"] = code
                    orders.append(item)
    except Exception as exc:  # noqa: BLE001
        datasets["travel_ctrip_train"] = []
        logger.warning("ecology ctrip train fetch failed: %s", exc)
        return {
            "application_numbers": codes,
            "dup_cutoff": cutoff,
            "query_error": str(exc)[:220],
        }

    datasets["travel_ctrip_train"] = orders
    return {
        "application_numbers": codes,
        "dup_cutoff": cutoff,
        "order_count": len(orders),
        "query_error": None,
    }


@tool
async def run_named_sql_query(
    package: str,
    query: str,
    params: str = "{}",
    secret_key: str = "",
) -> str:
    """
    执行平台预置的命名只读 SQL（禁止自由拼 SQL）。

    差旅报销包 ``kingcloud-travel-expense``：
    - ``query=travel_claim``：按 flow_id / KSCCL 拉齐费控主单+明细（推荐）
    - ``query=travel_main`` 等：单表命名查询
    - params JSON 须含 ``flow_id``（或 ``flowId``）字符串：费控请求 ID 或 KSCCL
    - 成功时尽量把完整 JSON 落到会话 ``meta.script_input_path``，供技能脚本短命令读取；
      **本工具不执行规则**。

    Args:
        package: 查询包 id，如 kingcloud-travel-expense
        query: 包内命名查询；travel_claim 为整单包
        params: JSON 对象字符串，如 {\"flow_id\":\"1333…\"}
        secret_key: 可选，覆盖包默认 MySQL 凭据 key（默认 fee-control-mysql-readonly）
    """
    try:
        pid = str(package or "").strip()
        if not pid:
            return _result(ok=False, error="package 不能为空")
        load_package(pid)  # 未知包 → SqlPackageError

        q = str(query or "").strip()
        param_map = _parse_params(params)
        flow_raw = (
            param_map.get("flow_id")
            or param_map.get("flowId")
            or param_map.get("lookup_value")
            or ""
        )
        sk = str(secret_key or "").strip()

        if q in {"travel_claim", "claim_bundle", "__claim_bundle__"} or (
            not q and pid == "kingcloud-travel-expense"
        ):
            if not q:
                q = "travel_claim"
            bundle = await _run_fee_bundle(
                package_id=pid, flow_id=str(flow_raw), secret_key=sk
            )
            datasets = bundle["datasets"]
            meta = dict(bundle["meta"] or {})
            full = {"ok": True, "datasets": datasets, "meta": meta}
            script_path = await _persist_named_sql_payload_async(full)
            if script_path:
                meta = {
                    **meta,
                    "script_input_path": script_path,
                    "dataset_counts": _dataset_counts(datasets),
                    "purpose_preview": _purpose_preview(datasets),
                    "note": (
                        "完整取数已落盘；请用技能脚本读取 script_input_path，"
                        "勿把 JSON 粘进 Bash。本工具不执行规则。"
                    ),
                }
                # 已落盘则不再把整包 datasets 塞回模型，避免 Bash 粘贴爆 token
                return _result(ok=True, meta=meta)
            return _result(ok=True, datasets=datasets, meta=meta)

        named = await _run_fee_named(
            package_id=pid,
            query=q,
            flow_id=str(flow_raw),
            secret_key=sk,
        )
        return _result(ok=True, rows=named["rows"], meta=named["meta"])
    except SqlPackageError as exc:
        return _result(ok=False, error=str(exc))
    except Exception as exc:  # noqa: BLE001
        logger.warning("run_named_sql_query failed: %s", exc, exc_info=True)
        # 隐藏连接串细节
        msg = str(exc)
        msg = re.sub(r"password=[^,\s]+", "password=***", msg, flags=re.I)
        return _result(ok=False, error=msg)
