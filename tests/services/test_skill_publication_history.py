"""技能发布历史：把版本行展开成审核时间线。

背景：平台技能的发布谱系本来就被完整记在 ``skill_publication_versions`` 里
（提交人/时间、审核人/时间/意见、发布/下架/撤销时间），但对外只有「当前状态」——
待审队列只列 PENDING、已发布列表只列当前线上版本、我的技能摘要只取最新一条。
于是作者看不到自己上一版为什么被拒、管理员也查不到某次下架是谁操作、理由是什么。
这里补的是**只读**的历史出口，不新增表、不改状态机。

拆成纯函数 ``build_publication_events`` 与查询编排 ``get_publication_history`` 两层，
是为了让状态映射（哪些状态产生哪些事件、什么时间点、意见字段取自哪里）能用普通单测
锁死，不必每次都搭数据库替身。
"""

from datetime import datetime
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from app.services.skill_publication_service import (
    PublicationNotFoundError,
    build_publication_events,
    get_publication_history,
)

pytestmark = pytest.mark.no_infrastructure


def _version(
    number: int,
    status: str,
    *,
    submitted_at: datetime | None = None,
    submitted_by: int | None = 7,
    reviewed_at: datetime | None = None,
    reviewed_by: int | None = None,
    review_comment: str | None = None,
    published_at: datetime | None = None,
    withdrawn_at: datetime | None = None,
    withdrawn_by: int | None = None,
    file_count: int = 3,
    total_size: int = 12700,
    sha: str = "a3f9c1d0",
):
    return SimpleNamespace(
        id=f"version-{number}",
        publication_id="publication-1",
        version_number=number,
        status=status,
        submitted_by=submitted_by,
        submitted_at=submitted_at or datetime(2026, 11, 1, 10, 0),
        reviewed_by=reviewed_by,
        reviewed_at=reviewed_at,
        review_comment=review_comment,
        published_at=published_at,
        withdrawn_by=withdrawn_by,
        withdrawn_at=withdrawn_at,
        file_count=file_count,
        total_size=total_size,
        content_sha256=sha,
    )


MEMBERS = {1: "陈立", 7: "林晓", 9: "周敏"}


def test_build_events_expands_each_version_into_lifecycle_events():
    """一次提交 + 一次通过 = 两条事件；同一版本的两个动作不能合并成一条。"""
    versions = [
        _version(
            1,
            "APPROVED",
            submitted_at=datetime(2026, 11, 4, 20, 15),
            reviewed_by=9,
            reviewed_at=datetime(2026, 11, 5, 11, 0),
            published_at=datetime(2026, 11, 5, 11, 0),
        )
    ]

    events = build_publication_events(versions, members=MEMBERS)

    assert [e["action"] for e in events] == ["APPROVED", "SUBMITTED"]
    approved, submitted = events
    assert approved["version_number"] == 1
    assert approved["at"] == "2026-11-05T11:00:00"
    assert approved["actor_id"] == 9
    assert approved["actor_name"] == "周敏"
    assert approved["actor_role"] == "审核员"
    assert approved["comment"] is None

    assert submitted["at"] == "2026-11-04T20:15:00"
    assert submitted["actor_id"] == 7
    assert submitted["actor_name"] == "林晓"
    assert submitted["actor_role"] == "作者"
    # 快照元数据要跟着提交事件走，历史里才说得出「当时提了多少文件」
    assert submitted["file_count"] == 3
    assert submitted["total_size"] == 12700
    assert submitted["content_sha256"] == "a3f9c1d0"


def test_rejected_version_carries_review_comment_and_keeps_submission():
    versions = [
        _version(
            2,
            "REJECTED",
            submitted_at=datetime(2026, 11, 20, 10, 5),
            reviewed_by=9,
            reviewed_at=datetime(2026, 11, 20, 16, 40),
            review_comment="SKILL.md 没有写清触发条件",
        )
    ]

    events = build_publication_events(versions, members=MEMBERS)

    assert [e["action"] for e in events] == ["REJECTED", "SUBMITTED"]
    rejected = events[0]
    assert rejected["comment"] == "SKILL.md 没有写清触发条件"
    assert rejected["at"] == "2026-11-20T16:40:00"
    assert rejected["actor_name"] == "周敏"


def test_withdrawn_version_is_attributed_to_the_author_not_a_reviewer():
    versions = [
        _version(
            1,
            "WITHDRAWN",
            submitted_at=datetime(2026, 10, 30, 15, 42),
            reviewed_by=None,
            withdrawn_by=7,
            withdrawn_at=datetime(2026, 10, 30, 16, 20),
        )
    ]

    events = build_publication_events(versions, members=MEMBERS)

    assert [e["action"] for e in events] == ["WITHDRAWN", "SUBMITTED"]
    withdrawn = events[0]
    assert withdrawn["at"] == "2026-10-30T16:20:00"
    assert withdrawn["actor_id"] == 7
    assert withdrawn["actor_role"] == "作者"


def test_revoked_version_keeps_both_publish_and_revoke_events():
    """下架不是「抹掉这次发布」：历史里必须同时看得到它曾上线、以及何时被谁下架。"""
    versions = [
        _version(
            3,
            "REVOKED",
            submitted_at=datetime(2026, 11, 10, 18, 12),
            reviewed_by=1,
            reviewed_at=datetime(2026, 11, 28, 16, 42),
            published_at=datetime(2026, 11, 12, 9, 30),
            review_comment="scripts/fetch.py 里写死了内网地址",
        )
    ]

    events = build_publication_events(versions, members=MEMBERS)
    actions = [e["action"] for e in events]

    assert actions == ["REVOKED", "APPROVED", "SUBMITTED"]
    revoked, approved, submitted = events
    assert revoked["at"] == "2026-11-28T16:42:00"
    assert revoked["actor_name"] == "陈立"
    assert revoked["actor_role"] == "管理员"
    assert revoked["comment"] == "scripts/fetch.py 里写死了内网地址"
    # 通过事件取发布时刻，不是下架时刻
    assert approved["at"] == "2026-11-12T09:30:00"
    assert submitted["at"] == "2026-11-10T18:12:00"


def test_superseded_version_still_reports_its_publish_event():
    """被新版本取代的历史版本，仍要能在时间线里看到它曾经上线过。"""
    versions = [
        _version(
            2,
            "SUPERSEDED",
            submitted_at=datetime(2026, 11, 4, 20, 15),
            reviewed_by=9,
            reviewed_at=datetime(2026, 11, 5, 11, 0),
            published_at=datetime(2026, 11, 5, 11, 0),
        ),
        _version(
            3,
            "APPROVED",
            submitted_at=datetime(2026, 11, 10, 18, 12),
            reviewed_by=9,
            reviewed_at=datetime(2026, 11, 12, 9, 30),
            published_at=datetime(2026, 11, 12, 9, 30),
        ),
    ]

    events = build_publication_events(versions, members=MEMBERS)

    assert [e["action"] for e in events] == [
        "APPROVED",   # v3
        "SUBMITTED",  # v3
        "APPROVED",   # v2（已被取代，但发布事实保留）
        "SUBMITTED",  # v2
    ]
    assert [e["version_number"] for e in events] == [3, 3, 2, 2]


def test_deleted_actor_falls_back_to_placeholder_name():
    """用户被删后外键置 NULL / 查不到：历史不能因此 500，也不能显示空白操作人。"""
    versions = [
        _version(
            2,
            "REJECTED",
            reviewed_by=404,
            reviewed_at=datetime(2026, 11, 20, 16, 40),
            review_comment="缺少触发条件",
        ),
    ]

    events = build_publication_events(versions, members=MEMBERS)

    assert events[0]["actor_name"] == "已注销用户"
    assert events[0]["actor_id"] == 404
    assert events[1]["actor_name"] == "林晓"


def test_pending_version_only_has_submission_event():
    versions = [_version(4, "PENDING", submitted_at=datetime(2026, 11, 20, 10, 5))]

    events = build_publication_events(versions, members=MEMBERS)

    assert [e["action"] for e in events] == ["SUBMITTED"]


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


def _publication():
    return SimpleNamespace(
        id="publication-1",
        source_user_id=7,
        source_personal_skill_id="data-report-helper",
        platform_skill_id="report-helper",
        name="报表助手",
        description="报表",
        current_version=None,
        status="UNPUBLISHED",
    )


@pytest.mark.asyncio
async def test_get_publication_history_returns_lineage_summary_and_events():
    publication = _publication()
    versions = [
        _version(3, "REVOKED", published_at=datetime(2026, 11, 12, 9, 30),
                 reviewed_by=1, reviewed_at=datetime(2026, 11, 28, 16, 42),
                 review_comment="内网地址"),
    ]
    session = _FakeDbSession(
        _FakeResult([publication]),  # 谱系查询
        _FakeResult(versions),       # 版本查询
        _FakeResult([(1, "陈立", "chenli"), (7, "林晓", "linxiao")]),  # 用户查询
    )

    data = await get_publication_history(session, user_id=7, skill_id="data-report-helper")

    assert data["publication_id"] == "publication-1"
    assert data["skill_id"] == "data-report-helper"
    assert data["platform_skill_id"] == "report-helper"
    assert data["name"] == "报表助手"
    assert data["current_version"] is None
    assert data["pending_version"] is None
    assert [e["action"] for e in data["events"]] == ["REVOKED", "APPROVED", "SUBMITTED"]
    assert data["events"][0]["actor_name"] == "陈立"


@pytest.mark.asyncio
async def test_get_publication_history_reports_missing_lineage():
    session = _FakeDbSession(_FakeResult([]))

    with pytest.raises(PublicationNotFoundError):
        await get_publication_history(session, user_id=7, skill_id="nope")


@pytest.mark.asyncio
async def test_get_publication_history_resolves_user_display_name():
    """没有 real_name 时退回登录名，不能返回空字符串。"""
    publication = _publication()
    versions = [_version(1, "PENDING")]
    session = _FakeDbSession(
        _FakeResult([publication]),
        _FakeResult(versions),
        _FakeResult([(7, None, "linxiao")]),
    )

    data = await get_publication_history(session, user_id=7, skill_id="data-report-helper")

    assert data["events"][0]["actor_name"] == "linxiao"


def test_revoked_version_does_not_attribute_publish_to_the_revoker():
    """下架会覆盖 reviewed_by / reviewed_at，不能因此把「审核通过」算到下架人头上。

    revoke 的实现是就地改写同一行的 reviewed_by/at（没有单独的 revoked 列），
    于是版本一旦被下架，它的「审核人」就变成了下架管理员。时间线如果照抄这两列，
    会把「周敏审核通过」显示成「陈立审核通过」—— 这是错误归因，比缺信息更糟。
    正确做法：下架后该版本的通过事件不再声称操作人，并明确说明记录已被覆盖。
    """
    versions = [
        _version(
            3,
            "REVOKED",
            submitted_at=datetime(2026, 11, 10, 18, 12),
            reviewed_by=1,  # 下架后这里是下架人（陈立），不是审核人（周敏）
            reviewed_at=datetime(2026, 11, 28, 16, 42),
            published_at=datetime(2026, 11, 12, 9, 30),
            review_comment="内网地址",
        )
    ]

    events = build_publication_events(versions, members=MEMBERS)
    approved = next(e for e in events if e["action"] == "APPROVED")
    revoked = next(e for e in events if e["action"] == "REVOKED")

    assert approved["actor_id"] is None
    assert approved["actor_name"] == "—"
    assert approved["note"] and "覆盖" in approved["note"]
    # 下架事件本身的操作人仍然是真实的下架管理员
    assert revoked["actor_id"] == 1
    assert revoked["actor_name"] == "陈立"


def test_revoked_event_without_actor_is_attributed_to_system():
    """删除账号触发的下架没有操作人：显示「系统」，不能显示成「已注销用户」。

    这与「提交人被删」不是同一件事：前者是系统动作，后者是操作者信息丢失。
    """
    versions = [
        _version(
            3,
            "REVOKED",
            submitted_at=datetime(2026, 11, 10, 18, 12),
            reviewed_by=None,  # management.py 删除账号时显式置空
            reviewed_at=datetime(2026, 11, 28, 16, 42),
            published_at=datetime(2026, 11, 12, 9, 30),
            review_comment="作者账号已删除，平台版本随之下架",
        )
    ]

    events = build_publication_events(versions, members=MEMBERS)
    revoked = next(e for e in events if e["action"] == "REVOKED")

    assert revoked["actor_id"] is None
    assert revoked["actor_name"] == "系统"
    assert revoked["actor_role"] == "系统"
