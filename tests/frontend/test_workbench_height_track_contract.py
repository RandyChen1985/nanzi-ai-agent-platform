from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest


pytestmark = pytest.mark.no_infrastructure
ROOT = Path(__file__).resolve().parents[2]
HELPERS_RUNNER = Path(__file__).resolve().parent / "workbench_height_track.mjs"


@pytest.mark.skipif(shutil.which("node") is None, reason="需要 node 才能执行纯函数行为测试")
def test_workbench_height_track_helpers_behaviour_via_node():
    result = subprocess.run(
        ["node", "--experimental-strip-types", "--no-warnings", str(HELPERS_RUNNER)],
        cwd=ROOT,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr
    assert "ok workbench height track helpers" in result.stdout
