"""FileService.downloadFileV2 与 Java SDK 契约。"""

from __future__ import annotations

import httpx
import pytest

pytestmark = pytest.mark.no_infrastructure


@pytest.mark.asyncio
async def test_download_file_v2_path_and_form():
    from app.plugins.ecology10.pojo.file.params.FileVo import FileVo
    from app.plugins.ecology10.service.FileService import FileService

    recorder: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        recorder["method"] = request.method
        recorder["url"] = str(request.url)
        recorder["params"] = dict(request.url.params)
        return httpx.Response(200, content=b"%PDF-demo")

    transport = httpx.MockTransport(handler)
    vo = FileVo(accessToken="tok", userid="u1", fileId="fid-1", module="workflow")
    data = await FileService.downloadFileV2(
        vo, "https://api.eteams.cn/", {}, transport=transport
    )
    assert recorder["method"] == "GET"
    assert "/api/file/v2/common/download/fid-1" in recorder["url"]
    assert recorder["params"]["access_token"] == "tok"
    assert recorder["params"]["userid"] == "u1"
    assert recorder["params"]["module"] == "workflow"
    assert data == b"%PDF-demo"
