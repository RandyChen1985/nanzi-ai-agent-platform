"""对接脚本与手册三步摘要契约。"""

from __future__ import annotations

from pathlib import Path

import pytest

pytestmark = pytest.mark.no_infrastructure

ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = ROOT / "frontend/src/utils/eventIntegrationScripts.ts"
GUIDE = ROOT / "frontend/src/utils/eventIntegrationGuide.ts"


def _read(path: Path) -> str:
    assert path.exists(), path
    return path.read_text(encoding="utf-8")


def test_bash_and_python_script_builders_exist():
    src = _read(SCRIPTS)
    assert "buildIntegrationBashScript" in src
    assert "buildIntegrationPythonScript" in src
    assert "openssl dgst -sha256 -hmac" in src
    assert "print $NF" in src  # 兼容裸 hex / HMAC-SHA256(...)= hex
    assert "Authorization: Bearer" in src
    assert "/api/v1/events/in/" in src
    assert "SOURCE_SECRET_PLACEHOLDER" in src
    assert "done|failed|cancelled|paused" in src or '"done"' in src
    # 须区分 401/403，禁止「假通」超时文案掩盖鉴权失败
    assert 'INGEST_HTTP" == "401"' in src or "入站验签失败（401）" in src
    assert "查结局鉴权失败（401）" in src
    assert "查结局 IP 未允许（403）" in src
    assert "exit 11" in src
    assert "exit 21" in src
    assert "sk_live" not in src
    assert "whsec_" not in src
    guide = _read(GUIDE)
    assert "SOURCE_SECRET_PLACEHOLDER = '<SOURCE_SECRET>'" in guide
    assert "print $NF" in guide


def test_guide_has_three_step_script_summary():
    src = _read(GUIDE)
    assert "推荐三步" in src
    assert "对接脚本" in src
    assert "一键验通" in src
    assert "SECRET" in src
