"""契约：SFC 里那些「解析器都放过、但 vite 构建会炸」的写法。

2026-11-30 踩过一次：在 Hero 的开始标签内部写了一条 HTML 注释
（`<div\n  class="…"\n  <!-- 说明 -->\n  :class="…">`）。

那一版通过了 `vue-tsc -b`、通过了 `@vue/compiler-sfc` 的 `parse` 与 `compileTemplate`、
也通过了 `tests/frontend/compile_vue_templates.cjs`（357 SFC / 0 problems），
直到 `vite build` 才以

    [vite:esbuild] Transform failed … 16:32: ERROR: Expected "}" but found "（"

失败——因为 plugin-vue 的 `compileScript({ inlineTemplate: true })` 会把这段属性区
当对象字面量内联进 script，esbuild 转译 TS 时才发现语法不成立。

所以这里补两条守卫：
1. 静态扫描：开始标签内部不允许出现 HTML 注释（秒级，进 CI）；
2. 全量构建级检查：`tests/frontend/vue_sfc_build_check.cjs` 对每个 SFC 走
   `compileScript(inlineTemplate) + esbuild.transformSync`，发版前手跑一次即可。
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

pytestmark = pytest.mark.no_infrastructure

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "frontend/src"

# 开始标签内隔着若干属性又出现 `<!--`：<div ... <!-- -->
# 用 DOTALL，允许注释前跨行
COMMENT_INSIDE_TAG = re.compile(r"<[A-Za-z][\w.-]*(?:\s[^<>]*?)??<!--", re.S)


def test_no_html_comment_inside_opening_tag():
    """开始标签的属性位置不能写 HTML 注释（非法 HTML，且 vite 构建会失败）。"""
    offenders: list[str] = []
    for path in sorted(SRC.rglob("*.vue")):
        src = path.read_text(encoding="utf-8")
        for match in COMMENT_INSIDE_TAG.finditer(src):
            line = src[: match.start()].count("\n") + 1
            offenders.append(f"{path.relative_to(ROOT)}:{line}")
    assert offenders == [], (
        "注释写在开始标签内部（非法 HTML，vite 构建会报 Expected \"}\"）："
        f"{offenders[:5]}"
    )


def test_build_level_sfc_checker_exists_and_runs():
    """全量构建级检查脚本要存在，且能在 frontend/ 下跑通（catch 上面那类无法静态发现的写法）。"""
    import json
    import subprocess

    harness = ROOT / "tests/frontend/vue_sfc_build_check.cjs"
    assert harness.exists(), "缺少 tests/frontend/vue_sfc_build_check.cjs"

    proc = subprocess.run(
        ["node", "../tests/frontend/vue_sfc_build_check.cjs", "--quiet"],
        cwd=str(ROOT / "frontend"),
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    payload = json.loads(proc.stdout.strip().splitlines()[-1])
    assert payload["checked"] > 300, payload
    assert payload["failed"] == 0, payload
