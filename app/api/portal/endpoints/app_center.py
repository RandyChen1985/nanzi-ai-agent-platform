"""应用中心门户 API：目录查询与运行门禁（P0-0b）。"""

from __future__ import annotations

from typing import Any, Dict

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from app.core.dependencies import get_current_user
from app.services.app_center import (
    AppCenterGateError,
    assert_app_callable,
    describe_app_for_user,
    list_app_records,
)

router = APIRouter()


class AppGateRequest(BaseModel):
    """预检 / 后续 invoke 共用：显式携带 app_id（与路径一致时由服务端再校验）。"""

    require_agent_binding: bool = Field(
        default=False,
        description="为 True 时未绑定 Agent 则 409（通道②接线用）",
    )


def _http_from_gate(err: AppCenterGateError) -> HTTPException:
    return HTTPException(
        status_code=err.http_status,
        detail={"code": err.code, "message": err.message},
    )


@router.get("/apps")
async def list_apps(user: Dict[str, Any] = Depends(get_current_user)):
    """列出服务端登记的 App（含运行状态；不含商店字段）。"""
    _ = user  # 需登录
    items = []
    for record in list_app_records():
        items.append(
            {
                "app_id": record.app_id,
                "name": record.name,
                "path": record.path,
                "runtime_enabled": record.runtime_enabled,
                "bound_agent_id": record.bound_agent_id,
            }
        )
    return {"items": items}


@router.get("/apps/{app_id}")
async def get_app(app_id: str, user: Dict[str, Any] = Depends(get_current_user)):
    """单应用详情 + 当前用户是否可调用。"""
    try:
        return describe_app_for_user(user, app_id)
    except AppCenterGateError as err:
        raise _http_from_gate(err) from err


@router.post("/apps/{app_id}/gate")
async def gate_app(
    app_id: str,
    body: AppGateRequest = AppGateRequest(),
    user: Dict[str, Any] = Depends(get_current_user),
):
    """接线最小集预检：通过则返回 app 记录；失败返回可区分 code。"""
    require_agent = bool(body.require_agent_binding)
    try:
        record = assert_app_callable(
            user,
            app_id,
            require_agent_binding=require_agent,
        )
    except AppCenterGateError as err:
        raise _http_from_gate(err) from err
    return {
        "ok": True,
        "app_id": record.app_id,
        "name": record.name,
        "runtime_enabled": record.runtime_enabled,
        "bound_agent_id": record.bound_agent_id,
    }
