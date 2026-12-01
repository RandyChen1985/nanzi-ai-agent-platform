"""V1 /users/profile 水平越权：他人档案不得泄露 api_key 与全量 permissions。"""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.api.v1.endpoints import users as users_module
from app.schemas.permission import PermissionSet, UserPermissionsResponse

pytestmark = pytest.mark.no_infrastructure


def _target_user(*, user_id: int = 42, user_name: str = "bob", role: str = "user"):
    return SimpleNamespace(
        id=user_id,
        user_name=user_name,
        role=role,
        status=1,
        remark="Bob",
    )


def _rich_permissions_response() -> UserPermissionsResponse:
    return UserPermissionsResponse(
        roles=["operator"],
        permissions=PermissionSet(
            apis=["GET:/api/v1/secret"],
            elements=["element:user:delete"],
            menus=["menu:system:users"],
        ),
    )


def _mock_db_session(user):
    session = MagicMock()

    async def _execute(_stmt):
        result = MagicMock()
        result.scalar_one_or_none.return_value = user
        return result

    session.execute = AsyncMock(side_effect=_execute)
    return session


@pytest.mark.asyncio
async def test_self_profile_returns_decrypted_api_key():
    """查询自己（默认）应返回明文 API Key 与权限。"""
    me = _target_user(user_id=7, user_name="alice")
    db = _mock_db_session(me)
    current_user = {"user_id": "7", "role": "user", "user_name": "alice"}
    perms = _rich_permissions_response()

    with (
        patch("app.api.v1.endpoints.users.PermissionService") as PermCls,
        patch(
            "app.services.auth_service.AuthService.get_decrypted_api_key",
            new_callable=AsyncMock,
            return_value="sk-self-key",
        ) as get_key,
    ):
        PermCls.return_value.get_user_permissions = AsyncMock(return_value=perms)
        PermCls.return_value.check_permission = AsyncMock(return_value=False)

        resp = await users_module.get_user_profile(
            username=None,
            current_user=current_user,
            db=db,
        )

    get_key.assert_awaited_once_with(7, db)
    body = resp.data
    assert body.api_key == "sk-self-key"
    assert body.username == "alice"
    assert "apis:GET:/api/v1/secret" in body.permissions
    assert body.roles == ["operator"]
    PermCls.return_value.check_permission.assert_not_called()


@pytest.mark.asyncio
async def test_other_user_without_privilege_hides_key_and_permissions():
    """无 view_key / 非 admin 查他人：不得解密 Key，不得返回全量 permissions。"""
    target = _target_user(user_id=42, user_name="bob")
    db = _mock_db_session(target)
    current_user = {"user_id": "7", "role": "user", "user_name": "alice"}
    perms = _rich_permissions_response()

    with (
        patch("app.api.v1.endpoints.users.PermissionService") as PermCls,
        patch(
            "app.services.auth_service.AuthService.get_decrypted_api_key",
            new_callable=AsyncMock,
            return_value="sk-victim-key",
        ) as get_key,
    ):
        PermCls.return_value.get_user_permissions = AsyncMock(return_value=perms)
        PermCls.return_value.check_permission = AsyncMock(return_value=False)

        resp = await users_module.get_user_profile(
            username="bob",
            current_user=current_user,
            db=db,
        )

    get_key.assert_not_awaited()
    PermCls.return_value.get_user_permissions.assert_not_awaited()
    body = resp.data
    assert body.username == "bob"
    assert body.id == 42
    assert body.api_key is None
    assert body.permissions == []
    assert body.roles == []


@pytest.mark.asyncio
async def test_other_user_with_view_key_returns_key_only():
    """持 element:user:view_key 可查他人 Key，但仍不得拉全量 permissions。"""
    target = _target_user(user_id=42, user_name="bob")
    db = _mock_db_session(target)
    current_user = {"user_id": "7", "role": "user", "user_name": "alice"}
    perms = _rich_permissions_response()

    with (
        patch("app.api.v1.endpoints.users.PermissionService") as PermCls,
        patch(
            "app.services.auth_service.AuthService.get_decrypted_api_key",
            new_callable=AsyncMock,
            return_value="sk-victim-key",
        ) as get_key,
    ):
        PermCls.return_value.get_user_permissions = AsyncMock(return_value=perms)
        PermCls.return_value.check_permission = AsyncMock(return_value=True)

        resp = await users_module.get_user_profile(
            username="bob",
            current_user=current_user,
            db=db,
        )

    get_key.assert_awaited_once_with(42, db)
    PermCls.return_value.check_permission.assert_awaited_once_with(
        7, "element", "element:user:view_key"
    )
    PermCls.return_value.get_user_permissions.assert_not_awaited()
    body = resp.data
    assert body.api_key == "sk-victim-key"
    assert body.permissions == []
    assert body.roles == []


@pytest.mark.asyncio
async def test_admin_querying_other_user_gets_full_profile():
    """admin 查他人可返回 Key 与 permissions（管理场景）。"""
    target = _target_user(user_id=42, user_name="bob")
    db = _mock_db_session(target)
    current_user = {"user_id": "1", "role": "admin", "user_name": "root"}
    perms = _rich_permissions_response()

    with (
        patch("app.api.v1.endpoints.users.PermissionService") as PermCls,
        patch(
            "app.services.auth_service.AuthService.get_decrypted_api_key",
            new_callable=AsyncMock,
            return_value="sk-victim-key",
        ) as get_key,
    ):
        PermCls.return_value.get_user_permissions = AsyncMock(return_value=perms)
        PermCls.return_value.check_permission = AsyncMock(return_value=False)

        resp = await users_module.get_user_profile(
            username="bob",
            current_user=current_user,
            db=db,
        )

    get_key.assert_awaited_once_with(42, db)
    PermCls.return_value.get_user_permissions.assert_awaited_once_with(42)
    PermCls.return_value.check_permission.assert_not_called()
    body = resp.data
    assert body.api_key == "sk-victim-key"
    assert "elements:element:user:delete" in body.permissions