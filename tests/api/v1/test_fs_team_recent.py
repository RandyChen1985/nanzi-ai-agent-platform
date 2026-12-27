from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest


pytestmark = pytest.mark.no_infrastructure


@pytest.mark.asyncio
async def test_team_recent_endpoint_returns_accessible_spaces_and_scanned_items(monkeypatch):
    from app.api.v1.endpoints import fs_team

    spaces = [
        SimpleNamespace(
            id="sp-brand", name="品牌内容中心", slug="brand", status=1, member_count=12
        ),
        SimpleNamespace(
            id="sp-disabled", name="已停用空间", slug="old", status=0, member_count=0
        ),
    ]
    list_spaces = AsyncMock(return_value=SimpleNamespace(data=SimpleNamespace(spaces=spaces)))
    captured = {}

    def fake_collect(scan_spaces, **kwargs):
        captured["spaces"] = scan_spaces
        captured.update(kwargs)
        return (
            [
                {
                    "space_id": "sp-brand",
                    "space_name": "品牌内容中心",
                    "name": "年度节奏.html",
                    "ref": "team/sp-brand/年度节奏.html",
                    "rel_path": "年度节奏.html",
                    "modified_at": "2026-12-27T07:00:00+08:00",
                }
            ],
            {"sp-brand": 3, "sp-disabled": 0},
            True,
            7,
        )

    monkeypatch.setattr(fs_team, "list_spaces", list_spaces)
    monkeypatch.setattr(fs_team, "collect_recent_team_files", fake_collect)

    response = await fs_team.list_team_recent(
        limit=15,
        days=5,
        space_id="sp-brand",
        keyword="年度",
        user_info={"user_id": 7},
        db=AsyncMock(),
    )
    data = response.data

    list_spaces.assert_awaited_once()
    assert list_spaces.await_args.kwargs["include_usage"] is False
    assert captured["limit"] == 15
    assert captured["days"] == 5
    assert captured["space_id"] == "sp-brand"
    assert captured["keyword"] == "年度"
    assert captured["user_info"] == {"user_id": 7}
    assert [space["id"] for space in captured["spaces"]] == ["sp-brand", "sp-disabled"]
    assert [space.id for space in data.spaces] == ["sp-brand"]
    assert data.spaces[0].recent_count == 3
    assert data.spaces[0].member_count == 12
    assert data.total == 7
    assert data.truncated is True
    assert data.days == 5
    assert data.items[0].name == "年度节奏.html"
    assert data.items[0].ref == "team/sp-brand/年度节奏.html"


def test_team_recent_route_is_registered():
    from app.api.v1.endpoints import fs_team

    paths = {route.path for route in fs_team.router.routes}
    assert "/team-spaces/recent" in paths
