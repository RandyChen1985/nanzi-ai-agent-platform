"""已发布谱系列表：管理员要能查已下架技能的发布历史。

背景：``list_published_publications`` 只返回**当前在线**版本，技能一下架就从
「已发布 / 下架管理」列表消失——作者能在「我的技能」里看自己的历史，管理员却
再也找不到那条谱系，等于「历史发布记录保留」这句承诺没有入口。
这里补一个只读列表：列出**曾经发布过**的谱系（含已下架），并按谱系去重取最新版本。
"""

from datetime import datetime
from types import SimpleNamespace

import pytest

from app.services.skill_publication_service import list_publication_lineages

pytestmark = pytest.mark.no_infrastructure


class _FakeScalars:
    def __init__(self, rows):
        self._rows = list(rows)

    def all(self):
        return list(self._rows)

    def first(self):
        return self._rows[0] if self._rows else None


class _FakeResult:
    def __init__(self, rows):
        self._rows = list(rows)

    def scalars(self):
        return _FakeScalars(self._rows)

    def all(self):
        return list(self._rows)

    def first(self):
        return self._rows[0] if self._rows else None


class _FakeDbSession:
    def __init__(self, *results):
        self._results = list(results)

    async def execute(self, *_args, **_kwargs):
        return self._results.pop(0) if self._results else _FakeResult([])


def _publication(publication_id: str, *, name: str, current_version=None, platform_id=None):
    return SimpleNamespace(
        id=publication_id,
        source_user_id=7,
        source_personal_skill_id=f"skill-{publication_id}",
        platform_skill_id=platform_id,
        name=name,
        description="desc",
        current_version=current_version,
        status="PUBLISHED" if current_version else "UNPUBLISHED",
        revoked_at=None,
        revoked_by=None,
    )


def _version(
    number: int,
    status: str,
    *,
    published_at=None,
    reviewed_by=9,
    withdrawn_at=None,
    file_count=3,
    total_size=12000,
):
    return SimpleNamespace(
        id=f"version-{number}",
        version_number=number,
        status=status,
        published_at=published_at or datetime(2026, 11, 12, 9, 30),
        reviewed_at=datetime(2026, 11, 12, 9, 30),
        review_comment=None,
        submitted_by=7,
        reviewed_by=reviewed_by,
        withdrawn_by=None,
        withdrawn_at=withdrawn_at,
        file_count=file_count,
        total_size=total_size,
        content_sha256="a3f9c1d0",
    )


@pytest.mark.asyncio
async def test_lineages_include_revoked_and_online_with_status():
    online_pub = _publication("pub-online", name="周报摘要", current_version=1, platform_id="weekly-digest")
    revoked_pub = _publication("pub-revoked", name="报表助手", current_version=None, platform_id="report-helper")
    rows = [
        (_version(1, "APPROVED"), online_pub),
        (_version(3, "REVOKED"), revoked_pub),
    ]
    session = _FakeDbSession(_FakeResult(rows))

    items = await list_publication_lineages(session)

    assert [item["publication_id"] for item in items] == ["pub-online", "pub-revoked"]
    online, revoked = items
    assert online["publication_status"] == "PUBLISHED"
    assert revoked["publication_status"] == "REVOKED"
    # 已下架谱系仍要带上平台技能 ID 与最后发布时间，历史抽屉和列表都要用
    assert revoked["platform_skill_id"] == "report-helper"
    assert revoked["published_at"] == "2026-11-12T09:30:00"


@pytest.mark.asyncio
async def test_lineages_keep_only_latest_version_per_publication():
    """同一谱系有多个历史版本时，列表只留最新的一条（版本号最大）。"""
    publication = _publication("pub-1", name="报表助手", current_version=3, platform_id="report-helper")
    rows = [
        (_version(3, "APPROVED"), publication),
        (_version(2, "SUPERSEDED"), publication),
        (_version(1, "SUPERSEDED"), publication),
    ]
    session = _FakeDbSession(_FakeResult(rows))

    items = await list_publication_lineages(session)

    assert len(items) == 1
    assert items[0]["version_number"] == 3
    assert items[0]["publication_status"] == "PUBLISHED"
