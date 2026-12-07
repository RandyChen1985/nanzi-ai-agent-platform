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
    """`/static/uploads/…` 放行看「形状 + 归属」，不要求文件存在。

    文件被清理或尚未落盘时摘掉整个附件，只会把「文件丢了」变成「附件莫名消失」
    （review 复核）。但**归属必须校验**（Review H2）：全局 `data/uploads/` 是共享目录，
    只有管理员、服务端已持久化的历史来源（`context_step_history`）或显式
    `trusted_urls` 才能引用其中的任意文件；普通用户不能凭一个路径就拿到别人的上传。

    本用例早先直接拿 `user_info=None` 断言 True —— 那是归属校验落地之前的口径，
    与本文件锁定的安全契约相反，已按现行实现改写。
    """
    owner = {"user_id": 12, "role": "user"}
    admin = {"user_id": 1, "role": "admin"}
    # 不要求文件存在：历史来源 / 可信 URL / 管理员三种合法身份都只校验形状
    assert (
        attachment_url_allowed(
            "/static/uploads/nanzi-missing-9c1.png", None, source="context_step_history"
        )
        is True
    )
    assert attachment_url_allowed("/static/uploads/nanzi-missing-9c1.png", admin) is True
    assert (
        attachment_url_allowed(
            "/static/uploads/nanzi-missing-9c1.png",
            owner,
            trusted_urls={"/static/uploads/nanzi-missing-9c1.png"},
        )
        is True
    )
    # 普通用户凭空引用别人的全局上传、以及匿名调用：都拒绝（不当入口凭证）
    assert attachment_url_allowed("/static/uploads/nanzi-missing-9c1.png", owner) is False
    assert attachment_url_allowed("/static/uploads/nanzi-missing-9c1.png", None) is False
    # 头像：多级路径放行本人，别人引用同一个头像拒绝
    assert attachment_url_allowed("/static/uploads/avatars/12/a.png", owner) is True
    assert (
        attachment_url_allowed(
            "/static/uploads/avatars/12/a.png", {"user_id": 13, "role": "user"}
        )
        is False
    )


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
    """`/static/uploads/avatars/<uid>/x.png` 这类多级资源必须（对本人）放行。

    历史缺陷：只取 `basename`，导致头像等真实存在的多级上传资源被判成非法附件
    （review 复核发现的误伤）。放行与否取决于归属，与文件是否存在无关；
    早先这里同样用 `user_info=None` 断言 True，归属校验落地后已不成立。
    """
    nested = tmp_path / "avatars" / "12"
    nested.mkdir(parents=True)
    (nested / "a.png").write_bytes(b"png")
    monkeypatch.setattr(
        "app.services.ai.attachment_guard._uploads_root", lambda: str(tmp_path)
    )

    owner = {"user_id": 12, "role": "user"}
    assert attachment_url_allowed("/static/uploads/avatars/12/a.png", owner) is True
    assert attachment_url_allowed("/static/uploads/avatars/12/missing.png", owner) is True
    # 别人引用同一个头像 / 带穿越段：拒绝
    assert (
        attachment_url_allowed(
            "/static/uploads/avatars/12/a.png", {"user_id": 13, "role": "user"}
        )
        is False
    )
    assert attachment_url_allowed("/static/uploads/../x.png", owner) is False


def test_relative_paths_to_other_workspace_or_ungranted_team_are_rejected(tmp_path, monkeypatch):
    """相对路径不再一律放行：指向他人工作区或未授权团队空间必须拒绝（Review C8）。"""
    data_root = tmp_path / "data"
    bob_file = data_root / "agent_workspaces" / "bob__2" / "secret.txt"
    bob_file.parent.mkdir(parents=True)
    bob_file.write_text("bob secret", encoding="utf-8")

    alice_file = data_root / "agent_workspaces" / "alice__1" / "mine.txt"
    alice_file.parent.mkdir(parents=True)
    alice_file.write_text("alice ok", encoding="utf-8")

    team_secret = data_root / "team" / "finance" / "salary.xlsx"
    team_secret.parent.mkdir(parents=True)
    team_secret.write_text("salary", encoding="utf-8")

    monkeypatch.setattr("app.utils.fs_paths.get_data_base_dir", lambda: str(data_root))
    monkeypatch.setattr("app.utils.fs_access.get_data_base_dir", lambda base=None: str(data_root))
    monkeypatch.setattr(
        "app.services.ai.runtime.agentscope.workspace.default_workspace_root",
        lambda: str(data_root / "agent_workspaces"),
    )

    alice = {"user_id": 1, "id": 1, "user_name": "alice", "role": "user", "fs_acl": {"spaces": {}}}
    assert attachment_url_allowed("agent_workspaces/bob__2/secret.txt", alice) is False
    assert attachment_url_allowed("data/agent_workspaces/bob__2/secret.txt", alice) is False
    assert attachment_url_allowed("team/finance/salary.xlsx", alice) is False
    assert attachment_url_allowed("data/team/finance/salary.xlsx", alice) is False
    assert attachment_url_allowed("../etc/passwd", alice) is False
    assert attachment_url_allowed("agent_workspaces/alice__1/mine.txt", alice) is True

    alice_with_team = {
        **alice,
        "fs_acl": {
            "spaces": {
                "sp-fin": {"slug": "finance", "name": "财务", "owner": False, "prefixes": {"": "read"}}
            }
        },
    }
    assert attachment_url_allowed("team/finance/salary.xlsx", alice_with_team) is True
    assert attachment_url_allowed(str(team_secret), alice_with_team) is True


def test_sanitize_only_mutates_messages_with_removed_files():
    """仅当本条消息确实剔除了附件时才覆盖 `msg['files']`（修复跨消息误用累计 removed）。"""
    second_files = [{"type": "file", "url": "docs/ok.txt"}]
    messages = [
        {
            "role": "user",
            "content": "m1",
            "files": [{"type": "local_file", "url": "/etc/passwd"}],
        },
        {
            "role": "user",
            "content": "m2",
            "files": second_files,
        },
    ]
    removed = sanitize_attachment_paths(messages, None, source="test")
    assert removed == 1
    assert messages[0]["files"] == []
    assert messages[1]["files"] is second_files


def test_executors_common_skips_skill_kb_and_enforces_user_acl(tmp_path, monkeypatch):
    """`executors/common.py` 必须跳过 skill/knowledge_base，并对有 user_info 的本地路径校 ACL。"""
    from app.services.ai.executors.common import (
        _attachment_abs_path,
        _resolve_image_local_path,
        convert_history_to_messages,
    )

    data_root = tmp_path / "data"
    bob_img = data_root / "agent_workspaces" / "bob__2" / "secret.png"
    bob_img.parent.mkdir(parents=True)
    bob_img.write_bytes(b"\x89PNG\r\n\x1a\n")

    alice_img = data_root / "agent_workspaces" / "alice__1" / "mine.png"
    alice_img.parent.mkdir(parents=True)
    alice_img.write_bytes(b"\x89PNG\r\n\x1a\n")

    team_trash = data_root / "team" / "finance" / ".TRASH" / "del.png"
    team_trash.parent.mkdir(parents=True)
    team_trash.write_bytes(b"\x89PNG\r\n\x1a\n")

    monkeypatch.setattr("app.services.ai.executors.common.get_data_base_dir", lambda: str(data_root))
    monkeypatch.setattr("app.utils.fs_paths.get_data_base_dir", lambda: str(data_root))
    monkeypatch.setattr("app.utils.fs_access.get_data_base_dir", lambda base=None: str(data_root))
    monkeypatch.setattr(
        "app.services.ai.runtime.agentscope.workspace.default_workspace_root",
        lambda: str(data_root / "agent_workspaces"),
    )

    alice = {
        "user_id": 1,
        "id": 1,
        "user_name": "alice",
        "role": "user",
        "fs_acl": {
            "spaces": {
                "sp-fin": {"slug": "finance", "name": "财务", "owner": True, "prefixes": {"": "write"}}
            }
        },
    }

    # skill / knowledge_base 即使伪造绝对路径也不得解析为本地附件或图片
    assert _resolve_image_local_path({"type": "skill", "url": str(alice_img)}, user_info=alice) is None
    assert _attachment_abs_path({"type": "skill", "url": str(bob_img)}, user_info=alice) == ""
    assert _attachment_abs_path({"type": "knowledge_base", "url": str(bob_img)}, user_info=alice) == ""

    # 他人工作区图片与团队 .TRASH 图片被拒，本人图片放行
    assert _resolve_image_local_path({"type": "local_file", "url": str(bob_img)}, user_info=alice) is None
    assert _attachment_abs_path({"type": "local_file", "url": str(bob_img)}, user_info=alice) == ""
    assert _resolve_image_local_path({"type": "local_file", "url": str(team_trash)}, user_info=alice) is None
    assert _resolve_image_local_path({"type": "local_file", "url": str(alice_img)}, user_info=alice) == str(
        alice_img.resolve()
    )

    # convert_history_to_messages 向下传 user_info：不编码也不透传他人本地图片路径
    msgs = convert_history_to_messages(
        [
            {
                "role": "user",
                "content": "看图",
                "files": [{"type": "local_file", "url": str(bob_img), "ext": ".png"}],
            }
        ],
        user_info=alice,
    )
    assert isinstance(msgs[0].content, str)
    assert str(bob_img) not in msgs[0].content


def test_chat_completions_hydrates_acl_before_sanitizing_attachments():
    """契约校验：chat.py 必须在 sanitize_attachment_paths 之前水合 fs_acl，防合法团队附件被误杀。"""
    from pathlib import Path

    chat_src = (
        Path(__file__).resolve().parents[2] / "app/api/v1/endpoints/chat.py"
    ).read_text(encoding="utf-8")
    hydrate_pos = chat_src.index("await hydrate_acl_snapshot(db, user_info)")
    sanitize_pos = chat_src.index(
        'sanitize_attachment_paths(history, user_info, source="chat_completions")'
    )
    assert hydrate_pos < sanitize_pos


def test_context_step_sanitizes_server_history_attachments():
    """契约校验：context_step 读取 server_history 后必须二次清洗附件路径（防撤权后历史外发）。"""
    from pathlib import Path

    ctx_src = (
        Path(__file__).resolve().parents[2]
        / "app/services/ai/pipeline/steps/context_step.py"
    ).read_text(encoding="utf-8")
    assert 'source="context_step_history"' in ctx_src
