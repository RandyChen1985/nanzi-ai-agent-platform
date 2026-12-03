"""根 README 对外品牌是 Mozi，图也换成 Mozi，MIT 署名仍指向 NanZi。"""

from pathlib import Path

import pytest

pytestmark = pytest.mark.no_infrastructure

ROOT = Path(__file__).resolve().parents[1]


def test_root_readmes_lead_with_mozi_and_keep_mit_lineage():
    zh = (ROOT / "README.md").read_text(encoding="utf-8")
    en = (ROOT / "README_EN.md").read_text(encoding="utf-8")

    assert zh.startswith("> **项目声明**")
    assert "# Mozi · 数字员工平台" in zh
    assert "NanZi（MIT）" in zh
    assert "Copyright Randy Chen" in zh
    assert "# NanZi · 智能体平台" not in zh

    assert "# Mozi · Digital Workforce Platform" in en
    assert "NanZi (MIT)" in en
    assert "# NanZi AI Agent Platform" not in en


def test_root_readme_hero_images_are_mozi_files():
    zh = (ROOT / "README.md").read_text(encoding="utf-8")
    required = [
        "docs/images/mozi-platform-promo-16x9.jpg",
        "docs/images/mozi-platform-overview-16x9.jpg",
        "docs/images/mozi-platform-architecture-16x9.jpg",
        "docs/images/mozi-core.jpg",
        "docs/images/mozi-e2e.jpg",
    ]
    for rel in required:
        assert rel in zh
        assert (ROOT / rel).is_file()
        assert "docs/images/nanzi-platform-promo-16x9.png" not in zh
