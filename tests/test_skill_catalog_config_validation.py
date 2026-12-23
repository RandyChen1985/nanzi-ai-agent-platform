"""系统配置 › 上下文管理 › 技能目录：三个预算参数的写入校验。

读取侧 ``resolve_skill_catalog_policy`` 会把非法值回退默认、越界值钳到安全范围；
但如果没有写入校验，管理员就会看到「保存成功」，实际运行的却是另一套值。
这三个键经系统配置页可改，也可能被 PATCH /api/portal/system/configs 直接写入。
"""

import pytest

from app.services.config_service import validate_config_update


@pytest.mark.parametrize(
    "key,values",
    [
        ("skill_catalog_max_chars", ["800", "4000", "20000", " 4096 "]),
        ("skill_catalog_desc_chars", ["20", "100", "500", " 80 "]),
        ("skill_catalog_max_entries", ["1", "50", "200", " 30 "]),
    ],
)
def test_skill_catalog_settings_accept_in_range_integers(key, values):
    for value in values:
        validate_config_update(key, value)


@pytest.mark.parametrize(
    "key,value",
    [
        ("skill_catalog_max_chars", "799"),
        ("skill_catalog_max_chars", "20001"),
        ("skill_catalog_desc_chars", "19"),
        ("skill_catalog_desc_chars", "501"),
        ("skill_catalog_max_entries", "0"),
        ("skill_catalog_max_entries", "201"),
    ],
)
def test_skill_catalog_settings_reject_out_of_range(key, value):
    with pytest.raises(ValueError):
        validate_config_update(key, value)


@pytest.mark.parametrize(
    "key",
    [
        "skill_catalog_max_chars",
        "skill_catalog_desc_chars",
        "skill_catalog_max_entries",
    ],
)
@pytest.mark.parametrize(
    "value",
    ["", "   ", "abc", "4k", "4000 字符", "4000.0", "1.5", "4000ms"],
)
def test_skill_catalog_settings_reject_non_integer(key, value):
    """系统配置页显示纯数字输入，但接口仍可能收到带单位、小数或空串。"""
    with pytest.raises(ValueError):
        validate_config_update(key, value)


@pytest.mark.asyncio
async def test_read_side_clamps_to_same_exact_boundaries(monkeypatch):
    """读写两侧共用边界；这里精确锁住 800/20/1 与 20000/500/200 两端。"""
    from app.services.ai.skills import catalog as catalog_module

    values = {
        "skill_catalog_max_chars": "1",
        "skill_catalog_desc_chars": "100000",
        "skill_catalog_max_entries": "100000",
    }

    async def low_get(key, default=None):
        return values.get(key, default)

    monkeypatch.setattr("app.services.config_service.ConfigService.get", low_get)
    assert await catalog_module.resolve_skill_catalog_policy() == {
        "max_chars": 800,
        "desc_chars": 500,
        "max_entries": 200,
    }

    values.update(
        {
            "skill_catalog_max_chars": "100000",
            "skill_catalog_desc_chars": "1",
            "skill_catalog_max_entries": "0",
        }
    )
    assert await catalog_module.resolve_skill_catalog_policy() == {
        "max_chars": 20000,
        "desc_chars": 20,
        "max_entries": 1,
    }
