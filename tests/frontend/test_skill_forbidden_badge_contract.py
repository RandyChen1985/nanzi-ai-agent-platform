"""「无权限」徽标契约：被权限禁用的公共技能必须肉眼可辨。

问题背景（用户实机反馈）：平台技能页显示 12 个技能，聊天里 ``list_available_skills``
却一个公共技能都没有。原因是该账号在 ``forbidden_skills`` 里被禁用了这 12 个，而后端
**故意**仍把被禁技能返回列表（只带 ``forbidden`` 标记），前端却从没渲染过这个标记——
于是"页面有、聊天没有"。

这条契约钉住三件事：
1. 列表与详情接口都带 ``forbidden``；
2. 网格卡片与表格行都渲染「无权限」徽标，且与 SKILL.md 的 ``enabled: false``（「已禁用」）
   是两个不同维度，不能合并成一个徽标；
3. 详情抽屉说明"为什么用不了"。
"""

from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def _read(relative: str) -> str:
    return (ROOT / relative).read_text(encoding="utf-8")


def test_platform_skill_list_keeps_forbidden_flag():
    """列表端点必须继续返回 forbidden 标记（被禁技能不过滤，但要能识别）。"""
    source = _read("app/api/portal/endpoints/skills.py")
    assert "forbidden_skill_ids_fold = {" in source
    assert (
        'meta["forbidden"] = str(item).strip().casefold() in forbidden_skill_ids_fold'
        in source
    )


def test_platform_skill_detail_returns_forbidden():
    source = _read("app/api/portal/endpoints/skills.py")
    detail = source[
        source.index("async def get_skill_detail") : source.index(
            "async def get_skill_file_content"
        )
    ]
    assert '"forbidden": forbidden' in detail, "详情要回传 forbidden，抽屉才能解释为什么用不了"


def test_skill_type_declares_forbidden():
    source = _read("frontend/src/views/SkillsManagement.vue")
    assert "forbidden?: boolean" in source


def test_grid_card_and_table_render_forbidden_badge():
    source = _read("frontend/src/views/SkillsManagement.vue")

    # 网格卡片 + 表格行各一处（普通用户锁罩时改成红色锁徽标，这一对灰色徽标是管理员回退）
    assert source.count("skill.forbidden && !skillLockInfoFor(skill)") == 2, (
        "网格视图与表格视图都要标「无权限」，否则切换视图后又会看不到"
    )
    assert source.count("当前账号无权使用该技能") >= 2, (
        "徽标要带 hover 说明（徽标本身只有三个字，说不出'交给谁解禁'）"
    )
    assert "无权限" in source

    # 与「已禁用」（SKILL.md enabled）必须是两个独立徽标：
    # 前者是"这个账号不能读"，后者是"这个技能整平台停用了"，混用会让人按错地方去修。
    assert '!isSkillEnabled(skill.enabled) && !skillLockInfoFor(skill)' in source
    assert ">已禁用</span>" in source


def test_detail_drawer_explains_forbidden():
    source = _read("frontend/src/views/SkillsManagement.vue")
    assert 'v-if="activeSkillForbidden"' in source
    assert "activeSkillForbidden.value = Boolean(data.forbidden)" in source
    assert "用户权限" in source and "解除" in source
