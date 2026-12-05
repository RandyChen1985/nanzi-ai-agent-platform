"""契约：智能体技能配置面板的候选必须包含个人技能（否则白名单选不到自己的技能）。

背景：智能体开启「自定义技能」后，白名单是**硬边界**——个人技能也必须出现在白名单里
才能被该智能体使用（见 ``list_skill_metas``）。如果候选列表只有平台技能，管理员就永远
勾不到个人技能，用户的个人技能会被无声挡在门外，看起来像"技能消失了"。

这里钉住合并规则：
1. 个人技能并入候选，``scope=personal``；
2. **同名时个人覆盖公共**，同一个 id 只返回一条，并用 ``overrides_platform`` 标出来
   （运行时就是这个规则，面板若显示成两条，管理员会以为可以「只要公共版」）；
3. 个人技能的 ``forbidden`` 恒为 False——``forbidden_skills`` 是平台技能的权限项；
4. 个人技能目录不存在 / 扫描失败时原样返回，不能让配置面板打不开。
"""

from __future__ import annotations

import pytest

from app.api.portal.endpoints.skills import _merge_personal_skill_candidates

pytestmark = pytest.mark.no_infrastructure


def _write_skill(root, skill_id: str, *, name: str, enabled: bool = True) -> None:
    skill_dir = root / skill_id
    skill_dir.mkdir(parents=True, exist_ok=True)
    (skill_dir / "SKILL.md").write_text(
        f"---\nname: {name}\ndescription: desc-{skill_id}\nenabled: {str(enabled).lower()}\n---\n\n# {name}\n",
        encoding="utf-8",
    )


def _platform_items():
    return [
        {"id": "alpha", "name": "Alpha", "description": "公共 alpha", "enabled": "true",
         "scope": "global", "overrides_platform": False, "forbidden": False},
        {"id": "beta", "name": "Beta", "description": "公共 beta", "enabled": "true",
         "scope": "global", "overrides_platform": False, "forbidden": True},
    ]


def test_personal_skills_merged_and_shadow_platform(tmp_path, monkeypatch):
    personal_root = tmp_path / "personal"
    _write_skill(personal_root, "alpha", name="我的 Alpha")  # 与平台同名 → 个人覆盖
    _write_skill(personal_root, "mine", name="我的独有技能")  # 只有个人有

    monkeypatch.setattr(
        "app.services.ai.skill_resolver.get_user_personal_skills_dir",
        lambda _user: str(personal_root),
    )

    merged = _merge_personal_skill_candidates(_platform_items(), {"id": 1})
    by_id = {item["id"]: item for item in merged}

    # 同名只留一条，且来自个人
    assert [item["id"] for item in merged].count("alpha") == 1
    assert by_id["alpha"]["scope"] == "personal"
    assert by_id["alpha"]["name"] == "我的 Alpha"
    assert by_id["alpha"]["overrides_platform"] is True

    # 个人独有技能也在候选里
    assert by_id["mine"]["scope"] == "personal"
    assert by_id["mine"]["overrides_platform"] is False

    # 没有同名个人版的平台技能保持原样（含 forbidden 标记）
    assert by_id["beta"]["scope"] == "global"
    assert by_id["beta"]["forbidden"] is True


def test_personal_candidates_are_never_forbidden(tmp_path, monkeypatch):
    """个人技能属于用户自己的资产，不受 forbidden_skills（平台技能权限项）影响。"""
    personal_root = tmp_path / "personal"
    _write_skill(personal_root, "alpha", name="我的 Alpha")

    monkeypatch.setattr(
        "app.services.ai.skill_resolver.get_user_personal_skills_dir",
        lambda _user: str(personal_root),
    )

    merged = _merge_personal_skill_candidates(_platform_items(), {"id": 1})
    alpha = next(item for item in merged if item["id"] == "alpha")
    assert alpha["forbidden"] is False


def test_missing_personal_dir_keeps_platform_items(tmp_path, monkeypatch):
    monkeypatch.setattr(
        "app.services.ai.skill_resolver.get_user_personal_skills_dir",
        lambda _user: str(tmp_path / "not-exists"),
    )
    merged = _merge_personal_skill_candidates(_platform_items(), {"id": 1})
    assert [item["id"] for item in merged] == ["alpha", "beta"]


def test_scan_failure_keeps_platform_items(tmp_path, monkeypatch):
    """扫描抛错时只能少掉个人候选，不能让整个技能列表 500（那会让配置面板打不开）。"""
    personal_root = tmp_path / "personal"
    personal_root.mkdir()

    def _boom(*_args, **_kwargs):
        raise RuntimeError("disk on fire")

    monkeypatch.setattr(
        "app.services.ai.skill_resolver.get_user_personal_skills_dir",
        lambda _user: str(personal_root),
    )
    monkeypatch.setattr(
        "app.services.ai.skill_resolver.scan_skill_dir_cached", _boom
    )
    merged = _merge_personal_skill_candidates(_platform_items(), {"id": 1})
    assert [item["id"] for item in merged] == ["alpha", "beta"]
