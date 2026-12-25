"""共享技能快照边界：根目录软链与越界 snapshot_path 必须拒绝。"""

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from app.models.skill_share import SkillShare
from app.services import skill_publication_service, skill_share_service

pytestmark = pytest.mark.no_infrastructure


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


class _FakeSession:
    def __init__(self, row):
        self.row = row

    async def execute(self, *_args, **_kwargs):
        return _FakeResult([self.row])


def _write_skill(root: Path, skill_id: str) -> Path:
    skill_dir = root / skill_id
    skill_dir.mkdir(parents=True)
    (skill_dir / "SKILL.md").write_text(
        f"---\nname: {skill_id}\ndescription: secret\n---\n\n# secret body\n",
        encoding="utf-8",
    )
    return skill_dir


def _settings(tmp_path: Path):
    skills_root = tmp_path / "global"
    skills_root.mkdir(exist_ok=True)
    return SimpleNamespace(SKILLS_DIR=str(skills_root))


def test_publication_assert_inside_resolves_symlink(tmp_path):
    root = tmp_path / "snapshot-root"
    root.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    link = root / "escape"
    link.symlink_to(outside, target_is_directory=True)

    with pytest.raises(ValueError):
        skill_publication_service._assert_inside(str(root), str(link / "SKILL.md"))


def test_create_share_snapshot_rejects_symlink_source_root(tmp_path):
    settings = _settings(tmp_path)
    outside = _write_skill(tmp_path / "outside", "secret")
    personal = tmp_path / "personal"
    personal.mkdir()
    link = personal / "secret"
    link.symlink_to(outside, target_is_directory=True)

    with patch.object(skill_share_service, "settings", settings):
        with pytest.raises(ValueError):
            skill_share_service.create_share_snapshot(
                source_path=str(link), share_id="share-symlink"
            )

    assert not (
        Path(settings.SKILLS_DIR).parent / "skill_share_snapshots" / "share-symlink"
    ).exists()


def test_create_personal_snapshot_rejects_symlink_source_root(tmp_path):
    settings = _settings(tmp_path)
    outside = _write_skill(tmp_path / "outside", "secret")
    personal = tmp_path / "personal"
    personal.mkdir()
    link = personal / "secret"
    link.symlink_to(outside, target_is_directory=True)

    with patch(
        "app.services.skill_publication_service.get_user_personal_skills_dir",
        return_value=str(personal),
    ), patch("app.services.skill_publication_service.settings", settings):
        with pytest.raises(ValueError):
            skill_publication_service.create_personal_skill_snapshot(
                user={"user_id": 7},
                skill_id="secret",
                publication_id="publication-symlink",
                version_number=1,
            )

    publication_root = Path(settings.SKILLS_DIR).parent / "skill_publication_snapshots"
    assert not (publication_root / "publication-symlink" / "v1").exists()


def test_validate_snapshot_tree_rejects_symlink_root(tmp_path):
    outside = _write_skill(tmp_path / "outside", "secret")
    link = tmp_path / "link"
    link.symlink_to(outside, target_is_directory=True)

    with pytest.raises(ValueError):
        skill_publication_service.validate_snapshot_tree(str(link))


@pytest.mark.asyncio
async def test_accept_share_rejects_snapshot_path_outside_share_root(tmp_path):
    settings = _settings(tmp_path)
    outside = _write_skill(tmp_path / "attacker-snapshot", "summarizer")
    row = SkillShare(
        id="share-outside",
        source_user_id=7,
        source_skill_id="summarizer",
        name="Summarizer",
        description="",
        message=None,
        target_user_id=9,
        status="PENDING",
        snapshot_path=str(outside),
        content_sha256="a" * 64,
        file_count=1,
        total_size=10,
    )
    session = _FakeSession(row)
    receiver_root = tmp_path / "receiver"
    receiver_root.mkdir()

    with patch.object(skill_share_service, "settings", settings), patch.object(
        skill_share_service, "get_user_personal_skills_dir", return_value=str(receiver_root)
    ):
        with pytest.raises(skill_share_service.ShareConflictError):
            await skill_share_service.accept_share(
                session, user={"user_id": 9, "user_name": "bob"}, share_id="share-outside"
            )

    assert row.status == "PENDING"
    assert not (receiver_root / "summarizer").exists()
