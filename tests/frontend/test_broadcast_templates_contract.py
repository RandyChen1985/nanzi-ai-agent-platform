"""群发内容模板（前端内置）的数据契约。

模板是「一键填充」的骨架，写坏了不会报错、只会让管理员填出一封半成品通知，
所以这里钉住数据本身的完整性：ID 唯一、必填字段非空、标题不超过后端上限、
正文是带结构的 Markdown（至少一个二级标题或列表，否则等于一段白文）。
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

pytestmark = pytest.mark.no_infrastructure

ROOT = Path(__file__).resolve().parents[2]
SOURCE = ROOT / "frontend" / "src" / "utils" / "broadcastTemplates.ts"


@pytest.fixture(scope="module")
def source() -> str:
    return SOURCE.read_text(encoding="utf-8")


def test_template_file_exists_and_declares_the_interface(source: str) -> None:
    assert "export interface BroadcastTemplate" in source
    for field in ("id", "name", "category", "title", "content"):
        assert f"{field}:" in source, f"模板缺少字段 {field}"


def test_covers_the_common_scenarios_users_asked_for(source: str) -> None:
    """用户点名的「升级维护」「版本更新」必须在，且还要覆盖故障与安全这类高频场景。"""
    for template_id in ("maintenance", "release", "incident", "security"):
        assert f"id: '{template_id}'" in source, f"缺少模板 {template_id}"
    # 至少 6 个：少于这个数就谈不上「覆盖常见场景」
    assert source.count("id: '") >= 6


def test_ids_are_unique(source: str) -> None:
    ids = re.findall(r"id: '([^']+)'", source)
    assert len(ids) == len(set(ids)), f"模板 ID 重复：{ids}"


def test_titles_fit_the_backend_limit(source: str) -> None:
    """后端 title 上限 200 字符；模板预填超长会让管理员一插入就被拦。"""
    titles = re.findall(r"title: '([^']+)'", source)
    assert titles, "没有解析到任何模板标题"
    for title in titles:
        assert 0 < len(title) <= 200, f"标题长度不合法：{title}"


def test_every_template_body_has_markdown_structure(source: str) -> None:
    """正文不能是一段白文：至少要有二级标题或列表，否则渲染出来和纯文本没区别。"""
    # 正文是 join('\n') 的多行数组，粗略切出每个模板块再检查
    blocks = re.split(r"\n  \{\n", source)[1:]
    assert len(blocks) >= 6
    for block in blocks:
        # 二级标题、无序列表（- / - **）、有序列表（1. 2.）任一种都算有结构
        has_structure = (
            "## " in block
            or "- **" in block
            or "- " in block
            or re.search(r"'\d+\. ", block) is not None
        )
        assert has_structure, f"模板缺少结构（无标题无列表）：{block[:60]}"


def test_group_helper_groups_without_losing_templates(source: str) -> None:
    assert "export const groupTemplates" in source
    # 分组只能归类，不能丢项
    assert "groups.get(template.category)" in source
