"""契约：三条「把版本置为 REVOKED」的写路径都必须给出可信的操作人。

发布历史的读侧依赖一个约定：REVOKED 版本的 `reviewed_by` 指向**本次下架动作的操作人**
（而不是当初的审核人），删除账号这种系统动作则显式置 None。读侧据此把「审核通过」
事件里的操作人置空并附说明，避免把发布归因给下架管理员。

这个约定此前只被 `revoke_published_version` 遵守：

* `mark_platform_skill_publications_revoked`（删除平台技能）只写 reviewed_at；
* `management.py`（删除账号）只写 reviewed_at。

于是历史里「下架已发布版本」会显示原审核人，而「审核通过」又被误清空。这里把三条
写路径一起钉住，避免以后新增第四条时再漏。
"""

from pathlib import Path
from unittest.mock import patch

import pytest

ROOT = Path(__file__).resolve().parents[3]
SERVICE = ROOT / "app/services/skill_publication_service.py"
MANAGEMENT = ROOT / "app/api/portal/endpoints/management.py"

pytestmark = pytest.mark.no_infrastructure


def _source(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def test_manual_revoke_records_the_operator():
    """revoke_published_version：下架人写进 reviewed_by。"""
    source = _source(SERVICE)
    start = source.index("async def revoke_published_version(")
    end = source.index("async def mark_platform_skill_publications_revoked(")
    body = source[start:end]
    assert "version.reviewed_by = _user_id(reviewer)" in body


def test_deleting_platform_skill_records_the_operator():
    """删除平台技能同样是下架：操作人要写进 reviewed_by，不然历史会显示原审核人。"""
    source = _source(SERVICE)
    start = source.index("async def mark_platform_skill_publications_revoked(")
    end = source.index("async def list_active_platform_skills_for_personal_skill(")
    body = source[start:end]
    assert "version.reviewed_by = actor_user_id" in body


def test_deleting_account_marks_revoke_as_system_action():
    """删除账号是系统动作：reviewed_by 置 None（读侧显示「系统」），并留下可读原因。"""
    source = _source(MANAGEMENT)
    assert "version.reviewed_by = None" in source
    assert "作者账号已删除" in source


@pytest.mark.asyncio
async def test_revoke_endpoint_commits_main_state_before_cleanup():
    """下架的 flush 必须在引用清理之前提交。

    ``remove_skill_references`` 的异常分支会 ``session.rollback()``。若主状态还只在
    同一个未提交事务里，一次子步骤失败就会把 REVOKED/下架原因一起回滚；而目录已经
    删了。因此端点必须先落库主操作，再开始尽力而为的引用清理。
    """
    from app.api.portal.endpoints import skills as skills_endpoints

    events: list[str] = []

    async def _revoke(session, **kwargs):
        events.append("revoke")
        return {"platform_skill_id": "public-demo", "publication_status": "REVOKED"}

    async def _cleanup(session, **kwargs):
        events.append("cleanup")
        return {"synced": {}, "warnings": []}

    class _Session:
        async def commit(self):
            events.append("commit")

    with (
        patch.object(skills_endpoints, "revoke_published_version", new=_revoke),
        patch.object(skills_endpoints, "remove_skill_references", new=_cleanup),
    ):
        await skills_endpoints.revoke_skill_publication(
            "version-1",
            skills_endpoints.RevokePublicationRequest(comment="内容不合规"),
            {"user_id": 1, "user_name": "admin", "role": "admin"},
            _Session(),
        )

    assert events[:2] == ["revoke", "commit"]
    assert "cleanup" in events
