"""iPhone 桌面图标上传端点的行为契约（不连库、不连网络）。

覆盖 review 里点出的几条真实风险：
- 带合成图上传时参数与图同时落库（参数被归一化）；
- 只提交合成图（改参数 / 老数据补生成）时 scale 越界被夹取；
- 非 PNG 的合成图必须 400（防止有人把 SVG/JPEG 塞进 iOS 桌面图标路径）；
- **没带合成图时既不写参数、也不删旧图**：这条分支几乎只在浏览器合成失败时出现，
  为它删掉一张正在生效的桌面图标，等于让 iOS 立刻退回默认图。
"""

import io
from unittest.mock import AsyncMock

import pytest
from starlette.datastructures import Headers, UploadFile

from app.api.portal.endpoints import system as sys_ep
from app.services.branding_settings_service import DEFAULT_APPLE_TOUCH_PARAMS, BrandingSettingsService

pytestmark = pytest.mark.no_infrastructure

PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 64
STORED_PARAMS = {
    "scale": 0.6,
    "background": "custom",
    "color1": "#112233",
    "color2": "#445566",
    "gradient": False,
}


def _upload(name: str, content: bytes = PNG, ctype: str = "image/png") -> UploadFile:
    return UploadFile(filename=name, file=io.BytesIO(content), headers=Headers({"content-type": ctype}))


@pytest.fixture()
def env(tmp_path, monkeypatch):
    branding_dir = tmp_path / "branding"
    branding_dir.mkdir()
    monkeypatch.setattr(sys_ep, "BRANDING_UPLOAD_DIR", str(branding_dir))

    save_mock = AsyncMock(return_value=DEFAULT_APPLE_TOUCH_PARAMS)
    raw_mock = AsyncMock(return_value={
        "enabled": True,
        "icon_url": "/branding/icon.png?t=1",
        "product_name": "x",
        "login_subtitle": "",
        "hide_login_sso": False,
        "hide_version_link": False,
        "contact_markdown": "",
        "copyright_text": "",
        "default_agent_name": "x",
        "apple_touch_icon_params": STORED_PARAMS,
    })
    monkeypatch.setattr(BrandingSettingsService, "save_apple_touch_params", save_mock)
    monkeypatch.setattr(BrandingSettingsService, "get_raw_settings", raw_mock)
    return {"dir": branding_dir, "save": save_mock, "raw": raw_mock}


@pytest.mark.asyncio
async def test_upload_with_composed_icon_persists_image_and_normalized_params(env):
    result = await sys_ep.upload_branding_icon(
        file=_upload("icon.png"),
        apple_touch_icon=_upload("apple-touch-icon.png"),
        apple_touch_scale="0.8",
        apple_touch_background="custom",
        apple_touch_color1="#ABCDEF",
        apple_touch_color2=None,
        apple_touch_gradient="false",
        user={"user_name": "tester"},
    )

    saved_params = env["save"].await_args.args[0]
    assert saved_params["scale"] == 0.8
    assert saved_params["background"] == "custom"
    assert saved_params["color1"] == "#abcdef", "颜色统一小写"
    assert saved_params["gradient"] is False
    assert result["apple_touch_icon"] is True
    assert result["apple_touch_icon_url"].startswith("/branding/icon-apple-touch.png?v=")
    assert sorted(path.name for path in env["dir"].iterdir()) == ["icon-apple-touch.png", "icon.png"]


@pytest.mark.asyncio
async def test_apple_touch_only_endpoint_clamps_out_of_range_scale(env):
    result = await sys_ep.upload_apple_touch_icon(
        apple_touch_icon=_upload("apple-touch-icon.png"),
        apple_touch_scale="1.5",
        apple_touch_background="white",
        apple_touch_color1=None,
        apple_touch_color2=None,
        apple_touch_gradient=None,
        user={"user_name": "tester"},
    )

    assert result["apple_touch_icon_params"]["scale"] == 1.0
    assert result["apple_touch_icon_params"]["background"] == "white"
    assert (env["dir"] / "icon-apple-touch.png").is_file()


@pytest.mark.asyncio
async def test_apple_touch_only_endpoint_rejects_non_png(env):
    with pytest.raises(Exception) as excinfo:
        await sys_ep.upload_apple_touch_icon(
            apple_touch_icon=_upload("x.jpg", ctype="image/jpeg"),
            apple_touch_scale=None,
            apple_touch_background=None,
            apple_touch_color1=None,
            apple_touch_color2=None,
            apple_touch_gradient=None,
            user={"user_name": "tester"},
        )
    assert getattr(excinfo.value, "status_code", None) == 400
    assert not (env["dir"] / "icon-apple-touch.png").exists()


@pytest.mark.asyncio
async def test_upload_without_composed_icon_keeps_previous_icon_and_params(env):
    previous = env["dir"] / "icon-apple-touch.png"
    previous.write_bytes(b"PREVIOUS-ICON")

    result = await sys_ep.upload_branding_icon(
        file=_upload("icon.png"),
        apple_touch_icon=None,
        apple_touch_scale=None,
        apple_touch_background=None,
        apple_touch_color1=None,
        apple_touch_color2=None,
        apple_touch_gradient=None,
        user={"user_name": "tester"},
    )

    assert env["save"].await_count == 0, "没带合成图时不得写参数"
    assert previous.read_bytes() == b"PREVIOUS-ICON", "瞬时合成失败不能毁掉正在生效的桌面图标"
    # 响应回显「已存储」的参数，而不是表单默认值，避免前端把本地调好的参数冲掉
    assert result["apple_touch_icon_params"] == STORED_PARAMS
    assert result["apple_touch_icon"] is False
