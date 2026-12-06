import pytest

pytestmark = pytest.mark.no_infrastructure


def test_build_api_resource_id():
    from app.core.v1_api_access import build_api_resource_id

    assert build_api_resource_id("get", "/api/v1/users/profile") == "GET:/api/v1/users/profile"


def test_expand_api_permission_candidates_includes_legacy_aliases():
    from app.core.v1_api_access import expand_api_permission_candidates

    canonical = "GET:/api/v1/users/profile"
    aliases = expand_api_permission_candidates(canonical)

    assert canonical in aliases
    assert "GET:/users/profile" in aliases
    assert "GET:/profile" in aliases


def test_legacy_api_grant_matches_canonical_runtime_id():
    from app.core.v1_api_access import expand_api_permission_candidates

    granted = {"GET:/profile"}
    runtime = "GET:/api/v1/users/profile"
    assert bool(granted & expand_api_permission_candidates(runtime))


def test_expand_api_permission_candidates_upgrades_short_path():
    from app.core.v1_api_access import expand_api_permission_candidates

    aliases = expand_api_permission_candidates("GET:/profile")

    assert "GET:/profile" in aliases
    assert "GET:/api/v1/profile" in aliases


def test_is_v1_api_whitelisted():
    from app.core.v1_api_access import is_v1_api_whitelisted

    assert is_v1_api_whitelisted("/api/v1/chat/completions") is True
    assert is_v1_api_whitelisted("/api/v1/chatbi/sql/execute") is False
    assert is_v1_api_whitelisted("/api/v1/tasks/123") is False
    assert is_v1_api_whitelisted("/api/v1/embed/tickets") is True
    assert is_v1_api_whitelisted("/api/v1/embed/tickets/exchange") is True
    assert is_v1_api_whitelisted("/api/v1/sandbox/docker/workspace/ensure") is True
    assert is_v1_api_whitelisted("/api/v1/sandbox/docker/workspace/status") is True
    assert is_v1_api_whitelisted("/api/v1/sandbox/k8s/workspace/ensure") is True
    assert is_v1_api_whitelisted("/api/v1/sandbox/k8s/workspace/status") is True
    assert is_v1_api_whitelisted("/api/v1/sandbox/k8s/workspace/stop") is True
    assert is_v1_api_whitelisted("/api/v1/sandbox/k8s/workspace/restart") is True
    # 管理端沙箱动作：白名单只放行到端点，能力边界由端点内 element:system:config_save 校验
    assert is_v1_api_whitelisted("/api/v1/admin/sandbox/docker/prebuild") is True
    assert is_v1_api_whitelisted("/api/v1/admin/sandbox/docker/prebuild-status") is True
    assert is_v1_api_whitelisted("/api/v1/admin/sandbox/docker/prebuild/stream") is True
    assert is_v1_api_whitelisted("/api/v1/admin/sandbox/e2b/test-connection") is True
    assert is_v1_api_whitelisted("/api/v1/admin/sandbox/ssh/test-connection") is True
    assert is_v1_api_whitelisted("/api/v1/admin/sandbox/k8s/check-rbac") is True
    # 用户侧「我的沙箱」：普通用户必须能用，否则会 403 Permission denied for API
    assert is_v1_api_whitelisted("/api/v1/sandbox/instances/mine") is True
    assert is_v1_api_whitelisted("/api/v1/sandbox/instances/mine/stop") is True
    assert is_v1_api_whitelisted("/api/v1/sandbox/instances/mine/restart") is True
    # 但白名单不能顺着 /sandbox/instances 前缀放宽到其它实例接口
    assert is_v1_api_whitelisted("/api/v1/sandbox/instances") is False
    assert is_v1_api_whitelisted("/api/v1/sandbox/instances/abc/detail") is False
    assert is_v1_api_whitelisted("/api/v1/users/profile") is False


def test_assignable_v1_api_resources_constant_has_expected_entries():
    from app.core.v1_api_access import ASSIGNABLE_V1_API_RESOURCES

    assert len(ASSIGNABLE_V1_API_RESOURCES) == 4
    ids = {item["id"] for item in ASSIGNABLE_V1_API_RESOURCES}
    assert ids == {
        "GET:/api/v1/users/profile",
        "POST:/api/v1/schema",
        "POST:/api/v1/chatbi/sql/execute",
        "POST:/api/v1/embed/tickets",
    }


def test_get_assignable_v1_api_resources_returns_static_list():
    from app.core.v1_api_access import get_assignable_v1_api_resources

    apis = get_assignable_v1_api_resources()

    assert len(apis) == 4
    assert {api["id"] for api in apis} == {
        "GET:/api/v1/users/profile",
        "POST:/api/v1/schema",
        "POST:/api/v1/chatbi/sql/execute",
        "POST:/api/v1/embed/tickets",
    }
    assert apis[0] is not get_assignable_v1_api_resources()[0]


def _make_request(method: str, path: str):
    """构造一个带 APIRoute 的最小 Request，足够让 resolve_v1_api_resource_id 走正路。"""
    from fastapi.routing import APIRoute
    from starlette.requests import Request

    route = APIRoute(path, endpoint=lambda: None, methods=[method])
    return Request(
        {
            "type": "http",
            "method": method,
            "path": path,
            "raw_path": path.encode(),
            "query_string": b"",
            "headers": [],
            "scheme": "http",
            "server": ("testserver", 80),
            "client": ("testclient", 1234),
            "route": route,
        }
    )


@pytest.mark.asyncio
async def test_my_sandboxes_endpoints_pass_for_normal_user_without_api_permission():
    """普通用户（无任何 api 权限）必须能用自己的沙箱接口。

    实机踩过：新增 `/sandbox/instances/mine` 没进 v1 白名单，普通用户一打开上下文
    面板就弹「Permission denied for API」，只有管理员（bypass）能看。
    """
    from app.core.dependencies import verify_v1_api_access

    for method, path in (
        ("GET", "/api/v1/sandbox/instances/mine"),
        ("POST", "/api/v1/sandbox/instances/mine/stop"),
        ("POST", "/api/v1/sandbox/instances/mine/restart"),
    ):
        # db 传 None：白名单命中会在查权限表之前就返回，一旦没命中这里会立刻炸
        user = await verify_v1_api_access(
            request=_make_request(method, path), user_info={"user_id": "2"}, db=None
        )
        assert user["user_id"] == "2"


@pytest.mark.asyncio
async def test_non_whitelisted_v1_path_still_checked(monkeypatch):
    """反向断言：非白名单路径仍要过权限表，白名单不能被放宽成「所有 /sandbox」。"""
    from fastapi import HTTPException

    from app.core.dependencies import verify_v1_api_access

    class _Deny:
        def __init__(self, _db=None):
            pass

        async def check_permission(self, *_args, **_kwargs):
            return False

    monkeypatch.setattr("app.services.permission_service.PermissionService", _Deny)
    with pytest.raises(HTTPException) as err:
        await verify_v1_api_access(
            request=_make_request("GET", "/api/v1/sandbox/instances/abc/detail"),
            user_info={"user_id": "2"},
            db=object(),
        )
    assert err.value.status_code == 403
