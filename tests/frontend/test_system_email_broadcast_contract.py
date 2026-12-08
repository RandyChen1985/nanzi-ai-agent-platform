"""管理员邮件群发的前端契约。

邮件群发复用了站内信群发的收件人解析与防误发闸门，但多了几件必须钉死的事：

1. **三个数必须一起出现**：命中 / 跳过（没填邮箱）/ 实际发信。只显示「命中 128」
   会让管理员以为 128 封都发出去了——本功能最容易被误解的点就在这里；
2. **发送是异步的**：前端拿 record_id 轮询进度，必须能中止剩余，且组件卸载要停轮询，
   重新进入面板还要能恢复轮询；
3. **SMTP 没配好就不让人把正文填完再失败**：进面板先查就绪状态并禁用预览 / 发送 / 试发。

2026-12 形态改版后补齐的口径（与站内信一致）：默认视图是历史列表（服务端搜索 +
前端状态筛选）、新建走四步向导弹窗、每步底栏说明「缺什么」、第 3 步可试发给自己
（只发操作者本人、60 秒冷却、429/400 的 detail 原样展示）。

本文件断言的是**行为关键点**（读 .vue 源码找关键子串），不是排版细节。
"""

from __future__ import annotations

from pathlib import Path

import pytest

pytestmark = pytest.mark.no_infrastructure

ROOT = Path(__file__).resolve().parents[2]


def _read(rel: str) -> str:
    return (ROOT / rel).read_text(encoding="utf-8")


def _block_after(text: str, marker: str, size: int = 900) -> str:
    """取 ``marker`` 之后固定长度的一段源码（用于 ``onMounted`` 这类短块）。"""
    index = text.find(marker)
    assert index >= 0, f"源码里找不到锚点：{marker}"
    return text[index : index + size]


def _body(text: str, marker: str) -> str:
    """取 ``marker`` 开头那个顶层函数的完整函数体。

    比 ``"xxx" in panel`` 更贴近行为：「试发请求体里没有收件人字段」这种断言，
    只在 sendTest 自己的函数体里成立才有意义（同名变量在别处出现不算数）。
    函数体按「行首的 ``}`` / ``};``」切——嵌套块的收尾都是缩进的。
    """
    start = text.find(marker)
    assert start >= 0, f"源码里找不到锚点：{marker}"
    ends = [
        position
        for position in (text.find("\n}\n", start), text.find("\n};\n", start))
        if position > 0
    ]
    assert ends, f"{marker} 的函数体没有正常收尾"
    return text[start : min(ends)]
def _code(text: str) -> str:
    """去掉整行注释后的源码：注释里出现的字样（例如「早先写了 if (...) return」）
    不该被当成代码行为来断言，也不该把断言自己绊倒。"""
    kept = [
        line
        for line in text.splitlines()
        if not line.lstrip().startswith("//")
        and not line.lstrip().startswith("*")
        and not line.lstrip().startswith("/*")
    ]
    return "\n".join(kept)


@pytest.fixture(scope="module")
def panel() -> str:
    return _read("frontend/src/components/system/EmailBroadcastPanel.vue")


@pytest.fixture(scope="module")
def wizard_steps() -> str:
    return _read("frontend/src/components/system/BroadcastWizardSteps.vue")


@pytest.fixture(scope="module")
def system_config() -> str:
    return _read("frontend/src/views/SystemConfig.vue")


# --------------------------------------------------------------------------- #
# 入口：仅 admin、与站内信群发并列
# --------------------------------------------------------------------------- #


def test_entry_is_admin_only_and_sits_next_to_portal_broadcast(system_config: str) -> None:
    assert (
        "import EmailBroadcastPanel from '../components/system/EmailBroadcastPanel.vue'"
        in system_config
    )
    assert 'v-if="isAdmin && diagSection === \'email_broadcast\'"' in system_config
    assert "@click=\"diagSection = 'email_broadcast'\"" in system_config
    # 二级项文案与图标：与「站内信群发」同一套样式，别让管理员找两遍
    assert "邮件群发" in system_config
    assert '<EnvelopeIcon class="h-4 w-4 shrink-0" />' in system_config
    # 普通用户的两项不能被挤掉
    assert "@click=\"diagSection = 'diag'\"" in system_config
    assert "@click=\"diagSection = 'instances'\"" in system_config


def test_diag_section_type_includes_email_broadcast(system_config: str) -> None:
    assert (
        "const diagSection = ref<'diag' | 'instances' | 'broadcast' | 'email_broadcast'>('diag')"
        in system_config
    )


# --------------------------------------------------------------------------- #
# 核心口径：没填邮箱的人被跳过，且三个数一起出现
# --------------------------------------------------------------------------- #


def test_preview_shows_hit_skipped_and_mailable_together(panel: str) -> None:
    assert "/api/portal/broadcast/email/preview" in panel
    # 三个数各自有标签，缺一个就会让「命中 = 实发」的误解回来
    for field in ("preview.total", "preview.skipped", "preview.mailable"):
        assert field in panel, f"预览区应展示 {field}"
    assert "未填邮箱 · 跳过" in panel
    assert "实际发信" in panel
    # 抽样名单里没邮箱的人必须被明确标出来，而不是留空
    assert "user.has_email ? user.email : '未填邮箱 · 跳过'" in panel


def test_user_search_marks_users_without_email(panel: str) -> None:
    assert "userEmail(user) || '未填邮箱 · 将跳过'" in panel


def test_explains_skipped_users_are_not_failures(panel: str) -> None:
    """跳过 ≠ 失败：文案必须说清，否则管理员会去查「为什么有人失败」。"""
    assert "会被自动忽略" in panel
    assert "不计为失败" in panel
    assert "站内信群发" in panel  # 需要通知到没邮箱的人时指路


# --------------------------------------------------------------------------- #
# 防误发：两个确认人数 + 改动即作废预览
# --------------------------------------------------------------------------- #


def test_send_carries_both_previewed_counts(panel: str) -> None:
    assert "/api/portal/broadcast/email/send" in panel
    # 只回传一个数会漏掉「有人被停用、同时另一个人补邮箱」这种漂移
    assert "confirm_mailable: preview.value.mailable" in panel
    assert "confirm_total: preview.value.total" in panel


def test_scope_or_content_change_invalidates_preview(panel: str) -> None:
    assert "[userIds, deptIds, roleIds, subject, content]" in panel
    assert "if (!suppressPreviewReset) resetPreview()" in panel
    # 后端 409（人数变了 / 已有任务在跑）时也要作废预览并退回预览步
    assert "status === 409" in panel
    assert "goStep(3)" in _body(panel, "const doSend = async () => {")


def test_audience_submits_scope_not_resolved_list(panel: str) -> None:
    assert "user_ids: userIds.value" in panel
    assert "dept_ids: deptIds.value" in panel
    assert "role_ids: roleIds.value" in panel


# --------------------------------------------------------------------------- #
# 默认视图：历史列表（服务端搜索 + 前端状态筛选）
# --------------------------------------------------------------------------- #


def test_default_view_is_the_history_list(panel: str) -> None:
    """进面板先看到「发过什么」，向导默认关闭。"""
    assert "const wizardOpen = ref(false)" in panel
    assert "＋ 新建邮件群发" in panel
    mounted = _block_after(panel, "onMounted(() => {", 200)
    # 重新进入面板要恢复轮询（refreshLatest 内部就是拉第一页 + 找 running 记录）
    assert "refreshLatest()" in mounted


def test_history_is_filtered_to_email_channel(panel: str) -> None:
    assert "/api/portal/broadcast/records" in panel
    assert "channel: 'email'" in panel
    # 通道写死，界面上没有「全部通道」这种混通道视图
    assert "全部通道" not in panel
    # 列表工具条上只有「状态筛选」一个下拉：通道不是可选维度
    assert panel.count("<select") == 1
    assert "channel: 'portal'" not in panel
    # 失败明细带原因：地址不存在 / 网关拒绝 的处理方式完全不同
    assert "failed_samples" in panel


def test_history_search_goes_to_the_server_with_debounce(panel: str) -> None:
    """搜索交给后端：历史会越攒越多，只过滤当前页会「搜不到明明发过的通知」。"""
    assert "searchKeyword" in panel
    assert "search: keyword" in panel
    assert "recordsSearchTimer = setTimeout(" in panel
    assert "}, 300)" in panel
    assert "void loadRecords(1)" in panel
    assert "没有匹配的记录" in panel


def test_status_filter_stays_local(panel: str) -> None:
    assert "filteredRecords" in panel
    for value in ("ok", "part", "aborted", "running"):
        assert f"value: '{value}'" in panel
    assert "status: statusFilter" not in panel


def test_resend_fills_form_and_repreviews(panel: str) -> None:
    assert "resendRecord" in panel
    assert "suppressPreviewReset" in panel
    assert "await runPreview()" in panel
    # 回填后回到第 1 步，让人重新走一遍向导
    assert "step.value = 1" in _body(panel, "const resendRecord = async (record: any)")


def test_body_is_rendered_through_markdown_preview(panel: str) -> None:
    """正文按 Markdown 渲染预览，且与后端发送时的渲染口径一致（都走平台工具函数）。"""
    assert "renderMarkdownPreview" in panel
    assert 'v-html="previewHtml"' in panel


# --------------------------------------------------------------------------- #
# 向导弹窗：四步 + 步骤条 + 底栏「缺什么」提示
# --------------------------------------------------------------------------- #


def test_wizard_is_a_four_step_modal(panel: str, wizard_steps: str) -> None:
    assert "const WIZARD_STEPS = ['收件人', '内容', '预览与试发', '确认发送']" in panel
    assert "import BroadcastWizardSteps from './BroadcastWizardSteps.vue'" in panel
    assert "<BroadcastWizardSteps" in panel
    assert "上一步" in panel
    assert "下一步" in panel
    assert "确认发送" in panel
    # 步骤条：只有走到过的步骤可以点回去，防止一步跳到发送
    assert "props.reachable" in wizard_steps
    assert "emit('select', index + 1)" in wizard_steps


def test_each_step_says_what_is_missing(panel: str) -> None:
    """底栏左侧必须有一句话，而不是只把「下一步」置灰。"""
    assert "const stepBlocker = computed(() => blockerForStep(step.value))" in panel
    assert "先选至少一种收件人范围（指定用户 / 部门 / 角色）" in panel
    assert "主题还没填" in panel
    assert "正文还没填" in panel
    assert "还没预览实际发信人数，点上面的「预览实际发信人数」" in panel
    assert "还没预览实际发信人数，请回到第 3 步重新预览" in panel
    assert "命中的人都没填邮箱，没有可发送的收件人" in panel
    assert ':disabled="Boolean(stepBlocker)"' in panel


def test_step_navigation_cannot_skip_validation(panel: str) -> None:
    assert "const maxReachedStep = ref(1)" in panel
    assert "if (target > maxReachedStep.value) return" in panel
    assert "maxReachedStep.value = Math.max(" in panel
    # 往前跳还要再过一次目标步的判定：回退改了范围后 maxReachedStep 不收缩
    assert "if (target > step.value && blockerForStep(target)) return" in _body(
        panel, "const goStep = (target: number) => {"
    )


# --------------------------------------------------------------------------- #
# 异步发送：轮询进度 + 中止 + 卸载清理
# --------------------------------------------------------------------------- #


def test_send_starts_polling_instead_of_waiting(panel: str) -> None:
    assert "/progress`" in panel
    assert "startPolling" in panel
    assert "setInterval" in panel
    assert "stopPolling" in panel
    # 组件卸载必须停掉定时器：否则切走页面后还在后台轮询
    unmount = _block_after(panel, "onUnmounted(() => {")
    assert "stopPolling()" in unmount


def test_progress_card_exposes_abort(panel: str) -> None:
    assert "/abort" in panel
    assert "abortSend" in panel
    assert "中止剩余" in panel
    # 已发出的不可撤回，这句话必须出现在按钮旁边
    assert "已发出的邮件无法撤回" in panel


def test_running_task_is_restored_when_reentering_panel(panel: str) -> None:
    """面板是 v-if 挂载的：切走再回来不能「忘记」正在跑的群发。"""
    assert "refreshLatest" in panel
    assert "isRunning(item.status)" in panel


def test_send_success_hands_over_to_polling_and_refreshes_list(panel: str) -> None:
    body = _body(panel, "const doSend = async () => {")
    assert "startPolling(Number(data.record_id))" in body
    assert "await loadRecords(1)" in body
    assert "wizardOpen.value = false" in body


# --------------------------------------------------------------------------- #
# SMTP 就绪：没配好就别让人填完正文才失败
# --------------------------------------------------------------------------- #


def test_smtp_readiness_gates_the_buttons(panel: str) -> None:
    assert "/api/portal/broadcast/email/ready" in panel
    assert "smtpReady" in panel
    assert "smtpReady.value && !sendBusy.value" in panel
    # 未就绪时给出可操作的一句话，而不是只说「失败」
    assert "参数配置 → 邮件服务" in panel
    # 未就绪连「新建」都不让点：填完正文才失败是最糟的顺序；
    # 后台任务在跑时也不让新建（同一时刻只允许一个邮件任务）；
    # submitting 也要挡：上一次 send 的回执回来会关窗 + resetForm，把新草稿清掉
    assert ':disabled="!smtpReady || taskRunning || submitting"' in panel
    # 就绪状态不能只在 onMounted 查一次：去参数配置补完 SMTP 回来要有「重新检测」入口
    assert '@click="loadReady()"' in panel
    assert "重新检测" in panel


def test_smtp_not_ready_also_blocks_the_test_send(panel: str) -> None:
    """试发同样要过 SMTP：不拦只是让人多失败一次。"""
    body = _block_after(panel, "const testBlocker = computed(() => {", 400)
    assert "smtpReady.value" in body
    assert "邮件服务未就绪" in body
    assert ':disabled="!canTest"' in panel


# --------------------------------------------------------------------------- #
# 第 3 步的「试发给自己」
# --------------------------------------------------------------------------- #


def test_test_send_goes_only_to_the_operator(panel: str) -> None:
    assert "/api/portal/broadcast/test/email" in panel
    body = _body(panel, "const sendTest = async () => {")
    # 试发请求体里刻意没有收件人字段：目标由服务端固定为当前操作者本人
    assert "audience" not in body
    assert "user_ids" not in body
    # 卡片文案：只发自己、不进历史、不计命中；目标是自己的邮箱
    assert "试发一封给自己" in panel
    assert "内容与正式发送完全一致，只发给操作者本人，不进群发历史、不计入命中人数" in panel
    assert "已试发 ·" in panel
    assert "testResult.target" in panel


def test_test_send_has_sixty_second_cooldown(panel: str) -> None:
    assert "const TEST_COOLDOWN_SECONDS = 60" in panel
    assert "冷却中" in panel
    assert "startTestCooldown()" in panel


def test_test_send_surfaces_server_detail_verbatim(panel: str) -> None:
    """429（试太频）/ 400（本人没填邮箱 / SMTP 未就绪）要把 detail 原样给用户看。"""
    body = _body(panel, "const sendTest = async () => {")
    # detail 一律经 extractApiErrorDetail 转成人话：422 的 detail 是数组，
    # 直接插值会渲染成 [{"loc":...}]
    assert "extractApiErrorDetail(error.response?.data" in body
    assert "error.response?.status === 429" in body
    # 200 + sent:false = 投递失败，展示服务端给的 message
    assert "data.message" in body


def test_timers_are_cleared_on_unmount(panel: str) -> None:
    unmount = _block_after(panel, "onUnmounted(() => {")
    assert "stopPolling()" in unmount
    assert "stopTestCooldown()" in unmount
    assert "clearTimeout(recordsSearchTimer)" in unmount


# --------------------------------------------------------------------------- #
# 参数配置：两个节奏参数只能填整数
# --------------------------------------------------------------------------- #


def test_pacing_configs_are_integer_inputs() -> None:
    """两个节奏参数只能填整数。

    它们走的是参数配置页的通用文本框，实测被填成「300jlj」「2k」（后端保存时才报错，
    管理员看不出哪里不对）。这里钉住：只保留数字、blur 归一范围、默认值兜底。
    """
    page = _read("frontend/src/views/SystemConfig.vue")
    # 显式表驱动（未知 key 不按整数渲染），不再用「不是 interval 就当 retries」的三元兜底
    assert "const BROADCAST_NUMBER_SPECS: Record<string, BroadcastNumberSpec> = {" in page
    assert "  email_broadcast_interval_ms: { min: 0, max: 60000," in page
    assert "  email_broadcast_max_retries: { min: 0, max: 5," in page
    assert '@input="onBroadcastNumberInput(item, $event)"' in page
    assert '@blur="onBroadcastNumberBlur(item, item.key)"' in page
    assert "replace(/\\D/g, '')" in page
    # 范围与后端 config_service.validate_config_update 同口径（0-60000 / 0-5）
    assert "max: 60000" in page
    assert "max: 5" in page
    assert "fallback: '300'" in page
    assert "fallback: '2'" in page


# --------------------------------------------------------------------------- #
# 审查回归：向导永远关得掉（C1）/ 判定单一来源（I1）/ 跳步校验（I2）
# --------------------------------------------------------------------------- #


def test_wizard_can_be_closed_while_a_task_is_running(panel: str) -> None:
    """C1：邮件群发跑十几分钟期间，向导绝不能出现「关不掉」。

    原实现 sending 一个状态既表示「请求在飞」又表示「后台任务在跑」，
    任务跑着时 ✕ 禁用、遮罩点不动、Esc 没接 → 整个后台被 z-[300] 遮罩锁死。
    """
    # 拆成两个状态：submitting（请求在飞）/ taskRunning（后台任务在跑）
    assert "const submitting = ref(false)" in panel
    assert "const taskRunning = ref(false)" in panel
    # closeWizard 不再因为任何发送状态提前 return
    body = _code(_body(panel, "const closeWizard = () => {"))
    assert "wizardOpen.value = false" in body
    # 关窗路径上不允许有任何提前 return（含 submitting / taskRunning 判定）
    assert "return" not in body
    # ✕ 不受任何发送状态影响，且 Esc / 遮罩都能关
    assert panel.count('aria-label="关闭"') >= 1
    assert ':disabled="submitting"' not in panel
    assert 'event.key !== \'Escape\'' in panel
    assert "window.addEventListener('keydown', onKeydown)" in panel
    # 入口侧同时收紧：任务在跑 / 请求在飞时都不让点「新建 / 回填重发」，并说明原因。
    # 加 submitting 的原因是：请求在飞时关窗是允许的，若此时还能新开一单向导，
    # 上一次的回执回来会 closeWizard + resetForm，把新草稿静默清空。
    assert ':disabled="resendLoadingId !== null || taskRunning || submitting"' in panel
    assert "上一次群发还在发送中，结束后才能回填重发" in panel
    open_wizard = _body(panel, "const openWizard = () => {")
    assert "if (submitting.value) return" in open_wizard


def test_step_blocker_is_the_single_source_of_truth(panel: str) -> None:
    """I1：底栏文案与「确认发送」按钮必须由同一个判定驱动。"""
    body = _body(panel, "const blockerForStep = (target: number) => {")
    assert "if (!subject.value.trim()) return '主题还没填'" in body
    assert "if (!content.value.trim()) return '正文还没填'" in body
    assert "if (!smtpReady.value)" in body
    assert "preview.value.mailable <= 0" in body
    assert "const canSend = computed(() => stepBlocker.value === '')" in panel
    assert ':disabled="!canSend"' in panel


def test_records_requests_cannot_race(panel: str) -> None:
    """I3：搜索 / 刷新 / 翻页 / 发送后刷新并发时，旧响应不能覆盖新结果。"""
    body = _body(panel, "const loadRecords = async (page = recordsPage.value) => {")
    assert "const seq = ++loadSeq" in body
    assert "if (seq !== loadSeq) return" in body
    assert "if (seq === loadSeq) recordsLoading.value = false" in body


def test_network_drop_after_send_checks_for_a_running_task(panel: str) -> None:
    """I5：发送请求拿不到回执时，必须去列表核对有没有 running 记录并挂上轮询。"""
    body = _body(panel, "const doSend = async () => {")
    assert "if (!error.response)" in body
    assert "const running = items.find((item: any) => isRunning(item.status))" in body
    assert "请求已发出但未收到回执，请看下方进度" in body


def test_polling_gives_up_after_repeated_failures(panel: str) -> None:
    """M6/M7：轮询连续失败 / 空 data 要停下并提示；卸载后不再写状态。"""
    assert "const POLL_MAX_FAILURES = 5" in panel
    assert "已停止自动刷新" in panel
    assert "if (disposed) return" in panel
    body = _body(panel, "const startPolling = (recordId: number) => {")
    assert "if (disposed) return" in body


def test_history_row_shows_mailable_count(panel: str) -> None:
    """M4：列表这一屏也要把「实际发信」摆出来，三个数不能只在弹窗里齐。"""
    assert "实际发信 {{ record.mailable_count }}" in panel


def test_abort_conflict_is_not_shown_as_an_error(panel: str) -> None:
    """M5：中止返回 409（任务已结束）是「来晚一步」，不是错误。"""
    body = _body(panel, "const abortSend = async () => {")
    assert "error.response?.status === 409" in body
    assert "这次群发已经结束了" in body


def test_dialogs_are_keyboard_dismissible_and_labelled(panel: str) -> None:
    """M8：两个弹窗都要能 Esc 关，并带 role/aria-modal。"""
    assert panel.count('role="dialog"') == 2
    assert panel.count('aria-modal="true"') == 2
    assert "const onKeydown = (event: KeyboardEvent) => {" in panel
    unmount = _block_after(panel, "onUnmounted(() => {")
    assert "window.removeEventListener('keydown', onKeydown)" in unmount


def test_pacing_number_blur_restores_original_instead_of_fallback() -> None:
    """M10：点进输入框再点走不能把配置改脏（空值应还原成保存时的原值）。"""
    page = _read("frontend/src/views/SystemConfig.vue")
    assert "const BROADCAST_NUMBER_SPECS: Record<string, BroadcastNumberSpec> = {" in page
    # 显式表：未知 key 不按整数渲染，不再有「不是 interval 就当 retries」的兜底
    assert "const broadcastNumberSpec = (key: string): BroadcastNumberSpec | null =>" in page
    assert '<div v-else-if="broadcastNumberSpec(item.key)">' in page
    assert "item.value = originalConfigs.value[key] ?? spec.fallback" in page

# --------------------------------------------------------------------------- #
# 第 2 步：内容模板 + 弹窗尺寸 / 移动端
# --------------------------------------------------------------------------- #


def test_step2_offers_content_templates(panel: str) -> None:
    """第 2 步要能一键插入常见场景模板，插入后 watch 会自动作废预览。"""
    assert "BroadcastTemplatePicker" in panel
    assert ':has-draft="hasContentDraft" @pick="applyTemplate"' in panel
    assert "const applyTemplate = (template: BroadcastTemplate) => {" in panel
    # 邮件通道预填的是「主题」
    assert "subject.value = template.title" in panel
    assert "content.value = template.content" in panel


def test_wizard_dialog_is_wide_and_mobile_friendly(panel: str) -> None:
    assert "lg:max-w-5xl" in panel
    assert "max-w-2xl" not in panel
    assert "p-2 backdrop-blur-[1px] sm:p-4" in panel
    # 高度给足：只给 max-h 时弹窗由内容决定高度，第 1 步的部门下拉会被下沿裁掉
    assert "h-[calc(var(--app-height,100dvh)-1rem)]" in panel
    assert "sm:h-[calc(var(--app-height,100dvh)-3rem)]" in panel
    assert "max-h-[52rem]" in panel
    # 部门下拉是绝对定位的，在向导的 overflow-y-auto 内容区里会被下沿裁掉：
    # 收窄下拉高度，整块才能落在可视区内
    assert 'menu-max-class="max-h-[11rem]"' in panel

def test_intro_text_opens_a_click_modal(panel: str) -> None:
    """「这个页面是干什么的」收进 ? 号的点击弹层，不是 hover 气泡（会被卡片裁掉）。"""
    assert "import HelpModalButton from './HelpModalButton.vue'" in panel
    assert '<HelpModalButton title="邮件群发" :text="PANEL_INTRO" />' in panel
    assert "const PANEL_INTRO =" in panel
    assert "InfoTooltip" not in panel, "不应再使用 hover 气泡"
    assert '<p class="mt-0.5 text-[11px] leading-relaxed text-gray-500">' not in panel
    # 弹层里仍要说清「没填邮箱会被跳过」，这是本面板最容易被误解的点
    assert "会被自动跳过" in panel


def test_content_and_preview_share_a_tab(panel: str) -> None:
    """正文与预览做成 tab，而不是上下堆叠。"""
    assert "const contentTab = ref<'edit' | 'preview'>('edit')" in panel
    assert 'role="tablist"' in panel
    assert "编辑正文" in panel
    assert "收件人看到的" in panel
    assert "v-show=\"contentTab === 'edit'\"" in panel
    assert "v-show=\"contentTab === 'preview'\"" in panel
    assert 'rows="14"' in panel


def test_inserting_template_returns_to_edit_tab(panel: str) -> None:
    assert "contentTab.value = 'edit'" in panel


# --------------------------------------------------------------------------- #
# 异步世代：在途响应不许覆盖新一轮的输入
# --------------------------------------------------------------------------- #


def test_preview_responses_are_generation_guarded(panel: str) -> None:
    """点预览 → 没回包就回上一步改范围 → 旧响应必须丢弃。

    不判世代的话，旧范围的人数会写回 preview，而第 4 步用的是新范围；两个范围
    人数恰好相同时后端 confirm_total 也拦不住 —— 「看到的名单」与「实际收件人」
    变成两批人，正是本面板护栏第 2 条要防的事。
    """
    assert "let previewSeq = 0" in panel
    body = _body(panel, "const runPreview = async () => {")
    assert "const seq = ++previewSeq" in body
    assert "seq !== previewSeq" in body
    # 改动即作废：resetPreview 要连带作废在途请求，而不只是清本地状态
    reset = _body(panel, "const resetPreview = () => {")
    assert "previewSeq += 1" in reset


def test_test_send_result_is_dropped_when_content_changed(panel: str) -> None:
    """试发结论只对「发出去的那份内容」有效。"""
    assert "const testContentKey = ()" in panel
    body = _body(panel, "const sendTest = async () => {")
    assert "const snapshot = testContentKey()" in body
    assert body.count("snapshot !== testContentKey()") >= 1


def test_error_banner_is_visible_on_every_step(panel: str) -> None:
    """409 / 网络失败的原因不能只写在第 3、4 步：人可能已经点回第 1、2 步。"""
    assert "跨步骤错误横幅" in panel
    # 只剩下「列表页头部」与「向导横幅」两处渲染，不再按步重复
    assert panel.count("{{ sendError }}") == 2


def test_send_guard_blocks_new_wizard_while_submitting(panel: str) -> None:
    body = _body(panel, "const openWizard = () => {")
    assert "if (submitting.value) return" in body
    # 步骤条同一口径：发送在飞时不许跳步（回退改了范围会让错误原因无处可显示）
    step_body = _body(panel, "const goStep = (target: number) => {")
    assert "if (submitting.value) return" in step_body


def test_history_pagination_respects_backend_page_cap(panel: str) -> None:
    """后端 page 上限 500：前端不封顶的话翻过界会拿到 422。"""
    assert "const RECORDS_MAX_PAGE = 500" in panel
    assert "Math.min(RECORDS_MAX_PAGE," in panel


def test_stalled_task_is_surfaced_from_heartbeat(panel: str) -> None:
    """只有 status 的话，卡死的 running 记录和正在发的长得一模一样。"""
    assert "progress_at" in panel
    assert "PROGRESS_STALL_MINUTES" in panel
    assert "syncStallMinutes" in panel


def test_preview_reset_also_clears_loading(panel: str) -> None:
    """作废在途预览时必须顺手把 loading 关掉。

    在途请求回来时 seq 已经对不上，它的 `finally` 会跳过收尾；只靠 finally 的话
    按钮会永远停在「解析中…」，`canPreview` 恒为 false，第 3 步彻底死锁。
    """
    reset = _body(panel, "const resetPreview = () => {")
    assert "previewLoading.value = false" in reset


def test_failed_task_is_not_reported_as_completed(panel: str) -> None:
    """failed（熔断 / SMTP 中途不可用）必须说「中断」，不能说「发送完成」。"""
    assert "发送中断" in panel
    poll = _body(panel, "const pollProgress = async (recordId: number) => {")
    assert poll.count("p.status === ") >= 2

def test_confirm_step_shows_rendered_body_not_raw_markdown(panel: str) -> None:
    """最后一步是「再核对一遍」，必须给收件人看到的样子，而不是 Markdown 原文。

    原来这里直接 `<pre>{{ content }}</pre>`，屏幕上是一片 `**…**` / `##`：
    既看不出成品，也判断不了表格/列表有没有排坏。原文仍保留（收进 <details>），
    方便需要核对源码的人。
    """
    # 渲染块出现了两处：第 2 步的「收件人看到的」预览 + 第 4 步的确认页
    assert panel.count('v-html="previewHtml"') >= 2
    assert "查看 Markdown 原文" in panel
    assert "<details" in panel
    # 确认页不得再直接贴原文
    confirm = panel[panel.index("确认发送") :]
    assert "{{ content.trim() }}" not in confirm.split("<details")[0], (
        "确认页正文必须是渲染后的，原文只能出现在 <details> 里"
    )
