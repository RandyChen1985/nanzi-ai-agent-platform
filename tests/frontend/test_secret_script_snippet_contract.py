"""凭据中心（个人端 + 管理端）多选生成 Python / Bash 脚本示例代码契约。

锁定四件事：
1. 纯函数行为（防变量名冲突、结构化字段提取、Python/Bash 生成、前置避坑提示）由 Node 真跑通过；
2. 共享弹窗组件按 `mode` 区分结构化字段查询接口：管理页走 `/admin/{id}/structure`（避免未授权 404），
   个人页走 `/{id}/fields`；
3. 个人凭据中心（`SecretCenter.vue`）支持列表多选、跨页签累加勾选、右侧单条快捷生成与底部悬浮栏；
4. 系统凭据管理页（`AdminSecretCenter.vue`）在卡片与列表两种视图均支持勾选、并在 `⋯` 菜单提供单条入口。
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

pytestmark = pytest.mark.no_infrastructure

ROOT = Path(__file__).resolve().parents[2]
MODAL = ROOT / "frontend/src/components/secrets/SecretScriptSnippetModal.vue"
MINE = ROOT / "frontend/src/views/SecretCenter.vue"
ADMIN = ROOT / "frontend/src/views/AdminSecretCenter.vue"
ROW_ACTIONS = ROOT / "frontend/src/components/secrets/SecretRowActions.vue"


def _run_node(script: str) -> str:
    proc = subprocess.run(
        ["node", "--experimental-strip-types", "--no-warnings", script],
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    return proc.stdout


@pytest.mark.skipif(shutil.which("node") is None, reason="需要 node 才能执行纯函数行为测试")
def test_snippet_generator_behaviour_runs_in_node() -> None:
    output = _run_node("tests/frontend/secret_script_snippet.mjs")
    assert "secret_script_snippet: all assertions passed" in output


def test_modal_splits_structure_endpoint_between_user_and_admin() -> None:
    source = MODAL.read_text(encoding="utf-8")
    assert "/api/portal/secrets/admin/${encodeURIComponent(item.id)}/structure" in source
    assert "/api/portal/secrets/${encodeURIComponent(item.id)}/fields" in source
    assert "extractFieldPathsFromResponse(" in source
    assert "generateScriptSnippet(" in source
    assert "collectSnippetWarnings(" in source
    assert '<Teleport to="body">' in source
    # 输入框不得在键入中强制替换成 SECRET，避免用户无法清空或输入下划线
    assert "varName: sanitizeVarIdentifier(" not in source
    # 弹窗需支持 Esc 关闭并清理监听，且重开时清空字段缓存以反映轮换变更
    assert "event.key === 'Escape'" in source
    assert "onBeforeUnmount(" in source
    assert "fieldsBySecretId.value = {}" in source
    # 合并为单个 watch 防止打开弹窗与切列表同一 tick 双发请求
    assert source.count("watch(") == 1


def test_personal_secret_center_wires_multiselect_and_modal() -> None:
    source = MINE.read_text(encoding="utf-8")
    assert "SecretScriptSnippetModal" in source
    assert 'mode="user"' in source
    assert "toggleAllVisibleChecked" in source
    assert "openSnippetGenerator('python')" in source
    assert "openSnippetGenerator('bash')" in source
    assert "openSnippetGenerator('python', selected.id)" in source
    assert "filterKind = 'checked'" in source
    # 切回「我的凭据 / 系统共享」时需退出跨页已勾选视图
    assert "watch(scope," in source
    # 悬浮条层级低于 Toast(z-60) 与页面弹窗(z-100)，且勾选态为页面底部预留留白
    assert "z-[55]" in source
    assert "pb-20" in source


def test_admin_secret_center_wires_multiselect_in_card_and_list_views() -> None:
    source = ADMIN.read_text(encoding="utf-8")
    actions = ROW_ACTIONS.read_text(encoding="utf-8")

    assert "SecretScriptSnippetModal" in source
    assert 'mode="admin"' in source
    assert "toggleAllVisibleChecked" in source
    assert "openSnippetGenerator('python')" in source
    assert "openSnippetGenerator('bash')" in source
    assert '@snippet="openSnippetGenerator(\'python\', item.id)"' in source
    # 卡片视图与列表视图各自都有单行勾选框
    assert source.count("toggleChecked(item.id,") >= 2
    assert "z-[55]" in source
    assert "pb-20" in source
    assert "生成脚本代码" in actions


def test_modal_only_marks_structured_fields_fetched_after_success() -> None:
    """字段拉取失败后不能留一个「已拉过」的假缓存。

    ``fetchedFieldIds`` 必须在请求成功后再登记；否则一次网络失败后，同一弹窗
    生命周期内不会再重试，而且并发再拉时会因旧请求被 seq 作废、又无人补拉，
    字段选择器会永久空白。
    """
    source = MODAL.read_text(encoding="utf-8")

    fetched_at = source.index("fetchedFieldIds.add(item.id)")
    request_at = source.index("const res = await axios.get(url)")
    assert fetched_at > request_at
    assert "fieldsBySecretId.value = { ...fieldsBySecretId.value, [item.id]: paths }" in source
