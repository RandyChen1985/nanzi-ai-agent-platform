"""根 README 对外品牌是 Mozi，不放上游的声明、联系方式和赞赏。"""

from pathlib import Path

import pytest

pytestmark = pytest.mark.no_infrastructure

ROOT = Path(__file__).resolve().parents[1]


def test_root_readmes_lead_with_mozi_without_upstream_notices():
    zh = (ROOT / "README.md").read_text(encoding="utf-8")
    en = (ROOT / "README_EN.md").read_text(encoding="utf-8")

    assert zh.startswith("# Mozi · 数字员工平台")
    for gone in ("项目声明", "贡献指南", "联系与交流", "支持与赞赏", "许可证", "weixin.png", "donate.png"):
        assert gone not in zh

    assert en.startswith("# Mozi · Digital Workforce Platform")
    for gone in ("Project Notice", "Contributing", "Contact & Community", "Sponsor & Support", "weixin.png", "donate.png"):
        assert gone not in en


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
