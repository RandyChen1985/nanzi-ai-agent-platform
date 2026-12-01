"""manual_test_*.py 不得硬编码真实密钥（RAGFlow / OpenClaw / sk- 等）。"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

pytestmark = pytest.mark.no_infrastructure

ROOT = Path(__file__).resolve().parent

# 文档示例中的 ragflow-... 占位符不算泄漏
RAGFLOW_KEY_LITERAL = re.compile(
    r"""['"]ragflow-[A-Za-z0-9_-]{12,}['"]""",
)
# 40 位十六进制常见于 OpenClaw / 令牌类密钥
HEX_API_KEY_LITERAL = re.compile(
    r"""['"][0-9a-fA-F]{40}['"]""",
)
# 真实 sk- 前缀（排除明显的测试占位）
SK_KEY_LITERAL = re.compile(
    r"""['"]sk-(?!test)[A-Za-z0-9_-]{8,}['"]""",
)

ALLOWED_PLACEHOLDER_SUBSTRINGS = (
    "sk-test",
    "ragflow-...",
    "<你的",
)


def _is_comment_or_doc(line: str) -> bool:
    stripped = line.strip()
    return stripped.startswith("#") or stripped.startswith('"""') or stripped.startswith("'''")


def test_manual_test_scripts_do_not_embed_live_secrets():
    offenders: list[str] = []
    for path in sorted(ROOT.glob("manual_test_*.py")):
        for lineno, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
            if _is_comment_or_doc(line):
                continue
            if any(token in line for token in ALLOWED_PLACEHOLDER_SUBSTRINGS):
                continue
            for pattern in (RAGFLOW_KEY_LITERAL, HEX_API_KEY_LITERAL, SK_KEY_LITERAL):
                if pattern.search(line):
                    offenders.append(f"{path.name}:{lineno}")
                    break
    assert not offenders, "manual_test 脚本中仍有硬编码密钥字面量：\n" + "\n".join(offenders)