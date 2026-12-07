"""UserService 审批最小集：findUser / getUsers / queryEmployee。"""

from __future__ import annotations

import json

import httpx
import pytest

pytestmark = pytest.mark.no_infrastructure


def _transport(recorder: dict, body: dict):
    def handler(request: httpx.Request) -> httpx.Response:
        recorder["method"] = request.method
        recorder["url"] = str(request.url)
        recorder["params"] = dict(request.url.params)
        raw = request.content or b""
        ct = request.headers.get("content-type", "")
        if "application/json" in ct and raw:
            recorder["json"] = json.loads(raw.decode())
        return httpx.Response(200, json=body)

    return httpx.MockTransport(handler)


@pytest.mark.asyncio
async def test_find_user_v3():
    from app.plugins.ecology10.pojo.user.params.UserVo import UserVo
    from app.plugins.ecology10.service.UserService import UserService

    rec: dict = {}
    transport = _transport(
        rec,
        {
            "message": {"errcode": "0"},
            "data": [{"userid": "u2", "name": "张三", "email": "a@b.com"}],
        },
    )
    await UserService.findUserV3(
        UserVo(
            accessToken="tok",
            name="张三",
            email="a@b.com",
            mobile="1",
            jobNum="j",
            userid="u2",
        ),
        "https://h",
        {},
        transport=transport,
    )
    assert "/user/v3/findUser" in rec["url"]
    assert rec["params"]["name"] == "张三"
    assert rec["params"]["email"] == "a@b.com"


@pytest.mark.asyncio
async def test_get_users_v3():
    from app.plugins.ecology10.pojo.user.params.UserVo import UserVo
    from app.plugins.ecology10.service.UserService import UserService

    rec: dict = {}
    transport = _transport(
        rec, {"message": {"errcode": "0"}, "data": [{"userid": "u9"}]}
    )
    await UserService.getUsersV3(
        UserVo(accessToken="tok", userid="u9"),
        "https://h",
        {},
        transport=transport,
    )
    assert "/user/v3/get" in rec["url"]
    assert rec["params"]["userid"] == "u9"


@pytest.mark.asyncio
async def test_query_employee():
    from app.plugins.ecology10.pojo.user.params.UserVo import UserVo
    from app.plugins.ecology10.service.UserService import UserService

    rec: dict = {}
    transport = _transport(
        rec,
        {
            "message": {"errcode": "0", "errmsg": "success"},
            "data": {"current": 1, "total": 1, "data": []},
        },
    )
    await UserService.queryEmployee(
        UserVo(
            accessToken="tok",
            current=1,
            pageSize=10,
            userStatusList=["1"],
            containUserInfo=True,
        ),
        "https://h",
        {},
        transport=transport,
    )
    assert rec["method"] == "POST"
    assert "/api/hrm/restful/queryEmployee" in rec["url"]
    assert rec["json"]["access_token"] == "tok"
    assert rec["json"]["current"] == 1
    assert rec["json"]["containUserInfo"] is True


@pytest.mark.asyncio
async def test_user_service_keeps_only_approval_lookup_methods():
    from app.plugins.ecology10.service.UserService import UserService

    kept = {"findUserV3", "getUsersV3", "queryEmployee"}
    public = {
        name
        for name in dir(UserService)
        if not name.startswith("_") and callable(getattr(UserService, name))
    }
    assert public == kept
    for removed in (
        "findAllUsersV3",
        "departmentUsersV3",
        "findUpdateUserV3",
        "queryUserInfoFieldsV4",
    ):
        assert not hasattr(UserService, removed)
