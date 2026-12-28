"""定时任务 config 入参收敛：approval_mode 校验与归一化。"""

from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException

from app.api.v1.endpoints.tasks import _sanitize_task_config


pytestmark = pytest.mark.no_infrastructure


@pytest.mark.asyncio
async def test_sanitize_task_config_normalizes_valid_approval_mode():
    db = AsyncMock()
    owner = {"user_id": 1, "role": "user"}

    for raw, expected in (
        ("unattended", "unattended"),
        ("  UNATTENDED ", "unattended"),
        ("ASK", "ask"),
        (" Allow ", "allow"),
        ("DeNy", "deny"),
    ):
        result = await _sanitize_task_config(db, owner, {"approval_mode": raw})
        assert result["approval_mode"] == expected


@pytest.mark.asyncio
@pytest.mark.parametrize("raw", [None, "", "   "])
async def test_sanitize_task_config_pops_blank_approval_mode(raw):
    db = AsyncMock()
    owner = {"user_id": 1, "role": "user"}

    result = await _sanitize_task_config(db, owner, {"approval_mode": raw, "model": "m1"})

    assert "approval_mode" not in result
    assert result["model"] == "m1"


@pytest.mark.asyncio
@pytest.mark.parametrize("raw", ["bogus", "auto", False, 0, 123, ["ask"], {"mode": "ask"}])
async def test_sanitize_task_config_rejects_invalid_approval_mode(raw):
    db = AsyncMock()
    owner = {"user_id": 1, "role": "user"}

    with pytest.raises(HTTPException) as exc:
        await _sanitize_task_config(db, owner, {"approval_mode": raw})

    assert exc.value.status_code == 400
    assert "approval_mode" in str(exc.value.detail)


@pytest.mark.asyncio
@pytest.mark.parametrize("legacy_raw", ["bogus", "auto", False, 0, 123])
async def test_sanitize_task_config_converges_unchanged_legacy_dirty_approval_mode(legacy_raw):
    """更新历史老脏任务且未改动 approval_mode 时，安全收敛为 'ask' 放行保存。"""
    db = AsyncMock()
    owner = {"user_id": 1, "role": "user"}

    result = await _sanitize_task_config(
        db,
        owner,
        {"approval_mode": legacy_raw, "model": "m2"},
        existing_config={"approval_mode": legacy_raw, "model": "m1"},
    )

    assert result["approval_mode"] == "ask"
    assert result["model"] == "m2"


@pytest.mark.asyncio
async def test_sanitize_task_config_still_rejects_changed_invalid_approval_mode_on_update():
    """更新任务时主动把 approval_mode 改成新的非法值（含 0 vs False 类型不同）依然严格 400。"""
    db = AsyncMock()
    owner = {"user_id": 1, "role": "user"}

    for existing_val, submitted_val in (
        ("legacy_bad", "new_bad"),
        ("ask", "bogus"),
        (0, False),
        (False, 0),
    ):
        with pytest.raises(HTTPException) as exc:
            await _sanitize_task_config(
                db,
                owner,
                {"approval_mode": submitted_val},
                existing_config={"approval_mode": existing_val},
            )
        assert exc.value.status_code == 400
        assert "approval_mode" in str(exc.value.detail)


@pytest.mark.asyncio
@pytest.mark.parametrize("existing_mode", ["ask", "deny", "allow", "unattended"])
async def test_sanitize_task_config_preserves_existing_approval_mode_when_omitted_on_patch(
    existing_mode,
):
    """整包 PATCH 省略 approval_mode 时不能把已有安全档位静默删成新默认。"""
    db = AsyncMock()
    owner = {"user_id": 1, "role": "user"}

    result = await _sanitize_task_config(
        db,
        owner,
        {"model": "m2"},
        existing_config={"approval_mode": existing_mode, "model": "m1"},
    )

    assert result["approval_mode"] == existing_mode
    assert result["model"] == "m2"


@pytest.mark.asyncio
@pytest.mark.parametrize("submitted", [None, "", "   "])
async def test_sanitize_task_config_explicit_blank_approval_mode_resets_existing(submitted):
    db = AsyncMock()
    owner = {"user_id": 1, "role": "user"}

    result = await _sanitize_task_config(
        db,
        owner,
        {"approval_mode": submitted, "model": "m2"},
        existing_config={"approval_mode": "ask", "model": "m1"},
    )

    assert "approval_mode" not in result
    assert result["model"] == "m2"


@pytest.mark.asyncio
@pytest.mark.parametrize("legacy_raw", ["bogus", False, 0])
async def test_sanitize_task_config_omitted_patch_converges_existing_legacy_dirty_mode(
    legacy_raw,
):
    db = AsyncMock()
    owner = {"user_id": 1, "role": "user"}

    result = await _sanitize_task_config(
        db,
        owner,
        {"model": "m2"},
        existing_config={"approval_mode": legacy_raw, "model": "m1"},
    )

    assert result["approval_mode"] == "ask"
