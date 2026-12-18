import os
import shutil
import uuid

import pytest
from httpx import ASGITransport, AsyncClient

from app.main import app
from app.utils.fs_access import get_user_private_workspace_root
from app.utils.fs_paths import get_data_base_dir


@pytest.mark.asyncio
async def test_check_exists_distinguishes_workspace_files_from_arbitrary_paths(
    db_session, valid_api_key
):
    """批量校验：本人工作区文件返回 True，非工作区路径、不存在路径、目录与越权路径统一返回 False。"""
    conv_id = f"conv-check-exists-{uuid.uuid4().hex[:8]}"
    created_dirs: list[str] = []

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        me_resp = await client.get(
            "/api/portal/auth/me",
            headers={"X-API-Key": valid_api_key},
        )
        assert me_resp.status_code == 200
        workspace_root = get_user_private_workspace_root(me_resp.json()["data"])
        assert workspace_root
        os.makedirs(workspace_root, exist_ok=True)

        session_dir = os.path.join(workspace_root, "sessions", conv_id)
        docs_sub = os.path.join(session_dir, "reports")
        os.makedirs(docs_sub, exist_ok=True)
        created_dirs.append(session_dir)

        real_file = os.path.join(docs_sub, "summary.md")
        with open(real_file, "w", encoding="utf-8") as handle:
            handle.write("# summary")

        jsonl_file = os.path.join(docs_sub, "records.jsonl")
        with open(jsonl_file, "w", encoding="utf-8") as handle:
            handle.write('{"ok": true}\n')

        amp_file = os.path.join(docs_sub, "R&D.md")
        with open(amp_file, "w", encoding="utf-8") as handle:
            handle.write("# R&D")

        # 构造另一个用户的私有文件，验证越权不会返回 True 也不会抛 403 泄漏差异
        base = get_data_base_dir()
        other_dir = os.path.join(base, "agent_workspaces", f"other_user__{uuid.uuid4().hex[:6]}")
        os.makedirs(other_dir, exist_ok=True)
        created_dirs.append(other_dir)
        other_file = os.path.join(other_dir, "secret.md")
        with open(other_file, "w", encoding="utf-8") as handle:
            handle.write("secret")

        # 构造指向工作区外部的软链接，验证软链逃逸被拦截为 False
        escape_link = os.path.join(docs_sub, "escape.txt")
        if os.path.lexists(escape_link):
            os.unlink(escape_link)
        os.symlink("/etc/hosts", escape_link)

        try:
            resp = await client.post(
                "/api/v1/chat/fs/check-exists",
                json={
                    "conversation_id": conv_id,
                    "paths": [
                        real_file,
                        "reports/summary.md",
                        "/workspace/reports/summary.md",
                        "reports/summary.md",  # 重复路径自动去重
                        "reports/records.jsonl",
                        "reports/R&D.md",
                        "docs/md/workspace_ks3_juicefs_ops_guide.md",
                        "reports/not_found.md",
                        docs_sub,  # 目录不是文件
                        other_file,
                        "../../etc/passwd",
                        escape_link,
                        "",
                    ],
                },
                headers={"X-API-Key": valid_api_key},
            )
            assert resp.status_code == 200
            body = resp.json()
            assert body["code"] == 200
            exists = body["data"]["exists"]

            assert exists[real_file] is True
            assert exists["reports/summary.md"] is True
            assert exists["/workspace/reports/summary.md"] is True
            assert exists["reports/records.jsonl"] is True
            assert exists["reports/R&D.md"] is True

            # .jsonl 在 check-exists 返回 True 后，实际调用 /preview 也必须能成功预览（不 400）
            preview_resp = await client.get(
                "/api/v1/chat/fs/preview",
                params={"path": "reports/records.jsonl", "conversation_id": conv_id},
                headers={"X-API-Key": valid_api_key},
            )
            assert preview_resp.status_code == 200
            assert '{"ok": true}' in preview_resp.text

            # 非工作区仓库路径、不存在路径、目录、他人的私有文件、路径穿越、越权软链一律 False
            assert exists["docs/md/workspace_ks3_juicefs_ops_guide.md"] is False
            assert exists["reports/not_found.md"] is False
            assert exists[docs_sub] is False
            assert exists[other_file] is False
            assert exists["../../etc/passwd"] is False
            assert exists[escape_link] is False
            assert exists[""] is False
        finally:
            for d in created_dirs:
                shutil.rmtree(d, ignore_errors=True)


@pytest.mark.asyncio
async def test_check_exists_empty_and_over_limit(db_session, valid_api_key):
    """空列表直接返回空映射；超过单次 100 条上限被请求校验拒绝。"""
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        empty_resp = await client.post(
            "/api/v1/chat/fs/check-exists",
            json={"paths": []},
            headers={"X-API-Key": valid_api_key},
        )
        assert empty_resp.status_code == 200
        assert empty_resp.json()["data"]["exists"] == {}

        over_limit_resp = await client.post(
            "/api/v1/chat/fs/check-exists",
            json={"paths": [f"docs/file_{i}.md" for i in range(101)]},
            headers={"X-API-Key": valid_api_key},
        )
        assert over_limit_resp.status_code in (400, 422)
