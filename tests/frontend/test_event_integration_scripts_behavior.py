"""生成对接脚本的 node 行为探针（语法 + 占位密钥短路）。"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

pytestmark = pytest.mark.no_infrastructure

ROOT = Path(__file__).resolve().parents[2]
PROBE = ROOT / "tests/frontend/event_integration_scripts_probe.mjs"


def test_generated_scripts_syntax_and_secret_short_circuit():
    completed = subprocess.run(
        ["node", str(PROBE)],
        cwd=ROOT,
        check=False,
        capture_output=True,
        text=True,
    )
    assert completed.returncode == 0, completed.stderr or completed.stdout
    payload = json.loads(completed.stdout.strip().splitlines()[-1])
    assert payload["ok"] is True
    assert payload["bashBytes"] > 500
    assert payload["pyBytes"] > 500
