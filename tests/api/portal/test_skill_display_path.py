"""技能卡片展示路径（``meta["path"]``）的契约。

历史实现写死 ``f"data/skills/{skill_id}"``，平台与个人技能共用同一个元数据函数，
于是「我的技能」卡片也显示 ``data/skills/xxx``——而个人技能的真身在
``<工作区根>/<user_key>/skills/xxx``。用户看到这个前缀会以为两类技能在同一目录，
提交平台技能的确认框里也会把"打包的是哪个目录"说错。

这里钉住 :func:`app.api.portal.endpoints.skills._skill_display_path` 的三条规则与兜底。
"""

from __future__ import annotations

import os

import pytest

from app.api.portal.endpoints import skills as skills_api

pytestmark = pytest.mark.no_infrastructure


def test_platform_skill_path_under_data_root():
    """容器内平台技能：``/app/data/skills/<id>`` → ``data/skills/<id>``。"""
    assert (
        skills_api._skill_display_path("/app/data/skills/alpha")
        == "data/skills/alpha"
    )


def test_personal_skill_path_under_data_root():
    """容器内个人技能：与平台技能**前缀不同**，一眼能看出不在技能库里。"""
    shown = skills_api._skill_display_path(
        "/app/data/agent_workspaces/alice__1/skills/alpha"
    )
    assert shown == "data/agent_workspaces/alice__1/skills/alpha"
    assert shown != "data/skills/alpha"


def test_personal_skill_path_under_workspace_root(tmp_path, monkeypatch):
    """本地开发（工作区在仓库内、不在 /app/data）：仍要落到 data/agent_workspaces/… 形式。"""
    workspace_root = tmp_path / "data" / "agent_workspaces"
    skill_dir = workspace_root / "alice__1" / "skills" / "alpha"
    skill_dir.mkdir(parents=True)

    from app.services.ai.runtime.agentscope import workspace as sandbox_workspace

    monkeypatch.setattr(
        sandbox_workspace, "default_workspace_root", lambda: str(workspace_root)
    )

    assert (
        skills_api._skill_display_path(str(skill_dir))
        == "data/agent_workspaces/alice__1/skills/alpha"
    )


def test_path_under_home_is_tilde_shortened():
    """本地平台技能根（``~/.agents/skills``）走 $HOME 规则，不要暴露完整主机路径。"""
    home = os.path.expanduser("~")
    shown = skills_api._skill_display_path(os.path.join(home, ".agents", "skills", "alpha"))
    assert shown == "~/.agents/skills/alpha"


def test_unknown_location_keeps_absolute_path():
    """三条规则都不命中时原样返回，绝不编造一个看起来合理的路径。"""
    assert (
        skills_api._skill_display_path("/opt/somewhere/else/skills/alpha")
        == "/opt/somewhere/else/skills/alpha"
    )


def test_metadata_path_uses_skill_directory(tmp_path):
    """``parse_skill_metadata`` 的 path 来自**技能目录**，而不是写死的字符串。"""
    skill_dir = tmp_path / "alpha"
    skill_dir.mkdir()
    skill_md = skill_dir / "SKILL.md"
    skill_md.write_text("---\nname: Alpha\ndescription: demo\n---\n", encoding="utf-8")

    meta = skills_api.parse_skill_metadata("alpha", str(skill_md))
    assert meta["path"] == skills_api._skill_display_path(str(skill_dir))
    assert meta["path"] != "data/skills/alpha"
