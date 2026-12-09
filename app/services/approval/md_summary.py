"""从 ``AI总结`` Markdown 派生展示：段落提取 + 【风险点】条目解析。

结论卡契约定稿（唯一契约本体：技能 ``references/output-contract.md``）把全部
展示内容收进 ``AI总结``（五段 Markdown）；本模块只放两个纯函数供消费端复用。
"""

from __future__ import annotations

import re

# 【风险点】条目行：``- 问题（不通过|存疑）``，结论括号可缺省（缺省不计数）
_RISK_ITEM_RE = re.compile(r"^-\s*(.*?)(?:（(不通过|存疑)）)?\s*$")


def _md_section(md: str, title: str) -> str:
    """提取 ``**【title】**`` 段正文（到下一段标题或结尾）。"""
    pattern = rf"\*\*【{re.escape(title)}】\*\*\s*\n(.*?)(?=\n\*\*【|\Z)"
    matched = re.search(pattern, md or "", re.S)
    return (matched.group(1) if matched else "").strip()


def _md_risk_items(md: str) -> list[dict[str, str]]:
    """解析【风险点】段 ``- 问题（不通过|存疑）`` 行 → ``[{"问题", "结论"}]``。"""
    items: list[dict[str, str]] = []
    for line in _md_section(md, "风险点").splitlines():
        matched = _RISK_ITEM_RE.match(line.strip())
        if not matched:
            continue
        problem = (matched.group(1) or "").strip()
        if not problem:
            continue
        items.append({"问题": problem, "结论": (matched.group(2) or "").strip()})
    return items
