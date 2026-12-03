"""真实库冒烟：publisher 反查依赖的表名列名必须与模型一致。"""

import uuid
from datetime import datetime

import pytest

from app.api.portal.endpoints.skills import _resolve_platform_publishers
from app.models.skill_publication import SkillPublication
from app.models.user import User
from sqlalchemy import delete

pytestmark = pytest.mark.asyncio


@pytest.fixture
async def publisher_rows(db_session):
    suffix = uuid.uuid4().hex[:8]
    user = User(
        user_name=f"publisher_{suffix}",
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
        source_personal_skill_id=f"src-{suffix}",
        platform_skill_id=f"platform-{suffix}",
        name="报表助手",
        description="",
        status="PUBLISHED",
        current_version=1,
        updated_at=datetime(2026, 11, 12, 9, 30),
    )
    db_session.add(publication)
    await db_session.commit()

    yield {"user": user, "publication": publication}

    await db_session.execute(
        delete(SkillPublication).where(SkillPublication.id == publication.id)
    )
    await db_session.execute(delete(User).where(User.id == user.id))
    await db_session.commit()


async def test_resolve_publishers_reads_real_schema(db_session, publisher_rows):
    platform_skill_id = publisher_rows["publication"].platform_skill_id

    publishers = await _resolve_platform_publishers(db_session, [platform_skill_id, "missing"])

    assert publishers[platform_skill_id]["user_id"] == publisher_rows["user"].id
    assert publishers[platform_skill_id]["name"] == "林晓"
    # 管理员的发布历史按谱系 ID 查，这里必须带出来
    assert publishers[platform_skill_id]["publication_id"] == publisher_rows["publication"].id
    assert "missing" not in publishers
