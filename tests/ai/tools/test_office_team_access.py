"""Office 工具（Word / Excel）对团队空间的读写。

历史状态：Word/Excel 工具**完全无法**碰团队空间——
- 读：`data/team/<slug>/` 不在 `resolve_document_input_path` 的白名单里，直接
  「文件不在当前会话允许访问的目录中」；
- 写：`resolve_document_output_path` 硬编码落到本人 `docs/`，参数只收文件名。

现在按「只在 Office 工具开放、邮件附件保持关闭」（安全优先）放开：

| 入口 | 团队空间 |
| --- | --- |
| `word_document_read` / `excel_document_read` | ✅ 按目录授权（read 或 write 均可读） |
| `word_document_write` / `excel_document_write` + `output_dir` | ✅ 需要该目录 **write** |
| 邮件附件（`resolve_email_attachments`） | ❌ 刻意保持拒绝 |
| 知识库导入（`knowledge_admin_tools`） | ❌ 未开放（另一个产品决策） |

写团队目录时会先备份已存在的同名文件到 `.versions`。
"""
import pytest
from docx import Document
from openpyxl import Workbook, load_workbook

from app.core.context import AgentContext, set_agent_context

pytestmark = pytest.mark.no_infrastructure

SLUG = "demo"


@pytest.fixture
def office_env(tmp_path, monkeypatch):
    """把 data 根、团队根搬到 tmp_path，并造一个团队空间。"""
    from app.services.ai.tools import document_paths
    from app.utils import fs_access

    data_root = tmp_path / "data"
    team_root = data_root / "team"
    team_space = team_root / SLUG
    reports = team_space / "reports"
    readonly_dir = team_space / "archive"
    reports.mkdir(parents=True)
    readonly_dir.mkdir(parents=True)
    (data_root / "uploads").mkdir()

    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "Budget"
    sheet.append(["项目", "金额"])
    sheet.append(["差旅", 1200])
    xlsx_path = reports / "预算.xlsx"
    workbook.save(xlsx_path)

    docx_path = reports / "纪要.docx"
    doc = Document()
    doc.add_paragraph("团队会议纪要")
    doc.save(docx_path)

    monkeypatch.setattr(document_paths, "get_data_base_dir", lambda: str(data_root))
    # `fs_access.normalize_fs_path()` 要求路径在 data 根之下，否则返回 None →
    # `is_team_fs_path()` 直接判否。所以 data 根必须一起搬，`get_team_root()`
    # 也就自然指向 `<tmp>/data/team`，不用单独 patch。
    monkeypatch.setattr(fs_access, "get_data_base_dir", lambda base=None: str(data_root))
    assert fs_access.get_team_root() == str(team_root), fs_access.get_team_root()

    async def _workspace_root():
        return str(tmp_path / "agent_workspaces")

    monkeypatch.setattr(document_paths, "resolve_workspace_root", _workspace_root)

    return {
        "data_root": data_root,
        "team_root": team_root,
        "team_space": team_space,
        "reports": reports,
        "readonly_dir": readonly_dir,
        "xlsx": xlsx_path,
        "docx": docx_path,
    }


def _set_context(*, allow_write: bool) -> dict:
    """装好工具上下文 + 权限快照。

    `current_user_info` 是 ContextVar，而且权限判定读的正是它。必须在**测试函数体内**
    （即 async task 的 context 里）设置——放在同步 fixture 里 set 的值传不进来。
    """
    from app.utils.context import current_user_info

    set_agent_context(
        AgentContext(
            agent_id="agent",
            agent_name="Agent",
            user_id=1,
            conversation_id="conv-office",
        )
    )
    # `reports/` 可写；`archive/` 只读
    permission = "write" if allow_write else "read"
    acl = {
        "spaces": {
            "sp-demo": {
                "slug": SLUG,
                "name": "演示空间",
                "owner": False,
                "prefixes": {"reports": permission, "archive": "read"},
            }
        }
    }
    info = {"user_id": "1", "fs_acl": acl}
    current_user_info.set(info)
    return info


# --------------------------------------------------------------------------- #
# 读
# --------------------------------------------------------------------------- #


@pytest.mark.asyncio
async def test_read_team_xlsx(office_env):
    """团队空间里的 Excel 可以读——这是「AI 能分析团队报表」的前提。"""
    from app.services.ai.tools.excel_document_tool import excel_document_read

    _set_context(allow_write=False)
    result = await excel_document_read.ainvoke(
        {"path": str(office_env["xlsx"]), "action": "inspect"}
    )
    assert result["status"] == "ok", result
    assert result["data"]["sheets"][0]["name"] == "Budget"


@pytest.mark.asyncio
async def test_read_team_docx(office_env):
    from app.services.ai.tools.word_document_tool import word_document_read

    _set_context(allow_write=False)
    result = await word_document_read.ainvoke(
        {"path": str(office_env["docx"]), "action": "inspect"}
    )
    text = str(result)
    assert "团队会议纪要" in text, text


@pytest.mark.asyncio
async def test_read_ungranted_team_path_is_rejected(office_env):
    """未授权的团队目录仍要拒绝：放开团队空间不等于放开整个 data/team。"""
    from app.services.ai.tools.document_paths import (
        DocumentPathError,
        resolve_document_input_path,
    )

    _set_context(allow_write=False)
    stranger = office_env["team_root"] / "other-space"
    stranger.mkdir(parents=True)
    target = stranger / "secret.xlsx"
    Workbook().save(target)

    with pytest.raises(DocumentPathError) as excinfo:
        await resolve_document_input_path(
            str(target),
            allowed_attachment_paths=[],
            user_id=1,
            conversation_id="conv-office",
            allowed_extensions={".xlsx"},
            user_name="alice",
            user_info={"user_id": "1", "fs_acl": {"spaces": {}}},
            allow_team=True,
        )
    assert "团队空间" in str(excinfo.value), excinfo.value


@pytest.mark.asyncio
async def test_email_attachment_still_rejects_team_file(office_env):
    """**安全边界**：邮件附件不传 `allow_team`，团队文件不能当附件外发。"""
    from app.services.ai.tools.document_paths import (
        DocumentPathError,
        resolve_email_attachments,
    )

    _set_context(allow_write=True)
    with pytest.raises(DocumentPathError):
        await resolve_email_attachments(
            [str(office_env["xlsx"])],
            allowed_attachment_paths=[],
            user_id=1,
            conversation_id="conv-office",
            user_name="alice",
        )


# --------------------------------------------------------------------------- #
# 写
# --------------------------------------------------------------------------- #


@pytest.mark.asyncio
async def test_write_xlsx_into_team_dir(office_env):
    """有写权限时，生成的工作簿直接落到团队目录。"""
    from app.services.ai.tools.excel_document_tool import excel_document_write

    _set_context(allow_write=True)
    target_dir = str(office_env["reports"])
    result = await excel_document_write.ainvoke(
        {
            "action": "create",
            "output_filename": "周报.xlsx",
            "output_dir": target_dir,
            "rows": [["周", "完成"], ["W1", 3]],
        }
    )
    assert result.get("status") in (None, "ok"), result
    produced = office_env["reports"] / "周报.xlsx"
    assert produced.is_file(), list(office_env["reports"].iterdir())
    workbook = load_workbook(produced)
    assert workbook.active.cell(row=2, column=1).value == "W1"
    workbook.close()


@pytest.mark.asyncio
async def test_write_docx_into_team_dir(office_env):
    from app.services.ai.tools.word_document_tool import word_document_write

    _set_context(allow_write=True)
    await word_document_write.ainvoke(
        {
            "action": "create",
            "output_filename": "会议记录.docx",
            "output_dir": str(office_env["reports"]),
            "title": "周会",
            "paragraphs": ["讨论了发布节奏"],
        }
    )
    produced = office_env["reports"] / "会议记录.docx"
    assert produced.is_file(), list(office_env["reports"].iterdir())
    text = "\n".join(p.text for p in Document(produced).paragraphs)
    assert "发布节奏" in text, text


@pytest.mark.asyncio
async def test_write_to_readonly_team_dir_is_rejected(office_env):
    from app.services.ai.tools.document_paths import (
        DocumentPathError,
        resolve_document_output_path,
    )

    _set_context(allow_write=True)  # reports 可写，archive 只读
    with pytest.raises(DocumentPathError) as excinfo:
        await resolve_document_output_path(
            "越权.xlsx",
            user_id=1,
            conversation_id="conv-office",
            allowed_extensions={".xlsx"},
            user_name="alice",
            target_dir=str(office_env["readonly_dir"]),
            user_info={
                "user_id": "1",
                "fs_acl": {
                    "spaces": {
                        "sp-demo": {
                            "slug": SLUG,
                            "owner": False,
                            "prefixes": {"reports": "write", "archive": "read"},
                        }
                    }
                },
            },
        )
    assert "可编辑权限" in str(excinfo.value), excinfo.value


@pytest.mark.asyncio
async def test_overwrite_in_team_dir_keeps_version(office_env):
    """覆盖团队文件前必须留历史副本（与 write_file 同口径）。"""
    from app.services.ai.tools.excel_document_tool import excel_document_write

    _set_context(allow_write=True)
    existing = office_env["reports"] / "预算.xlsx"
    before = existing.read_bytes()

    await excel_document_write.ainvoke(
        {
            "action": "write_cells",
            "output_filename": "预算.xlsx",
            "output_dir": str(office_env["reports"]),
            "path": str(existing),
            "sheet_name": "Budget",
            "cells": [{"address": "B2", "value": 1300}],
        }
    )

    versions = office_env["team_space"] / ".versions" / "reports"
    assert versions.is_dir(), list((office_env["team_space"]).iterdir())
    backups = [n for n in versions.iterdir() if n.name.startswith("预算.xlsx.")]
    assert len(backups) == 1, list(versions.iterdir())
    assert backups[0].read_bytes() == before, "历史副本必须是覆盖前的内容"


@pytest.mark.asyncio
async def test_team_office_write_failure_cleans_new_backup_and_temp(office_env):
    """Office 保存失败时原文件不动，本次新建的重复历史副本与临时文件必须回收。"""
    from app.services.ai.tools.document_paths import team_document_write_transaction

    _set_context(allow_write=True)
    target = office_env["xlsx"]
    before = target.read_bytes()

    with pytest.raises(RuntimeError, match="save failed"):
        async with team_document_write_transaction(target) as write_path:
            write_path.write_bytes(b"partial workbook")
            raise RuntimeError("save failed")

    assert target.read_bytes() == before
    versions = office_env["team_space"] / ".versions" / "reports"
    assert not versions.exists() or not list(versions.iterdir())
    assert not [
        path
        for path in target.parent.iterdir()
        if path.name.startswith(".office-write-")
    ]


@pytest.mark.asyncio
async def test_team_office_backup_cancellation_cleans_new_backup(
    office_env, monkeypatch
):
    """取消发生在备份线程内时，等待后台结果并回收目标未变的重复历史副本。"""
    import asyncio
    import threading

    from app.services.ai.tools.document_paths import team_document_write_transaction
    from app.utils import fs_versions

    _set_context(allow_write=True)
    target = office_env["xlsx"]
    before = target.read_bytes()
    started = threading.Event()
    release = threading.Event()
    real_backup = fs_versions.backup_team_file_before_overwrite

    def slow_backup(*args, **kwargs):
        result = real_backup(*args, **kwargs)
        started.set()
        assert release.wait(2)
        return result

    monkeypatch.setattr(
        fs_versions, "backup_team_file_before_overwrite", slow_backup
    )

    async def run_transaction() -> None:
        async with team_document_write_transaction(target) as write_path:
            write_path.write_bytes(b"partial workbook")

    task = asyncio.create_task(run_transaction())
    for _ in range(200):
        if started.is_set():
            break
        await asyncio.sleep(0.01)
    assert started.is_set()
    task.cancel()
    release.set()
    with pytest.raises(asyncio.CancelledError):
        await task

    assert target.read_bytes() == before
    versions = office_env["team_space"] / ".versions" / "reports"
    assert not versions.exists() or not list(versions.iterdir())


@pytest.mark.asyncio
async def test_output_dir_outside_team_is_rejected(office_env):
    """非团队目录一律拒绝：个人文件的出口只有 docs/。"""
    from app.services.ai.tools.document_paths import (
        DocumentPathError,
        resolve_document_output_path,
    )

    _set_context(allow_write=True)
    with pytest.raises(DocumentPathError) as excinfo:
        await resolve_document_output_path(
            "x.xlsx",
            user_id=1,
            conversation_id="conv-office",
            allowed_extensions={".xlsx"},
            user_name="alice",
            target_dir=str(office_env["data_root"] / "uploads"),
            user_info={"user_id": "1", "fs_acl": {"spaces": {}}},
        )
    assert "团队空间" in str(excinfo.value), excinfo.value


@pytest.mark.asyncio
async def test_default_output_dir_still_personal_docs(office_env):
    """不传 output_dir 时行为不变：落本人 docs/。"""
    from app.services.ai.tools.document_paths import resolve_document_output_path

    _set_context(allow_write=True)
    output = await resolve_document_output_path(
        "普通.xlsx",
        user_id=1,
        conversation_id="conv-office",
        allowed_extensions={".xlsx"},
        user_name="alice",
        user_info={"user_id": "1", "fs_acl": {"spaces": {}}},
    )
    assert output.parent.name == "docs", output


@pytest.mark.asyncio
async def test_resolve_document_output_path_refreshes_acl_and_rejects_symlink(
    office_env, monkeypatch
):
    """写团队目录前刷新 ACL 快照，且拒绝输出目标本身为符号链接。"""
    from app.services.ai.tools.document_paths import (
        DocumentPathError,
        resolve_document_output_path,
    )

    refreshed: list[bool] = []

    async def _fake_refresh(u_info, **_kwargs):
        refreshed.append(True)
        return u_info.get("fs_acl") or {"spaces": {}}

    monkeypatch.setattr(
        "app.services.fs_share_access.refresh_acl_snapshot_if_stale",
        _fake_refresh,
    )

    user_info = _set_context(allow_write=True)
    # 指向只读目录的软链目标必须被拒绝
    symlink_target = office_env["reports"] / "trap.xlsx"
    symlink_target.symlink_to(office_env["readonly_dir"] / "ro.xlsx")

    with pytest.raises(DocumentPathError, match="符号链接"):
        await resolve_document_output_path(
            "trap.xlsx",
            user_id=1,
            conversation_id="conv-office",
            allowed_extensions={".xlsx"},
            user_name="alice",
            target_dir=str(office_env["reports"]),
            user_info=user_info,
        )
    assert refreshed == [True]
