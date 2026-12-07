"""DeptService.listDeptV2：获取组织架构。"""

from __future__ import annotations

import httpx
import pytest

pytestmark = pytest.mark.no_infrastructure


def _transport(recorder: dict, body: dict):
    def handler(request: httpx.Request) -> httpx.Response:
        recorder["method"] = request.method
        recorder["url"] = str(request.url)
        recorder["params"] = dict(request.url.params)
        return httpx.Response(200, json=body)

    return httpx.MockTransport(handler)


@pytest.mark.asyncio
async def test_list_dept_v2_without_dept_id_loads_org():
    from app.plugins.ecology10.pojo.dept.params.DeptListParam import DeptListParam
    from app.plugins.ecology10.service.DeptService import DeptService

    rec: dict = {}
    transport = _transport(
        rec,
        {
            "message": {"errcode": "0"},
            "department": [
                {
                    "id": "1",
                    "name": "总部",
                    "parent": {"id": "0", "name": "根"},
                },
                {"id": "2", "name": "财务部", "code": "FIN"},
            ],
        },
    )
    result = await DeptService.listDeptV2(
        DeptListParam(accessToken="tok"),
        "https://oa.example/papi/openapi",
        {},
        transport=transport,
    )
    assert rec["method"] == "GET"
    assert rec["url"].startswith("https://oa.example/papi/openapi/department/v2/list")
    assert rec["params"]["access_token"] == "tok"
    assert "depid" not in rec["params"]
    assert result.department is not None
    assert result.department[0].name == "总部"
    assert result.department[0].parent is not None
    assert result.department[0].parent.name == "根"
    assert result.department[1].code == "FIN"


@pytest.mark.asyncio
async def test_list_dept_v2_passes_filter_params():
    from app.plugins.ecology10.pojo.dept.params.DeptListParam import DeptListParam
    from app.plugins.ecology10.service.DeptService import DeptService

    rec: dict = {}
    transport = _transport(rec, {"message": {"errcode": "0"}, "department": []})
    await DeptService.listDeptV2(
        DeptListParam(accessToken="tok", deptId=9, status="1", isDelete="0"),
        "https://h/",
        {},
        transport=transport,
    )
    assert rec["params"]["depid"] == "9"
    assert rec["params"]["status"] == "1"
    assert rec["params"]["isDelete"] == "0"
    assert rec["url"].startswith("https://h/department/v2/list")


def test_dept_service_only_lists_departments():
    from app.plugins.ecology10.service.DeptService import DeptService

    public = {
        name
        for name in dir(DeptService)
        if not name.startswith("_") and callable(getattr(DeptService, name))
    }
    assert public == {"listDeptV2"}
