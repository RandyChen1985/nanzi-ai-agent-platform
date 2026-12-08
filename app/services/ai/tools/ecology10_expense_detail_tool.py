"""E10 流程详情取数工具：按流程 requestId 拉差旅报销单据详情（插件代持凭证）。

取代 ``run_named_sql_query`` 费控直连：数据来源为插件中心 ecology10 的
``getWorkflowRequest`` + ``getRequestLog``（经 ``ecology10_runtime`` 换 token），
返回中文表单形态的 ``field_values`` / ``approval_values``，供流程 AI 摘要直读。
"""
from __future__ import annotations

import json
import logging
from typing import Any

from app.services.ai.tools.tool_compat import tool

logger = logging.getLogger(__name__)


def _result_shell(
    ok: bool,
    *,
    error: str = "",
    request_id: str = "",
    userid: str = "",
    detail: dict[str, Any] | None = None,
) -> dict[str, Any]:
    out: dict[str, Any] = {"ok": ok}
    if request_id:
        out["request_id"] = request_id
    if userid:
        out["userid"] = userid
    if error:
        out["error"] = error
    if detail is not None:
        out["detail"] = detail
    return out


@tool
async def get_ecology10_expense_detail(
    request_id: str,
    userid: str = "",
) -> str:
    """
    按 E10 流程 requestId 拉取差旅报销单据的流程详情（插件中心代持凭证，不暴露令牌）。

    返回 ``detail``：``field_values`` 为表单字段（主单 + 费用明细子表 + 附件清单，
    中文列名，明细行为对象数组）、``approval_values`` 为审批流转记录，另有
    ``flow_name`` / ``flow_node_name``。差旅报销 AI 摘要以此为唯一数据来源。

    Args:
        request_id: E10 流程请求 ID（纯数字，事件摘要 ``request=`` 后的数字）。
            不要传 KSC 单据编号（KSCBX/KSCCL 开头的 flow_id），接口不认。
        userid: 可选，E10 操作人 userid；缺省用插件管理配置的 default_userid。
    """
    rid = str(request_id or "").strip()
    if not rid:
        return json.dumps(
            _result_shell(False, error="request_id 不能为空"),
            ensure_ascii=False,
        )
    if not rid.isdigit():
        return json.dumps(
            _result_shell(
                False,
                error=(
                    "request_id 须为 E10 流程数字 ID（事件 request= 后的数字）；"
                    "KSC 单据编号不支持"
                ),
                request_id=rid,
            ),
            ensure_ascii=False,
        )

    try:
        from app.core.orm import AsyncSessionLocal
        from app.services.ecology10_runtime import (
            Ecology10AccessError,
            fetch_business_detail_for_integration,
        )

        async with AsyncSessionLocal() as db:
            payload = await fetch_business_detail_for_integration(
                db,
                rid,
                userid=str(userid or "").strip() or None,
            )
        return json.dumps(
            _result_shell(
                True,
                request_id=str(payload.get("request_id") or rid),
                userid=str(payload.get("userid") or ""),
                detail=payload.get("detail") or {},
            ),
            ensure_ascii=False,
        )
    except Exception as exc:  # noqa: BLE001
        from app.services.ecology10_runtime import Ecology10AccessError

        if isinstance(exc, Ecology10AccessError):
            msg = exc.message
        else:
            logger.warning(
                "get_ecology10_expense_detail failed request_id=%s: %s",
                rid,
                exc,
                exc_info=True,
            )
            msg = str(exc).split("\n", 1)[0].strip()
        return json.dumps(
            _result_shell(False, error=msg, request_id=rid),
            ensure_ascii=False,
        )
