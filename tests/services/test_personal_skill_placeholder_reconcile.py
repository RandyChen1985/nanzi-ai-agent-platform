"""空技能占位目录的自动清理契约。

背景：``<user_workdir>/skills`` 同时是「个人技能源目录」和 AgentScope 的 workspace 技能根，
它 ``initialize()`` 时先建目标目录、再拷内容，源被换掉就留下空壳。空壳会被平铺枚举当成
个人技能（工作台里显示「暂无描述 + 空文件树」），还会让「新建同名个人技能」误报「ID 已存在」。

清理挂在沙箱孤儿对账的同一节奏上（默认 10 分钟），这里钉住它的四条安全边界。
"""

from __future__ import annotations

import os
import time

import pytest

from app.services.ai.runtime.agentscope import workspace as ws

pytestmark = pytest.mark.no_infrastructure


def _make_empty(path, *, age_seconds: float) -> None:
    path.mkdir(parents=True, exist_ok=True)
    stamp = time.time() - age_seconds
    os.utime(path, (stamp, stamp))


@pytest.fixture()
def workspace_root(tmp_path, monkeypatch):
    root = tmp_path / "agent_workspaces"
    root.mkdir()
    monkeypatch.setattr(ws, "default_workspace_root", lambda: str(root))
    return root


def test_removes_only_stale_empty_placeholders(workspace_root):
    skills = workspace_root / "u1" / "skills"
    _make_empty(skills / "stale-empty", age_seconds=3600)
    _make_empty(skills / "just-created", age_seconds=0)

    real = skills / "real-skill"
    real.mkdir()
    (real / "SKILL.md").write_text("---\nname: real\n---\n", encoding="utf-8")

    no_md = skills / "no-skill-md"
    no_md.mkdir()
    (no_md / "assets.txt").write_text("x", encoding="utf-8")

    (skills / "not-a-dir.txt").write_text("x", encoding="utf-8")
    _make_empty(skills / ".seed" / "inside-seed", age_seconds=3600)
    _make_empty(workspace_root / "u2" / "skills" / "other-stale", age_seconds=3600)

    removed = ws.reconcile_empty_personal_skill_placeholders()

    assert sorted(os.path.basename(p) for p in removed) == ["other-stale", "stale-empty"]
    assert not (skills / "stale-empty").exists()
    assert not (workspace_root / "u2" / "skills" / "other-stale").exists()
    # 以下都必须保留
    assert (skills / "just-created").is_dir(), "刚建出来、可能还在写 SKILL.md 的目录不能删"
    assert (real / "SKILL.md").is_file()
    assert (no_md / "assets.txt").is_file(), "缺 SKILL.md 但有文件的目录不是占位"
    assert (skills / "not-a-dir.txt").is_file()
    assert (skills / ".seed" / "inside-seed").is_dir(), "点目录不参与占位清理"


def test_dry_run_only_reports(workspace_root):
    skills = workspace_root / "u1" / "skills"
    _make_empty(skills / "stale-empty", age_seconds=3600)

    removed = ws.reconcile_empty_personal_skill_placeholders(dry_run=True)

    assert len(removed) == 1
    assert (skills / "stale-empty").is_dir(), "dry-run 不能删任何东西"


def test_survives_missing_workspace_root(tmp_path, monkeypatch):
    monkeypatch.setattr(
        ws, "default_workspace_root", lambda: str(tmp_path / "not-created")
    )
    assert ws.reconcile_empty_personal_skill_placeholders() == []
