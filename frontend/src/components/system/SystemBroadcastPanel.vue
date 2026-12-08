<script setup lang="ts">
/**
 * 管理员站内信群发面板（仅 admin 可见，入口在「系统配置与运维 → 系统运维」二级栏）。
 *
 * 形态：**默认视图是历史列表**，点「新建站内信群发」才弹四步向导弹窗
 * （收件人 → 内容 → 预览与试发 → 确认发送）。
 * 为什么改成这个形态：这个面板一年打开几十次，其中大半只是来查「上次到底发的是什么」，
 * 一进来就是一屏长表单，历史和正文都被压在下面；拆成向导之后，「看命中人数」这一关
 * 变成了一个必须经过的步骤，没法被顺手跳过。
 *
 * 必须守住的护栏（动代码前先读完这几条）：
 * 1. 收件人只提交「范围」（用户 / 部门 / 角色），最终名单由服务端解析；
 * 2. 任何范围或正文改动都会清空已预览的命中人数（resetPreview），必须重新预览才能发送——
 *    否则管理员看着 300 人点发送，实际可能发给了 500 人；
 * 3. 发送请求必须带 confirm_total: preview.value.total，后端据此拒绝「预览后人数变了」；
 * 4. 每一步不满足条件时，底栏左侧要说清「缺什么」，而不是只把按钮置灰——
 *    灰掉的按钮不会告诉人为什么不给走；
 * 5. 本面板只发站内信：历史列表 channel 写死 portal，弹窗里也不放任何切通道的控件。
 *    混通道会让「回填重发」把一封邮件记录装进站内信向导，等于静默改写投递方式。
 */
import { computed, nextTick, onMounted, onUnmounted, ref, watch } from "vue";
import axios from "../../utils/axios";
import { extractApiErrorDetail } from "../../utils/apiErrorDetail";
import DepartmentPicker from "../department/DepartmentPicker.vue";
import BroadcastWizardSteps from "./BroadcastWizardSteps.vue";
import BroadcastTemplatePicker from "./BroadcastTemplatePicker.vue";
import HelpModalButton from "./HelpModalButton.vue";
import { renderMarkdownPreview } from "../../utils/markdown";
import type { BroadcastTemplate } from "../../utils/broadcastTemplates";

// ---- 向导骨架 ----
const WIZARD_STEPS = ["收件人", "内容", "预览与试发", "确认发送"];
const wizardOpen = ref(false);
const step = ref(1);
// 到达过的最大步数：步骤条只允许点回已经走过的步骤，
// 否则点一下「确认发送」就绕过了「收件人 / 内容 / 预览」三道校验
const maxReachedStep = ref(1);

const goStep = (target: number) => {
  if (target < 1 || target > WIZARD_STEPS.length) return;
  // 发送请求在飞时不允许跳步（含回退）：回退改了范围会清空预览，而 409/网络失败
  // 的原因只有第 3/4 步在渲染 —— 人停在第 1/2 步时那条原因谁都看不见。
  // 「上一步」按钮本来就因为 submitting 置灰，步骤条必须同一口径。
  if (submitting.value) return;
  if (target > maxReachedStep.value) return;
  // 回退随时可以，往前跳必须重新过一遍判定：改了范围 / 清空正文后
  // maxReachedStep 不会收缩，只看「到达过」就能一脚点进第 4 步
  if (target > step.value && blockerForStep(target)) return;
  step.value = target;
};

// ---- 收件人范围 ----
/**
 * 面板用途说明。放在 ? 气泡里而不是标题下方常驻：
 * 这类「这个页面是干什么的」文案对老用户是噪音，对新用户看一次就够。
 */
const PANEL_INTRO =
  "把同一条消息写入多个用户的门户消息中心（右上角铃铛）。" +
  "发送后不会推送到钉钉 / 邮件等外部渠道，也不可撤回；站内信按平台策略保留 30 天。";

const userIds = ref<number[]>([]);
const deptIds = ref<number[]>([]);
const roleIds = ref<number[]>([]);

const title = ref("");

/** 第 2 步的模板选取：填充后 watch 会自动作废预览（内容变了，之前的人数不再可信） */
const hasContentDraft = computed(
  () => title.value.trim().length > 0 || content.value.trim().length > 0,
);

const applyTemplate = (template: BroadcastTemplate) => {
  title.value = template.title;
  content.value = template.content;
  // 插入模板后一定是要接着改的：从预览态切回编辑态，否则用户以为没生效
  contentTab.value = "edit";
};

/**
 * 正文区在「编辑 / 预览」之间切换，而不是上下堆叠。
 *
 * 堆叠的代价是两边都吃不饱：正文写不了几行就把预览顶出屏幕，预览又被压成细缝。
 * 做成 tab 后两个视图各自占满同一块区域；写正文和看效果本来就是两件事。
 */
const contentTab = ref<"edit" | "preview">("edit");

/** 铃铛里看到的渲染结果：与邮件通道同样走平台 markdown 工具，保证排版口径一致 */
const previewHtml = computed(() =>
  content.value.trim() ? renderMarkdownPreview(content.value) : "",
);

/** 历史记录详情里的正文同样渲染：点「查看」是想知道当时发的是什么，
 *  不是看 Markdown 源码（源码收在下面的 <details> 里）。 */
const recordDetailHtml = computed(() => {
  const raw = String(recordDetail.value?.content || "");
  return raw.trim() ? renderMarkdownPreview(raw) : "";
});
const content = ref("");
const level = ref<"info" | "success" | "warning" | "error">("info");

const levelOptions = [
  { value: "info", label: "普通", hint: "蓝色" },
  { value: "success", label: "成功", hint: "绿色" },
  { value: "warning", label: "提醒", hint: "橙色" },
  { value: "error", label: "重要", hint: "红色" },
] as const;

// ---- 用户搜索 ----
const userKeyword = ref("");
const userResults = ref<any[]>([]);
const userSearching = ref(false);
const selectedUsers = ref<Record<number, string>>({});
let searchTimer: ReturnType<typeof setTimeout> | null = null;

const searchUsers = async () => {
  const keyword = userKeyword.value.trim();
  if (!keyword) {
    userResults.value = [];
    return;
  }
  userSearching.value = true;
  try {
    const res = await axios.get("/api/portal/management/users", {
      params: { search: keyword, size: 20, status: 1 },
    });
    userResults.value = res.data?.items || [];
  } catch {
    userResults.value = [];
  } finally {
    userSearching.value = false;
  }
};

const onUserKeywordInput = () => {
  if (searchTimer) clearTimeout(searchTimer);
  searchTimer = setTimeout(searchUsers, 300);
};

const userLabel = (user: any) => `${user.real_name || user.user_name}（${user.user_name}）`;

const toggleUser = (user: any) => {
  const id = Number(user.id);
  const next = [...userIds.value];
  const index = next.indexOf(id);
  if (index >= 0) {
    next.splice(index, 1);
    delete selectedUsers.value[id];
  } else {
    next.push(id);
    selectedUsers.value[id] = userLabel(user);
  }
  userIds.value = next;
};

const removeSelectedUser = (id: number) => {
  userIds.value = userIds.value.filter((item) => item !== id);
  delete selectedUsers.value[id];
};

// ---- 角色 ----
const roles = ref<any[]>([]);
const rolesLoading = ref(false);

const loadRoles = async () => {
  rolesLoading.value = true;
  try {
    const res = await axios.get("/api/portal/roles", { params: { page: 1, size: 200 } });
    roles.value = res.data?.items || [];
  } catch {
    roles.value = [];
  } finally {
    rolesLoading.value = false;
  }
};

// ---- 预览 ----
const preview = ref<{ total: number; sample: any[] } | null>(null);
const previewLoading = ref(false);
const previewError = ref("");

// 回填重发时，赋值会触发下面的 watch 清空预览 —— 那会立刻把刚跑出来的预览冲掉。
// 用一个标志位在回填期间抑制重置，回填完再手动跑一次预览。
let suppressPreviewReset = false;
// 预览请求世代：只接受「最后一次发起」的响应（同 loadRecords 的 loadSeq）
let previewSeq = 0;

const audiencePayload = () => ({
  user_ids: userIds.value,
  dept_ids: deptIds.value,
  role_ids: roleIds.value,
});
const hasAudience = computed(
  () => userIds.value.length > 0 || deptIds.value.length > 0 || roleIds.value.length > 0,
);
const canPreview = computed(() => hasAudience.value && !previewLoading.value);

const resetPreview = () => {
  // 作废**在途**的预览请求：见 runPreview 里的 seq 说明。
  // 同时必须自己把 loading 关掉：在途请求回来时 seq 已对不上，它的 finally 会
  // 跳过收尾 —— 不在这里关，按钮就会永远停在「解析中…」且 canPreview 恒为 false，
  // 第 3 步彻底死锁（只能关窗重开）。
  previewSeq += 1;
  previewLoading.value = false;
  preview.value = null;
  previewError.value = "";
  // 试发结论只对「刚才那份内容」有效：标题 / 正文 / 级别一动，卡片上的「已试发」就是假信息
  testResult.value = null;
  testError.value = "";
};

// 范围或正文一变，之前的命中人数就不可信了，必须重新预览
watch([userIds, deptIds, roleIds, title, content, level], () => {
  if (!suppressPreviewReset) resetPreview();
}, { deep: true });

const runPreview = async () => {
  if (!canPreview.value) return;
  // 请求世代：点「预览」→ 还没回包就回上一步改了范围 → 旧响应必须丢弃。
  // 不判世代的话，旧范围的命中人数会写回 preview，而第 4 步实际用的是新范围 ——
  // 两个范围人数恰好相同时后端 confirm_total 也拦不住，等于「看到的人数」
  // 和「实际写入的那批人」不是同一批。
  const seq = ++previewSeq;
  previewLoading.value = true;
  previewError.value = "";
  try {
    const res = await axios.post("/api/portal/broadcast/preview", {
      audience: audiencePayload(),
      limit: 10,
    });
    if (disposed || seq !== previewSeq) return;
    preview.value = res.data?.data || { total: 0, sample: [] };
    // 重新预览成功 = 人数对上了，上一次 409 的红字作废（否则会在第 4 步常驻）
    sendError.value = "";
  } catch (error: any) {
    if (disposed || seq !== previewSeq) return;
    preview.value = null;
    previewError.value = extractApiErrorDetail(error.response?.data, "预览失败，请稍后重试");
  } finally {
    // 只有最后一次请求有资格关 loading
    if (seq === previewSeq) previewLoading.value = false;
  }
};

// ---- 试发（只发给自己）----
// 前端 60 秒冷却：服务端有同样的节流（超了返回 429），这里同步倒计时是为了
// 不让「按钮可点但点一次必然报错」这种事反复发生。
const TEST_COOLDOWN_SECONDS = 60;
const testSending = ref(false);
const testResult = ref<{ at: string; target: string } | null>(null);
const testError = ref("");
const testCooldown = ref(0);
let testTimer: ReturnType<typeof setInterval> | null = null;

const stopTestCooldown = () => {
  if (testTimer) {
    clearInterval(testTimer);
    testTimer = null;
  }
  testCooldown.value = 0;
};

const startTestCooldown = (seconds = TEST_COOLDOWN_SECONDS) => {
  // 组件已卸载就别再建定时器：请求可能在切走二级页签之后才回包，
  // 那时 onUnmounted 已经跑过，这里新建的 interval 再也没人清
  if (disposed) return;
  stopTestCooldown();
  testCooldown.value = Math.max(1, Math.round(seconds));
  testTimer = setInterval(() => {
    testCooldown.value -= 1;
    if (testCooldown.value <= 0) stopTestCooldown();
  }, 1000);
};

const clockNow = () =>
  new Date().toLocaleTimeString("zh-CN", { hour: "2-digit", minute: "2-digit" });

/** 试发结论只对「发出去的那份内容」有效，用内容指纹判断在途响应是否已过期。 */
const testContentKey = () =>
  `${title.value.trim()}\u0000${content.value.trim()}\u0000${level.value}`;

const testBlocker = computed(() => {
  if (!title.value.trim()) return "标题还没填，填完才能试发";
  if (!content.value.trim()) return "正文还没填，填完才能试发";
  return "";
});

const canTest = computed(
  () => !testSending.value && testCooldown.value <= 0 && testBlocker.value === "",
);

const sendTest = async () => {
  if (!canTest.value) return;
  // 发出去的是「这一刻的内容」：回来时若内容已被改过，结论就不能再挂到新内容上
  const snapshot = testContentKey();
  testSending.value = true;
  testError.value = "";
  try {
    // 请求体里刻意没有收件人字段：试发对象由服务端固定为当前操作者本人。
    // 前端不给「填个地址」的入口，就不存在借群发接口往别人那儿写的口子。
    const res = await axios.post("/api/portal/broadcast/test/portal", {
      title: title.value.trim(),
      content: content.value.trim(),
      level: level.value,
    });
    if (disposed) return;
    // 服务端这一次已经记了节流打卡，前端一律进冷却（内容改了也照样冷却）
    startTestCooldown();
    if (snapshot !== testContentKey()) return;
    const data = res.data?.data || {};
    if (data.sent) {
      testResult.value = { at: clockNow(), target: data.target || "你的消息中心" };
    } else {
      // 200 + sent:false = 投递失败，服务端给了具体原因，原样展示
      testError.value = data.message || "试发没有投递成功，请稍后重试";
    }
  } catch (error: any) {
    if (disposed) return;
    // 429（试太频）/ 400（自身条件不满足）的 detail 是给人看的，直接展示
    const detail = extractApiErrorDetail(error.response?.data, "试发失败，请稍后重试");
    if (error.response?.status === 429) {
      // 服务端说的秒数才是准的，按它倒数计时
      const wait = Number(/请\s*(\d+)\s*秒/.exec(String(detail))?.[1] || TEST_COOLDOWN_SECONDS);
      startTestCooldown(wait);
    }
    if (snapshot !== testContentKey()) return;
    testError.value = detail;
  } finally {
    testSending.value = false;
  }
};

// ---- 发送 ----
// 站内信 send 是同步请求（后端一次事务写入），所以这里只有「请求在飞」一个状态。
// 名字从 sending 改成 submitting 是为了和邮件面板对齐语义：它只表示这次 POST 没回包，
// 不代表后台还有任务在跑——不允许用它去拦「关弹窗」。
const submitting = ref(false);
// 组件是否已卸载：面板是 v-if 挂载的，切走之后所有在途回调都不该再写状态/建定时器
let disposed = false;
const resultMessage = ref("");
const sendError = ref("");

const audienceSummary = computed(() => {
  const parts: string[] = [];
  if (userIds.value.length) parts.push(`指定用户 ${userIds.value.length} 人`);
  if (deptIds.value.length) parts.push(`部门 ${deptIds.value.length} 个（含下级）`);
  if (roleIds.value.length) parts.push(`角色 ${roleIds.value.length} 个`);
  return parts.join(" + ") || "未选择";
});

/**
 * 「走到某一步需要满足什么」的单一事实来源。
 *
 * 参数是目标步号而不是直接读 step，原因有两个：
 * 1. 底栏文案与按钮 disabled 必须由**同一个**判定驱动。早先第 3/4 步只查 preview，
 *    而发送按钮还要求标题/正文非空：走过去把标题清空再退回来，第 4 步按钮灰着、
 *    底栏却说「已就绪」——两种说法必须来自同一处；
 * 2. 步骤条回跳要用它判定「目标步现在还能不能进」：回退改了范围后 maxReachedStep
 *    不会收缩，不做这个判定就能直接点进第 4 步看到「将向 0 个启用账号写入」。
 */
const blockerForStep = (target: number) => {
  if (!hasAudience.value) return "先选至少一种收件人范围（指定用户 / 部门 / 角色）";
  if (target === 1) return "";
  if (!title.value.trim()) return "标题还没填";
  if (!content.value.trim()) return "正文还没填";
  if (target === 2) return "";
  if (!preview.value) {
    // 人就在第 3 步时别说「回上一步」——方向写反了会让人怀疑自己点错了
    return target === 3
      ? "还没预览命中人数，点上面的「预览命中人数」"
      : "还没预览命中人数，请回到第 3 步重新预览";
  }
  if (preview.value.total <= 0) return "预览命中 0 个启用账号，换个范围重新预览";
  if (submitting.value) return "正在发送，等这次请求返回…";
  return "";
};

/** 底栏左侧那句话 & 底部按钮 disabled 的唯一依据。 */
const stepBlocker = computed(() => blockerForStep(step.value));

/**
 * 发送按钮是否可用 = 底栏那句「缺什么」为空。
 *
 * 刻意从 stepBlocker 派生而不是各写一套条件：两套条件迟早漂移成
 * 「按钮灰着、底栏却说已就绪」或者反过来（后者更危险，会让人以为能发）。
 */
const canSend = computed(() => stepBlocker.value === "");

const goNext = () => {
  if (stepBlocker.value) return;
  if (step.value >= WIZARD_STEPS.length) return;
  step.value += 1;
  maxReachedStep.value = Math.max(maxReachedStep.value, step.value);
};

const goPrev = () => {
  if (step.value <= 1) return;
  step.value -= 1;
};

const resetForm = () => {
  userIds.value = [];
  deptIds.value = [];
  roleIds.value = [];
  title.value = "";
  content.value = "";
  level.value = "info";
  selectedUsers.value = {};
  resendBaseline.value = null;
  // 搜索词与结果列表也要清：只清勾选态会让重开的弹窗第 1 步显示上次的关键字和名单，
  // 「已选 0 人」与列表里的勾选框对不上，很容易被当成选择丢失
  userKeyword.value = "";
  userResults.value = [];
  if (searchTimer) {
    clearTimeout(searchTimer);
    searchTimer = null;
  }
  resetPreview();
};

const openWizard = () => {
  // 发送请求在飞时不允许新开一单：否则上一次的回执回来会关窗 + resetForm，
  // 把新写了一半的草稿静默清空（请求在飞时关窗是允许的，所以这条必须拦住）
  if (submitting.value) return;
  resetForm();
  sendError.value = "";
  resultMessage.value = "";
  step.value = 1;
  maxReachedStep.value = 1;
  wizardOpen.value = true;
};

const closeWizard = () => {
  // 任何状态下都必须能关：弹窗开着一块 fixed 遮罩、✕ 又点不动，用户只能刷新页面。
  // 请求还在飞时关掉也没关系——结果会落到列表头部的提示上（发送成功后也会自动刷新列表）。
  wizardOpen.value = false;
  resetForm();
};

/** 站内信发送是同步请求：名单大时后端要在一个事务里写几千行，60s 的全局超时不够用。 */
const SEND_TIMEOUT_MS = 300000;

const doSend = async () => {
  if (!preview.value || submitting.value) return;
  if (stepBlocker.value) return;
  submitting.value = true;
  sendError.value = "";
  try {
    const res = await axios.post(
      "/api/portal/broadcast/send",
      {
        audience: audiencePayload(),
        title: title.value.trim(),
        content: content.value.trim(),
        level: level.value,
        // 回传预览时的人数：后端会重新解析范围，对不上直接 409，而不是「按新人数照发」
        confirm_total: preview.value.total,
      },
      // 单独放宽超时：全局 60s 在几千人的名单上可能超时，前端报「失败」而消息其实已经写进去了，
      // 管理员一重试就是第二次群发（这条不可撤回）。宁可多等，也别制造假失败。
      { timeout: SEND_TIMEOUT_MS },
    );
    const sent = res.data?.data?.sent ?? 0;
    resultMessage.value = `已发送 ${sent} 条站内信`;
    submitting.value = false;
    wizardOpen.value = false;
    resetForm();
    // 新的一次群发已经落库，历史列表立刻刷新（第一页第一条就是刚发的这条）
    await loadRecords(1);
  } catch (error: any) {
    const status = error.response?.status;
    submitting.value = false;
    if (!error.response) {
      // 超时 / 断网：后端可能已经写完了，只是回执没回来。
      // 既不能报「发送失败」（管理员会重发 → 重复群发），也不能说成功。
      // 立刻刷一次历史，让列表自己说话，并把这句话显式写在界面上。
      await loadRecords(1);
      sendError.value =
        "没有收到服务端回执：这次群发可能已经发出，请先看下面历史列表里有没有新记录，再决定是否重发";
      return;
    }
    const detail = extractApiErrorDetail(error.response?.data, "发送失败，请稍后重试");
    sendError.value = detail;
    if (status === 409) {
      // 命中人数在预览之后变了（有人被停用 / 部门调整）：作废预览并退回第 3 步，
      // 让管理员重新看一次人数再发，而不是拿旧人数反复撞闸门
      resetPreview();
      goStep(3);
    }
  }
};

// ---- 历史列表（默认视图）----
const records = ref<any[]>([]);
const recordsTotal = ref(0);
const recordsPage = ref(1);
const RECORDS_PAGE_SIZE = 10;
const recordsLoading = ref(false);
const recordsError = ref("");
const recordDetail = ref<any | null>(null);
const resendLoadingId = ref<number | null>(null);
// 回填重发时记下当次的历史命中人数，用来在预览结果里对比「历史 vs 现在」
const resendBaseline = ref<{ id: number; recipient_count: number } | null>(null);

// 搜索走服务端（标题 / 发送人模糊匹配）：历史会越攒越多，
// 只过滤当前页会让人「搜不到明明发过的通知」
const searchKeyword = ref("");
let recordsSearchTimer: ReturnType<typeof setTimeout> | null = null;

const onSearchInput = () => {
  if (recordsSearchTimer) clearTimeout(recordsSearchTimer);
  recordsSearchTimer = setTimeout(() => {
    void loadRecords(1);
  }, 300);
};

// 状态筛选留在前端：它是「当前这页里的分类视图」，为它加一个后端参数不划算。
// 站内信是**同步批量写入**：记录恒为 status='sent'、failed_count=0，既没有排队/发送中，
// 也没有中止/部分失败。所以选项里只能有「全部 / 全部成功」——留着「有失败 / 已中止」
// 是死选项，管理员选完只会看到一片空白（和当初去掉「发送中」是同一条理由）。
const statusFilter = ref<"all" | "ok">("all");
const statusFilterOptions = [
  { value: "all", label: "全部状态" },
  { value: "ok", label: "全部成功" },
] as const;

const isRunning = (status?: string) => status === "queued" || status === "running";

const statusLabel = (record: any) => {
  const status = String(record.status || "");
  if (status === "queued") return "排队中";
  if (status === "running") return "发送中";
  if (status === "aborted") return "已中止";
  if (status === "failed") return "失败";
  if (Number(record.failed_count || 0) > 0) return "部分失败";
  return "全部成功";
};

const statusClass = (record: any) => {
  const status = String(record.status || "");
  if (isRunning(status)) return "bg-blue-50 text-blue-600 border-blue-200";
  if (status === "aborted") return "bg-gray-100 text-gray-500 border-gray-200";
  if (status === "failed" || Number(record.failed_count || 0) > 0) {
    return "bg-amber-50 text-amber-700 border-amber-200";
  }
  return "bg-emerald-50 text-emerald-700 border-emerald-200";
};

const matchesStatusFilter = (record: any) => {
  const status = String(record.status || "");
  if (statusFilter.value === "all") return true;
  // ok = 真的跑完、也没失败过一封（站内信理论上恒成立，这里仍按数据判定，
  // 免得哪天历史里混进别的状态时「全部成功」把它也算进去）
  return (
    !isRunning(status) &&
    status !== "aborted" &&
    status !== "failed" &&
    Number(record.failed_count || 0) === 0
  );
};

const filteredRecords = computed(() => records.value.filter(matchesStatusFilter));
const hasActiveFilter = computed(
  () => Boolean(searchKeyword.value.trim()) || statusFilter.value !== "all",
);

const clearFilters = () => {
  const hadKeyword = Boolean(searchKeyword.value.trim());
  searchKeyword.value = "";
  statusFilter.value = "all";
  // 关键字是服务端过滤条件，清空后必须重新拉一次第 1 页，否则列表还停在旧结果上
  if (hadKeyword) void loadRecords(1);
};

/** 后端对 page 有上限（`Query(1, ge=1, le=500)`）：前端不封顶的话，记录超过
 *  5000 条时点「下一页」会拿到 422，界面显示一串 JSON 校验错误。 */
const RECORDS_MAX_PAGE = 500;

const recordsPageCount = computed(() =>
  Math.min(RECORDS_MAX_PAGE, Math.max(1, Math.ceil(recordsTotal.value / RECORDS_PAGE_SIZE))),
);

// 请求序号：搜索（防抖）/ 刷新 / 翻页 / 发送后刷新会并发，
// 早到晚到的旧响应会把新结果覆盖掉（recordsTotal / recordsPage 也跟着回写）。
// 只接受「最后一次发起」的响应。
let loadSeq = 0;

const loadRecords = async (page = recordsPage.value) => {
  const seq = ++loadSeq;
  recordsLoading.value = true;
  recordsError.value = "";
  try {
    const keyword = searchKeyword.value.trim();
    const res = await axios.get("/api/portal/broadcast/records", {
      // 只取站内信通道：历史表里还有邮件群发记录，混进来会被「回填」成站内信表单
      params: {
        page,
        size: RECORDS_PAGE_SIZE,
        channel: "portal",
        ...(keyword ? { search: keyword } : {}),
      },
    });
    // 迟到的响应直接丢弃：它描述的是上一次搜索/上一页的结果
    if (seq !== loadSeq) return [];
    records.value = res.data?.data?.items || [];
    recordsTotal.value = Number(res.data?.data?.total || 0);
    recordsPage.value = page;
  } catch (error: any) {
    // 已经被更新的请求取代时，旧请求的失败也不该覆盖界面
    if (seq !== loadSeq) return;
    recordsError.value = extractApiErrorDetail(error.response?.data, "历史记录加载失败");
  } finally {
    // 只有最后一次请求才有资格关掉 loading，否则先回来的那个会把 loading 提前关掉
    if (seq === loadSeq) recordsLoading.value = false;
  }
};

/** 范围摘要：历史列表里一行说清「发给了谁的范围」。 */
const audienceLabel = (audience: any) => {
  const parts: string[] = [];
  if (audience?.user_ids?.length) parts.push(`指定 ${audience.user_ids.length} 人`);
  if (audience?.dept_ids?.length) parts.push(`${audience.dept_ids.length} 个部门`);
  if (audience?.role_ids?.length) parts.push(`${audience.role_ids.length} 个角色`);
  return parts.join(" + ") || "未指定范围";
};

/**
 * 站内信「已发」人数。
 *
 * sent_count 是给邮件进度用的列，站内信记录恒为 0（同步批量写入，写进去就算送达）。
 * 直接展示会变成「命中 300 · 已发 0」，看起来像一封都没发出去，所以回落到命中人数。
 */
const sentCountOf = (record: any) =>
  Number(record.sent_count || 0) || Number(record.recipient_count || 0);

const formatTime = (value?: string | null) =>
  value ? new Date(value).toLocaleString("zh-CN") : "";

const openRecordDetail = async (record: any) => {
  try {
    const res = await axios.get(`/api/portal/broadcast/records/${record.id}`);
    recordDetail.value = res.data?.data || null;
  } catch (error: any) {
    recordsError.value = extractApiErrorDetail(error.response?.data, "详情加载失败");
  }
};

/**
 * 「回填重发」= 把历史输入装回向导弹窗的第 1 步 + 自动跑一次预览。
 *
 * 刻意不直接调用发送接口：历史记录只存「范围」而不存最终名单，人员可能已经变了；
 * 装回后重新预览，让「历史 128 人 / 现在 130 人」的差异摆在操作者眼前，
 * 再一步步走到第 4 步手动点发送。
 */
const resendRecord = async (record: any) => {
  if (resendLoadingId.value !== null) return;
  // 提交中不允许回填：上一次的回执会关窗清草稿，且回填本身会另开一单向导
  if (submitting.value) return;
  resendLoadingId.value = Number(record.id);
  sendError.value = "";
  try {
    const res = await axios.get(`/api/portal/broadcast/records/${record.id}`);
    const detail = res.data?.data;
    if (!detail) throw new Error("记录不存在");

    resetForm();
    suppressPreviewReset = true;
    title.value = detail.title || "";
    content.value = detail.content || "";
    level.value = (detail.level || "info") as typeof level.value;
    userIds.value = [...(detail.audience?.user_ids || [])];
    deptIds.value = [...(detail.audience?.dept_ids || [])];
    roleIds.value = [...(detail.audience?.role_ids || [])];
    // 记录不存名单快照，用户标签只能用 ID 占位；想看到名字就重新搜索勾选
    selectedUsers.value = {};
    resendBaseline.value = {
      id: Number(detail.id),
      recipient_count: Number(detail.recipient_count || 0),
    };
    resultMessage.value = "";
    // 等 watch 跑完再放行，否则赋值动作会把下面刚跑出来的预览清掉
    await nextTick();
    suppressPreviewReset = false;

    step.value = 1;
    maxReachedStep.value = 1;
    wizardOpen.value = true;
    await runPreview();
  } catch (error: any) {
    suppressPreviewReset = false;
    sendError.value = extractApiErrorDetail(error.response?.data, "回填失败，请稍后重试");
  } finally {
    resendLoadingId.value = null;
  }
};

/** Esc 关闭弹窗：fixed 遮罩盖住整屏时，键盘是最自然的逃生通道。 */
const onKeydown = (event: KeyboardEvent) => {
  if (event.key !== "Escape") return;
  // 详情叠在向导之上时优先关详情
  if (recordDetail.value) {
    recordDetail.value = null;
    return;
  }
  if (wizardOpen.value) closeWizard();
};

onMounted(() => {
  loadRoles();
  loadRecords(1);
  window.addEventListener("keydown", onKeydown);
});

onUnmounted(() => {
  // 面板是 v-if 挂载的：切走之后这些定时器必须停，否则会在后台继续跑
  disposed = true;
  window.removeEventListener("keydown", onKeydown);
  if (searchTimer) clearTimeout(searchTimer);
  if (recordsSearchTimer) clearTimeout(recordsSearchTimer);
  stopTestCooldown();
});
</script>

<template>
  <div class="flex min-h-0 min-w-0 flex-1 flex-col gap-4 overflow-y-auto overflow-x-hidden custom-scrollbar pb-6">
    <!-- 顶部说明 + 新建入口 -->
    <div class="rounded-xl border border-gray-200/80 bg-white px-4 py-3 shadow-xs">
      <div class="flex flex-wrap items-center justify-between gap-2">
        <div class="min-w-0">
          <div class="flex min-w-0 items-center gap-1.5">
            <h2 class="text-sm font-bold text-gray-800">站内信群发</h2>
            <!-- 入口说明收进 ? 点击弹层：它只在第一次进来时有用，常驻会一直挤占列表上方的版面 -->
            <HelpModalButton title="站内信群发" :text="PANEL_INTRO" />
          </div>
        </div>
        <div class="flex items-center gap-2">
          <span class="rounded-full border border-amber-200 bg-amber-50 px-2 py-0.5 text-[10px] font-bold text-amber-700">仅管理员可用</span>
          <button
            type="button"
            class="whitespace-nowrap rounded-lg bg-primary px-3 py-2 text-xs font-bold text-white hover:bg-primary/90 disabled:cursor-not-allowed disabled:opacity-50"
            :disabled="submitting"
            :title="submitting ? '正在发送，等这次请求返回…' : ''"
            @click="openWizard"
          >＋ 新建站内信群发</button>
        </div>
      </div>
      <p class="mt-2 rounded-lg bg-gray-50 px-3 py-2 text-[10.5px] leading-relaxed text-gray-500">
        发送后不会推送到钉钉 / 邮件等外部渠道，也不可撤回；站内信按平台策略保留 30 天。
        部门范围自动包含其全部下级部门，同一个人只会收到一条。
      </p>
      <p v-if="resultMessage" class="mt-2 text-[11px] font-bold text-emerald-600">{{ resultMessage }}</p>
      <p v-if="sendError && !wizardOpen" class="mt-2 text-[11px] text-red-500">{{ sendError }}</p>
    </div>

    <!-- 历史列表：默认视图 -->
    <div class="rounded-xl border border-gray-200/80 bg-white p-4 shadow-xs">
      <div class="flex flex-wrap items-center gap-2">
        <input
          v-model="searchKeyword"
          type="search"
          placeholder="搜索标题 / 发送人"
          class="min-w-0 flex-1 rounded-lg border border-gray-300 px-2.5 py-1.5 text-xs focus:border-primary focus:outline-none focus:ring-1 focus:ring-primary/30 sm:max-w-xs"
          @input="onSearchInput"
        />
        <select
          v-model="statusFilter"
          class="rounded-lg border border-gray-300 px-2 py-1.5 text-[11px] font-bold text-gray-600 focus:border-primary focus:outline-none"
        >
          <option v-for="option in statusFilterOptions" :key="option.value" :value="option.value">{{ option.label }}</option>
        </select>
        <button
          v-if="hasActiveFilter"
          type="button"
          class="rounded-lg border border-gray-200 px-2 py-1.5 text-[11px] font-bold text-gray-500 hover:bg-gray-50"
          @click="clearFilters"
        >清空筛选</button>
        <span class="ml-auto text-[11px] text-gray-400">共 {{ recordsTotal }} 次</span>
        <button
          type="button"
          class="rounded-lg border border-gray-200 px-2 py-1.5 text-[11px] font-bold text-gray-500 hover:bg-gray-50 disabled:opacity-50"
          :disabled="recordsLoading"
          @click="loadRecords(recordsPage)"
        >{{ recordsLoading ? "加载中…" : "刷新" }}</button>
      </div>

      <p v-if="recordsError" class="mt-2 text-[11px] text-red-500">{{ recordsError }}</p>
      <p v-else-if="recordsLoading && !records.length" class="mt-3 text-[11px] text-gray-400">加载中…</p>
      <p v-else-if="!records.length" class="mt-3 text-[11px] text-gray-400">
        {{ hasActiveFilter ? "没有匹配的记录。" : "还没有群发记录，点右上角「新建站内信群发」发第一条。" }}
      </p>
      <p v-else-if="!filteredRecords.length" class="mt-3 text-[11px] text-gray-400">
        没有匹配的记录，换个状态筛选或清空筛选再看看。
      </p>
      <div v-else class="mt-3 space-y-1.5">
        <div
          v-for="record in filteredRecords"
          :key="record.id"
          class="flex flex-wrap items-center gap-2 rounded-lg border border-gray-100 px-3 py-2"
        >
          <div class="min-w-0 flex-1">
            <p class="truncate text-[12px] font-bold text-gray-700">{{ record.title }}</p>
            <p class="mt-0.5 truncate text-[10.5px] text-gray-400">
              {{ formatTime(record.created_at) }} · {{ audienceLabel(record.audience) }} ·
              命中 {{ record.recipient_count }} · 已发 {{ sentCountOf(record) }}
              <template v-if="record.failed_count"> · 失败 {{ record.failed_count }}</template>
              <template v-if="record.skipped_count"> · 跳过 {{ record.skipped_count }}</template>
              · {{ record.sender_real_name || record.sender_user_name || "管理员" }}
            </p>
          </div>
          <span class="shrink-0 rounded-full border px-2 py-0.5 text-[10px] font-bold" :class="statusClass(record)">
            {{ statusLabel(record) }}
          </span>
          <button
            type="button"
            class="rounded-lg border border-gray-200 px-2 py-1 text-[11px] font-bold text-gray-500 hover:bg-gray-50"
            @click="openRecordDetail(record)"
          >查看</button>
          <button
            type="button"
            class="rounded-lg bg-gray-100 px-2 py-1 text-[11px] font-bold text-gray-600 hover:bg-gray-200 disabled:opacity-50"
            :disabled="resendLoadingId !== null || submitting"
            @click="resendRecord(record)"
          >{{ resendLoadingId === Number(record.id) ? "准备中…" : "回填重发" }}</button>
        </div>
      </div>

      <div v-if="recordsTotal > RECORDS_PAGE_SIZE" class="mt-3 flex items-center justify-end gap-2 text-[11px] text-gray-500">
        <button
          type="button"
          class="rounded-lg border border-gray-200 px-2 py-1 font-bold disabled:opacity-40"
          :disabled="recordsPage <= 1 || recordsLoading"
          @click="loadRecords(recordsPage - 1)"
        >上一页</button>
        <span>{{ recordsPage }} / {{ recordsPageCount }}</span>
        <button
          type="button"
          class="rounded-lg border border-gray-200 px-2 py-1 font-bold disabled:opacity-40"
          :disabled="recordsPage >= recordsPageCount || recordsLoading"
          @click="loadRecords(recordsPage + 1)"
        >下一页</button>
      </div>
    </div>

    <!-- 记录详情 -->
    <teleport to="body">
      <div
        v-if="recordDetail"
        class="fixed inset-0 z-[280] flex items-center justify-center bg-black/35 p-4 backdrop-blur-[1px]"
        role="dialog"
        aria-modal="true"
        aria-label="群发记录详情"
        @click.self="recordDetail = null"
      >
        <div class="max-h-[calc(var(--app-height,100dvh)-2rem)] w-full max-w-lg overflow-y-auto rounded-2xl bg-white p-5 shadow-2xl">
          <div class="flex items-start justify-between gap-3">
            <h3 class="min-w-0 text-sm font-bold text-gray-800">{{ recordDetail.title }}</h3>
            <button
              type="button"
              class="shrink-0 rounded-full p-1 text-gray-400 hover:bg-gray-100 hover:text-gray-600"
              aria-label="关闭"
              @click="recordDetail = null"
            >✕</button>
          </div>
          <p class="mt-1 text-[11px] text-gray-400">
            {{ formatTime(recordDetail.created_at) }} · {{ audienceLabel(recordDetail.audience) }} ·
            命中 {{ recordDetail.recipient_count }} ·
            {{ recordDetail.sender_real_name || recordDetail.sender_user_name || "管理员" }}
          </p>
          <div class="mt-3 overflow-hidden rounded-lg border border-gray-200">
            <p class="border-b border-gray-100 bg-gray-50/60 px-3 py-1.5 text-[10px] font-bold text-gray-400">当时发出去的内容（渲染后）</p>
            <div class="max-h-64 overflow-y-auto px-3 py-2">
              <div
                v-if="recordDetailHtml"
                class="prose prose-sm max-w-none text-xs leading-relaxed text-gray-700"
                v-html="recordDetailHtml"
              ></div>
              <p v-else class="text-[11px] text-gray-400">（正文为空）</p>
            </div>
            <details class="border-t border-gray-100">
              <summary class="cursor-pointer select-none px-3 py-1.5 text-[10px] font-bold text-gray-400 hover:text-gray-600">查看 Markdown 原文</summary>
              <pre class="max-h-40 overflow-y-auto whitespace-pre-wrap border-t border-gray-100 bg-gray-50 px-3 py-2 text-[11px] leading-relaxed text-gray-600">{{ recordDetail.content }}</pre>
            </details>
          </div>
          <div v-if="recordDetail.failed_samples?.length" class="mt-2 rounded-lg border border-red-100 bg-red-50 px-3 py-2">
            <p class="text-[10px] font-bold text-red-700">失败明细（最多展示 50 条）</p>
            <p
              v-for="(item, index) in recordDetail.failed_samples"
              :key="index"
              class="mt-0.5 break-all text-[10.5px] leading-relaxed text-red-700"
            >{{ item.email || item.user_name || "整体失败" }}：{{ item.reason }}</p>
          </div>
          <div class="mt-4 flex justify-end gap-2">
            <button
              type="button"
              class="rounded-lg border px-3 py-2 text-xs font-bold text-gray-600"
              @click="recordDetail = null"
            >关闭</button>
            <button
              type="button"
              class="rounded-lg bg-primary px-3 py-2 text-xs font-bold text-white disabled:cursor-not-allowed disabled:opacity-50"
              :disabled="submitting"
              @click="resendRecord(recordDetail); recordDetail = null"
            >回填重发</button>
          </div>
        </div>
      </div>
    </teleport>

    <!-- 新建群发向导 -->
    <teleport to="body">
      <div
        v-if="wizardOpen"
        class="fixed inset-0 z-[300] flex items-center justify-center bg-black/35 p-2 backdrop-blur-[1px] sm:p-4"
        role="dialog"
        aria-modal="true"
        aria-label="新建站内信群发"
        @click.self="closeWizard"
      >
        <div class="flex h-[calc(var(--app-height,100dvh)-1rem)] max-h-[52rem] w-full max-w-4xl flex-col overflow-hidden rounded-xl bg-white shadow-2xl sm:h-[calc(var(--app-height,100dvh)-3rem)] sm:rounded-2xl lg:max-w-5xl">
          <!-- 头部 -->
          <div class="flex items-start justify-between gap-3 border-b border-gray-100 px-4 py-3">
            <div class="min-w-0">
              <h3 class="text-sm font-bold text-gray-800">新建站内信群发</h3>
              <p class="mt-0.5 text-[11px] text-gray-500">
                第 {{ step }} 步 / 共 {{ WIZARD_STEPS.length }} 步 · {{ WIZARD_STEPS[step - 1] }}
              </p>
            </div>
            <button
              type="button"
              class="shrink-0 rounded-full p-1 text-gray-400 hover:bg-gray-100 hover:text-gray-600"
              aria-label="关闭"
              @click="closeWizard"
            >✕</button>
          </div>

          <div class="px-4 pt-3">
            <BroadcastWizardSteps
              :steps="WIZARD_STEPS"
              :current="step"
              :reachable="maxReachedStep"
              @select="goStep"
            />
          </div>

          <!-- 跨步骤错误横幅：409（人数漂移）与网络失败都可能发生在第 4 步，
               而人可能已经点回第 1/2 步。只写在某一屏里等于让原因凭空消失
               （底栏只会显示「先选范围 / 标题还没填」）。 -->
          <p
            v-if="sendError"
            class="mx-4 mt-2 rounded-lg border border-red-200 bg-red-50 px-3 py-2 text-[11px] leading-relaxed text-red-700"
          >{{ sendError }}</p>

          <!-- 步骤内容 -->
          <div class="min-h-0 flex-1 overflow-y-auto px-4 py-3">
            <!-- 第 1 步：收件人 -->
            <div v-if="step === 1" class="space-y-3">
              <p class="rounded-lg bg-gray-50 px-3 py-2 text-[10.5px] leading-relaxed text-gray-500">
                三种范围取并集后按账号去重，只命中启用账号；部门自动包含全部下级部门。
              </p>
              <div class="flex flex-wrap items-center gap-2">
                <span class="text-[11px] font-bold text-gray-600">{{ audienceSummary }}</span>
                <span v-if="!hasAudience" class="text-[10.5px] text-gray-400">至少选一种范围才能继续</span>
              </div>
              <div class="grid gap-3 lg:grid-cols-3">
                <!-- 指定用户 -->
                <div class="rounded-lg border border-gray-200 p-3">
                  <p class="mb-2 text-[11px] font-bold text-gray-600">指定用户</p>
                  <input
                    v-model="userKeyword"
                    type="search"
                    placeholder="搜索姓名或登录名"
                    class="w-full rounded-lg border border-gray-300 px-2.5 py-1.5 text-xs focus:border-primary focus:outline-none focus:ring-1 focus:ring-primary/30"
                    @input="onUserKeywordInput"
                  />
                  <div v-if="userSearching" class="mt-2 text-[10px] text-gray-400">搜索中…</div>
                  <div v-else-if="userKeyword.trim() && !userResults.length" class="mt-2 text-[10px] text-gray-400">
                    没有匹配的启用账号
                  </div>
                  <div v-else-if="userResults.length" class="mt-2 max-h-40 space-y-0.5 overflow-y-auto">
                    <label
                      v-for="user in userResults"
                      :key="user.id"
                      class="flex cursor-pointer items-center gap-1.5 rounded px-1 py-1 text-[11px] text-gray-700 hover:bg-gray-50"
                    >
                      <input
                        type="checkbox"
                        class="h-3.5 w-3.5 rounded border-gray-300"
                        :checked="userIds.includes(Number(user.id))"
                        @change="toggleUser(user)"
                      />
                      <span class="truncate">{{ userLabel(user) }}</span>
                    </label>
                  </div>
                  <div v-if="userIds.length" class="mt-2 flex flex-wrap gap-1 border-t border-gray-100 pt-2">
                    <button
                      v-for="id in userIds"
                      :key="id"
                      type="button"
                      class="inline-flex items-center gap-1 rounded-full bg-gray-100 px-2 py-0.5 text-[10px] font-bold text-gray-600 hover:bg-red-50 hover:text-red-600"
                      :title="`移除 ${selectedUsers[id] || id}`"
                      @click="removeSelectedUser(id)"
                    >
                      {{ selectedUsers[id] || `用户 ${id}` }}
                      <span aria-hidden="true">×</span>
                    </button>
                  </div>
                </div>

                <!-- 部门 -->
                <div class="rounded-lg border border-gray-200 p-3">
                  <p class="mb-2 text-[11px] font-bold text-gray-600">部门<span class="ml-1 font-normal text-gray-400">（含下级）</span></p>
                  <!-- menu-max-class 收窄下拉高度：向导的步骤内容区是 overflow-y-auto，
                       下拉超出下沿会被裁掉（列表最后几个部门只显示半行） -->
                  <DepartmentPicker v-model="deptIds" menu-max-class="max-h-[11rem]" />
                  <p class="mt-2 text-[10px] leading-relaxed text-gray-400">
                    已选 {{ deptIds.length }} 个部门，其下级部门成员会一并命中。
                  </p>
                </div>

                <!-- 角色 -->
                <div class="rounded-lg border border-gray-200 p-3">
                  <p class="mb-2 text-[11px] font-bold text-gray-600">角色</p>
                  <div v-if="rolesLoading" class="text-[10px] text-gray-400">加载中…</div>
                  <div v-else-if="!roles.length" class="text-[10px] text-gray-400">暂无业务角色</div>
                  <div v-else class="max-h-40 space-y-0.5 overflow-y-auto">
                    <label
                      v-for="role in roles"
                      :key="role.id"
                      class="flex cursor-pointer items-center gap-1.5 rounded px-1 py-1 text-[11px] text-gray-700 hover:bg-gray-50"
                    >
                      <input
                        v-model="roleIds"
                        type="checkbox"
                        :value="Number(role.id)"
                        class="h-3.5 w-3.5 rounded border-gray-300"
                      />
                      <span class="truncate">{{ role.name }}</span>
                    </label>
                  </div>
                </div>
              </div>
            </div>

            <!-- 第 2 步：内容 -->
            <div v-else-if="step === 2" class="space-y-3">
              <BroadcastTemplatePicker :has-draft="hasContentDraft" @pick="applyTemplate" />
              <div>
                <label class="mb-1 block text-[11px] font-bold text-gray-600">标题</label>
                <input
                  v-model="title"
                  maxlength="200"
                  placeholder="例如：平台将于今晚 22:00 进行维护"
                  class="w-full rounded-lg border border-gray-300 px-3 py-2 text-xs focus:border-primary focus:outline-none focus:ring-1 focus:ring-primary/30"
                />
              </div>
              <div>
                <!-- 正文区：编辑 / 预览二选一，各自占满同一块高度 -->
                <div class="mb-1 flex items-center gap-1" role="tablist" aria-label="正文与预览">
                  <button
                    type="button"
                    role="tab"
                    :aria-selected="contentTab === 'edit'"
                    class="rounded-t-lg border-b-2 px-2.5 py-1 text-[11px] font-bold transition-colors"
                    :class="contentTab === 'edit' ? 'border-primary text-primary' : 'border-transparent text-gray-400 hover:text-gray-600'"
                    @click="contentTab = 'edit'"
                  >编辑正文</button>
                  <button
                    type="button"
                    role="tab"
                    :aria-selected="contentTab === 'preview'"
                    class="rounded-t-lg border-b-2 px-2.5 py-1 text-[11px] font-bold transition-colors"
                    :class="contentTab === 'preview' ? 'border-primary text-primary' : 'border-transparent text-gray-400 hover:text-gray-600'"
                    @click="contentTab = 'preview'"
                  >用户点开铃铛看到的</button>
                  <span class="ml-auto text-[10px] text-gray-400">Markdown 会渲染成排版</span>
                </div>

                <div v-show="contentTab === 'edit'">
                  <textarea
                    v-model="content"
                    rows="14"
                    maxlength="10000"
                    placeholder="支持 Markdown：标题、列表、表格、加粗等"
                    class="w-full resize-y rounded-lg border border-gray-300 px-3 py-2 text-xs leading-relaxed focus:border-primary focus:outline-none focus:ring-1 focus:ring-primary/30"
                    role="tabpanel"
                  ></textarea>
                  <p class="mt-1 text-[10px] text-gray-400">{{ content.length }} / 10000 · 用户点开铃铛里的消息会看到渲染后的排版</p>
                </div>

                <div
                  v-show="contentTab === 'preview'"
                  class="min-h-[19rem] rounded-lg border border-gray-200 px-3 py-2.5"
                  role="tabpanel"
                >
                  <p class="border-b border-gray-100 pb-1.5 text-xs font-bold text-gray-800">
                    {{ title.trim() || '（未填写标题）' }}
                  </p>
                  <div
                    v-if="previewHtml"
                    class="prose prose-sm mt-2 max-w-none text-xs leading-relaxed text-gray-700"
                    v-html="previewHtml"
                  ></div>
                  <p v-else class="mt-2 text-[11px] text-gray-400">
                    填写正文后这里会显示渲染效果。
                    <button type="button" class="ml-1 font-bold text-primary hover:underline" @click="contentTab = 'edit'">去写正文</button>
                  </p>
                </div>
              </div>
              <div>
                <label class="mb-1 block text-[11px] font-bold text-gray-600">级别</label>
                <div class="grid grid-cols-2 gap-2 sm:flex sm:flex-wrap">
                  <label
                    v-for="option in levelOptions"
                    :key="option.value"
                    class="flex cursor-pointer items-center gap-1.5 rounded-lg border px-2.5 py-1.5 text-[11px] font-bold"
                    :class="level === option.value ? 'border-primary/40 bg-primary/5 text-primary' : 'border-gray-200 text-gray-600'"
                  >
                    <input v-model="level" type="radio" :value="option.value" class="h-3 w-3" />
                    {{ option.label }}
                    <span class="font-normal text-gray-400">{{ option.hint }}</span>
                  </label>
                </div>
              </div>
              <p class="rounded-lg bg-gray-50 px-3 py-2 text-[10.5px] leading-relaxed text-gray-500">
                改了标题 / 正文 / 级别，之前预览的命中人数就会作废：收件人范围和内容必须成对确认。
              </p>
            </div>

            <!-- 第 3 步：预览与试发 -->
            <div v-else-if="step === 3" class="space-y-3">
              <!-- 409 等发送失败会被退回本步重新预览：原因要在这里也看得见 -->
              <div class="rounded-xl border border-gray-200 p-3">
                <div class="flex flex-wrap items-center gap-2">
                  <button
                    type="button"
                    class="whitespace-nowrap rounded-lg bg-gray-100 px-3 py-2 text-xs font-bold text-gray-600 hover:bg-gray-200 disabled:cursor-not-allowed disabled:opacity-50"
                    :disabled="!canPreview"
                    @click="runPreview"
                  >{{ previewLoading ? "解析中…" : "预览命中人数" }}</button>
                  <span v-if="preview" class="text-[11px] font-bold" :class="preview.total ? 'text-emerald-600' : 'text-amber-600'">
                    命中 {{ preview.total }} 个启用账号{{ preview.total ? "" : "（无人可发）" }}
                  </span>
                  <span v-else class="text-[11px] text-gray-400">预览后才知道到底会发给多少人</span>
                </div>
                <p v-if="previewError" class="mt-2 text-[11px] text-red-500">{{ previewError }}</p>
                <!-- 回填重发：把「历史人数 vs 现在人数」摆出来，人员变了要看得见 -->
                <span
                  v-if="resendBaseline && preview"
                  class="mt-2 inline-block rounded-full px-2 py-0.5 text-[10px] font-bold"
                  :class="preview.total === resendBaseline.recipient_count ? 'bg-gray-100 text-gray-500' : 'bg-amber-50 text-amber-700'"
                >
                  历史命中 {{ resendBaseline.recipient_count }} 人
                  <template v-if="preview.total !== resendBaseline.recipient_count">
                    → 现在 {{ preview.total }} 人（人员有变动，请确认后再发）
                  </template>
                </span>
                <div v-if="preview?.sample?.length" class="mt-2 rounded-lg bg-gray-50 px-3 py-2">
                  <p class="text-[10px] font-bold text-gray-400">抽样名单（前 {{ preview.sample.length }} 人）</p>
                  <p class="mt-1 text-[11px] leading-relaxed text-gray-600">
                    <span v-for="(user, index) in preview.sample" :key="user.user_id">
                      {{ user.real_name || user.user_name }}<span v-if="index < preview.sample.length - 1">、</span>
                    </span>
                  </p>
                </div>
              </div>

              <!-- 试发：只发给自己 -->
              <div class="rounded-xl border border-gray-200 p-3">
                <div class="flex flex-wrap items-center justify-between gap-2">
                  <h4 class="text-xs font-bold text-gray-700">试发一条给自己</h4>
                  <span v-if="testResult" class="rounded-full bg-emerald-50 px-2 py-0.5 text-[10px] font-bold text-emerald-700">
                    已试发 · {{ testResult.at }} · {{ testResult.target }}
                  </span>
                </div>
                <p class="mt-1 text-[10.5px] leading-relaxed text-gray-500">
                  内容与正式发送完全一致，只发给操作者本人，不进群发历史、不计入命中人数。
                </p>
                <div class="mt-2 flex flex-wrap items-center gap-2">
                  <button
                    type="button"
                    class="whitespace-nowrap rounded-lg bg-gray-100 px-3 py-2 text-xs font-bold text-gray-600 hover:bg-gray-200 disabled:cursor-not-allowed disabled:opacity-50"
                    :disabled="!canTest"
                    @click="sendTest"
                  >
                    {{ testSending
                      ? "试发中…"
                      : testCooldown > 0
                        ? `冷却中 ${testCooldown}s`
                        : "试发到我的消息中心" }}
                  </button>
                  <span v-if="testBlocker" class="text-[10.5px] text-amber-600">{{ testBlocker }}</span>
                  <span v-else class="text-[10.5px] text-gray-400">60 秒内不可重复试发</span>
                </div>
                <p v-if="testError" class="mt-2 text-[11px] leading-relaxed text-red-500">{{ testError }}</p>
              </div>
            </div>

            <!-- 第 4 步：确认发送 -->
            <div v-else class="space-y-3">
              <div class="rounded-xl border border-gray-200 p-3">
                <h4 class="text-xs font-bold text-gray-700">确认发送站内信？</h4>
                <p class="mt-1 text-[11px] leading-relaxed text-gray-500">
                  将向 <b class="text-gray-800">{{ preview?.total ?? 0 }}</b> 个启用账号写入这条消息，发送后不可撤回。
                </p>
                <div class="mt-2 space-y-1 rounded-lg bg-gray-50 px-3 py-2 text-[11px] text-gray-600">
                  <p><span class="text-gray-400">范围：</span>{{ audienceSummary }}</p>
                  <p class="truncate"><span class="text-gray-400">标题：</span>{{ title.trim() }}</p>
                  <p><span class="text-gray-400">级别：</span>{{ levelOptions.find((item) => item.value === level)?.label || level }}</p>
                  <p><span class="text-gray-400">试发：</span>
                    <template v-if="testResult">已试发（{{ testResult.at }} · {{ testResult.target }}）</template>
                    <template v-else>未试发（不强制，但建议先看一眼收件效果）</template>
                  </p>
                </div>
                <!-- 最后一步是「再核对一遍」，所以给人看的是**用户点开铃铛看到的那条**。
                     原来这里直接贴 Markdown 原文（`**…**` / `##`），既不像成品，
                     也判断不了排版。原文收进 <details>，需要核对源码时再展开。 -->
                <div class="mt-2 overflow-hidden rounded-lg border border-gray-200">
                  <p class="border-b border-gray-100 bg-gray-50/60 px-3 py-1.5 text-[10px] font-bold text-gray-400">用户点开铃铛看到的（渲染后）</p>
                  <div class="max-h-56 overflow-y-auto px-3 py-2">
                    <p class="border-b border-gray-100 pb-1.5 text-xs font-bold text-gray-800">{{ title.trim() || '（未填写标题）' }}</p>
                    <div
                      v-if="previewHtml"
                      class="prose prose-sm mt-2 max-w-none text-xs leading-relaxed text-gray-700"
                      v-html="previewHtml"
                    ></div>
                    <p v-else class="mt-2 text-[11px] text-gray-400">（正文为空）</p>
                  </div>
                  <details class="border-t border-gray-100">
                    <summary class="cursor-pointer select-none px-3 py-1.5 text-[10px] font-bold text-gray-400 hover:text-gray-600">查看 Markdown 原文</summary>
                    <pre class="max-h-40 overflow-y-auto whitespace-pre-wrap border-t border-gray-100 bg-gray-50 px-3 py-2 text-[11px] leading-relaxed text-gray-600">{{ content.trim() }}</pre>
                  </details>
                </div>
              </div>
            </div>
          </div>

          <!-- 底栏：固定；左侧说明缺什么，右侧上一步 / 下一步（末步为确认发送） -->
          <div class="flex flex-wrap items-center gap-2 border-t border-gray-100 bg-white px-4 py-3">
            <p v-if="stepBlocker" class="min-w-0 flex-1 text-[11px] font-bold text-amber-600">{{ stepBlocker }}</p>
            <p v-else class="min-w-0 flex-1 text-[11px] text-gray-400">
              {{ step === WIZARD_STEPS.length ? "发送后不可撤回，请再核对一遍人数与正文" : "这一步已就绪，可以继续" }}
            </p>
            <div class="grid w-full grid-cols-2 gap-2 sm:flex sm:w-auto sm:items-center">
              <button
                type="button"
                class="whitespace-nowrap rounded-lg border border-gray-200 px-3 py-2 text-xs font-bold text-gray-600 disabled:opacity-40"
                :disabled="step <= 1 || submitting"
                @click="goPrev"
              >上一步</button>
              <button
                v-if="step < WIZARD_STEPS.length"
                type="button"
                class="whitespace-nowrap rounded-lg bg-primary px-3 py-2 text-xs font-bold text-white hover:bg-primary/90 disabled:cursor-not-allowed disabled:opacity-50"
                :disabled="Boolean(stepBlocker)"
                @click="goNext"
              >下一步</button>
              <button
                v-else
                type="button"
                class="whitespace-nowrap rounded-lg bg-primary px-3 py-2 text-xs font-bold text-white hover:bg-primary/90 disabled:cursor-not-allowed disabled:opacity-60"
                :disabled="!canSend"
                @click="doSend"
              >{{ submitting ? "发送中…" : "确认发送" }}</button>
            </div>
          </div>
        </div>
      </div>
    </teleport>
  </div>
</template>
