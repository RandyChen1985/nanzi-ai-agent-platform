from pathlib import Path

import pytest

pytestmark = pytest.mark.no_infrastructure

ROOT = Path(__file__).resolve().parents[3]
SKILL = ROOT / "app" / "services" / "ai" / "skill_seeds" / "invoice-recognition" / "SKILL.md"


def test_invoice_skill_seed_exists_and_requires_tool():
    assert SKILL.is_file()
    text = SKILL.read_text(encoding="utf-8")
    assert text.lstrip().startswith("---")
    assert "name: invoice-recognition" in text
    assert "recognize_invoice" in text
    assert "needs_user_confirm" in text
    assert "read_image" in text  # 明确禁止只靠它编字段
    assert "verify_mode" in text
    assert (SKILL.parent / "references" / "cn-fields.md").is_file()
    assert (SKILL.parent / "references" / "overseas-fields.md").is_file()


def test_ensure_platform_skill_seeds_copies_missing(tmp_path):
    from app.services.ai.skill_seeds import ensure_platform_skill_seeds

    installed = ensure_platform_skill_seeds(str(tmp_path))
    assert "invoice-recognition" in installed
    assert (tmp_path / "invoice-recognition" / "SKILL.md").is_file()
    # 第二次不覆盖
    assert ensure_platform_skill_seeds(str(tmp_path)) == []
