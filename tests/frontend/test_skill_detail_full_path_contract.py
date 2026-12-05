"""技能详情抽屉展示「完整技能路径」的契约。

卡片底部那行路径是 ``truncate`` 的（浮层宽度有限，长路径必然被截断），用户没法看全、
更没法复制。详情抽屉里必须给出全文，并且两个详情接口都要把 ``path`` 带回来——
否则前端拿不到值、这行永远是空的。

这条契约同时钉住三件事：
1. 平台技能详情接口返回 ``path``；
2. 个人技能详情接口返回 ``path``；
3. 详情抽屉渲染 ``activeSkillPath`` 并支持一键复制。
"""

from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def _read(relative: str) -> str:
    return (ROOT / relative).read_text(encoding="utf-8")


def test_platform_skill_detail_returns_path():
    source = _read("app/api/portal/endpoints/skills.py")
    # 只截取 get_skill_detail 的函数体（下一个端点是 get_skill_file_content）
    detail = source[
        source.index("async def get_skill_detail") : source.index(
            "async def get_skill_file_content"
        )
    ]
    assert '"path": meta.get("path", "")' in detail, (
        "平台技能详情必须回传 path，否则详情抽屉的完整路径行永远不渲染"
    )


def test_personal_skill_detail_returns_path():
    source = _read("app/api/portal/endpoints/personal_skills.py")
    assert '"path": meta.get("path", "")' in source, (
        "个人技能详情必须回传 path（个人技能的真身在 agent_workspaces/<user_key>/skills/ 下）"
    )


def test_detail_drawer_shows_full_path_and_copy():
    source = _read("frontend/src/views/SkillsManagement.vue")

    assert "activeSkillPath.value = String(data.path" in source, (
        "详情加载成功后要把接口返回的 path 落进 activeSkillPath"
    )
    assert "{{ activeSkillPath }}" in source, "详情抽屉要渲染完整路径"
    assert "copyActiveSkillPath" in source, "长路径要能一键复制（卡片那行截断后没法手动选）"

    # 详情里的路径行必须是可换行/可选中全文的，不能再套 truncate
    start = source.index("{{ activeSkillPath }}")
    block = source[max(0, start - 700) : start]
    assert "break-all" in block, "完整路径必须允许换行（长路径单行放不下）"
    assert "select-all" in block, "完整路径要能一键选中，方便手动复制"
    assert "truncate" not in block.split("activeSkillPath")[0].split("<div")[-1], (
        "详情里的路径行不应再被 truncate 截断"
    )
