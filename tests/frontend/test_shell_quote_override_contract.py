"""契约：@scalar/api-client 传递依赖 shell-quote 须经 overrides 抬升到 >1.8.4（CVE）。"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

pytestmark = pytest.mark.no_infrastructure

ROOT = Path(__file__).resolve().parents[2]
PACKAGE_JSON = ROOT / "frontend/package.json"
PACKAGE_LOCK = ROOT / "frontend/package-lock.json"


def _semver_gt(patch_tuple: tuple[int, ...], baseline: tuple[int, ...]) -> bool:
    for left, right in zip(patch_tuple, baseline):
        if left != right:
            return left > right
    return len(patch_tuple) > len(baseline)


def _parse_version(version: str) -> tuple[int, ...]:
    return tuple(int(part) for part in version.split("."))


def test_package_json_overrides_shell_quote_minimum() -> None:
    data = json.loads(PACKAGE_JSON.read_text(encoding="utf-8"))
    overrides = data.get("overrides") or {}
    assert "shell-quote" in overrides, "frontend/package.json 须含 overrides.shell-quote"
    minimum = _parse_version(overrides["shell-quote"].lstrip("^~>="))
    assert _semver_gt(minimum, (1, 8, 4))


def test_package_lock_resolves_shell_quote_above_1_8_4() -> None:
    lock = json.loads(PACKAGE_LOCK.read_text(encoding="utf-8"))
    node = lock.get("packages", {}).get("node_modules/shell-quote") or {}
    version = node.get("version")
    assert version, "package-lock 缺少 node_modules/shell-quote"
    assert _semver_gt(_parse_version(version), (1, 8, 4)), (
        f"shell-quote 锁定版本须 >1.8.4，当前为 {version}"
    )