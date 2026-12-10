"""插件管理 Portal API。"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.dependencies import require_api_key, require_permission
from app.core.orm import get_db_session
from app.plugins.ecology10.call_log_context import set_operator_name
from app.plugins.runtime.registry import get_plugin_meta
from app.services import plugin_call_log_service, plugin_settings_service

router = APIRouter()


def _operator_from_user(user: dict) -> str:
    for key in ("real_name", "user_name", "username", "name"):
        val = user.get(key)
        if val and str(val).strip():
            return str(val).strip()
    return str(user.get("user_id") or "系统")


class PluginCapabilityItem(BaseModel):
    module: str
    name: str
    method: str
    path: str


class PluginUpdateRequest(BaseModel):
    enabled: Optional[bool] = None
    base_url: Optional[str] = None
    app_key: Optional[str] = None
    corpid: Optional[str] = None
    app_secret: Optional[str] = Field(
        default=None, description="省略或空字符串表示保留原密钥"
    )
    capabilities: Optional[list[PluginCapabilityItem]] = None
    reset_capabilities: bool = False


class PluginCapabilitiesUpdateRequest(BaseModel):
    capabilities: list[PluginCapabilityItem]
    reset: bool = False


class PluginOpenPermissionsUpdateRequest(BaseModel):
    open_permissions: list[PluginCapabilityItem] = Field(default_factory=list)
    reset: bool = False


@router.get(
    "",
    dependencies=[
        Depends(require_permission("element", "element:plugin_management:view"))
    ],
)
async def list_plugins(
    user: dict = Depends(require_api_key),
    db: AsyncSession = Depends(get_db_session),
) -> dict[str, Any]:
    set_operator_name(_operator_from_user(user))
    items = await plugin_settings_service.list_plugins_for_portal(db)
    return {"items": items}


@router.get(
    "/{plugin_key}",
    dependencies=[
        Depends(require_permission("element", "element:plugin_management:view"))
    ],
)
async def get_plugin(
    plugin_key: str,
    user: dict = Depends(require_api_key),
    db: AsyncSession = Depends(get_db_session),
) -> dict[str, Any]:
    set_operator_name(_operator_from_user(user))
    if get_plugin_meta(plugin_key) is None:
        import app.plugins.ecology10.plugin as eco

        eco.ensure_registered()
    if get_plugin_meta(plugin_key) is None:
        raise HTTPException(status_code=404, detail=f"未知插件：{plugin_key}")
    row = await plugin_settings_service.get_setting(db, plugin_key)
    return plugin_settings_service.serialize_setting(plugin_key, row)


@router.put(
    "/{plugin_key}",
    dependencies=[
        Depends(require_permission("element", "element:plugin_management:edit"))
    ],
)
async def update_plugin(
    plugin_key: str,
    body: PluginUpdateRequest,
    user: dict = Depends(require_api_key),
    db: AsyncSession = Depends(get_db_session),
) -> dict[str, Any]:
    set_operator_name(_operator_from_user(user))
    import app.plugins.ecology10.plugin as eco

    eco.ensure_registered()
    if get_plugin_meta(plugin_key) is None:
        raise HTTPException(status_code=404, detail=f"未知插件：{plugin_key}")
    try:
        caps = (
            [c.model_dump() for c in body.capabilities]
            if body.capabilities is not None
            else None
        )
        row = await plugin_settings_service.upsert_setting(
            db,
            plugin_key,
            enabled=body.enabled,
            base_url=body.base_url,
            app_key=body.app_key,
            corpid=body.corpid,
            app_secret=body.app_secret,
            capabilities=caps,
            reset_capabilities=body.reset_capabilities,
            updated_by=_operator_from_user(user),
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return plugin_settings_service.serialize_setting(plugin_key, row)


@router.put(
    "/{plugin_key}/capabilities",
    dependencies=[
        Depends(require_permission("element", "element:plugin_management:edit"))
    ],
)
async def update_plugin_capabilities(
    plugin_key: str,
    body: PluginCapabilitiesUpdateRequest,
    user: dict = Depends(require_api_key),
    db: AsyncSession = Depends(get_db_session),
) -> dict[str, Any]:
    set_operator_name(_operator_from_user(user))
    import app.plugins.ecology10.plugin as eco

    eco.ensure_registered()
    if get_plugin_meta(plugin_key) is None:
        raise HTTPException(status_code=404, detail=f"未知插件：{plugin_key}")
    try:
        row = await plugin_settings_service.upsert_setting(
            db,
            plugin_key,
            capabilities=None if body.reset else [c.model_dump() for c in body.capabilities],
            reset_capabilities=body.reset,
            updated_by=_operator_from_user(user),
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return plugin_settings_service.serialize_setting(plugin_key, row)


@router.put(
    "/{plugin_key}/open-permissions",
    dependencies=[
        Depends(require_permission("element", "element:plugin_management:edit"))
    ],
)
async def update_plugin_open_permissions(
    plugin_key: str,
    body: PluginOpenPermissionsUpdateRequest,
    user: dict = Depends(require_api_key),
    db: AsyncSession = Depends(get_db_session),
) -> dict[str, Any]:
    set_operator_name(_operator_from_user(user))
    import app.plugins.ecology10.plugin as eco

    eco.ensure_registered()
    if get_plugin_meta(plugin_key) is None:
        raise HTTPException(status_code=404, detail=f"未知插件：{plugin_key}")
    try:
        row = await plugin_settings_service.upsert_setting(
            db,
            plugin_key,
            open_permissions=(
                None
                if body.reset
                else [c.model_dump() for c in body.open_permissions]
            ),
            reset_open_permissions=body.reset,
            updated_by=_operator_from_user(user),
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return plugin_settings_service.serialize_setting(plugin_key, row)


@router.post(
    "/{plugin_key}/probe",
    dependencies=[
        Depends(require_permission("element", "element:plugin_management:edit"))
    ],
)
async def probe_plugin(
    plugin_key: str,
    user: dict = Depends(require_api_key),
    db: AsyncSession = Depends(get_db_session),
) -> dict[str, Any]:
    set_operator_name(_operator_from_user(user))
    import app.plugins.ecology10.plugin as eco

    eco.ensure_registered()
    if get_plugin_meta(plugin_key) is None:
        raise HTTPException(status_code=404, detail=f"未知插件：{plugin_key}")
    try:
        return await plugin_settings_service.probe_plugin(db, plugin_key)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get(
    "/{plugin_key}/calls",
    dependencies=[
        Depends(require_permission("element", "element:plugin_management:view"))
    ],
)
async def list_plugin_calls(
    plugin_key: str,
    user: dict = Depends(require_api_key),
    db: AsyncSession = Depends(get_db_session),
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    status_filter: Optional[str] = Query(None, alias="status"),
    sys_module: Optional[str] = None,
    since: Optional[datetime] = None,
    until: Optional[datetime] = None,
) -> dict[str, Any]:
    set_operator_name(_operator_from_user(user))
    import app.plugins.ecology10.plugin as eco

    eco.ensure_registered()
    if get_plugin_meta(plugin_key) is None:
        raise HTTPException(status_code=404, detail=f"未知插件：{plugin_key}")
    return await plugin_call_log_service.list_call_logs(
        db,
        plugin_key=plugin_key,
        page=page,
        page_size=page_size,
        status=status_filter,
        sys_module=sys_module,
        since=since,
        until=until,
    )
