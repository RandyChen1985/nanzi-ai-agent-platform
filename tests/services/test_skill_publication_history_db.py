"""发布历史查询对真实 schema 的冒烟：SQL、字段映射、用户姓名 join。

纯函数与 fake session 覆盖不到「表名/列名写错、join 取错列」这类错误——
`select(User.id, User.real_name, User.user_name)` 在替身里永远是对的。
这里用真实库跑一遍最小谱系，造的数据带唯一前缀，跑完按 ID 删干净。
"""

import uuid
from datetime import datetime

import pytest
from sqlalchemy import delete, select

from app.models.skill_publication import SkillPublication, SkillPublicationVersion
from app.models.user import User
from app.services.skill_publication_service import get_publication_history


@pytest.fixture
async def lineage(db_session):
    """一条最小谱系：v1 被驳回，v2 审核中。"""
    suffix = uuid.uuid4().hex[:8]
    user = User(
        user_name=f"history_probe_{suffix}",
        real_name="林晓",
        api_key_hash=f"hash_{suffix}",
        api_key_encrypted=f"enc_{suffix}",
        role="user",
        status=1,
    )
    db_session.add(user)
    await db_session.flush()

    publication = SkillPublication(
        id=str(uuid.uuid4()),
        source_user_id=user.id,
        source_personal_skill_id=f"history-probe-{suffix}",
        name="报表助手",
        description="",
        status="PENDING",
        current_version=None,
    )
    db_session.add(publication)
    await db_session.flush()

    rejected = SkillPublicationVersion(
        id=str(uuid.uuid4()),
        publication_id=publication.id,
        version_number=1,
        status="REJECTED",
        snapshot_path="/tmp/does-not-matter",
        content_sha256="a" * 64,
        file_count=3,
        total_size=12700,
        submitted_by=user.id,
    )
    pending = SkillPublicationVersion(
        id=str(uuid.uuid4()),
        publication_id=publication.id,
        version_number=2,
        status="PENDING",
        snapshot_path="/tmp/does-not-matter",
        content_sha256="b" * 64,
        file_count=4,
        total_size=15800,
        submitted_by=user.id,
    )
    db_session.add_all([rejected, pending])
    await db_session.commit()

    yield {"user": user, "publication": publication}

    await db_session.execute(
        delete(SkillPublicationVersion).where(
            SkillPublicationVersion.publication_id == publication.id
        )
    )
    await db_session.execute(
        delete(SkillPublication).where(SkillPublication.id == publication.id)
    )
    await db_session.execute(delete(User).where(User.id == user.id))
    await db_session.commit()


async def test_history_reads_real_lineage_with_display_name(db_session, lineage):
    data = await get_publication_history(
        db_session,
        user_id=lineage["user"].id,
        skill_id=lineage["publication"].source_personal_skill_id,
    )

    assert data["publication_id"] == lineage["publication"].id
    assert data["skill_id"] == lineage["publication"].source_personal_skill_id
    assert data["name"] == "报表助手"
    assert data["pending_version"] == 2, "待审版本号要能直接给抽屉用"
    assert all(event["actor_name"] == "林晓" for event in data["events"])
    actions = [event["action"] for event in data["events"]]
    assert actions == ["SUBMITTED", "SUBMITTED"]


async def test_history_scoped_to_other_user_returns_not_found(db_session, lineage):
    from app.services.skill_publication_service import PublicationNotFoundError

    with pytest.raises(PublicationNotFoundError):
        await get_publication_history(
            db_session,
            user_id=lineage["user"].id + 999,
            skill_id=lineage["publication"].source_personal_skill_id,
        )


async def test_history_by_publication_id_ignores_author(db_session, lineage):
    """管理员按 publication_id 查，不传 user_id 也能读。"""
    data = await get_publication_history(
        db_session,
        publication_id=lineage["publication"].id,
    )

    assert data["publication_id"] == lineage["publication"].id
    assert len(data["events"]) == 2


@pytest.fixture
async def duplicate_lineages(db_session):
    """同一作者、同一 skill_id 存在两条谱系（历史脏数据 / 并发提交残留）。

    submit 会复用已有谱系，正常不会出现两条；但库上没有 (user_id, skill_id) 唯一约束，
    人工改库或早期并发可能留下重复。查历史必须稳定取「最近更新」的那条，不能返回随机的。
    """
    suffix = uuid.uuid4().hex[:8]
    user = User(
        user_name=f"history_dup_{suffix}",
        real_name="林晓",
        api_key_hash=f"hash_{suffix}",
        api_key_encrypted=f"enc_{suffix}",
        role="user",
        status=1,
    )
    db_session.add(user)
    await db_session.flush()

    skill_id = f"history-dup-{suffix}"
    older = SkillPublication(
        id=f"00000000-{suffix}-a",
        source_user_id=user.id,
        source_personal_skill_id=skill_id,
        name="旧谱系",
        description="",
        status="UNPUBLISHED",
        updated_at=datetime(2026, 1, 1, 10, 0),
    )
    newer = SkillPublication(
        id=f"ffffffff-{suffix}-b",
        source_user_id=user.id,
        source_personal_skill_id=skill_id,
        name="新谱系",
        description="",
        status="UNPUBLISHED",
        updated_at=datetime(2026, 2, 1, 10, 0),
    )
    db_session.add_all([older, newer])
    await db_session.commit()

    yield {"user": user, "skill_id": skill_id}

    for publication_id in (older.id, newer.id):
        await db_session.execute(
            delete(SkillPublication).where(SkillPublication.id == publication_id)
        )
    await db_session.execute(delete(User).where(User.id == user.id))
    await db_session.commit()


async def test_history_prefers_most_recently_updated_lineage(db_session, duplicate_lineages):
    data = await get_publication_history(
        db_session,
        user_id=duplicate_lineages["user"].id,
        skill_id=duplicate_lineages["skill_id"],
    )

    assert data["name"] == "新谱系", "重复谱系时必须取最近更新的那条，否则历史会随机串条"


@pytest.fixture
async def revoked_lineage(db_session):
    """一条已下架的谱系：曾经发布过 v2，之后被管理员下架。"""
    suffix = uuid.uuid4().hex[:8]
    user = User(
        user_name=f"history_revoked_{suffix}",
        real_name="林晓",
        api_key_hash=f"hash_{suffix}",
        api_key_encrypted=f"enc_{suffix}",
        role="user",
        status=1,
    )
    db_session.add(user)
    await db_session.flush()

    publication = SkillPublication(
        id=str(uuid.uuid4()),
        source_user_id=user.id,
        source_personal_skill_id=f"history-revoked-{suffix}",
        platform_skill_id=f"revoked-{suffix}",
        name="已下架技能",
        description="",
        status="UNPUBLISHED",
        current_version=None,
    )
    db_session.add(publication)
    await db_session.flush()

    version = SkillPublicationVersion(
        id=str(uuid.uuid4()),
        publication_id=publication.id,
        version_number=2,
        status="REVOKED",
        snapshot_path="/tmp/does-not-matter",
        content_sha256="c" * 64,
        file_count=3,
        total_size=12700,
        submitted_by=user.id,
        reviewed_by=user.id,
        published_at=datetime(2026, 11, 12, 9, 30),
        reviewed_at=datetime(2026, 11, 28, 16, 42),
    )
    db_session.add(version)
    await db_session.commit()

    yield {"user": user, "publication": publication, "version": version}

    await db_session.execute(
        delete(SkillPublicationVersion).where(
            SkillPublicationVersion.publication_id == publication.id
        )
    )
    await db_session.execute(
        delete(SkillPublication).where(SkillPublication.id == publication.id)
    )
    await db_session.execute(delete(User).where(User.id == user.id))
    await db_session.commit()


async def test_revoked_lineage_is_listed_for_history_but_not_for_revoke(
    db_session, revoked_lineage
):
    """下架后：历史视图还能查到它，可下架列表里必须没有（否则点了只会 409）。"""
    from app.services.skill_publication_service import (
        list_publication_lineages,
        list_published_publications,
    )

    publication_id = revoked_lineage["publication"].id

    lineages = await list_publication_lineages(db_session)
    matched = [item for item in lineages if item["publication_id"] == publication_id]
    assert len(matched) == 1
    assert matched[0]["publication_status"] == "REVOKED"
    assert matched[0]["platform_skill_id"] == revoked_lineage["publication"].platform_skill_id
    assert matched[0]["revoked_at"] == "2026-11-28T16:42:00"

    online = await list_published_publications(db_session)
    assert all(item["publication_id"] != publication_id for item in online)
