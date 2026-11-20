"""应用中心门户 API：目录、运行门禁与通道② invoke。"""

from __future__ import annotations

from typing import Any, Dict, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from app.core.dependencies import get_current_user, require_admin
from app.services.app_center import (
    AppCenterGateError,
    assert_app_callable,
    describe_app_for_user,
    invoke_app_channel2,
    list_app_records,
    set_runtime_enabled,
)

router = APIRouter()


class AppGateRequest(BaseModel):
    require_agent_binding: bool = Field(
        default=False,
        description="为 True 时未绑定 Agent 则 409",
    )


class AppInvokeRequest(BaseModel):
    prompt: Optional[str] = Field(
        default=None,
        description="可选用户提示；空则使用应用默认只读分析提示",
    )


class AppRuntimeRequest(BaseModel):
    runtime_enabled: bool = Field(description="False=运行停用，拒绝新执行")


def _http_from_gate(err: AppCenterGateError) -> HTTPException:
    return HTTPException(
        status_code=err.http_status,
        detail={"code": err.code, "message": err.message},
    )


@router.get("/apps")
async def list_apps(user: Dict[str, Any] = Depends(get_current_user)):
    """列出服务端登记的 App（含运行状态与绑定）。"""
    _ = user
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
    """接线最小集预检。"""
    try:
        record = assert_app_callable(
            user,
            app_id,
            require_agent_binding=bool(body.require_agent_binding),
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


@router.post("/apps/{app_id}/invoke")
async def invoke_app(
    app_id: str,
    body: AppInvokeRequest = AppInvokeRequest(),
    user: Dict[str, Any] = Depends(get_current_user),
):
    """通道②：门禁 + 调用已绑定已发布 Agent；返回 content 与 execution_id。"""
    try:
        return await invoke_app_channel2(
            user,
            app_id,
            prompt=body.prompt,
        )
    except AppCenterGateError as err:
        raise _http_from_gate(err) from err


@router.patch("/apps/{app_id}/runtime")
async def patch_app_runtime(
    app_id: str,
    body: AppRuntimeRequest,
    _admin: Dict[str, Any] = Depends(require_admin),
):
    """D6 最小：管理员切换运行停用（Phase 0 内存登记；Phase 1 再进 app_catalog）。"""
    record = set_runtime_enabled(app_id, body.runtime_enabled)
    if record is None:
        raise HTTPException(
            status_code=404,
            detail={"code": "unknown_app", "message": "应用不存在或未登记"},
        )
    return {
        "app_id": record.app_id,
        "runtime_enabled": record.runtime_enabled,
        "name": record.name,
    }
