"""P1：delete_user 不得抹掉其他管理员的 revoked_by 审计；谱系/版本查询需行锁。

旧实现把 ``publication.revoked_by = None`` 写在 ``if`` 外面：删除一个作者账号时，
会连坐清掉其他管理员此前对该发布的下架人记录；另外并发审批/下架与删用户之间
没有行锁，双方可能基于旧状态互相覆盖。
"""

from __future__ import annotations

import re
from datetime import datetime
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest

pytestmark = pytest.mark.no_infrastructure

ROOT = Path(__file__).resolve().parents[3]
MANAGEMENT = ROOT / "app/api/portal/endpoints/management.py"


def _delete_user_body() -> str:
    source = MANAGEMENT.read_text(encoding="utf-8")
    return source.split("async def delete_user(", 1)[1].split("\n@router.", 1)[0]


def test_delete_user_locks_publication_and_version_queries():
    body = _delete_user_body()
    code_only = "\n".join(line.split("#", 1)[0] for line in body.splitlines())
    flat = re.sub(r"\s+", "", code_only)
    assert (
        "select(SkillPublication).where(SkillPublication.source_user_id==user_id)"
        ".with_for_update()" in flat
    )
    assert (
        "select(SkillPublicationVersion).where("
        "SkillPublicationVersion.publication_id==publication.id).with_for_update()"
        in flat
    )


class _EmptyScalars:
    def all(self):
        return []

    def first(self):
        return None


class _EmptyResult:
    def scalars(self):
        return _EmptyScalars()

    def scalar(self):
        return 0

    def scalar_one_or_none(self):
        return None


class _RowsScalars:
    def __init__(self, rows):
        self._rows = rows

    def all(self):
        return list(self._rows)


class _RowsResult:
    def __init__(self, rows):
        self._rows = rows

    def scalars(self):
        return _RowsScalars(self._rows)


async def _run_delete_user(publications):
    from app.api.portal.endpoints import management as management_endpoint
    from app.services.auth_service import AuthService
    from app.services.permission_service import PermissionService
    from app.models.user import User

    user = User(id=42, user_name="author42", role="user", api_key_hash="hash-42")

    async def _execute(stmt, *args, **kwargs):
        sql = str(stmt)
        if "FROM skill_publications" in sql and "skill_publication_versions" not in sql:
            return _RowsResult(publications)
        if "FROM skill_publication_versions" in sql:
            return _RowsResult([])
        return _EmptyResult()

    db = MagicMock()
    db.execute = AsyncMock(side_effect=_execute)
    db.get = AsyncMock(return_value=user)
    db.flush = AsyncMock()
    db.delete = AsyncMock()
    db.commit = AsyncMock()

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(AuthService, "invalidate_user_auth_cache", AsyncMock())
        mp.setattr(
            PermissionService,
            "invalidate_cached_permissions_for_users",
            AsyncMock(),
        )
        await management_endpoint.delete_user(
            user_id=42, admin={"user_id": 1}, db=db
        )
    return user


@pytest.mark.asyncio
async def test_delete_user_preserves_other_admins_revoke_audit():
    from app.models.skill_publication import SkillPublication

    publication = SkillPublication(
        id="p-historical",
        source_user_id=42,
        source_personal_skill_id="old-skill",
        name="old-skill",
        status="UNPUBLISHED",
        current_version=None,
        revoked_at=datetime(2026, 1, 2, 3, 4, 5),
        revoked_by=99,
    )

    await _run_delete_user([publication])

    assert publication.source_user_id is None
    assert publication.revoked_by == 99, "不能清掉其他管理员此前下架的操作人记录"


@pytest.mark.asyncio
async def test_delete_user_clears_revoker_only_when_it_is_deleted_user():
    from app.models.skill_publication import SkillPublication

    publication = SkillPublication(
        id="p-self-revoked",
        source_user_id=42,
        source_personal_skill_id="old-skill",
        name="old-skill",
        status="UNPUBLISHED",
        current_version=None,
        revoked_at=datetime(2026, 1, 2, 3, 4, 5),
        revoked_by=42,
    )

    await _run_delete_user([publication])

    assert publication.revoked_by is None, "下架人就是要被删除的用户时必须为外键解绑"


@pytest.mark.asyncio
async def test_delete_user_clears_self_revoker_even_when_publication_is_pending_again():
    """重新提交会把状态改回 PENDING，但可能仍带着上一次自下架的 revoked_by；
    删用户时不能因为状态分支先行而漏掉这次外键解绑。"""
    from app.models.skill_publication import SkillPublication

    publication = SkillPublication(
        id="p-pending-resubmitted",
        source_user_id=42,
        source_personal_skill_id="old-skill",
        name="old-skill",
        status="PENDING",
        current_version=None,
        revoked_at=datetime(2026, 1, 2, 3, 4, 5),
        revoked_by=42,
    )

    await _run_delete_user([publication])

    assert publication.status == "UNPUBLISHED"
    assert publication.revoked_by is None


@pytest.mark.asyncio
async def test_delete_user_marks_newly_revoked_as_system_action():
    from app.models.skill_publication import SkillPublication

    publication = SkillPublication(
        id="p-online",
        source_user_id=42,
        source_personal_skill_id="live-skill",
        name="live-skill",
        status="PUBLISHED",
        current_version=1,
        revoked_by=99,
    )

    await _run_delete_user([publication])

    assert publication.status == "UNPUBLISHED"
    assert publication.current_version is None
    assert publication.revoked_at is not None
    # 本次是作者账号删除触发的系统下架，不指向任何用户（不能记成此前下架的管理员）
    assert publication.revoked_by is None
