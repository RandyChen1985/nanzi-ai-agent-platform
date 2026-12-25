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
            competitor.mkdir()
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
