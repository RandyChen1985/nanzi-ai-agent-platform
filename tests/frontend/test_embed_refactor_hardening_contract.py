"""EmbedChat 重构收尾加固的回归契约。

覆盖重构 review 中确认的问题：
1. Trace 弹窗抽成子组件后必须自己恢复 Markdown scoped 样式与深色主题作用域，删除按钮空态不误触；
2. 预览态是挂载后才解析的普通变量，宿主桥必须用 getter 读取，且 preview=1 在 setup 期即生效；
3. 移动端「进行中的会话」modal 被 Teleport 到 body，Header 的全局外点关闭必须排除移动端；
4. 命令弹窗/用户消息编辑气泡必须使用原生 v-model，保留 IME composition 保护；
5. 恢复器/发送引擎在 await 让出后复检卸载、会话代次、写入方令牌；确认流被接管时取消事件泵；
6. 卸载/切会话/换身份时的定时器、监听、会话局部状态清理。
"""

from pathlib import Path

import pytest

pytestmark = pytest.mark.no_infrastructure

ROOT = Path(__file__).resolve().parents[2]
EMBED_CHAT = "frontend/src/views/EmbedChat.vue"
HOST_BRIDGE = "frontend/src/composables/embed/useEmbedHostBridge.ts"
HEADER = "frontend/src/components/embed/EmbedChatHeader.vue"
TRACE_MODAL = "frontend/src/components/embed/EmbedTraceModal.vue"
COMMAND_MODAL = "frontend/src/components/embed/EmbedCommandModal.vue"
USER_MESSAGE = "frontend/src/components/embed/EmbedUserMessage.vue"
RECOVERY = "frontend/src/composables/embed/useEmbedStreamRecovery.ts"
SEND = "frontend/src/composables/embed/useEmbedSendMessage.ts"
INTERACTIVE = "frontend/src/composables/embed/useEmbedInteractiveActions.ts"
HISTORY = "frontend/src/composables/embed/useEmbedHistory.ts"


def _read(relative_path: str) -> str:
    return (ROOT / relative_path).read_text(encoding="utf-8")


def _body(source: str, signature: str) -> str:
    start = source.index(signature)
    brace = source.index("{", start)
    depth = 0
    for idx in range(brace, len(source)):
        ch = source[idx]
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return source[start : idx + 1]
    raise AssertionError(f"未找到与签名配对的结束花括号: {signature}")


def test_trace_modal_keeps_markdown_scope_and_dark_theme():
    modal = _read(TRACE_MODAL)
    assert '<style scoped src="@/styles/embedChatMarkdown.css"></style>' in modal, (
        "TraceModal 拆出后必须自己引入 Markdown scoped 样式，否则弹窗里的回答全部退回默认排版"
    )
    assert ':class="{ dark: isDark }"' in modal, (
        "Teleport 内容缺 .dark[data-v] 祖先会让深色代码块/表格样式不命中"
    )
    assert "isDark: boolean;" in modal
    view = _read(EMBED_CHAT)
    assert ":is-dark=\"config.theme === 'dark'\"" in view, "父组件未把当前主题透传给 TraceModal"


def test_trace_modal_delete_button_requires_trace_id():
    modal = _read(TRACE_MODAL)
    assert 'v-if="traceLogData?.trace_id"' in modal, (
        "加载中/空数据时删除按钮仍可点，会弹出没有 trace_id 的僵死确认框"
    )
    assert modal.count('v-if="traceLogData?.trace_id"') >= 2, (
        "删除按钮与其后的竖向分隔线都应以 traceLogData?.trace_id 为条件，避免空态残留孤立竖线"
    )


def test_preview_guard_reads_live_state_not_setup_snapshot():
    bridge = _read(HOST_BRIDGE)
    assert "getIsPreviewSession: () => boolean;" in bridge
    assert "if (options.getIsPreviewSession()) return false;" in bridge
    assert "options.isPreviewSession" not in bridge, "预览态仍是按值快照，onMounted 置 true 后读不到"
    view = _read(EMBED_CHAT)
    assert 'isPreviewSession = new URLSearchParams(window.location.search).get("preview") === "1";' in view, (
        "preview=1 必须在 setup 期生效，否则 immediate theme watch 会先污染宿主编排"
    )
    assert "getIsPreviewSession: () => isPreviewSession," in view


def test_mobile_active_runs_modal_is_not_closed_by_header_global_click():
    header = _read(HEADER)
    body = _body(header, "const handleHeaderMoreGlobalClick = (event: MouseEvent) => {")
    normalized = " ".join(body.split())
    assert (
        'if ( !props.isMobile && props.showActiveRuns && activeRunsRef.value '
        '&& !activeRunsRef.value.contains(event.target as Node) ) { emit("close-active-runs"); }'
        in normalized
    ), (
        "移动端活动会话弹窗不在 activeRunsRef DOM 树内，点击刷新/空白区会被 document 监听误关"
    )


def test_command_modal_and_user_edit_keep_native_vmodel_ime_guard():
    command = _read(COMMAND_MODAL)
    assert 'v-model="labelModel"' in command
    assert 'v-model="commandModel"' in command
    assert "const labelModel = computed({" in command
    assert "const commandModel = computed({" in command
    assert '@input="emit(\'update:label\'' not in command
    assert '@input="emit(\'update:command\'' not in command

    user = _read(USER_MESSAGE)
    assert 'v-model="editContentModel"' in user
    assert "const editContentModel = computed({" in user
    assert '@input="emit(\'update:editContent\'' not in user


def test_recovery_schedulers_and_awaits_recheck_unmounted_generation_and_writer():
    recovery = _read(RECOVERY)
    for signature in (
        "const scheduleStreamReplay = () => {",
        "const scheduleRunRecoverySync = () => {",
    ):
        assert "if (options.isEmbedUnmounted()) return;" in _body(recovery, signature), (
            f"{signature} 缺少卸载守卫，卸载后仍可能重新起定时器"
        )

    poll_body = _body(recovery, "const pollConversationStreamEvents = async () => {")
    after_next_tick = poll_body.split("await nextTick();", 1)[1]
    assert "options.isEmbedUnmounted()" in after_next_tick
    assert "options.conversationId.value !== cid" in after_next_tick
    assert "replayGeneration !== options.getStreamReplayGeneration()" in after_next_tick
    assert "options.getStreamInFlight()" in after_next_tick, (
        "按帧 await 后不复检写入方/会话，旧轮询会把游标与正文写进已切走的会话"
    )

    sync_body = " ".join(
        _body(
            recovery,
            "const syncLatestSessionHistory = async (",
        ).split()
    )
    assert (
        "await options.fetchConversationHistory(false); if ( options.isEmbedUnmounted() "
        "|| conversationChanged() || syncGeneration !== visibilitySyncGeneration "
        "|| options.getStreamInFlight() ) { return; }"
        in sync_body
    ), "reload 分支 await 后缺卸载/代次/流在途复检，可能在新流开始后 finishRecoveredTurn"

    assert "stopRemoteRunWatch = watch(options.remoteRunActive" in recovery
    assert "stopRecoveryPendingWatch = watch(recoveryPending" in recovery
    dispose = _body(recovery, "const disposeRunRecovery = () => {")
    assert "stopRemoteRunWatch?.();" in dispose
    assert "stopRecoveryPendingWatch?.();" in dispose


def test_send_stream_rechecks_abort_unmount_and_writer_after_yield():
    send = _read(SEND)
    body = _body(send, "const sendMessageInternal = async (snapshot: ChatSendSnapshot) => {")
    assert "if (controller.signal.aborted) {" in body
    assert 'abortError.name = "AbortError";' in body
    assert "options.isEmbedUnmounted() || options.getLiveWriterToken() !== streamToken" in body
    normalized = " ".join(body.split())
    assert (
        "if ( !receivedDuplicateRequest && options.getLiveWriterToken() === streamToken "
        "&& !options.isEmbedUnmounted() ) {"
        in normalized
    ), "正常收流后的草稿/时间线清理必须限定为当前写入方且未卸载"


def test_permission_resume_cancels_event_pump_when_taken_over():
    interactive = _read(INTERACTIVE)
    body = _body(interactive, "const confirmPendingPermission = async (")
    assert body.count("permissionEventPump.cancel();") >= 2, (
        "被接管分支缺少 permissionEventPump.cancel()，未触发的定时器/帧回调会继续 dispatch 旧流事件"
    )
    takeover_at = body.index("// 已被恢复流接管")
    assert "permissionEventPump.cancel();" in body[takeover_at : takeover_at + 300], (
        "接管分支必须自己取消事件泵，不能只依赖 else 之前的另一处 cancel"
    )


def test_unmount_and_session_reset_clean_all_timers_and_pending_revive_watch():
    view = _read(EMBED_CHAT)
    unmount_start = view.index("onUnmounted(() => {\n  if (activeRunsRefreshTimer !== null)")
    unmount_body = view[unmount_start : view.index("\n});", unmount_start)]
    for statement in (
        "cancelHistoryAdoption();",
        "clearStallTimer();",
        "clearStalePendingTimer();",
        "stopStreamLivenessWatch();",
    ):
        assert statement in unmount_body, f"主组件卸载清理缺少：{statement}"

    reset_body = _body(view, "const resetConversationScopedState = () => {")
    assert "stopPendingReviveWatch?.();" in reset_body, (
        "切会话/换身份后旧 watcher 不该再等 run 收敛复活旧消息卡片"
    )
    assert "stopPendingReviveWatch = null;" in reset_body


def test_history_resets_loaded_flag_on_identity_switch():
    history = _read(HISTORY)
    assert "const resetHistoryLoadedOnce = () => {" in history
    assert "historyLoadedOnce.value = false;" in history
    assert "resetHistoryLoadedOnce," in history

    view = _read(EMBED_CHAT)
    history_block = view[view.index("historyList.value = [];") :]
    history_block = history_block[: history_block.index("resetHistoryFilters({ silent: true });")]
    assert "resetHistoryLoadedOnce();" in history_block, (
        "换身份清空历史列表时必须同步归零加载标记，否则 pending 占位按已加载错误渲染"
    )


def test_cancel_history_adoption_invalidates_inflight_click():
    history = _read(HISTORY)
    cancel_body = _body(history, "const cancelHistoryAdoption = () => {")
    assert "historyAdoptionSequence += 1;" in cancel_body, (
        "只 abort 不递增序号，await 后的旧点击仍会弹 toast 或继续采用旧会话"
    )
    view = _read(EMBED_CHAT)
    reset_body = _body(view, "const resetConversationScopedState = () => {")
    assert "cancelHistoryAdoption();" in reset_body, (
        "新建会话/换会话/换身份都必须作废在途的历史归属校验"
    )


def test_poll_rechecks_unmount_after_every_await():
    recovery = _read(RECOVERY)
    poll_body = _body(recovery, "const pollConversationStreamEvents = async () => {")
    assert poll_body.count("options.isEmbedUnmounted()") >= 3, (
        "axios 返回、20 帧让出、nextTick 三处 await 后都必须复检卸载"
    )
    response_guard = poll_body[
        poll_body.index("const response = await axios.get(") : poll_body.index("const plan = planStreamReplay(")
    ]
    assert "options.isEmbedUnmounted()" in response_guard
    assert "await new Promise((resolve) => setTimeout(resolve, 0));" in poll_body
    after_yield = poll_body.split(
        "await new Promise((resolve) => setTimeout(resolve, 0));", 1
    )[1]
    assert "options.isEmbedUnmounted()" in after_yield.split("options.applyPermissionStreamEvent", 1)[0]


def test_extracted_skeleton_components_keep_custom_pulse_animation():
    for path in (
        "frontend/src/components/embed/EmbedStateOverlays.vue",
        TRACE_MODAL,
    ):
        source = _read(path)
        assert "@keyframes pulse-skeleton" in source, f"{path} 缺少原 pulse-skeleton 动画"
        assert ".animate-pulse {" in source, f"{path} 未覆盖 Tailwind 默认 .animate-pulse"


def test_auth_attempts_are_guarded_against_late_results():
    auth = _read("frontend/src/composables/embed/useEmbedAuth.ts")
    assert "const beginAuthAttempt = (intentKey?: string) =>" in auth
    assert "const isAuthAttemptCurrent = (attempt: number) => attempt === authAttemptSeq;" in auth
    exchange_body = _body(auth, "const exchangeTicketAndApplyCore = async")
    ticket_guard = "if (latestAuthIntentKey && latestAuthIntentKey !== requestKey) return false;"
    assert exchange_body.count(ticket_guard) >= 2
    post_at = exchange_body.index("const res = await axios.post")
    exchange_guard_at = exchange_body.index(ticket_guard, post_at)
    ticket_write_at = exchange_body.index("syncValidatedCredentials(sessionData.session_token)")
    assert exchange_guard_at < ticket_write_at, (
        "ticket 兑换 await 后、写 token 前必须确认自己仍是当前认证意图"
    )
    validate_body = auth[
        auth.index("const validateTokenCore = async") : auth.index("const applyHostInitConfig = async")
    ]
    assert "const authAttempt = authAttemptSeq;" in validate_body
    assert "stillCurrentAuthAttempt()" in validate_body
    validate_guard = "if (!stillCurrentAuthAttempt()) return false;"
    assert validate_body.count(validate_guard) == 7, "校验写入前的认证代次守卫不得被删减"
    strict_block = validate_body[
        validate_body.index("if (strict) {") : validate_body.index("const candidates:")
    ]
    assert strict_block.index(validate_guard) < strict_block.index(
        "syncValidatedCredentials(issuedSessionToken || token)"
    )
    loop_block = validate_body[validate_body.index("for (const key of candidates)"):]
    assert loop_block.index(validate_guard) < loop_block.index(
        "syncValidatedCredentials(issuedSessionToken || key)"
    )
    cookie_block = validate_body[validate_body.index("if (!options.config.token) {"):]
    assert cookie_block.index(validate_guard) < cookie_block.index(
        "attachCookieIdentity(body.data)"
    )
    switch_block = validate_body[
        validate_body.index("const switchToCookieIdentityIfChanged"):
        validate_body.index("if (strict) {")
    ]
    assert switch_block.index(validate_guard) < switch_block.index("attachCookieIdentity(body.data)")
    apply_body = _body(auth, "const applyHostInitConfig = async")
    assert "const authAttempt = beginAuthAttempt(" in apply_body
    assert '          : "cookie",' not in apply_body, (
        "无凭据 INIT_CONFIG 不能把凭据意图改写成 cookie，否则会丢弃在途 ticket"
    )
    assert "await awaitCurrentTicketResolution()" in apply_body
    assert "latestAuthIntentKey.startsWith(\"ticket:\")" in apply_body
    assert "ticketExchangeFailureReason.value" in apply_body, (
        "ticket 已失败但凭据阶段已注销时，后续无凭据 INIT_CONFIG 仍不能回落 Cookie"
    )
    assert apply_body.count("if (options.isEmbedUnmounted() || !isAuthAttemptCurrent(authAttempt)) return;") >= 3
    handle_body = _body(auth, "const handleInitConfig = async")
    assert "const requestSeq = ++hostInitRequestSeq;" in handle_body
    assert "if (requestSeq === hostInitRequestSeq) {" in handle_body

    view = _read(EMBED_CHAT)
    normalized_view = " ".join(view.split())
    assert (
        "conversationInitializationGeneration += 1; const authAttempt = beginAuthAttempt();"
        in normalized_view
    ), "initChat 必须作废旧初始化并建立自己的认证尝试"
    assert (
        "const credentialResolutionStillCurrent = await waitForPendingCredentialResolution();"
        in normalized_view
    ), "凭据核销/校验在途时 initChat 必须先等待，不能抢先用旧凭据启动"
    assert 'if (!isAuthAttemptCurrent(authAttempt)) return "superseded";' in view
    assert "const ticketAuthAttempt = beginAuthAttempt(`ticket:${trimmedTicket}`);" in view
    assert "if (embedUnmounted || !isAuthAttemptCurrent(ticketAuthAttempt)) return;" in view
    assert "const ticketAuthAttempt = beginAuthAttempt(`ticket:${ticketFromUrl.trim()}`);" in view


def test_send_and_resend_guard_conversation_after_awaits():
    send = _read(SEND)
    body = _body(send, "const sendMessageInternal = async (snapshot: ChatSendSnapshot) => {")
    assert "const isTurnSuperseded = () =>" in body
    normalized = " ".join(body.split())
    for snippet in (
        "const quotaBlock = await options.ensureCanSend(); if (isTurnSuperseded()) return;",
        "const systemCommandHandled = await options.handleSystemCommand(content); if (isTurnSuperseded()) return;",
        "await nextTick(); if (isTurnSuperseded()) return;",
    ):
        assert snippet in normalized, f"发送 await 后缺会话/卸载复检：{snippet}"

    view = _read(EMBED_CHAT)
    save_body = _body(view, "const saveAndResend = async () => {")
    assert "const conversationAtStart = conversationId.value;" in save_body
    assert "conversationId.value !== conversationAtStart" in save_body
    assert "editingMsgId.value !== editingIdAtStart" in save_body
    assert "const isEditResending = ref(false);" in view
    assert "isEditResending.value = true;" in save_body
    assert "isEditResending.value = false;" in save_body
    assert "消息历史已按服务端结果同步，请重新编辑后再发送" in save_body, (
        "服务端截断后若并发编辑改写了状态，必须让界面与服务端同步并提示，不能静默放弃"
    )
    assert ':is-edit-resending="isEditResending"' in view
    message = _read("frontend/src/components/embed/EmbedUserMessage.vue")
    assert message.count(':disabled="isEditResending"') >= 3, (
        "截断请求期间必须禁用编辑输入与取消/发送按钮，避免状态被并发改写"
    )
    regen_body = _body(view, "const regenerate = async () => {")
    assert "const conversationAtStart = conversationId.value;" in regen_body
    assert "embedUnmounted || conversationId.value !== conversationAtStart" in regen_body


def test_history_list_fetch_invalidated_by_sequence_and_signal():
    history = _read(HISTORY)
    body = _body(history, "const fetchHistory = async (isLoadMore = false) => {")
    assert "const requestSeq = ++historyFetchSequence;" in body
    assert "signal: abortController.signal" in body
    assert "if (requestSeq !== historyFetchSequence) return;" in body
    assert "const invalidateHistoryFetch = () => {" in history
    assert "historyFetchSequence += 1;" in history
    assert "if (requestSeq === historyFetchSequence)" in body
    assert body.count("historyFetchAbortController?.abort();") >= 1, "新请求必须 abort 旧请求"
    invalidate_body = _body(history, "const invalidateHistoryFetch = () => {")
    assert "historyFetchAbortController?.abort();" in invalidate_body
    assert "loadingHistory.value = false;" in invalidate_body
    assert "loadingMoreHistory.value = false;" in invalidate_body

    view = _read(EMBED_CHAT)
    assert view.count("invalidateHistoryFetch();") >= 3, (
        "换身份、实例切换、卸载三个入口都应作废在途历史请求"
    )
    loader_body = _body(view, "const fetchConversationHistory = async (")
    assert loader_body.count("embedUnmounted ||") == 3, (
        "首屏历史的三处代次守卫都必须同时检查卸载，不能只满足文件内出现三次"
    )


def test_resource_options_cleared_on_identity_and_mutations_isolated():
    resource = _read("frontend/src/composables/embed/useEmbedResourceScope.ts")
    reset_body = _body(resource, "const resetResourceOptionsForIdentityChange = () => {")
    for snippet in (
        "resourceOptionsRequestSeq += 1;",
        "resourceOptionsLoaded.value = false;",
        "resourceOptions.datasets = [];",
        "resourceOptions.knowledge_bases = [];",
        "resourceOptions.skills = [];",
        "resourceOptions.mcp_tools = [];",
        "showResourceScopeModal.value = false;",
        "resourceScopeModalDraft.value = emptyResourceScopeState();",
        "resourceScopeWriteAbortController?.abort();",
    ):
        assert snippet in reset_body, f"身份切换资源选项清理缺少：{snippet}"
    persist_body = _body(resource, "const persistResourceScope = async")
    assert "const targetConversationId = options.conversationId.value;" in persist_body
    assert "const mutationEpoch = resourceScopeMutationEpoch;" in persist_body
    assert "options.conversationId.value !== targetConversationId" in persist_body
    assert "mutationEpoch !== resourceScopeMutationEpoch" in persist_body
    assert "resourceScopeLoadSequence += 1;" in persist_body, (
        "保存成功后要作废可能在途的旧范围读取，避免旧 GET 覆盖刚写的新范围"
    )
    assert "signal: abortController.signal" in persist_body, (
        "资源范围 PUT 必须可 abort，否则切走再切回时旧请求仍会在服务端晚落库"
    )
    assert "if (abortController.signal.aborted) return null;" in persist_body
    assert "resourceScopeWriteAbortController?.abort();" in persist_body
    assert "return null;" in persist_body
    assert "const beginResourceScopeMutation = (): number | null => {" in resource
    assert "if (resourceScopeSaving.value) {" in resource
    assert resource.count("const savingSeq = beginResourceScopeMutation();") == 4, (
        "四个资源写入口都必须经过串行化 guard"
    )
    assert resource.count("endResourceScopeMutation(savingSeq);") == 4

    view = _read(EMBED_CHAT)
    assert view.count("resetResourceOptionsForIdentityChange();") >= 2, (
        "换身份与实例切换都必须清空资源选项缓存/弹窗草稿"
    )
    assert "isEmbedUnmounted: () => embedUnmounted," in view
    assert "onUnmounted(() => {" in resource
    switch_reset_body = _body(resource, "const resetResourceScopeForSessionSwitch = () => {")
    for snippet in (
        "resourceScopeMutationEpoch += 1;",
        "resourceScopeSavingSeq += 1;",
        "resourceScopeSaving.value = false;",
        "resourceScopeLoadSequence += 1;",
        "showResourceScopeModal.value = false;",
        "resourceScopeModalDraft.value = emptyResourceScopeState();",
        "resourceScopeActiveTab.value = \"datasets\";",
        "resourceScopeWriteAbortController?.abort();",
    ):
        assert snippet in switch_reset_body, f"切会话资源范围清理缺少：{snippet}"
    load_body = _body(resource, "const loadResourceScope = async () => {")
    assert "const mutationEpoch = resourceScopeMutationEpoch;" in load_body
    assert "mutationEpoch !== resourceScopeMutationEpoch" in load_body
    conversation_reset_body = _body(view, "const resetConversationScopedState = () => {")
    assert "resetResourceScopeForSessionSwitch();" in conversation_reset_body
    assert "invalidateSavedReportRuns();" in conversation_reset_body


def test_saved_report_execute_is_bound_to_its_conversation():
    report = _read("frontend/src/composables/embed/useEmbedSavedReport.ts")
    body = _body(report, "const executeSavedReportWithOptions = async")
    assert "const reportConversationId = options.conversationId.value;" in body
    assert "const savedReportRunToken = ++savedReportRunSeq;" in body
    assert "const isConversationGone = () =>" in body
    assert "const isReportRunCurrent = () => savedReportRunToken === savedReportRunSeq;" in body
    assert "const isReportBubbleStale = () =>" in body
    assert "!options.messages.value.includes(agentMsg.value)" in body, (
        "加载更多历史会替换 messages 数组但保留消息对象，失效判断必须按对象是否仍在列表"
    )
    assert "params: { conversation_id: reportConversationId }" in body
    assert "conversation_id: reportConversationId," in body
    assert body.count("if (isReportBubbleStale()) return;") >= 4
    finally_at = body.rindex("} finally {")
    assert "if (isReportRunCurrent() && !isConversationGone()) {" in body[finally_at:], (
        "报表收尾清锁必须校验本轮 run token 与会话归属，不能只比 conversationId"
    )
    assert "const invalidateSavedReportRuns = () => {" in report
    view = _read(EMBED_CHAT)
    assert "isEmbedUnmounted: () => embedUnmounted," in view


def test_recovery_revive_waits_for_trusted_run_status_and_unmount():
    recovery = _read(RECOVERY)
    revive_watch = "[options.remoteRunActive, options.statusUnknown, recoveryGraceExpired],"
    assert recovery.count(revive_watch) == 1
    assert "armPendingRevive(existingAgent);" in recovery
    assert "armPendingRevive(restoredAgent);" in recovery
    assert "if (active || (unknown && !graceExpired)) return;" in recovery
    arm_body = _body(recovery, "const armPendingRevive = (msg: Message) => {")
    assert "pendingReviveArmed = true;" in arm_body
    assert "requestPendingReviveSync?.(verifyEpoch);" in arm_body
    finish_body = _body(recovery, "const finishRecoveredTurn = () => {")
    assert "clearPendingReviveTarget();" in finish_body, (
        "恢复轮正常落库后必须清掉待复活目标，不能把已完成的卡片再改回 pending"
    )
    maybe_body = _body(recovery, "const maybeRevivePendingInterruptedCard = () => {")
    assert "options.getActiveStreamDraft()?.msg !== pendingReviveTarget" in maybe_body
    assert "options.getIsLoadingHistory()" in maybe_body
    assert "let historyFetchSucceeded = false;" in recovery
    assert "syncOptions?.allowReviveAtEpoch !== undefined" in recovery
    assert "syncOptions.allowReviveAtEpoch === pendingReviveVerifyEpoch" in recovery
    assert "maybeRevivePendingInterruptedCard();" in recovery, (
        "只有同代次历史同步真的成功拿到最新数据，才允许判定卡片被中断"
    )
    assert ".then(() => maybeRevivePendingInterruptedCard())" not in recovery, (
        "同步请求失败或仍在加载时不能直接复活恢复卡片"
    )
    restore_body = _body(recovery, "const restoreEmbedStreamSnapshot = async")
    assert "if (!cid || options.isEmbedUnmounted()) return;" in restore_body
    assert restore_body.count("options.isEmbedUnmounted()") >= 4, (
        "快照恢复入口及每个 await 后都不得在卸载后继续写消息/建 watcher"
    )
    view = _read(EMBED_CHAT)
    assert view.count("embedUnmounted ||") >= 3, "首屏历史三处代次守卫都应包含卸载判断"
    unmount_body = view[
        view.index("onUnmounted(() => {\n  if (activeRunsRefreshTimer !== null)") :
    ]
    assert "historyRequestSequence += 1;" in unmount_body
    assert "historyAbortController?.abort();" in unmount_body
    assert "handlers.clearVisibilitySyncTimer(true);" in unmount_body, (
        "卸载必须作废在途的后台历史同步，不能只清定时器"
    )
    sync_body = _body(recovery, "const syncLatestSessionHistory = async (")
    assert "options.isEmbedUnmounted() || syncGeneration !== visibilitySyncGeneration" in sync_body


def test_trace_modal_ignores_late_responses():
    trace = _read("frontend/src/composables/embed/useEmbedTraceModal.ts")
    body = _body(trace, "const openTraceLogs = async")
    assert "traceRequestSeq += 1;" in body
    assert "const requestSeq = traceRequestSeq;" in body
    assert body.count("if (requestSeq !== traceRequestSeq) return;") >= 2
    assert "if (requestSeq === traceRequestSeq) loadingTrace.value = false;" in body
    close_body = _body(trace, "const closeTraceModal = () => {")
    assert "traceRequestSeq += 1;" in close_body
    reset_body = _body(trace, "const resetTraceModalState = () => {")
    assert "traceRequestSeq += 1;" in reset_body
    assert "showTraceModal.value = false;" in reset_body
    assert "clearTimeout(closeTraceTimer);" in trace
    toggle_body = _body(trace, "const toggleTurnSteps = async (turn: any) => {")
    assert "turnStepsRequestSeq" in toggle_body
    assert "modalRequestSeq !== traceRequestSeq" in toggle_body, (
        "步骤加载晚回时，弹窗若已关闭/重开不得再写 turn"
    )
    continue_body = _body(trace, "const continueChatFromTrace = () => {")
    assert "traceRequestSeq += 1;" in continue_body, "继续聊天也要作废在途 Trace 请求"


def test_init_chat_waits_for_credential_resolution_before_invalidating_it():
    auth = _read("frontend/src/composables/embed/useEmbedAuth.ts")
    exchange_wrapper = _body(auth, "const exchangeTicketAndApply = async (ticket")
    assert (
        "const finishCredentialResolution = beginCredentialResolution(intentKey);"
        in exchange_wrapper
    )
    assert "finishCredentialResolution(latestAuthIntentKey === intentKey ? result : null);" in exchange_wrapper
    validate_wrapper = auth[
        auth.index("const validateToken = async (validateOptions") : auth.index(
            "const applyHostInitConfig = async"
        )
    ]
    assert (
        "const finishCredentialResolution = beginCredentialResolution(latestAuthIntentKey);"
        in validate_wrapper
    )
    assert "finishCredentialResolution(authAttemptSeq === ownerAttempt ? result : null);" in validate_wrapper
    wait_body = _body(auth, "const waitForPendingCredentialResolution = async")
    assert "if (!pending || pending.key !== intentAtEntry) return true;" in wait_body
    assert "while (pending && pending.key === latestAuthIntentKey)" in wait_body
    assert "if (latestAuthIntentKey !== intentAtEntry) return false;" in wait_body
    assert "if (resolved === false) return false;" in wait_body, (
        "凭据核销明确失败时不得返回 true 让外层 initChat 误判被接管而跳过失败态处理"
    )
    assert "return pending.ownerAttempt !== authAttemptSeq;" in wait_body, (
        "同一凭据意图重入后，已失效的 owner 不能继续让新的 initChat 无条件让位"
    )

    view = _read(EMBED_CHAT)
    normalized = " ".join(view.split())
    wait_at = normalized.index("await waitForPendingCredentialResolution();")
    bump_at = normalized.index(
        "conversationInitializationGeneration += 1; const authAttempt = beginAuthAttempt();"
    )
    assert wait_at < bump_at, "必须等凭据阶段落定后再递增初始化代次/建立认证 attempt"
    assert "hasPendingCredentialResolution()" in normalized
    assert "getCredentialIntentKey() !== credentialIntentAtEntry" in normalized
    reset_start = view.index("const resetSession = async")
    reset_body = view[reset_start : view.index("const startNewConversation", reset_start)]
    assert "beginAuthAttempt(`token:${newToken.trim()}`);" in reset_body, (
        "resetSession 收到新 token 时必须建立新凭据意图，不能被旧 ticket 在途结果覆盖"
    )
    auth_recovery = _read("frontend/src/utils/authRecovery.ts")
    assert 'if (result === "superseded") return' in auth_recovery, (
        "被新认证接管的 initChat 返回后，恢复流程不得用旧的 hasPermission=false 误报失败"
    )


def test_every_conversation_switch_resets_runtime_and_report_lock():
    view = _read(EMBED_CHAT)
    reset_body = _body(view, "const resetConversationScopedState = () => {")
    assert "resetResourceScopeForSessionSwitch();" in reset_body
    assert "invalidateSavedReportRuns();" in reset_body
    adopt_body = _body(view, "const adoptConversationId = (nextConversationId: string) => {")
    assert "resetConversationScopedState();" in adopt_body
    assert "messages.value = [];" in adopt_body
    instance_start = view.index("if (instanceChanged) {")
    instance_body = view[instance_start : view.index("if (data.agent_id) {", instance_start)]
    assert "resetConversationScopedState();" in instance_body
    generate_start = view.index("const generateNewConversation = (")
    generate_body = view[generate_start : view.index("loadResourceScope();", generate_start)]
    assert "resetConversationScopedState();" in generate_body
    init_body = view[view.index("const initChat = async (") : view.index("// History State")]
    assert init_body.count("adoptConversationId(") == 3, "宿主/续接/活跃会话三个采用点都要走统一复位"


def test_fetch_user_info_cannot_overwrite_a_new_identity():
    view = _read(EMBED_CHAT)
    body = _body(view, "const fetchUserInfo = async () => {")
    assert "const identityAtRequest = currentIdentityKey();" in body
    guard = "if (embedUnmounted || currentIdentityKey() !== identityAtRequest) return;"
    assert guard in body
    assert body.index(guard) < body.index("currentUser.value = res.data.data;")


def test_quota_and_compact_recheck_conversation_after_awaits():
    view = _read(EMBED_CHAT)
    slash = _read("frontend/src/composables/embed/useEmbedSlashCommands.ts")
    assert "useEmbedSlashCommands(" in view
    quota_body = _body(slash, "const showQuotaStatusInChat = async () => {")
    assert "const targetConversationId = options.getConversationId();" in quota_body
    quota_normalized = " ".join(quota_body.split())
    assert "await options.refreshQuota(); if (!isStillCurrent()) return;" in quota_normalized
    compact_body = _body(view, "const manualCompactEmbedContext = async (")
    assert "const targetConversationId = conversationId.value;" in compact_body
    assert "conversationId: targetConversationId" in compact_body
    assert compact_body.count("if (!isStillCurrent()) return;") >= 2, (
        "压缩与状态刷新每个 await 后都要确认仍是发起时会话"
    )


def test_consumed_ticket_reuse_fails_closed_when_identity_differs_or_is_unknown():
    auth = _read("frontend/src/composables/embed/useEmbedAuth.ts")
    body = _body(auth, "const exchangeTicketOnce = (ticket")
    assert "consumedTicketIdentities.get(`ticket:${key}`)" in body, (
        "记录时用 ticket: 前缀，查询也必须用同一 key，否则身份校验永远落空"
    )
    assert "if (!spentIdentity || spentIdentity !== currentIdentity) {" in body
    assert 'ticketExchangeFailureReason.value = "ticket_invalid";' in body
    assert "return Promise.resolve(false);" in body


def test_external_lock_release_invalidates_saved_report_runs():
    view = _read(EMBED_CHAT)
    stop_body = _body(view, "const stopGeneration = (options?: StopGenerationOptions) => {")
    assert "invalidateSavedReportRuns();" in stop_body
    assert stop_body.index("invalidateSavedReportRuns();") < stop_body.index("isProcessing.value = false;")
    recovery = _read(RECOVERY)
    assert recovery.count("options.invalidateSavedReportRuns?.();") >= 3, (
        "恢复器所有外部释放 isProcessing 的路径都必须同时作废报表 run token"
    )
    view_section = view[
        view.index("useEmbedStreamRecovery({"):view.index("const focusChatInputWhenReady")
    ]
    assert "invalidateSavedReportRuns: () => invalidateSavedReportRuns()," in view_section


def test_history_click_on_current_conversation_does_not_reset_runtime():
    history = _read(HISTORY)
    body = _body(history, "const handleHistoryClick = async (item: any) => {")
    same_start = body.index("if (target === options.conversationId.value) {")
    same_block = body[same_start : body.index("return;", same_start)]
    assert "resetConversationScopedState" not in same_block, (
        "同会话复位会清空资源范围却不会触发 conversationId watch 重载，可能用空范围覆盖服务端"
    )
    assert "void options.fetchConversationHistory(false);" in same_block


def test_edit_resend_state_is_request_scoped_and_reset_on_session_switch():
    view = _read(EMBED_CHAT)
    reset_body = _body(view, "const resetConversationScopedState = () => {")
    for snippet in (
        "editResendRequestSeq += 1;",
        "isEditResending.value = false;",
        "editingMsgId.value = null;",
        "editContent.value = \"\";",
    ):
        assert snippet in reset_body, f"会话切换必须清理编辑重发现场：{snippet}"
    save_body = _body(view, "const saveAndResend = async () => {")
    assert "const editResendRequestSeqAtStart = ++editResendRequestSeq;" in save_body
    assert "if (editResendRequestSeqAtStart === editResendRequestSeq) {" in save_body
    assert "editResendRequestSeqAtStart !== editResendRequestSeq" in save_body
    message = _read(USER_MESSAGE)
    assert ':disabled="isProcessing || isEditResending"' in message


def test_superseded_init_chat_releases_its_own_skeleton_token():
    view = _read(EMBED_CHAT)
    init_body = view[view.index("const initChat = async (") : view.index("// History State")]
    assert "let skeletonFinishRequested = false;" in init_body
    assert "skeletonFinishRequested = true;" in init_body
    assert "finishThreadSkeleton(skeletonToken);" in init_body[init_body.rindex("} finally {"):], (
        "superseded/异常早退要在 finally 归还自己创建的骨架 token"
    )


def test_explicit_auth_failure_fails_closed_without_cookie_recovery_loop():
    """显式 ticket/token 失权必须 fail-closed：不广播 AUTH_EXPIRED 触发 Cookie 自动复活，
    且清空活跃凭据、阻止 recoverAuthFromHost/validateTokenCore 回落，并避免未校验 token 提前落盘。
    """
    auth = _read("frontend/src/composables/embed/useEmbedAuth.ts")
    view = _read(EMBED_CHAT)

    assert "const EXPLICIT_AUTH_FAILURE_REASONS = new Set<AuthFailureReason>([" in auth
    assert "const isExplicitTicketFailureActive = () =>" in auth
    assert "const clearActiveCredentials = () => {" in auth
    for cleanup in (
        'options.config.token = "";',
        'delete axios.defaults.headers.common["Authorization"];',
        'delete axios.defaults.headers.common["X-API-Key"];',
        "options.clearEmbedSession();",
        "options.lastSessionCookieIssued.value = false;",
    ):
        assert cleanup in _body(auth, "const clearActiveCredentials = () => {"), cleanup

    # 显式凭据失败不得触发 broadcastAuthExpired → AUTH_RECOVERED → Cookie 自动回落循环
    watch_start = auth.index("watch(hasPermission,")
    watch_block = auth[watch_start : auth.index("  });", watch_start)]
    assert "EXPLICIT_AUTH_FAILURE_REASONS.has(authFailureReason.value)" in watch_block
    assert "haltBackgroundPollingForAuthExpired({ notifyHost: false });" in watch_block

    recover_body = _body(auth, "const recoverAuthFromHost = () => {")
    assert "EXPLICIT_AUTH_FAILURE_REASONS.has(authFailureReason.value)" in recover_body
    assert "isExplicitCredentialFailureActive()" in recover_body

    validate_core = auth[
        auth.index("const validateTokenCore = async") : auth.index("const validateToken = async")
    ]
    assert "if (isExplicitCredentialFailureActive()) {" in validate_core

    # 同票复用在途 Promise / 无凭据等待在途 ticket 时必须同步刷新 ownerAttempt
    exchange_once = _body(auth, "const exchangeTicketOnce = (ticket")
    assert "credentialResolution.ownerAttempt = authAttemptSeq;" in exchange_once
    assert "if (!hasPermission.value || isAuthExpired() || !options.config.token?.trim()) {" in exchange_once
    await_ticket = _body(auth, "const awaitCurrentTicketResolution = async (): Promise<boolean | null> => {")
    assert "pending.ownerAttempt = authAttemptSeq;" in await_ticket

    # strictTokenValidation 必须被后续无 strict_token 字段的 INIT_CONFIG 继承
    apply_body = _body(auth, "const applyHostInitConfig = async (data: Record<string, any>) => {")
    assert "const strict = data.strict_token === true || strictTokenValidation.value;" in apply_body
    assert apply_body.count("clearActiveCredentials();") >= 4

    # resetSession(newToken) 不得在服务端校验前把新 token 提前写入 config.token / sessionStorage
    reset_body = view[
        view.index("const resetSession = async") : view.index("const startNewConversation")
    ]
    assert "syncValidatedCredentials(" not in reset_body
    assert "setPendingExplicitToken(trimmedToken);" in reset_body
    assert "clearActiveCredentials();" in reset_body

    # initChat 失权时必须保留显式 ticket/token 失败原因并清空旧凭据
    init_body = view[view.index("const initChat = async (") : view.index("// History State")]
    assert "const explicitTicketFailure = isExplicitTicketFailureActive();" in init_body
    assert "if (explicitTicketFailure || hadToken) {" in init_body
    assert "clearActiveCredentials();" in init_body


def test_recovery_revive_epoch_gating_retry_return_and_terminal_card_settlement():
    """恢复卡片必须经同代次完整重试窗口与成功历史接口核验后才可复活，防止误复活与漏复活死锁。"""
    recovery = _read(RECOVERY)
    view = _read(EMBED_CHAT)

    # 1. 不得存在不可取消的 300ms setTimeout 兜底或绕过核验的直接复活
    arm_body = _body(recovery, "const armPendingRevive = (msg: Message) => {")
    assert "setTimeout(" not in arm_body
    assert "const verifyEpoch = ++pendingReviveVerifyEpoch;" in arm_body
    assert "requestPendingReviveSync?.(verifyEpoch);" in arm_body

    # 2. maybeRevivePendingInterruptedCard 遇到历史加载中时挂一次性 watcher，避免静默 return 死锁
    maybe_body = _body(recovery, "const maybeRevivePendingInterruptedCard = () => {")
    assert "stopPendingReviveHistoryWatch = watch(" in maybe_body
    assert "options.getStopPendingReviveWatch()?.();" in maybe_body

    # 3. syncLatestSessionHistory：isApiSuccess 校验、重试窗口内必须 return、终态更新同步落定卡片
    sync_body = _body(recovery, "const syncLatestSessionHistory = async (")
    assert "isApiSuccess(res.data) && Array.isArray(res.data?.data?.items)" in sync_body
    assert "settlePendingCardsOnTerminal(currentMsg, latestServerItem.status);" in sync_body
    retry_section = sync_body[sync_body.index("if (attempt < maxAttempts) {") :]
    assert "if (needsSync) {" in retry_section
    assert "scheduleHistoryRetry(" in retry_section
    assert "return;" in retry_section[: retry_section.index("} else if (maxAttempts > 1) {")]

    # 4. finishRecoveredTurn 同步落定非挂起终态卡片，stopGeneration 清理待复活 watcher
    finish_body = _body(recovery, "const finishRecoveredTurn = () => {")
    assert "settlePendingCardsOnTerminal(settledTarget, settledTarget.status);" in finish_body
    stop_body = _body(view, "const stopGeneration = (options?: StopGenerationOptions) => {")
    assert "stopPendingReviveWatch?.();" in stop_body


def test_saved_report_checks_all_busy_locks_and_streams_invalidate_report_runs():
    """固化报表入口必须检查全部会话忙锁，且主流/恢复流启动时必须作废旧报表 run token。"""
    report = _read("frontend/src/composables/embed/useEmbedSavedReport.ts")
    send = _read(SEND)
    interactive = _read("frontend/src/composables/embed/useEmbedInteractiveActions.ts")
    view = _read(EMBED_CHAT)

    exec_body = _body(report, "const executeSavedReportWithOptions = async (")
    for busy_flag in (
        "options.isProcessing.value",
        "options.remoteRunBusy.value",
        "options.recoveryLocking.value",
        "options.pendingPermissionLocking.value",
        "options.sendLocked.value",
    ):
        assert busy_flag in exec_body, f"固化报表执行入口缺少忙态守卫：{busy_flag}"

    send_body = _body(send, "const sendMessageInternal = async (snapshot: ChatSendSnapshot) => {")
    assert "options.invalidateSavedReportRuns?.();" in send_body
    assert send_body.index("options.invalidateSavedReportRuns?.();") < send_body.index(
        "options.isProcessing.value = true;"
    )

    for sig in (
        "const submitPendingExternalExecution = async (msg: Message) => {",
        "const confirmPendingPermission = async (",
    ):
        body = _body(interactive, sig)
        assert "options.invalidateSavedReportRuns?.();" in body, sig
        assert body.index("options.invalidateSavedReportRuns?.();") < body.index(
            "options.isProcessing.value = true;"
        ), sig

    report_start = view.index("useEmbedSavedReport({")
    report_wire = view[report_start : view.index("});", report_start)]
    for prop in ("remoteRunBusy,", "recoveryLocking,", "pendingPermissionLocking,", "sendLocked,"):
        assert prop in report_wire, f"EmbedChat 未向 useEmbedSavedReport 透传 {prop}"
    send_wire = view[view.index("useEmbedSendMessage({") : view.index("useEmbedInteractiveActions({")]
    assert "invalidateSavedReportRuns," in send_wire
    interactive_wire = view[
        view.index("useEmbedInteractiveActions({") : view.index("dispatchResumeDirective:")
    ]
    assert "invalidateSavedReportRuns," in interactive_wire


def test_history_pagination_resets_on_reload_and_preempts_changed_filters():
    """首屏/重拉历史必须重置 offset 与 hasMore；侧栏筛选或关键词变更必须抢占在途刷新请求。"""
    view = _read(EMBED_CHAT)
    history = _read(HISTORY)

    conv_hist_body = _body(view, "const fetchConversationHistory = async (")
    assert "if (isLoadMore) {" in conv_hist_body
    assert "hasMoreHistory.value = rawItems.length >= HISTORY_LIMIT;" in conv_hist_body
    assert "historyOffset.value = rawItems.length;" in conv_hist_body

    fetch_hist_body = _body(history, "const fetchHistory = async (isLoadMore = false) => {")
    assert "const querySignature = buildHistoryQuerySignature();" in fetch_hist_body
    assert "if (loadingHistory.value && querySignature === activeHistoryQuerySignature)" in fetch_hist_body
    assert "activeHistoryQuerySignature = querySignature;" in fetch_hist_body
    assert 'activeHistoryQuerySignature = "";' in fetch_hist_body
    assert 'activeHistoryQuerySignature = "";' in _body(history, "const invalidateHistoryFetch = () => {")


def test_explicit_token_candidate_staging_and_identity_reconcile_contracts():
    """显式 token 校验前不提前写 config.token、失败后禁止回落 Cookie、strict 等待态不误报 AUTH_EXPIRED、
    换票切用户替换 currentUser/accountInfo 并在注入 business_context 前完成身份清理。
    """
    auth = _read("frontend/src/composables/embed/useEmbedAuth.ts")
    view = _read(EMBED_CHAT)

    assert "const pendingExplicitToken = ref(\"\");" in auth
    assert "const explicitTokenRejected = ref(false);" in auth
    assert "const isExplicitTokenFailureActive = () =>" in auth
    assert "const setPendingExplicitToken = (token: string) => {" in auth

    # watch(hasPermission) 必须避让 strict 等待态，避免首屏误发 AUTH_EXPIRED
    watch_start = auth.index("watch(hasPermission,")
    watch_block = auth[watch_start : auth.index("  });", watch_start)]
    assert "isAwaitingHostInitConfig.value" in watch_block
    assert "isExplicitCredentialFailureActive()" in watch_block

    # applyHostInitConfig：拦截显式空白/拒签 token、用 candidateToken 校验后再置 hasPermission、切身份先清理再注入 payload
    apply_body = _body(auth, "const applyHostInitConfig = async (data: Record<string, any>) => {")
    assert "if (hasBlankExplicitToken || isExplicitTokenFailureActive()) {" in apply_body
    assert "setPendingExplicitToken(incomingToken);" in apply_body
    assert "await validateToken({ strict, candidateToken: incomingToken })" in apply_body
    assert "options.config.token = incomingToken;" not in apply_body
    assert apply_body.count("options.reconcileIdentityChange?.();") == 3
    # 无凭据 INIT_CONFIG 遇到在途显式 token 必须接棒校验，不提前发虚假 INIT_SUCCESS
    assert "pendingExplicitToken.value.trim()" in apply_body
    # setPendingExplicitToken 仅暂存候选，不在校验完成前清空既有已生效凭据
    stage_body = _body(auth, "const setPendingExplicitToken = (token: string) => {")
    assert "options.config.token =" not in stage_body
    assert "options.clearEmbedSession()" not in stage_body
    # markExplicitTokenRejected 统一置拒签并清理活跃凭据
    assert "const markExplicitTokenRejected = () => {" in auth
    assert "explicitTokenRejected.value = true;" in _body(auth, "const markExplicitTokenRejected = () => {")
    # 切换凭据意图时必须清空 pendingExplicitToken，防止被取消的候选 token 残留引发串号/踢下线
    begin_attempt_body = _body(auth, "const beginAuthAttempt = (intentKey?: string) => {")
    assert 'pendingExplicitToken.value = "";' in begin_attempt_body
    # 非 strict 模式下显式 token 返回 200 非 success 同样早退，禁止回落旧存储令牌
    validate_core = auth[
        auth.index("const validateTokenCore = async") : auth.index("const validateToken = async")
    ]
    assert 'latestAuthIntentKey.startsWith("token:") ? pendingExplicitToken.value : ""' in validate_core
    assert "if (!ok && explicitToken && key === explicitToken) {" in validate_core
    # URL ?token= 初始化调度与 Cookie 引导必须识别 hasExplicitPendingToken()
    sched_url = _body(view, "const scheduleUrlTokenInitialization = () => {")
    assert "hasExplicitPendingToken()" in sched_url
    sched_cookie = _body(view, "const scheduleCookieOnlyInitialization = () => {")
    assert "hasExplicitPendingToken()" in sched_cookie
    # INIT_CONFIG 携带 instance_id 须补写实例化 sessionStorage 桶
    payload_body = _body(view, "const applyInitConfigPayload = (data: Record<string, any>) => {")
    assert "persistEmbedSession(config.token);" in payload_body

    # exchangeTicketAndApplyCore 切用户不合并旧字段、同步 accountInfo 并清残留失败原因
    exchange_core = _body(auth, "const exchangeTicketAndApplyCore = async")
    assert "options.accountInfo.value = { ...nextUser };" in exchange_core
    assert 'ticketExchangeFailureReason.value = "";' in exchange_core
    assert "explicitTokenRejected.value = false;" in exchange_core

    # exchangeTicketOnce 复用在途 Promise 时清空失败原因并重绑 credentialResolution
    exchange_once = _body(auth, "const exchangeTicketOnce = (ticket")
    assert "beginCredentialResolution(ticketKey)" in exchange_once

    # URL ?token= 入口先建立 token 意图并暂存候选，不在校验前发业务接口
    mounted_token_start = view.index('} else if (query.get("token")) {')
    mounted_token_block = view[mounted_token_start : view.index("const recoveryHandlers =", mounted_token_start)]
    assert "beginAuthAttempt(`token:${token.trim()}`);" in mounted_token_block
    assert "setPendingExplicitToken(token);" in mounted_token_block
    assert "config.token = token;" not in mounted_token_block
    assert "hasExplicitPendingToken()" in mounted_token_block

    # resetSession(ticket/newToken) 不在校验前调用 generateNewConversation，且以显式 forceNewSession 建新会话
    reset_body = view[
        view.index("const resetSession = async") : view.index("const startNewConversation")
    ]
    assert reset_body.index("await exchangeTicketOnce(") < reset_body.index("generateNewConversation();")
    assert "await initChat({ skipAuth: true, forceNewSession: true });" in reset_body
    assert "await initChat({ forceNewSession: true });" in reset_body
    assert "markExplicitTokenRejected();" in reset_body
    assert "if (!hasPermission.value) {" in reset_body
    init_body = view[view.index("const initChat = async") : view.index("// History State")]
    assert "else if (options?.forceNewSession) {" in init_body
    assert "requestedConversationId = \"\";" in init_body[init_body.index("if (requestedAdoption === 'adoptable')") :]


def test_saved_report_protected_from_recovery_invalidation_and_param_races():
    """固化报表执行中受 isSavedReportRunning 保护不被恢复器误杀，且冻结参数/防抖清空旧预览防串单与绕权。"""
    report = _read("frontend/src/composables/embed/useEmbedSavedReport.ts")
    recovery = _read(RECOVERY)
    view = _read(EMBED_CHAT)

    assert "const isSavedReportRunning = ref(false);" in report
    assert "isSavedReportRunning.value = false;" in _body(report, "const invalidateSavedReportRuns = () => {")
    assert "options.cancelPendingHistorySync?.();" in _body(report, "const executeSavedReportWithOptions = async (")
    assert "const frozenRunParams = buildSavedReportRunParams(report, reportRunForm.value);" in report
    assert "params: frozenRunParams," in report
    assert "if (pendingSavedReport.value === report) {" in report
    assert "if (isReportExecutionBlocked()) return;" in _body(report, "const handleExecuteSavedReport = async (")
    sched_body = _body(report, "const scheduleSavedReportPreview = (immediate = false) => {")
    assert "reportRunPreview.value = null;" in sched_body
    assert "watch(showReportRunModal," in report

    # 恢复器三处外部清锁与 shouldKeepRecoverySync 均避让运行中的固化报表与数据门户刷新
    assert recovery.count("if (!options.isSavedReportRunning?.()) {") == 3
    assert "isProcessing: options.isProcessing.value && !options.isSavedReportRunning?.()" in recovery
    assert "lastMsg?.isSavedReportResult ? undefined : lastMsg" in recovery
    assert "isSavedReportRunning: () => isSavedReportRunning.value || datasetMenuLoading.value," in view


def test_visibility_sync_preserves_revive_epoch_without_timer_clobber():
    """所有外部历史同步入口必须作废旧在途并自动继承 pendingReviveVerifyEpoch，且按 generation 绑定活跃核验。"""
    recovery = _read(RECOVERY)
    sync_body = _body(recovery, "const syncLatestSessionHistory = async (")
    assert "syncOptions = { allowReviveAtEpoch: pendingReviveVerifyEpoch };" in sync_body
    assert "if (syncOptions?.allowReviveAtEpoch !== undefined && maxAttempts < 5)" in sync_body
    assert "activeReviveSync = {" in sync_body
    assert "hadSuccessfulFetch: everFetchedSuccessfully" in sync_body

    mount_body = _body(recovery, "const mountRunRecoveryLoop = () => {")
    assert "const reviveSyncAlreadyRunning =" in mount_body
    assert "activeReviveSync.generation === visibilitySyncGeneration" in mount_body
    assert "syncOptions?.allowReviveAtEpoch !== undefined" in sync_body
    assert "activeReviveSync = null;" in mount_body
    assert mount_body.count("clearVisibilitySyncTimer(true);") >= 7


def test_stream_takeover_guards_stop_handoff_and_interactive_busy_locks():
    """主流被接管后不写脏恢复流；子智能体确认流停止后不自动续聊；业务确认/提问卡校验全部忙锁。"""
    send = _read(SEND)
    interactive = _read("frontend/src/composables/embed/useEmbedInteractiveActions.ts")

    send_body = _body(send, "const sendMessageInternal = async (snapshot: ChatSendSnapshot) => {")
    assert "const ownsLiveWriterInCatch = options.getLiveWriterToken() === streamToken;" in send_body
    assert "if (!ownsLiveWriterInCatch) {" in send_body
    assert "if (options.getAbortController?.() === controller) {" in send_body
    send_finally = send_body[send_body.rindex("} finally {") :]
    assert "if (ownsLiveWriter && options.conversationId.value === streamConversationId) {" in send_finally
    assert send_finally.index("if (ownsLiveWriter && options.conversationId.value === streamConversationId) {") < send_finally.index('type: "CONVERSATION_ACTIVE"')

    ext_body = _body(interactive, "const submitPendingExternalExecution = async (msg: Message) => {")
    assert "if (options.getLiveWriterToken() !== resumeToken) {" in ext_body
    assert "let streamAborted = false;" in ext_body
    assert "!aborted && (" in ext_body

    perm_body = _body(interactive, "const confirmPendingPermission = async (")
    assert "let streamAborted = false;" in perm_body
    assert "if (resumeAbort.signal.aborted) {" in perm_body
    assert "const aborted = streamAborted || resumeAbort.signal.aborted;" in perm_body
    assert "pending.resumeDirective = undefined;" in perm_body
    assert "!aborted && (" in perm_body

    for sig in (
        "const submitBusinessConfirmation = async (",
        "const submitUserQuestion = async (",
    ):
        start = interactive.index(sig)
        body = interactive[start : start + 700]
        for busy in (
            "options.isProcessing.value",
            "options.remoteRunBusy?.value",
            "options.recoveryLocking?.value",
            "options.pendingPermissionLocking.value",
            "options.sendLocked?.value",
        ):
            assert busy in body, f"{sig} 缺少忙锁 {busy}"


def test_dataset_menu_refresh_lock_fast_switch_history_and_history_filter_edge_cases():
    """数据门户刷新受全忙锁与代次保护；快切取消的历史不提前还原快照；换身份静默重置筛选且支持强制刷新。"""
    view = _read(EMBED_CHAT)
    history = _read(HISTORY)
    scroll = _read("frontend/src/composables/embed/useEmbedAutoScroll.ts")

    assert "let datasetMenuRefreshSeq = 0; // @conversation-scoped: datasetMenuRefreshSeq" in view
    refresh_body = _body(view, "const refreshDatasetMenuNavigation = async (msg: Message) => {")
    assert "const refreshSeq = ++datasetMenuRefreshSeq;" in refresh_body
    assert "cancelPendingHistorySync();" in refresh_body
    assert "invalidateSavedReportRuns();" in refresh_body
    assert "if (!isRefreshCurrent()) return;" in refresh_body
    # 不得在 try 内提前释放 isProcessing，统一在 finally 内释放
    refresh_try = refresh_body[: refresh_body.rindex("} finally {")]
    assert "isProcessing.value = false;" not in refresh_try
    assert "if (isRefreshCurrent()) {" in refresh_body[refresh_body.rindex("} finally {") :]
    assert "datasetMenuRefreshSeq += 1;" in _body(view, "const resetConversationScopedState = () => {")
    assert "datasetMenuRefreshSeq += 1;" in _body(view, "const stopGeneration = (options?: StopGenerationOptions) => {")

    # 快切会话被取消的 fetchConversationHistory 返回 "superseded" 跳过还原，500/抖动（"failed"）仍照常还原快照
    click_body = _body(history, "const handleHistoryClick = async (item: any) => {")
    assert 'if (status === "superseded" || options.conversationId.value !== target) return;' in click_body
    assert 'type ConversationHistoryLoadResult = "loaded" | "failed" | "superseded";' in view
    assert "activeFirstPageHistoryLoad.initializationGeneration === expectedInitializationGeneration" in view
    assert "const canPreemptSameConversation =" in view
    assert "return activeFirstPageHistoryLoad.promise;" in view
    assert "const forceRefreshHistory = () => {" in history
    assert "clearHistoryFilterDebounce();" in _body(history, "const invalidateHistoryFetch = () => {")
    assert "if (suppressHistoryFilterWatchSeq > 0) return;" in history
    assert "invalidateHistoryFetch();" in _body(history, "const handleDeleteSingleHistory = async (item: any) => {")
    assert "cancelAnimationFrame(scrollToBottomFrame);" in scroll


def test_phase2_review_fixes_quick_question_action_dark_css_and_seq_guards():
    """Phase 2（Batch 7-9）双路审查收口防线：
    1) EmbedAgentMessage 中 DatasetCapabilityMenu 的 @quick-question 必须透传第 2 参数 action；
    2) embedChatMarkdown.css 暗色规则兼容子组件 scoped 挂载（.dark [class*="markdown-theme-"] :deep(...)）；
    3) useEmbedSandboxPanels 的可复用结果与产物计数拉取带请求序号并卸载作废；
    4) useEmbedRoutingAndAgents 手动切路由递增序号防旧 loadConversationRouting 回滚；
    5) useEmbedBrowserPanel 的空闲计时响应校验会话与可见性；
    6) bindRoutingAgentWatchers 在 restoreHistorySidebarPreference 之后调用，消除潜伏 TDZ。
    """
    agent_msg = _read("frontend/src/components/embed/EmbedAgentMessage.vue")
    assert "@quick-question=\"(payload, action) => emit('quick-question', payload, action)\"" in agent_msg
    assert '(e: "show-citation", payload: { id: string; anchor?: HTMLElement }): void;' in agent_msg

    md_css = _read("frontend/src/styles/embedChatMarkdown.css")
    assert '.dark [class*="markdown-theme-"] :deep(.markdown-body pre)' in md_css
    assert '.dark [class*="markdown-theme-"] :deep(.markdown-body tbody tr:nth-child(even))' in md_css
    assert '.dark [class*="markdown-theme-"] :deep(.markdown-body tbody tr:hover)' in md_css

    panels = _read("frontend/src/composables/embed/useEmbedSandboxPanels.ts")
    assert "let reusableLoadSeq = 0;" in panels
    assert "let artifactLoadSeq = 0;" in panels
    assert "if (seq !== reusableLoadSeq || options.conversationId.value !== cid) return;" in panels
    assert "if (seq !== artifactLoadSeq || options.conversationId.value !== cid) return;" in panels
    assert "onUnmounted(() => {" in panels

    routing = _read("frontend/src/composables/embed/useEmbedRoutingAndAgents.ts")
    assert "conversationRoutingLoadSequence += 1;" in _body(routing, "const switchToAuto = () => {")
    assert "conversationRoutingLoadSequence += 1;" in _body(routing, "const switchToExpert = (agentId: string) => {")
    assert "conversationRoutingLoadSequence += 1;" in _body(routing, "const applyIntegrationAgentLock = (agentId: string) => {")

    browser = _read("frontend/src/composables/embed/useEmbedBrowserPanel.ts")
    assert "if (browserSessionId.value !== sessionId || !browserPanelVisible.value) return;" in browser

    view = _read(EMBED_CHAT)
    assert view.index("const restoreHistorySidebarPreference = () => {") < view.index("bindRoutingAgentWatchers();")


def test_regenerate_button_uses_reference_identity_not_message_id():
    """重新生成按钮只挂在真正的最后一条 agent 消息上，不能被同 id 的旧消息误命中。"""
    agent_msg = _read("frontend/src/components/embed/EmbedAgentMessage.vue")
    view = _read(EMBED_CHAT)

    assert "isRegenerateTarget: boolean;" in agent_msg
    assert 'v-if="isRegenerateTarget && !isProcessing"' in agent_msg
    assert 'v-if="isLastAgentMessage && !isProcessing"' not in agent_msg
    assert ':is-regenerate-target="msg === lastAgentMessage"' in view


def test_identity_switch_invalidates_inflight_agent_directory_and_slash_requests():
    """换身份/卸载必须在 await 后按代次丢弃旧用户的智能体列表、账号偏好与快捷指令响应。"""
    routing = _read("frontend/src/composables/embed/useEmbedRoutingAndAgents.ts")
    slash = _read("frontend/src/composables/embed/useEmbedSlashCommands.ts")
    view = _read(EMBED_CHAT)

    assert "let allowedAgentsRequestSeq = 0;" in routing
    assert "let userPortalPreferencesRequestSeq = 0;" in routing
    agents_body = _body(routing, "const fetchAllowedAgents = async (force = false) => {")
    assert "const requestSeq = ++allowedAgentsRequestSeq;" in agents_body
    assert "if (requestSeq !== allowedAgentsRequestSeq) return;" in agents_body
    assert "if (requestSeq === allowedAgentsRequestSeq) isLoadingAgents.value = false;" in agents_body
    prefs_body = _body(routing, "const fetchUserPortalPreferences = async () => {")
    assert "const requestSeq = ++userPortalPreferencesRequestSeq;" in prefs_body
    assert "if (requestSeq !== userPortalPreferencesRequestSeq) return;" in prefs_body
    invalidate_body = _body(routing, "const invalidateAgentDirectoryRequests = () => {")
    assert "allowedAgentsRequestSeq += 1;" in invalidate_body
    assert "userPortalPreferencesRequestSeq += 1;" in invalidate_body
    assert "isLoadingAgents.value = false;" in invalidate_body
    assert "invalidateAgentDirectoryRequests," in routing
    routing_unmount = _body(routing, "onUnmounted(() => {")
    assert "allowedAgentsRequestSeq += 1;" in routing_unmount
    assert "userPortalPreferencesRequestSeq += 1;" in routing_unmount

    assert "let slashCommandsRequestSeq = 0;" in slash
    slash_body = _body(slash, "const fetchSlashCommands = async () => {")
    assert "const requestSeq = ++slashCommandsRequestSeq;" in slash_body
    assert "if (requestSeq !== slashCommandsRequestSeq) return;" in slash_body
    assert "invalidateSlashCommandsRequests," in slash
    slash_unmount = _body(slash, "onUnmounted(() => {")
    assert "slashCommandsRequestSeq += 1;" in slash_unmount
    assert "slashCommandsRequestSeq += 1;" in _body(
        slash, "const invalidateSlashCommandsRequests = () => {"
    )

    reset_body = _body(view, ") => {\n  const previousId = conversationId.value;")
    assert "invalidateAgentDirectoryRequests();" in reset_body
    assert "invalidateSlashCommandsRequests();" in reset_body


def test_browser_panel_async_actions_recheck_session_generation():
    """浏览器面板的保持活跃/结束会话/切换动作模式在 await 后必须校验会话归属。"""
    browser = _read("frontend/src/composables/embed/useEmbedBrowserPanel.ts")

    assert "const isBrowserSessionCurrent = (sessionId: string) => browserSessionId.value === sessionId;" in browser
    for signature, minimum_guards in (
        ("const keepBrowserActive = async () => {", 2),
        ("const closeBrowserSession = async (destroyProfile: boolean = false) => {", 2),
        ("const updateBrowserApprovalMode = async (mode: BrowserApprovalMode) => {", 1),
    ):
        body = _body(browser, signature)
        assert body.count("if (!isBrowserSessionCurrent(sessionId)) return;") >= minimum_guards
    assert _body(browser, "const keepBrowserActive = async () => {").count(
        "if (!browserPanelVisible.value) return;"
    ) >= 2
    for signature in (
        "const closeBrowserPanel = () => {",
        "const closeBrowserSession = async (destroyProfile: boolean = false) => {",
    ):
        assert "browserOpenConflictRetries = 0;" in _body(browser, signature)


def test_identity_switch_resets_citation_tool_output_and_rag_preview_state():
    """换身份时前一位用户的工具输出/引用/原文预览与画布内容必须立即关闭并作废在途读取。"""
    citations = _read("frontend/src/composables/embed/useEmbedCitationsAndPreview.ts")
    view = _read(EMBED_CHAT)

    assert "resetEmbedCitationsForIdentityChange," in citations
    reset_body = _body(citations, "const resetEmbedCitationsForIdentityChange = () => {")
    assert "toolOutputRequestSeq += 1;" in reset_body
    assert "toolOutputDrawer.value = {" in reset_body
    assert "closeCitationPopover();" in reset_body
    assert "ragPreviewVisible.value = false;" in reset_body
    assert 'ragPreviewDatasetId.value = "";' in reset_body
    assert 'ragPreviewDocId.value = "";' in reset_body
    assert 'ragPreviewContent.value = "";' in reset_body
    assert 'embedTraceId.value = "";' in reset_body
    assert "showEmbedTrace.value = false;" in reset_body
    assert "closeCanvas();" in reset_body

    assert "resetEmbedCitationsForIdentityChange," in view
    identity_body = _body(view, ") => {\n  const previousId = conversationId.value;")
    assert "resetEmbedCitationsForIdentityChange();" in identity_body


def test_clear_local_model_override_clears_instance_scoped_key():
    """多实例嵌入页清理模型覆盖时必须清掉实例键，并阻止读侧回退命中全局旧键。"""
    routing = _read("frontend/src/composables/embed/useEmbedRoutingAndAgents.ts")
    body = _body(routing, "const clearLocalModelOverride = () => {")

    assert 'configStorageKey("yovole_override_model")' in body
    assert 'if (scopedKey === "yovole_override_model") {' in body
    assert 'localStorage.removeItem("yovole_override_model");' in body
    assert 'writeConfigValue("yovole_override_model", "");' in body
    assert "try {" in body


def test_identity_switch_resets_models_workspace_root_and_sandbox_panels():
    """换身份必须清掉模型列表、工作区根路径与沙箱/统计抽屉，不能沿用上一用户现场。"""
    routing = _read("frontend/src/composables/embed/useEmbedRoutingAndAgents.ts")
    citations = _read("frontend/src/composables/embed/useEmbedCitationsAndPreview.ts")
    panels = _read("frontend/src/composables/embed/useEmbedSandboxPanels.ts")
    view = _read(EMBED_CHAT)

    invalidate_body = _body(routing, "const invalidateAgentDirectoryRequests = () => {")
    assert "conversationRoutingLoadSequence += 1;" in invalidate_body
    assert "fetchModelsSeq += 1;" in invalidate_body
    assert "chatScopedModels.value = [];" in invalidate_body
    assert "availableModels.value = [];" in invalidate_body
    assert "chatModelsLoaded.value = false;" in invalidate_body

    root_body = _body(citations, "const ensureUserWorkspaceRoot = async () => {")
    assert "const requestSeq = ++userWorkspaceRootRequestSeq;" in root_body
    assert "if (requestSeq !== userWorkspaceRootRequestSeq) return;" in root_body
    assert "if (requestSeq === userWorkspaceRootRequestSeq) userWorkspaceRootLoading = false;" in root_body
    citation_reset_body = _body(citations, "const resetEmbedCitationsForIdentityChange = () => {")
    assert 'userWorkspaceRoot.value = "";' in citation_reset_body
    assert "userWorkspaceRootRequestSeq += 1;" in citation_reset_body
    assert "userWorkspaceRootLoading = false;" in citation_reset_body

    assert "resetSandboxPanelsForIdentityChange," in panels
    panel_reset_body = _body(panels, "const resetSandboxPanelsForIdentityChange = () => {")
    for statement in (
        "reusableLoadSeq += 1;",
        "artifactLoadSeq += 1;",
        "showWorkspaceDrawer.value = false;",
        "showMyArtifactsDrawer.value = false;",
        "showMemoryDrawer.value = false;",
        "showStatsModal.value = false;",
        "showMySandboxes.value = false;",
        "currentStats.value = [];",
        "currentImageUsage.value = null;",
        "expandedStats.value = {};",
        "knownEmptyConversationIds.clear();",
        "resetMySandboxes();",
    ):
        assert statement in panel_reset_body, statement

    assert "resetSandboxPanelsForIdentityChange," in view
    identity_body = _body(view, ") => {\n  const previousId = conversationId.value;")
    assert "resetSandboxPanelsForIdentityChange();" in identity_body


def test_embed_agent_message_uses_shared_markdown_theme_type_and_clean_imports():
    """markdownTheme 与 ChatSettings 的 9 套主题保持一致，并清理重构遗留的导入/注解。"""
    agent_msg = _read("frontend/src/components/embed/EmbedAgentMessage.vue")
    view = _read(EMBED_CHAT)
    routing = _read("frontend/src/composables/embed/useEmbedRoutingAndAgents.ts")

    assert 'import type { MarkdownTheme } from "@/types/markdownTheme";' in agent_msg
    assert "markdownTheme: MarkdownTheme;" in agent_msg
    assert 'import type { MarkdownTheme } from "@/types/markdownTheme";' in view
    assert 'markdownTheme: "default" as MarkdownTheme,' in view
    assert 'import type { MarkdownTheme } from "@/types/markdownTheme";' in routing
    assert "markdownTheme: MarkdownTheme;" in routing
    assert "ChatSendOverrides" not in view
    assert "// @conversation-scoped: datasetMenuRefreshSeq" in view
