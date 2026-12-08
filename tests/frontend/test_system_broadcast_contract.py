"""管理员站内信群发的前端契约。

群发是「一次写上千行、发出去收不回」的广播动作，交互上的护栏必须钉死。
本文件守的是**行为关键点**（读 .vue 源码找关键子串），不是排版细节。

2026-12 形态改版后新增的三组口径：

1. **默认视图是历史列表**，新建走四步向导弹窗（收件人 → 内容 → 预览与试发 → 确认发送）。
   列表搜索走服务端（``channel`` 写死后端模糊匹配标题 / 发送人），状态筛选走前端；
2. **每步不满足条件时底栏要一句话说清缺什么**（``stepBlocker``），而不是只把按钮置灰；
3. **试发只发给自己**：请求体没有收件人字段、60 秒冷却、429 的 detail 原样展示。

沿用的两条核心护栏：

- **只能先预览再发送**：发送请求必须带 ``confirm_total``，且按钮可用性依赖预览结果。
  少了这条，管理员看着「300 人」点发送，后端却按当时的真实人数发；
- **任何范围/正文改动都要作废预览**：否则预览是旧的、发送按新范围算，对不上。

另外钉住入口可见性（仅 admin）、通道独立性（弹窗里没有切通道控件）与铃铛里的
「公告」标识，避免它们被顺手改掉。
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
    return _read("frontend/src/components/system/SystemBroadcastPanel.vue")


@pytest.fixture(scope="module")
def wizard_steps() -> str:
    return _read("frontend/src/components/system/BroadcastWizardSteps.vue")


@pytest.fixture(scope="module")
def system_config() -> str:
    return _read("frontend/src/views/SystemConfig.vue")


# --------------------------------------------------------------------------- #
# 入口与可见性
# --------------------------------------------------------------------------- #


def test_entry_visible_to_admin_only(system_config: str) -> None:
    assert (
        "import SystemBroadcastPanel from '../components/system/SystemBroadcastPanel.vue'"
        in system_config
    )
    # 入口与面板都用 isAdmin 兜住；后端两个端点同样 require_admin
    assert 'v-if="isAdmin && diagSection === \'broadcast\'"' in system_config
    assert 'v-if="isAdmin"' in system_config
    assert "@click=\"diagSection = 'broadcast'\"" in system_config


def test_bell_labels_broadcast_as_announcement() -> None:
    bell = _read("frontend/src/components/PortalNotificationBell.vue")
    assert 'item?.category === "system_broadcast"' in bell
    assert 'return "公告"' in bell
    assert "admin_broadcast" in bell


# --------------------------------------------------------------------------- #
# 核心护栏：先预览再发送、改动即作废、409 后退回预览
# --------------------------------------------------------------------------- #


def test_send_carries_previewed_total(panel: str) -> None:
    assert "/api/portal/broadcast/preview" in panel
    assert "/api/portal/broadcast/send" in panel
    # 发送请求必须回传预览时的人数，后端据此拒绝「预览后人数变化」
    assert "confirm_total: preview.value.total" in panel
    # 没有有效预览就不允许发送（判定在唯一的事实来源 blockerForStep 里）
    assert "preview.value.total <= 0" in panel


def test_scope_change_invalidates_preview(panel: str) -> None:
    assert "[userIds, deptIds, roleIds, title, content, level]" in panel
    # 后端返回 409（人数变了）时也要作废预览并退回预览步，否则会拿旧人数重试
    assert "status === 409" in panel
    assert "resetPreview()" in panel
    assert "goStep(3)" in _body(panel, "const doSend = async () => {")


def test_audience_submits_scope_not_resolved_user_list(panel: str) -> None:
    """前端只提交范围，最终名单由服务端解析。"""
    assert "user_ids: userIds.value" in panel
    assert "dept_ids: deptIds.value" in panel
    assert "role_ids: roleIds.value" in panel


def test_resend_suppresses_preview_reset_during_fill(panel: str) -> None:
    """回填会触发 watch；若不抑制，刚跑出来的预览会被立刻清空。"""
    assert "suppressPreviewReset" in panel
    assert "if (!suppressPreviewReset) resetPreview();" in panel


# --------------------------------------------------------------------------- #
# 默认视图：历史列表（服务端搜索 + 前端状态筛选）
# --------------------------------------------------------------------------- #


def test_default_view_is_the_history_list(panel: str) -> None:
    """进面板先看到「发过什么」，不是一屏长表单。"""
    # 向导默认关闭，历史列表在 onMounted 就拉第一页
    assert "const wizardOpen = ref(false);" in panel
    assert "＋ 新建站内信群发" in panel
    mounted = _block_after(panel, "onMounted(() => {", 200)
    assert "loadRecords(1)" in mounted


def test_history_is_filtered_to_portal_channel(panel: str) -> None:
    """历史表两种通道共用：站内信面板必须只取 portal。

    不传 channel 时后端会返回混合列表，邮件群发记录会被这里的「回填重发」回填成
    站内信向导（正文照搬、级别默认），等于把一封邮件静默改写成一堆站内信。
    """
    assert 'channel: "portal"' in panel
    # 通道是写死的常量，不是界面上可切换的选项
    assert "全部通道" not in panel
    # 列表工具条上只有「状态筛选」一个下拉：通道不是可选维度
    assert panel.count("<select") == 1
    assert 'channel: "email"' not in panel


def test_history_search_goes_to_the_server_with_debounce(panel: str) -> None:
    """搜索交给后端：历史会越攒越多，只过滤当前页会「搜不到明明发过的通知」。"""
    assert "searchKeyword" in panel
    assert "search: keyword" in panel
    # 300ms 防抖后重新请求第 1 页，而不是每敲一个字打一次接口
    assert "recordsSearchTimer = setTimeout(" in panel
    assert "}, 300)" in panel
    assert "void loadRecords(1)" in panel
    # 搜索结果为空时的文案
    assert "没有匹配的记录" in panel


def test_status_filter_stays_local(panel: str) -> None:
    """状态筛选只是「这一页的分类视图」，不额外加后端参数。

    站内信是同步批量写入：记录恒为 status='sent'、failed_count=0。所以选项只有
    「全部 / 全部成功」——「有失败 / 已中止 / 发送中」都是死选项，选了必然一片空白。
    """
    assert "filteredRecords" in panel
    assert 'value: "ok"' in panel
    for dead in ("part", "aborted", "running"):
        assert f'value: "{dead}"' not in panel, f"站内信记录不存在 {dead} 状态，选项是死选项"
    assert "status: statusFilter" not in panel


def test_history_list_and_resend_fill_back_the_form(panel: str) -> None:
    """「回填重发」= 回填向导 + 自动预览，而不是直接调用发送接口。"""
    assert "/api/portal/broadcast/records" in panel
    assert "resendRecord" in panel
    # 回填的是历史输入（标题/正文/级别/三个范围维度）
    for field in ("detail.title", "detail.content", "detail.level", "detail.audience"):
        assert field in panel
    # 回填之后必须重新预览：人员可能已变化，不能照旧人数直接发
    assert "await runPreview()" in panel
    # 并回到第 1 步，让人重新走一遍
    assert "step.value = 1" in _body(panel, "const resendRecord = async (record: any)")
    # 把「历史人数 vs 现在人数」的差异显示出来
    assert "resendBaseline" in panel
    assert "历史命中" in panel


def test_detail_dialog_shows_full_body_and_failed_samples(panel: str) -> None:
    assert "recordDetail" in panel
    assert "recordDetail.content" in panel
    assert "recordDetail.failed_samples" in panel


# --------------------------------------------------------------------------- #
# 向导弹窗：四步 + 步骤条 + 底栏「缺什么」提示
# --------------------------------------------------------------------------- #


def test_wizard_is_a_four_step_modal(panel: str, wizard_steps: str) -> None:
    assert 'const WIZARD_STEPS = ["收件人", "内容", "预览与试发", "确认发送"];' in panel
    # 步骤条抽成共享组件（两个通道共用，避免两边状态口径漂移）
    assert 'import BroadcastWizardSteps from "./BroadcastWizardSteps.vue";' in panel
    assert "<BroadcastWizardSteps" in panel
    assert ":reachable=" in panel
    # 底部固定「上一步 / 下一步」，末步换成「确认发送」
    assert "上一步" in panel
    assert "下一步" in panel
    assert "确认发送" in panel

    # 步骤条本身：只有走到过的步骤可以点回去，防止一步跳到发送
    assert "props.reachable" in wizard_steps
    assert "emit('select', index + 1)" in wizard_steps


def test_each_step_says_what_is_missing(panel: str) -> None:
    """底栏左侧必须有一句话，而不是只把「下一步」置灰。"""
    assert "const stepBlocker = computed(() => blockerForStep(step.value))" in panel
    # 四处典型阻塞原因都要有对应的可读文案
    assert "先选至少一种收件人范围（指定用户 / 部门 / 角色）" in panel
    assert "标题还没填" in panel
    assert "正文还没填" in panel
    assert "还没预览命中人数，点上面的「预览命中人数」" in panel
    assert "还没预览命中人数，请回到第 3 步重新预览" in panel
    assert "预览命中 0 个启用账号，换个范围重新预览" in panel
    # 文案落在底栏左侧（amber 强调），按钮禁用以它为条件
    assert ':disabled="Boolean(stepBlocker)"' in panel


def test_step_navigation_cannot_skip_validation(panel: str) -> None:
    """步骤条只能回点「到达过的步骤」，否则点一下第 4 步就绕过了全部校验。"""
    assert "const maxReachedStep = ref(1);" in panel
    assert "if (target > maxReachedStep.value) return;" in panel
    assert "maxReachedStep.value = Math.max(" in panel
    # 往前跳还要再过一次目标步的判定：回退改了范围后 maxReachedStep 不收缩
    assert "if (target > step.value && blockerForStep(target)) return;" in _body(
        panel, "const goStep = (target: number) => {"
    )


def test_wizard_has_no_channel_switcher(panel: str) -> None:
    """站内信面板只管站内信：弹窗里不能出现切通道的控件。"""
    for word in ("投递渠道", "切换通道", "邮件群发（仅邮件）"):
        assert word not in panel


# --------------------------------------------------------------------------- #
# 第 3 步的「试发给自己」
# --------------------------------------------------------------------------- #


def test_test_send_goes_only_to_the_operator(panel: str) -> None:
    assert "/api/portal/broadcast/test/portal" in panel
    body = _body(panel, "const sendTest = async () => {")
    # 试发请求体里刻意没有收件人字段：目标由服务端固定为当前操作者
    assert "audience" not in body
    assert "user_ids" not in body
    # 卡片文案要说清「只发给自己、不进历史、不计命中」
    assert "试发一条给自己" in panel
    assert "内容与正式发送完全一致，只发给操作者本人，不进群发历史、不计入命中人数" in panel
    # 成功后展示「已试发 · HH:MM · 目标」
    assert "已试发 ·" in panel
    assert "testResult.target" in panel


def test_test_send_has_sixty_second_cooldown(panel: str) -> None:
    """试发成功后前端进 60 秒冷却（服务端同样限流）。"""
    assert "const TEST_COOLDOWN_SECONDS = 60;" in panel
    assert "冷却中" in panel
    assert "startTestCooldown()" in panel
    assert ":disabled=\"!canTest\"" in panel


def test_test_send_surfaces_server_detail_verbatim(panel: str) -> None:
    """429（试太频）/ 400（自身条件不满足）要把 detail 原样给用户看。"""
    body = _body(panel, "const sendTest = async () => {")
    # detail 一律经 extractApiErrorDetail 转成人话：422 的 detail 是数组，
    # 直接插值会渲染成 [{"loc":...}]
    assert "extractApiErrorDetail(error.response?.data" in body
    assert "error.response?.status === 429" in body
    # 200 + sent:false = 投递失败，展示服务端给的 message
    assert "data.message" in body


# --------------------------------------------------------------------------- #
# 发送成功后的收尾
# --------------------------------------------------------------------------- #


def test_send_success_closes_wizard_and_refreshes_list(panel: str) -> None:
    body = _body(panel, "const doSend = async () => {")
    assert "wizardOpen.value = false" in body
    # 新记录在最上面：重新拉第 1 页
    assert "await loadRecords(1)" in body


def test_timers_are_cleared_on_unmount(panel: str) -> None:
    """面板是 v-if 挂载的：切走之后防抖定时器与试发倒计时必须停。"""
    body = _block_after(panel, "onUnmounted(() => {")
    assert "clearTimeout(searchTimer)" in body
    assert "clearTimeout(recordsSearchTimer)" in body
    assert "stopTestCooldown()" in body


# --------------------------------------------------------------------------- #
# 审查回归：弹窗必须永远关得掉 / 判定单一来源 / 请求竞态 / 超时
# --------------------------------------------------------------------------- #


def test_wizard_can_always_be_closed(panel: str) -> None:
    """弹窗开着却关不掉是最糟的状态：遮罩挡住整个后台、✕ 点不动、只能刷新页面。

    所以 ``closeWizard`` 里**不允许**因为「请求在飞 / 任务在跑」提前 return。
    """
    body = _code(_body(panel, "const closeWizard = () => {"))
    assert "wizardOpen.value = false" in body
    # 关窗路径上不允许有任何提前 return（含 submitting 判定）
    assert "return" not in body
    # Esc 也要能关（fixed 遮罩盖住整屏时，键盘是最自然的逃生通道）
    assert "window.addEventListener(\"keydown\", onKeydown)" in panel
    assert 'event.key !== "Escape"' in panel


def test_step_blocker_is_the_single_source_of_truth(panel: str) -> None:
    """底栏文案与「确认发送」按钮必须由同一个判定驱动。

    第 3/4 步的判定要把标题、正文一起算上，否则走到后面清空标题再回来，
    按钮灰着而底栏说「已就绪」。
    """
    body = _body(panel, "const blockerForStep = (target: number) => {")
    assert "if (!title.value.trim()) return \"标题还没填\"" in body
    assert "if (!content.value.trim()) return \"正文还没填\"" in body
    assert "preview.value.total <= 0" in body
    # canSend 从 stepBlocker 派生，不再自己写一套条件
    assert 'const canSend = computed(() => stepBlocker.value === "")' in panel
    assert ':disabled="!canSend"' in panel


def test_records_requests_cannot_race(panel: str) -> None:
    """搜索（防抖）/ 刷新 / 翻页 / 发送后刷新会并发，晚到的旧响应不能覆盖新结果。"""
    body = _body(panel, "const loadRecords = async (page = recordsPage.value) => {")
    assert "const seq = ++loadSeq;" in body
    assert "if (seq !== loadSeq) return" in body
    assert "if (seq === loadSeq) recordsLoading.value = false;" in body


def test_send_timeout_is_widened_and_failure_says_it_may_have_sent(panel: str) -> None:
    """站内信是同步请求：几千人的名单可能超过全局 60s 超时。

    超时被当成「失败」→ 管理员重试 → 重复群发（且不可撤回）。
    所以单独放宽超时，且拿不到回执时明确提示「可能已经发出，先看历史」。
    """
    assert "const SEND_TIMEOUT_MS = 300000;" in panel
    assert "{ timeout: SEND_TIMEOUT_MS }" in panel
    assert "这次群发可能已经发出" in panel

# --------------------------------------------------------------------------- #
# 第 2 步：内容模板 + 弹窗尺寸 / 移动端
# --------------------------------------------------------------------------- #


def test_step2_offers_content_templates(panel: str) -> None:
    """第 2 步要能一键插入常见场景模板（升级维护 / 版本更新 / 故障通告…）。

    模板里的内容只填进草稿，改动不回写模板；因为内容变了，预览必须跟着作废。
    """
    assert "BroadcastTemplatePicker" in panel
    assert ':has-draft="hasContentDraft" @pick="applyTemplate"' in panel
    assert "const applyTemplate = (template: BroadcastTemplate) => {" in panel
    assert "title.value = template.title" in panel
    assert "content.value = template.content" in panel


def test_wizard_dialog_is_wide_and_mobile_friendly(panel: str) -> None:
    """四步向导在宽屏要更宽（1024），窄屏贴边并压掉多余留白。

    高度用 **h + max-h** 而不是只给 max-h：只给上限时弹窗高度由内容决定，第 1 步
    内容少就会缩到几百像素，部门下拉（绝对定位、max-h-64）直接被弹窗下沿裁掉。
    """
    assert "lg:max-w-5xl" in panel
    assert "max-w-2xl" not in panel
    assert "p-2 backdrop-blur-[1px] sm:p-4" in panel
    assert "h-[calc(var(--app-height,100dvh)-1rem)]" in panel
    assert "sm:h-[calc(var(--app-height,100dvh)-3rem)]" in panel
    # 上限避免超大屏上弹窗拉满整屏
    assert "max-h-[52rem]" in panel
    # 部门下拉是绝对定位的，在向导的 overflow-y-auto 内容区里会被下沿裁掉：
    # 收窄下拉高度，整块才能落在可视区内
    assert 'menu-max-class="max-h-[11rem]"' in panel


def test_steps_collapse_to_one_line_on_mobile() -> None:
    """四个中文步骤名在手机上必然折行，窄屏压成「进度线段 + 第 N / 4 步」。"""
    steps = _read("frontend/src/components/system/BroadcastWizardSteps.vue")
    assert 'class="flex items-center gap-2 sm:hidden"' in steps
    assert "第 {{ current }} / {{ steps.length }} 步 · {{ steps[current - 1] }}" in steps
    assert "hidden flex-wrap items-center gap-1.5 sm:flex" in steps

def test_intro_text_opens_a_click_modal(panel: str) -> None:
    """「这个页面是干什么的」收进 ? 号的**点击弹层**，不是 hover 气泡。

    一开始用的是 hover tooltip，实际表现是气泡被头部卡片的 `overflow` 裁掉一半
    （群发面板头部有固定高度 + overflow），还得往上滚才看得全。改成点击弹层后：
    居中、带遮罩、点遮罩 / ✕ / Esc 关闭，与「参数配置 → 配置参数说明」同一种交互。
    """
    assert 'import HelpModalButton from "./HelpModalButton.vue";' in panel
    assert '<HelpModalButton title="站内信群发" :text="PANEL_INTRO" />' in panel
    assert "const PANEL_INTRO =" in panel
    assert "InfoTooltip" not in panel, "不应再使用 hover 气泡"
    # 副标题段落不该再出现在模板里
    assert '<p class="mt-0.5 text-[11px] leading-relaxed text-gray-500">' not in panel
    # 气泡里要保留关键约束，别在收进弹层时把信息丢了
    assert "保留 30 天" in panel or "不可撤回" in panel


def test_help_modal_is_a_real_click_layer() -> None:
    """弹层组件本身必须是点击打开 + 可关闭的模态，而不是 hover 气泡。"""
    modal = _read("frontend/src/components/system/HelpModalButton.vue")
    assert '@click.stop="open = true"' in modal
    assert '<Teleport to="body">' in modal
    assert 'class="fixed inset-0 z-[200] flex items-center justify-center bg-black/50 p-4 backdrop-blur-sm"' in modal
    assert 'role="dialog"' in modal and 'aria-modal="true"' in modal
    # 三种关闭方式：遮罩、✕、Esc
    assert '@click.self="open = false"' in modal
    assert "if (event.key === 'Escape' && open.value) open.value = false" in modal
    # 正文保留换行，长说明不会被压成一段
    assert "whitespace-pre-wrap" in modal
    # 没有被裁切的风险：定位在 body 上，不受父容器 overflow 影响
    assert "absolute bottom-full" not in modal


def test_content_and_preview_share_a_tab(panel: str) -> None:
    """正文与预览做成 tab，而不是上下堆叠。

    堆叠时两边都吃不饱：正文只有 8 行（再高就把预览顶出屏幕），预览被压成细缝。
    做成 tab 后两个视图各自占满同一块区域。
    """
    assert 'const contentTab = ref<"edit" | "preview">("edit");' in panel
    assert 'role="tablist"' in panel
    assert "编辑正文" in panel
    assert "用户点开铃铛看到的" in panel
    assert 'v-show="contentTab === \'edit\'"' in panel
    assert 'v-show="contentTab === \'preview\'"' in panel
    assert "rows=\"14\"" in panel
    # 站内信此前没有预览，这回补上，且与邮件共用平台的 markdown 渲染口径
    assert "renderMarkdownPreview" in panel
    assert 'v-html="previewHtml"' in panel


def test_inserting_template_returns_to_edit_tab(panel: str) -> None:
    """插入模板后必须切回编辑态：停在预览态会让人以为模板没生效。"""
    assert 'contentTab.value = "edit";' in panel


# --------------------------------------------------------------------------- #
# 异步世代：在途响应不许覆盖新一轮的输入
# --------------------------------------------------------------------------- #


def test_preview_responses_are_generation_guarded(panel: str) -> None:
    """点预览 → 没回包就回上一步改范围 → 旧响应必须丢弃。"""
    assert "let previewSeq = 0" in panel
    body = _body(panel, "const runPreview = async () => {")
    assert "const seq = ++previewSeq" in body
    assert "seq !== previewSeq" in body
    reset = _body(panel, "const resetPreview = () => {")
    assert "previewSeq += 1" in reset


def test_test_send_result_is_dropped_when_content_changed(panel: str) -> None:
    """试发结论只对「发出去的那份内容」有效：改完标题再回来不能还显示「已试发」。"""
    assert "const testContentKey = ()" in panel
    body = _body(panel, "const sendTest = async () => {")
    assert "const snapshot = testContentKey()" in body
    assert body.count("snapshot !== testContentKey()") >= 1


def test_error_banner_is_visible_on_every_step(panel: str) -> None:
    """409 / 网络失败的原因不能只写在第 3、4 步：人可能已经点回第 1、2 步。"""
    assert "跨步骤错误横幅" in panel
    assert panel.count("{{ sendError }}") == 2


def test_send_guard_blocks_new_wizard_while_submitting(panel: str) -> None:
    """请求在飞时关窗是允许的，但不能再新开一单：否则在途回执会清掉新草稿。"""
    body = _body(panel, "const openWizard = () => {")
    assert "if (submitting.value) return" in body
    resend = _body(panel, "const resendRecord = async (record: any) => {")
    assert "if (submitting.value) return" in resend
    step_body = _body(panel, "const goStep = (target: number) => {")
    assert "if (submitting.value) return" in step_body


def test_history_pagination_respects_backend_page_cap(panel: str) -> None:
    assert "const RECORDS_MAX_PAGE = 500" in panel
    assert "Math.min(RECORDS_MAX_PAGE," in panel


def test_reopening_the_wizard_clears_user_search(panel: str) -> None:
    """只清勾选态会让重开的弹窗显示上次的关键字与名单，和「已选 0 人」对不上。"""
    body = _body(panel, "const resetForm = () => {")
    assert 'userKeyword.value = ""' in body
    assert "userResults.value = []" in body


def test_preview_reset_also_clears_loading(panel: str) -> None:
    """作废在途预览时必须顺手把 loading 关掉（否则按钮永远停在「解析中…」）。"""
    reset = _body(panel, "const resetPreview = () => {")
    assert "previewLoading.value = false" in reset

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
