"""安全沙箱 Docker/K8s 容器与 Pod 运维管理弹层前端契约测试。"""
from __future__ import annotations

from pathlib import Path

import pytest

pytestmark = pytest.mark.no_infrastructure

ROOT = Path(__file__).resolve().parents[2]
SYSTEM_CONFIG = ROOT / "frontend/src/views/SystemConfig.vue"
MODAL = ROOT / "frontend/src/components/system/SandboxInstancesModal.vue"
SANDBOX_API = ROOT / "app/api/v1/endpoints/sandbox.py"


def test_system_config_gates_sandbox_instances_entry_by_policy_and_permission():
    src = SYSTEM_CONFIG.read_text(encoding="utf-8")

    assert "import SandboxInstancesModal" in src
    assert "String(category) === 'sandbox' && canSave && sandboxManageBackend" in src
    assert "v-if=\"canSave && (item.value === 'docker' || item.value === 'k8s')\"" in src
    assert "<SandboxInstancesModal" in src

    start = src.index("const fetchSandboxInstancesSummary = async")
    call = src.index("/api/v1/admin/sandbox/instances", start)
    assert "!canSave" in src[start:call], "拉取摘要前必须检查 canSave 防止无权静默 403"


def test_sandbox_instances_modal_matches_backend_admin_endpoints():
    modal_src = MODAL.read_text(encoding="utf-8")
    backend_src = SANDBOX_API.read_text(encoding="utf-8")

    for path in (
        "/admin/sandbox/instances",
        "/admin/sandbox/instances/kill",
        "/admin/sandbox/instances/restart",
        "/admin/sandbox/instances/cleanup-stale",
    ):
        assert path in backend_src, f"后端缺少端点 {path}"
        assert f"/api/v1{path}" in modal_src, f"前端弹窗未对接 {path}"

    assert "/detail" in modal_src
    assert "/admin/sandbox/instances/{target_id}/detail" in backend_src
    assert "include_stats: false" in modal_src
    assert "include_stats: true" in modal_src
    assert "<Teleport to=\"body\">" in modal_src


def test_idle_reclaim_quota_explains_the_referenced_relaxation():
    """剩余时间是 sandbox_idle_time 的 N 倍时必须解释清楚，否则管理员会以为配置没生效。

    背景（用户）：系统配置里 sandbox_idle_time 设成 15 分钟，沙箱实例面板却显示
    「60 分钟后空闲回收」——那是「仍被会话引用（refcount > 0）」时按倍数放宽的正常结果，
    但页面一个字都没解释，读者只能以为配置没读到。
    """
    modal_src = MODAL.read_text(encoding="utf-8")
    admin_src = (ROOT / "app/services/ai/runtime/agentscope/sandbox_admin.py").read_text(encoding="utf-8")
    system_config_src = SYSTEM_CONFIG.read_text(encoding="utf-8")

    # 后端：倍数与基础阈值必须有单一来源，并且随条目一起下发
    assert "def _idle_multiplier_for(refcount: int) -> float:" in admin_src
    assert "deadline_seconds = idle_seconds * _idle_multiplier_for(refcount)" in admin_src
    assert admin_src.count('"idle_seconds": int(idle_seconds),') == 2, "Docker 与 K8s 两条链路都要下发基础阈值"
    assert admin_src.count('"idle_multiplier": _idle_multiplier_for(') == 2

    # 前端：类型、格式化函数与模板渲染缺一不可（只加类型不渲染等于没做）
    assert "idle_seconds?: number | null" in modal_src
    assert "idle_multiplier?: number | null" in modal_src
    assert "const formatIdleQuotaNote = (item: SandboxInstanceItem): string => {" in modal_src
    assert "受管引用 · 阈值放宽 ${multiplier}×（基础 ${Math.round(baseSeconds / 60)} 分钟）" in modal_src
    assert 'v-if="formatIdleQuotaNote(item)"' in modal_src

    # 配置项自身也要写明这条规则（文案来自库里的 description，前端补一段，不动迁移）
    assert "if (item.key === 'sandbox_idle_time') {" in system_config_src
    sandbox_note = system_config_src[system_config_src.index("if (item.key === 'sandbox_idle_time') {"):]
    sandbox_note = sandbox_note[: sandbox_note.index("}\n") + 1]
    assert "按 2 倍放宽" in sandbox_note
    assert "沙箱实例面板会标出当前生效的倍数" in sandbox_note


def test_bulk_cleanup_shows_progress_feedback():
    """一键清理逐台销毁可能几十秒：必须让用户看见"在动"，否则点完像没反应。

    用户反馈：点「无孤儿/僵死需清理」/「一键清理」后没有任何反馈，过一会刷新才发现清完了。
    现在：按钮转 spinner + 已等待秒数、列表上方状态条、其它操作禁用、完成后自动刷新并提示台数。
    """
    modal_src = MODAL.read_text(encoding="utf-8")

    assert "const cleaning = ref(false)" in modal_src
    assert "const cleaningElapsed = ref(0)" in modal_src
    # 计时器：进入清理态启动、finally 里停掉，卸载时也要清
    assert "cleaningTimer = setInterval(" in modal_src
    assert "stopCleaningTimer()" in modal_src
    assert modal_src.count("stopCleaningTimer()") >= 3
    # 按钮文案与 spinner
    assert "正在清理…已等待 ${cleaningElapsed}s" in modal_src
    assert 'v-if="cleaning"' in modal_src
    assert 'class="h-3.5 w-3.5 animate-spin"' in modal_src
    # 列表上方的进度条
    assert "正在回收孤儿与僵死沙箱…已等待 {{ cleaningElapsed }}s" in modal_src
    assert "完成后会自动刷新列表" in modal_src
    # 结果提示带耗时 + 完成后自动刷新
    assert "一键清理完成（用时 ${elapsed}s）" in modal_src
    cleanup_fn = modal_src[modal_src.index("const executeCleanupStale = async"):]
    cleanup_fn = cleanup_fn[: cleanup_fn.index("\n}\n")]
    assert "await fetchInstances(true)" in cleanup_fn
    assert "operating.value = true" in cleanup_fn


def test_mobile_responsive_layout_prevents_header_crush_and_exposes_cards():
    """移动端（<768px）必须采用全屏弹层 + 两行顶栏 + 单一滚动流 + 卡片视图，避免头部挤压与列表被压扁。"""
    modal_src = MODAL.read_text(encoding="utf-8")

    # 弹层外壳：统一以 md（768px）为移动端/桌面端分界，消除 640~767px 横屏/小平板断点撕裂
    assert "h-[100dvh] w-full flex-col overflow-hidden rounded-none" in modal_src
    assert "md:h-[min(86vh,800px)] md:w-[min(1160px,95vw)] md:rounded-2xl" in modal_src

    # 头部：移动端两行紧凑布局（含 iOS 安全区）与桌面端单行布局分流
    assert "pt-[max(0.625rem,env(safe-area-inset-top))] md:hidden" in modal_src
    assert "hidden shrink-0 items-center justify-between gap-4 border-b border-gray-200 bg-white px-5 py-4 md:flex" in modal_src

    # 清理进度条固定在滚动容器外层顶部，移动端滚到列表底部也能看见反馈
    cleaning_pos = modal_src.index("正在回收孤儿与僵死沙箱…已等待 {{ cleaningElapsed }}s")
    scroll_pos = modal_src.index("flex min-h-0 flex-1 flex-col overflow-y-auto")
    assert cleaning_pos < scroll_pos, "清理进行中提示条必须位于滚动容器外层顶部，避免滑到底部时滚出视口"

    # KPI 2x2 十字分割线 + 吸顶工具栏（移动端隐藏重复 Tab）
    assert "grid-cols-2 gap-px border-b border-gray-200 bg-gray-200 md:grid-cols-4" in modal_src
    assert "sticky top-0 z-10 flex shrink-0 items-center justify-between" in modal_src
    assert "hidden rounded-lg bg-gray-100 p-0.5 text-xs md:inline-flex" in modal_src

    # 列表响应式双视图：移动端卡片流（md:hidden）+ 桌面端 7 列表格（hidden ... md:table）
    assert '<div class="md:hidden">' in modal_src
    assert 'class="hidden w-full border-collapse text-left text-xs md:table"' in modal_src
    assert modal_src.count('v-if="formatIdleQuotaNote(item)"') >= 2

    # 移动端批量条固定在底部栏上方，滑到深处勾选也能直接点操作
    batch_mobile_pos = modal_src.index("移动端批量选择操作条")
    table_end_pos = modal_src.index("</table>")
    assert batch_mobile_pos > table_end_pos, "移动端批量操作条必须固定在滚动主体之外的底部栏上方"

    # 详情抽屉：移动端全宽带返回键、支持安全区，确认弹窗支持长容器名折行
    assert "w-full flex-col bg-white shadow-2xl md:w-[min(520px,92%)]" in modal_src
    assert "<ChevronLeftIcon" in modal_src
    assert "pb-[max(0.5rem,env(safe-area-inset-bottom))]" in modal_src
    assert "grid-cols-[76px_1fr]" in modal_src
    assert "break-words text-xs leading-relaxed text-gray-600" in modal_src



def test_skill_set_column_explains_sandbox_identity():
    """实例列表要能直接看出「这台装了哪些技能」，从而判断切智能体有没有换台。

    沙箱身份 = 用户 + 技能集合令牌，令牌由入选的技能目录集合算出。名单取自容器/Pod 的
    逐技能挂载（后端反解），所以名单相同就是同一台容器在复用，名单不同才是另起一台——
    不需要管理员进容器 `ls /workspace/skills` 或比对 docker ps。
    """
    modal = MODAL.read_text(encoding="utf-8")

    # 类型契约：列表项与详情都带技能集合字段
    for field in (
        "skill_ids?: string[]",
        "skill_count?: number",
        "skills_enumerable?: boolean",
        "personal_skills_mounted?: boolean",
    ):
        assert field in modal, field

    # 桌面表格新增「技能集合」列（列头 + 单元格都渲染摘要）
    assert '<th class="w-52 px-3 py-2.5">技能集合</th>' in modal
    assert modal.count("formatSkillSummary(item)") >= 2, "桌面单元格与移动端卡片都要渲染"
    assert "formatSkillTooltip(item)" in modal

    # 摘要口径：前 3 个 + 剩余个数；不可枚举 / 无技能都要有明确文案，不能显示空白
    summary = modal.split("const formatSkillSummary", 1)[1].split("const formatSkillTooltip", 1)[0]
    assert "SKILL_SUMMARY_LIMIT = 3" in modal
    assert "'不可枚举'" in summary
    assert "'无技能'" in summary
    assert "`${head} +${rest}`" in summary

    # 详情抽屉给全量名单（列表只带前 12 个）
    detail_row = modal.split('data-testid="sandbox-detail-skills"', 1)
    if len(detail_row) > 1:
        assert "detailData.skill_ids" in detail_row[1]
    else:
        assert "v-for=\"sid in detailData.skill_ids\"" in modal
        assert "detailData.skill_count ?? detailData.skill_ids.length" in modal


def test_skill_ids_participate_in_search():
    """按技能名搜实例：想知道「哪些沙箱装了 skill-xxx」时不必逐个点详情。"""
    modal = MODAL.read_text(encoding="utf-8")
    filter_body = modal.split("const filteredItems = computed", 1)[1].split(
        "const allVisibleSelected", 1
    )[0]
    assert "item.skill_ids ?? []" in filter_body
