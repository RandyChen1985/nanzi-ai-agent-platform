from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

pytestmark = pytest.mark.no_infrastructure
ROOT = Path(__file__).resolve().parents[2]


def _read(relative: str) -> str:
    return (ROOT / relative).read_text(encoding="utf-8")


def test_identity_lifecycle_helpers_enforce_draft_owner_and_logout_actions():
    helper = _read("frontend/src/utils/workbenchIdentityLifecycle.ts")
    layout = _read("frontend/src/composables/useWorkbenchLayout.ts")
    templates = _read("frontend/src/composables/useWorkbenchTemplates.ts")
    page = _read("frontend/src/views/PersonalWorkbench.vue")

    # 草稿 key 必须由编辑开始时的 owner 决定，而不是 flush 时的 current user。
    assert "resolveWorkbenchDraftWriteTarget(draftOwnerId, currentUserId.value" in layout
    assert "flushLocalDraftForIdentitySwitch" in layout
    assert "invalidateForIdentityChange" in layout
    assert "clearStoredLocalDraft(draftOwnerId)" in layout
    assert "function clearTemplates" in templates
    assert "requestGeneration !== generation" in templates
    assert "onScopeDispose(() => {" in templates

    # 跨标签登出/换号要能与首屏水合、本页路由登出区分开。
    assert "resolveWorkbenchIdentityAction(" in page
    assert 'window.addEventListener("storage", handleWorkbenchStorage)' in page
    assert 'window.location.replace("/login")' in page
    assert "workbench-identity-reset-overlay" in page
    assert "if (identityResetPending.value || !userInfo.value) return" in page
    reset_idx = page.index("function beginWorkbenchIdentityReset(")
    reset_block = page[reset_idx : reset_idx + 1800]
    branch_idx = reset_block.index("if (nextIdentity !== null) {")
    branch_block = reset_block[branch_idx:]
    flush_branch, else_block = branch_block.split("} else {", 1)
    assert "flushLocalDraftForIdentitySwitch()" in flush_branch
    assert "discardLocalDraft()" not in flush_branch
    discard_branch = else_block.split("clearWorkbenchPersonalStates()", 1)[0]
    assert "discardLocalDraft()" in discard_branch
    assert "flushLocalDraftForIdentitySwitch()" not in discard_branch
    assert "clearWorkbenchPersonalStates()" in reset_block
    assert "clearMyWorkbenchTemplates()" in reset_block

    # 正常草稿保存仍只允许写入当前身份，不允许用 owner-only 旁路。
    assert "options: { preserveOwnerDraft?: boolean }" in helper
    assert "if (!options.preserveOwnerDraft && owner !== current)" in helper


@pytest.mark.skipif(shutil.which("node") is None, reason="需要 node 才能执行纯函数行为测试")
def test_identity_lifecycle_behaviour_via_node():
    runner = Path(__file__).resolve().parent / "workbench_identity_lifecycle.mjs"
    result = subprocess.run(
        ["node", "--experimental-strip-types", "--no-warnings", str(runner)],
        cwd=ROOT,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr
    assert "ok workbench identity lifecycle" in result.stdout


@pytest.mark.skipif(shutil.which("node") is None, reason="需要 node 才能执行纯函数行为测试")
def test_persist_lifecycle_merges_revision_after_dispose_via_node():
    runner = Path(__file__).resolve().parent / "workbench_persist_lifecycle.mjs"
    result = subprocess.run(
        ["node", "--experimental-strip-types", "--no-warnings", str(runner)],
        cwd=ROOT,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr
    assert "ok workbench persist lifecycle" in result.stdout


def test_persist_response_merges_revision_before_dispose_early_return():
    layout = _read("frontend/src/composables/useWorkbenchLayout.ts")
    persist_start = layout.index("async function persistLayoutNow(")
    persist_end = layout.index("function persistLayout(", persist_start)
    persist_block = layout[persist_start:persist_end]

    # 卸载不再让成功响应整体作废；必须先合并 revision，再因 finalize-after-dispose 退出。
    assert 'if (scopeDisposed || lifecycleAbandoned) return "superseded"' not in persist_block
    assert "resolveWorkbenchPersistResponseDisposition(" in persist_block
    assert "resolveWorkbenchPersistBaselineMerge(" in persist_block
    merge_idx = persist_block.index(
        "layout.value = { ...layout.value, revision: baseline.revision }"
    )
    finalize_idx = persist_block.index('if (disposition === "finalize-after-dispose") return "superseded"')
    assert merge_idx < finalize_idx

    # 模块级个人卡片 ID 只在页面仍然存活且身份一致时同步。
    sync_idx = persist_block.index("setPersistedPersonalWidgetIds(")
    guard_idx = persist_block.rfind('if (disposition === "apply")', 0, sync_idx)
    assert guard_idx >= 0
