"""iPhone 桌面图标合成参数的归一化契约。

背景：桌面图标由浏览器按参数合成，参数存在 `branding.apple_touch_icon` 配置里。
这些参数来自表单（字符串）、也可能来自库里的旧 JSON，还必须能容忍手改配置——
所以归一化必须「逐字段回退」而不是整组丢弃：管理员调好的缩放不该因为颜色写错就一起没了。
"""

import pytest

from app.services.branding_settings_service import (
    DEFAULT_APPLE_TOUCH_PARAMS,
    normalize_apple_touch_params,
    parse_apple_touch_params,
    serialize_apple_touch_params,
)

pytestmark = pytest.mark.no_infrastructure


def test_defaults_match_the_documented_defaults():
    assert DEFAULT_APPLE_TOUCH_PARAMS == {
        "scale": 0.72,
        "background": "gradient",
        "color1": "#4c4ce6",
        "color2": "#4464ee",
        "gradient": True,
    }


def test_scale_is_clamped_and_rounded():
    assert normalize_apple_touch_params({"scale": 2})["scale"] == 1.0
    assert normalize_apple_touch_params({"scale": 0.1})["scale"] == 0.5
    assert normalize_apple_touch_params({"scale": "0.834"})["scale"] == 0.83
    # 非法数值回退默认，不整组丢弃
    assert normalize_apple_touch_params({"scale": "abc", "background": "custom"}) == {
        **DEFAULT_APPLE_TOUCH_PARAMS,
        "background": "custom",
    }


def test_background_only_accepts_known_modes():
    for mode in ("gradient", "white", "black", "cover", "custom"):
        assert normalize_apple_touch_params({"background": mode})["background"] == mode
    assert normalize_apple_touch_params({"background": "rainbow"})["background"] == "gradient"
    assert normalize_apple_touch_params({"background": "  WHITE  "})["background"] == "white"


def test_colors_are_validated_and_lowercased():
    params = normalize_apple_touch_params({"color1": "#ABCDEF", "color2": "red"})
    assert params["color1"] == "#abcdef"
    assert params["color2"] == DEFAULT_APPLE_TOUCH_PARAMS["color2"]


def test_gradient_flag_accepts_form_strings():
    assert normalize_apple_touch_params({"gradient": "false"})["gradient"] is False
    assert normalize_apple_touch_params({"gradient": "0"})["gradient"] is False
    assert normalize_apple_touch_params({"gradient": "true"})["gradient"] is True
    assert normalize_apple_touch_params({})["gradient"] is True


def test_parse_falls_back_on_empty_and_broken_payloads():
    assert parse_apple_touch_params("") == DEFAULT_APPLE_TOUCH_PARAMS
    assert parse_apple_touch_params(None) == DEFAULT_APPLE_TOUCH_PARAMS
    assert parse_apple_touch_params("{not json") == DEFAULT_APPLE_TOUCH_PARAMS
    assert parse_apple_touch_params("[1,2,3]") == DEFAULT_APPLE_TOUCH_PARAMS
    assert parse_apple_touch_params({"scale": 0.9})["scale"] == 0.9


def test_serialize_is_stable_and_round_trips():
    raw = {"background": "custom", "scale": 0.8, "color1": "#123456", "gradient": False}
    serialized = serialize_apple_touch_params(raw)
    # sort_keys：同一个参数集合永远序列化成同一个字符串，避免无意义的历史记录
    assert serialized == '{"background": "custom", "color1": "#123456", "color2": "#4464ee", "gradient": false, "scale": 0.8}'
    assert parse_apple_touch_params(serialized) == normalize_apple_touch_params(raw)
