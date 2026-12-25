"""分享物化并发：改名瞬间被另一个事务抢占目标目录时应换后缀重试而非 500。"""

import errno
import os
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from app.services import skill_share_service

pytestmark = pytest.mark.no_infrastructure


def _write_skill(root: Path, skill_id: str) -> Path:
    skill = root / skill_id
    skill.mkdir(parents=True)
    (skill / "SKILL.md").write_text(
        f"---\nname: {skill_id}\ndescription: d\n---\n\nbody\n",
        encoding="utf-8",
    )
    return skill


def test_materialize_share_snapshot_retries_when_replace_races(tmp_path):
    settings = SimpleNamespace(SKILLS_DIR=str(tmp_path / "global"))
    (tmp_path / "global").mkdir()
    source = _write_skill(tmp_path / "source", "summarizer")
    with patch.object(skill_share_service, "settings", settings):
        snapshot = skill_share_service.create_share_snapshot(
            source_path=str(source), share_id="share-race"
        )

    receiver = tmp_path / "receiver"
    receiver.mkdir()
    real_replace = os.replace
    raced = {"done": False}

    def racing_replace(src, dst):
        dst_text = os.fspath(dst)
        if not raced["done"] and dst_text == str(receiver / "summarizer"):
            raced["done"] = True
            competitor = receiver / "summarizer"
            # 新实现会先用 mkdir 占住目标；这里模拟占位目录被混合写入了内容，
            # 此时 os.replace 同样必须失败，且不能删掉别人的文件。
            (competitor / "marker.txt").write_text("other", encoding="utf-8")
            raise OSError(errno.ENOTEMPTY, "Directory not empty", dst_text)
        return real_replace(src, dst)

    with patch.object(skill_share_service.os, "replace", racing_replace):
        result = skill_share_service.materialize_share_snapshot(
            snapshot_path=snapshot.snapshot_path,
            skills_root=str(receiver),
            preferred_skill_id="summarizer",
        )

    assert raced["done"] is True
    assert result.skill_id == "summarizer-2"
    assert (receiver / "summarizer" / "marker.txt").read_text(encoding="utf-8") == "other"
    assert (receiver / "summarizer-2" / "SKILL.md").is_file()
    assert not list(receiver.glob(".summarizer*"))


def test_materialize_does_not_replace_concurrent_empty_skill_directory(
    tmp_path, monkeypatch
):
    """POSIX rename 可覆盖空目录；抢占检查必须用排他 mkdir 重新占位。"""
    settings = SimpleNamespace(SKILLS_DIR=str(tmp_path / "global"))
    (tmp_path / "global").mkdir()
    source = _write_skill(tmp_path / "source", "summarizer")
    with patch.object(skill_share_service, "settings", settings):
        snapshot = skill_share_service.create_share_snapshot(
            source_path=str(source), share_id="share-empty-race"
        )

    receiver = tmp_path / "receiver"
    receiver.mkdir()
    target = receiver / "summarizer"
    target.mkdir()
    real_lexists = os.path.lexists
    real_mkdir = os.mkdir
    real_replace = os.replace
    stale_checks = {"done": False}

    def _stale_lexists(path):
        if os.fspath(path) == str(target) and not stale_checks["done"]:
            return False
        return real_lexists(path)

    def _racing_mkdir(path, *args, **kwargs):
        if os.fspath(path) == str(target):
            stale_checks["done"] = True
        return real_mkdir(path, *args, **kwargs)

    def _racing_replace(src, dst):
        if os.fspath(dst) == str(target):
            stale_checks["done"] = True
        return real_replace(src, dst)

    monkeypatch.setattr(skill_share_service.os.path, "lexists", _stale_lexists)
    monkeypatch.setattr(skill_share_service.os, "mkdir", _racing_mkdir)
    monkeypatch.setattr(skill_share_service.os, "replace", _racing_replace)
    monkeypatch.setattr(
        skill_share_service, "resolve_personal_skill_dir", lambda *_a, **_k: None
    )
    result = skill_share_service.materialize_share_snapshot(
        snapshot_path=snapshot.snapshot_path,
        skills_root=str(receiver),
        preferred_skill_id="summarizer",
    )

    assert result.skill_id == "summarizer-2"
    assert target.is_dir() and not any(target.iterdir()), "并发空目录不能被覆盖"
    assert (receiver / "summarizer-2" / "SKILL.md").is_file()
