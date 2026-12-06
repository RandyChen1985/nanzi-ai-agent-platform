"""附件路径守卫（Review C8 入口侧）的单元测试。"""

from __future__ import annotations

import pytest

from app.services.ai.attachment_guard import (
    attachment_url_allowed,
    sanitize_attachment_paths,
)

pytestmark = pytest.mark.no_infrastructure


def test_relative_and_remote_urls_are_passthrough():
    """相对/逻辑路径与公网链接不指向服务器文件系统，交给工具层或浏览器处理。"""
    assert attachment_url_allowed("docs/报告.docx", None) is True
    assert attachment_url_allowed("workspace://file?path=docs/a.md", None) is True
    assert attachment_url_allowed("https://cdn.example.com/a.png", None) is True
    assert attachment_url_allowed("", None) is True


def test_system_absolute_path_is_rejected():
    """`/etc/passwd` 这类宿主文件不是任何用户的合法附件。"""
    assert attachment_url_allowed("/etc/passwd", None) is False


def test_missing_absolute_path_is_rejected():
    """不存在的绝对路径没有正当用途，只可能是探测。"""
    assert attachment_url_allowed("/tmp/nanzi-not-exists-4f8a2c", None) is False


def test_static_uploads_traversal_is_rejected():
    """`/static/uploads/../../etc/passwd` 会被 basename 收窄，落点不存在即拒。"""
    assert attachment_url_allowed("/static/uploads/../../etc/passwd", None) is False


def test_static_uploads_only_checks_shape():
    """`/static/uploads/…` 只校验形状，不要求文件存在。

    这条前缀只能映射到 `<data>/uploads/` 之内，本身就是安全面；文件被清理或尚未落盘时
    摘掉整个附件，只会把「文件丢了」变成「附件莫名消失」（review 复核）。
    """
    assert attachment_url_allowed("/static/uploads/nanzi-missing-9c1.png", None) is True
    assert attachment_url_allowed("/static/uploads/avatars/12/a.png", None) is True


def test_skill_and_knowledge_base_types_are_untouched():
    """技能/知识库的 `url` 不是文件路径，由各自清洗逻辑负责。"""
    messages = [
        {
            "role": "user",
            "content": "hi",
            "files": [
                {"type": "skill", "url": "/etc/passwd"},
                {"type": "knowledge_base", "url": "kb-1"},
            ],
        }
    ]
    assert sanitize_attachment_paths(messages, None) == 0
    assert len(messages[0]["files"]) == 2


def test_sanitize_removes_illegal_attachments_and_keeps_legal_ones():
    messages = [
        {
            "role": "user",
            "content": "看下这两个文件",
            "files": [
                {"type": "local_file", "url": "/etc/passwd", "filename": "passwd"},
                {"type": "file", "url": "docs/a.txt", "filename": "a.txt"},
                {"type": "image", "url": "https://cdn.example.com/a.png"},
            ],
        },
        {"role": "assistant", "content": "好的"},
    ]
    removed = sanitize_attachment_paths(messages, None, source="test")

    assert removed == 1
    remaining = [item.get("url") for item in messages[0]["files"]]
    assert "/etc/passwd" not in remaining
    assert "docs/a.txt" in remaining
    assert "https://cdn.example.com/a.png" in remaining


def test_sanitize_is_noop_for_messages_without_files():
    messages = [{"role": "user", "content": "no attachments"}]
    assert sanitize_attachment_paths(messages, None) == 0
    assert "files" not in messages[0]


def test_generic_static_prefix_rejects_traversal():
    """`/static/…` 不是文件系统路径，但也不该把 `..` 段当静态资源放行。

    真正的读取由工具层再收口；这里锁的是入口防线的口径：除了 `/static/uploads/<name>`
    这种明确映射到 `<data>/uploads` 的形态，其它 `/static/…` 至少不能带穿越段。
    """
    assert attachment_url_allowed("/static/branding/logo.png", None) is True
    assert attachment_url_allowed("/static/../etc/passwd", None) is False
    assert attachment_url_allowed("/static/a/../../etc/passwd", None) is False


def test_static_uploads_supports_nested_paths(tmp_path, monkeypatch):
    """`/static/uploads/avatars/<uid>/x.png` 这类多级资源必须放行。

    历史缺陷：只取 `basename`，导致头像等真实存在的多级上传资源被判成非法附件
    （review 复核发现的误伤）。
    """
    nested = tmp_path / "avatars" / "12"
    nested.mkdir(parents=True)
    (nested / "a.png").write_bytes(b"png")
    monkeypatch.setattr(
        "app.services.ai.attachment_guard._uploads_root", lambda: str(tmp_path)
    )

    assert attachment_url_allowed("/static/uploads/avatars/12/a.png", None) is True
    assert attachment_url_allowed("/static/uploads/avatars/12/missing.png", None) is True
    assert attachment_url_allowed("/static/uploads/../x.png", None) is False
