import { subagentResumeLabel } from "./subagentTrace";
import type { SubagentTraceMeta } from "./subagentTrace";

export type ProcessTimelineStatus = "pending" | "success" | "error" | "warning" | "interrupted";
export type ToolResolutionStatus = "disabled" | "missing" | "filtered";
export type ProcessTimelineTodoStatus = "pending" | "in_progress" | "completed";

export type FileToolMetadata = {
  operation: "read" | "write" | "edit" | "search";
  path: string;
  target_type: "file" | "directory";
  document_type?: "word" | "excel";
  action?: string;
  file_name?: string | null;
  file_extension?: string;
  range?: { start?: number; limit?: number };
  paragraph_range?: { start?: number; limit?: number };
  table_range?: { start?: number; limit?: number };
  sheet_name?: string;
  cell_range?: string;
  pattern?: string;
  glob?: string;
  changes?: Record<string, unknown>;
  size_bytes?: number;
  mime_type?: string;
};

export type InvoiceToolMetadata = {
  verify_mode_applied?: string | null;
  models_used?: string[];
  conflict_fields?: string[];
  ok?: boolean;
  error_code?: string | null;
  timing_ms?: number | null;
  secondary_triggered?: boolean;
};

export type ProcessTimelineTextItem = {
  kind: "text";
  id: string;
  textKind: "narration" | "reasoning";
  content: string;
  pending: boolean;
  interrupted?: boolean;
  started_at?: number | null;
  execution_time_ms?: number | null;
  children?: ProcessTimelineLogItem[];
  childrenExpanded?: boolean;
  /** 深度思考正文是否展开；未设置时：进行中展开，结束后折叠。 */
  contentExpanded?: boolean;
  /**
   * 精简密度下多轮思考被合并成一行时的汇总信息。
   * 有它即表示「这一项代表若干轮思考」，`content` 为空、正文不再逐轮渲染。
   */
  mergedReasoning?: import("./reasoningDensity").MergedReasoningSummary;
  /** Parallel expert streams key pending narration by agent name. */
  sourceId?: string;
  sourceLabel?: string;
};

export type ProcessTimelineLogItem = {
  kind: "log";
  id: string | number;
  parent_id?: string | number;
  title: string;
  details: string;
  status: ProcessTimelineStatus;
  error_reason?: string;
  category?: string;
  tool_name?: string;
  /**
   * 工具入参的展示文本（命令类工具即命令原文）。
   * 与 details（工具输出）分开承载：工具完成事件只覆盖 details，
   * 命令不能被输出冲掉，也不该占用输出的截断预算。
   */
  tool_args?: string;
  /** 本次工具调用实际使用的模型与温度（后端工具事件携带，用于排查配置）。 */
  model?: string;
  temperature?: number;
  /** AgentScope 归一化后的框架侧结果状态（success / error / timeout / denied / interrupted）。 */
  tool_result_state?: string;
  /**
   * 本次工具调用真实的超时秒数（三级解析后的生效值）。
   * 后端随「调用工具」事件下发；缺失时才回退 `run_config` 的版本级/全局级快照。
   */
  timeout_seconds?: number | null;
  file_metadata?: FileToolMetadata;
  invoice_metadata?: InvoiceToolMetadata;
  /**
   * 模型为本次工具调用写的意图摘要（AgentScope 内置 Bash 的 description），
   * 用于行标题旁回答「这条命令在干什么」。
   */
  tool_summary?: string;
  /**
   * 工具输出是否被**展示层**截断（后端 `tool_log_display_max_chars`），以及截断前真实字符数。
   * 只影响时间线展示：完整内容在审计轨迹里，前端据此给「查看完整输出」入口。
   */
  details_truncated?: boolean;
  details_full_chars?: number;
  /**
   * 主动提问（ask_user_question）卡片的持久化快照。
   * 卡片实时渲染依赖消息对象上的 `userQuestion`，该字段不落库；历史回放时
   * 只能从 process_timeline 的这个字段重建，缺失则只剩一行「需要用户回答」。
   */
  user_question?: PersistedUserQuestion | null;
  resolution_status?: ToolResolutionStatus;
  /** 本条工具调用因「本会话总是允许」而免于弹框，时间线上做轻标记。 */
  auto_approved?: boolean;
  /**
   * 子代理思考（后端 `category="reasoning"` 的日志）。
   *
   * 它走日志通道而不是文本项，是因为思考既不能进委派结果、也不能进父会话正文；
   * 标出来是为了让渲染层用 Markdown + 「子代理思考」标签，而不是当工具输出丢进 `<pre>`。
   */
  reasoning?: boolean;
  execution_time_ms?: number | null;
  started_at?: number | null;
  /**
   * 后端事件序号（Redis journal 分配的会话维度单调递增值）。
   *
   * 时间线位置本来由「首次到达」决定，并发工具 / 断线补发 / 多路事件交错时会偏离
   * 真实发生顺序。首帧带上它就按它排序（见 `orderTimelineBySeq`）；缺失（本地创建的
   * 文本项、老快照）则保持原序。
   */
  seq?: number;
  subagent?: SubagentTraceMeta;
  /**
   * 远端 MCP 工具上报的进度快照（瞬态，不落库）。
   * `total` 缺失时前端按「不确定态」渲染呼吸条，不能假装是 0%。
   */
  progress?: number | null;
  total?: number | null;
  /** 远端给的进度文案，例如「检索数据集 3/10」。 */
  progressMessage?: string | null;
  isExpanded?: boolean;
  /**
   * 用户手动点开/收起过这条。
   *
   * 只由渲染层的点击入口置位，用来保护「用户正在看的内容」不被自动折叠抽走——
   * 没有这个标记，就分不清「默认收起」和「用户特意展开」。
   */
  userToggled?: boolean;
  children?: ProcessTimelineLogItem[];
  childrenExpanded?: boolean;
};

/** 提问卡落库形态：只含稳定内容，回答状态由历史消息另行回填。 */
export type PersistedUserQuestion = {
  question_id: string;
  question: string;
  /** 与实时卡片的 `UserQuestionOption` 同形：disabled / action 也要回放。 */
  options: Array<{ id: string; label: string; description?: string; disabled?: boolean; action?: string }>;
  is_multi_select?: boolean;
  allow_custom_input?: boolean;
  context?: string;
  purpose?: string;
  tool_call_id?: string;
  /** 委派子代理提问时的来源标识；父代理自己提问时不落这两个键。 */
  source_agent_name?: string;
  /** 来源的展示名，卡片据此渲染「来自：xxx」徽标。 */
  source_agent_display_name?: string;
};

export type ProcessTimelineTodo = {
  content: string;
  status: ProcessTimelineTodoStatus;
};

export type ProcessTimelineTodoItem = {
  kind: "todo";
  /**
   * 后端事件序号。
   *
   * 清单项实际不参与事件序排序，但这里必须声明：`SeqOrderableNode` 的字段全是可选，
   * 一个字段都不沾的 todo 会触发 TS 的弱类型检测（「no properties in common」），
   * 连带让 `orderTimelineBySeq(ProcessTimelineItem[])` 的整条调用链失败。
   */
  seq?: number;
  id: string;
  title: string;
  todos: ProcessTimelineTodo[];
  counts: Record<ProcessTimelineTodoStatus, number>;
  /** 本轮清单已终结（成功/失败/取消），不会再更新：不再渲染「进行中」。 */
  settled?: boolean;
  /** 终结原因，用于文案区分「已完成 / 已中断 / 已失败」。 */
  settledStatus?: string;
};

export type ProcessTimelineItem = ProcessTimelineTextItem | ProcessTimelineLogItem | ProcessTimelineTodoItem;

/**
 * 树遍历用的子节点读取。
 *
 * `children` 只声明在 text / log 两个变体上（todo 项当前不挂子节点），
 * 直接写 `item.children` 在 union 上不合法。把「哪些变体有子节点」收在这里，
 * 递归遍历的代码就不必每处窄化。
 */
export function timelineItemChildren(item: ProcessTimelineItem): ProcessTimelineItem[] {
  return item.kind === "todo" ? [] : item.children ?? [];
}

export const PREPARATION_TIMELINE_PARENT_ID = "preparation:auth_context_capability";

/** 「沙箱工作区准备」日志的固定 id（占位/就绪/失败共用，前端按 id 覆盖更新）。 */
export const WORKSPACE_PREWARM_LOG_ID = "workspace:sandbox";

/** 沙箱预热各阶段的安抚文案，按耗时增长切换，让用户感知任务仍在推进而非卡死。 */
const PREWARM_STAGE_LABELS: Array<{ afterMs: number; label: string }> = [
  { afterMs: 0, label: "首次创建沙箱，正在申请隔离资源配置…" },
  { afterMs: 4000, label: "正在初始化沙箱工作区（拉取镜像与启动运行环境）…" },
  { afterMs: 10000, label: "创建工作区耗时较长，请稍候（最长约 60 秒）…" },
];

export function defaultChildrenExpandedForLog(id: string | number | undefined): boolean {
  // 「鉴权及上下文与能力准备」父节点**默认展开**：准备阶段的子项
  // （知识库和专家清单加载、工作区准备）正是用户此刻唯一能看到的进展，
  // 折叠起来等于把进度藏了。清爽由 `shouldCollapsePreparationChildren`
  // 负责——它在「已有回答且无 pending」时把这个父节点收起，
  // 因此已完成的历史消息仍然只占一行。
  //
  // 这里保留 id 入参是为了让调用方语义不变（曾经按 id 特判过折叠）。
  void id;
  return true;
}

/**
 * 准备父级的子项此刻是否应该收起。
 *
 * **默认就是收起的，只有出问题才展开。** 准备项一节就有好几行，摊着会吃掉大半个
 * 思考卡片；它是全自动流程，用户不需要盯着每一步，标题行已经带状态标签
 * （进行中 / 完成 / 失败）与「N 项准备」计数，够看出进展。
 *
 * 早先的规则是「进行中展开、跑完收起」，结果流式里同一个节点先摊开再收起来，
 * 视觉上就是闪一下——收起判定必须在**一开始**就成立，不能等状态收敛才翻转。
 *
 * **每次渲染重算，而不是在判定成立那一刻把 `childrenExpanded` 改成 false。**
 * 时间线对象在流式过程中会被 `mergeTimelineLogs` 反复合并、历史恢复时整棵重建，
 * 一次性写进去的标志会被新对象冲掉——用户看到的就是「跑完了准备项还摊着」。
 * 判定改成派生值后，无论对象重建多少次，结果都跟着当前状态走。
 *
 * 两种例外保持展开：
 * 1. 出了错 / 被中断——用户得看得见是哪一步出的问题，收起等于藏故障；
 * 2. 用户手动点开过（`userToggled`），否则正看着的人会被当场抽走。
 */
/**
 * 整张思考卡片的展开决策。
 *
 * 两条规则，顺序不能换：
 * 1. **生成完就折叠**——有正文且没有待办步骤时一律收成标题行。「思考过程」开关
 *    不参与这条判断，它只管生成过程中要不要摊开看进度。
 * 2. **生成中听设置**——开关有值就按开关（开=展开看推理链、关=只留标题行），
 *    没设置则默认展开看进度。
 *
 * 返回 `null` 表示「不要改」：用户手动点过标题栏，之后只认用户操作。
 */
export function resolveTimelineExpanded(input: {
  hasAnswer?: boolean;
  hasPending?: boolean;
  expandThoughts?: boolean;
  userToggled?: boolean;
}): boolean | null {
  if (input.userToggled) return null;
  if (input.hasAnswer && !input.hasPending) return false;
  if (input.expandThoughts !== undefined) return Boolean(input.expandThoughts);
  return true;
}

export function shouldCollapsePreparationChildren(input: {
  isPreparation: boolean;
  userToggled?: boolean;
  status?: string;
}): boolean {
  if (!input.isPreparation) return false;
  if (input.userToggled) return false;
  if (input.status === "error" || input.status === "interrupted") return false;
  return true;
}

/** 判定某条时间线项是否仍处于等待中的「沙箱工作区准备」行。 */
export function isWorkspacePrewarmPending(
  item: { id?: string | number; status?: string } | undefined,
): boolean {
  if (!item || item.status !== "pending") return false;
  const id = String(item.id || "");
  return id === WORKSPACE_PREWARM_LOG_ID || id.startsWith("workspace:sandbox:");
}

/** 依据已等待毫秒返回"推进中的"阶段安抚文案。 */
export function workspacePrewarmStageLabel(elapsedMs: number): string {
  let label = PREWARM_STAGE_LABELS[0]?.label || "首次创建沙箱，正在申请隔离资源配置…";
  for (const stage of PREWARM_STAGE_LABELS) {
    if (elapsedMs >= stage.afterMs) label = stage.label;
  }
  return label;
}

/** 已等待秒数（向下取整，负值按 0 处理），用于「已等待 Ns」展示。 */
export function workspacePrewarmElapsedSeconds(elapsedMs: number): number {
  return Math.max(0, Math.floor(elapsedMs / 1000));
}

export interface PendingHintStage {
  afterMs: number;
  label: string;
}

export interface PendingHint {
  /** 要显示的文字；空串表示只显示指示器、不显示任何文案（非沙箱项前 30 秒即如此）。 */
  label: string;
  elapsedSeconds: number;
  /** 该行是否应显示「已等待 Ns ·」前缀；正在走右侧实时秒表的行不重复显示，没有文案时也不显示。 */
  showElapsed: boolean;
  /**
   * 该行用哪种指示器。
   *
   * 沙箱保留既有的横向进度条（亮蓝横条是「正在创建工作区」的专属签名），
   * 其余类别用石板灰转圈——形状与颜色都与沙箱拉开，避免被读成同一件事。
   */
  indicator: "bar" | "spinner";
}

/**
 * 非沙箱挂起项开始「补一句话」的阈值（毫秒）。
 *
 * 早期版本按类别给了 3s / 10s / 20s 三档递进文案，但短档说的都是「正在做什么」，
 * 而挂起行的标题已经写了这件事（「调用工具 · Bash」「模型调用 · DeepSeek」），
 * 再补一句同义话只是噪音。因此非沙箱项在阈值内**只转圈、不写字**。
 */
export const PENDING_HINT_LABEL_AFTER_MS = 30000;

/**
 * 非沙箱挂起项唯一的一档文案。
 *
 * 只陈述「还没结束」这个事实，不替用户猜原因（内容长？网络慢？）——猜错了
 * 用户会以为「快好了」，反而更焦躁。
 */
const PENDING_HINT_LATE_LABEL = "仍在处理中…";

/** 沙箱之外的挂起项共用同一档，不再按 category 分表。 */
const PENDING_HINT_LATE_STAGES: PendingHintStage[] = [
  { afterMs: PENDING_HINT_LABEL_AFTER_MS, label: PENDING_HINT_LATE_LABEL },
];

/**
 * 返回某条挂起项此刻应显示的安抚提示；返回 null 表示这行连转圈都不该有。
 *
 * 调用方每 500ms 随既有心跳重算，因此这里必须是纯函数、不持有状态。
 * 返回值里的 `label` 可能是空串——那表示「只有指示器、没有文字」，
 * 这是非沙箱项在前 30 秒的正常形态，不是异常。
 * 沙箱保持 0 秒立即显示（其文案本就是「首次创建」那一刻的叙述）。
 */
export function resolvePendingHint(
  item: ProcessTimelineLogItem | undefined,
  now: number,
  isLiveTimer: boolean,
): PendingHint | null {
  if (!item || item.status !== "pending") return null;
  const startedAt = item.started_at;
  if (typeof startedAt !== "number" || !Number.isFinite(startedAt)) return null;

  const isSandbox = isWorkspacePrewarmPending(item);
  const category = String(item.category || "default");
  // permission / external 机器没在跑，agent 行标题已自解释；
  // 详见 PENDING_HINT_SILENT_CATEGORIES 的说明
  if (!isSandbox && PENDING_HINT_SILENT_CATEGORIES.has(category)) return null;

  const stages = isSandbox ? PREWARM_STAGE_LABELS : PENDING_HINT_LATE_STAGES;
  const elapsedMs = Math.max(0, now - startedAt);
  let label = "";
  for (const stage of stages) {
    if (elapsedMs >= stage.afterMs) label = stage.label;
  }

  return {
    label,
    elapsedSeconds: Math.max(0, Math.floor(elapsedMs / 1000)),
    // 没有文案时「已等待 Ns ·」无处置，前缀只与文案同生同灭
    showElapsed: Boolean(label) && !isLiveTimer,
    indicator: isSandbox ? "bar" : "spinner",
  };
}

/** 将底层事件名转换为思考卡片中的用户语言，原始详情仍保留在展开内容中。 */
export function formatTimelineTitle(title: unknown): string {
  const value = String(title || "处理步骤");
  if (value === "Agent 回复开始") return "主专家开始处理";
  if (value === "Agent 回复结束") return "主专家处理完成";
  if (value.startsWith("工具预检：")) return "工具可用性检查";
  if (value === "智能体配置变更：历史会话状态已重置") return "会话状态已更新";
  if (value.startsWith("模型调用: ")) return `模型调用 · ${value.slice("模型调用: ".length)}`;
  if (value.startsWith("工具完成: ")) {
    // 耗时统一由右侧承载（execution_time_ms / 实时秒表）。老会话的标题里
    // 已存有后端写死的 `(NNNNms)`，渲染时剥掉，免得同一行并排两个对不上的数字。
    const toolName = value
      .slice("工具完成: ".length)
      .replace(/\s*\(\d+(?:\.\d+)?ms\)\s*$/, "");
    return `工具完成 · ${toolName}`;
  }
  if (value.startsWith("调用子代理: ")) return `委派智能体 · ${value.slice("调用子代理: ".length)}`;
  if (value.startsWith("调用子代理：")) return `委派智能体 · ${value.slice("调用子代理：".length)}`;
  if (value.startsWith("调用工具: ")) {
    const toolName = value.slice("调用工具: ".length).trim();
    if (toolName === "sub_agent_call") return "委派智能体";
    if (toolName === "sub_agent_batch_call") return "并行委派智能体";
    return `调用工具 · ${toolName}`;
  }
  return value;
}

/**
 * 把模型为工具调用写的意图摘要追加到行标题后（如 `工具完成 · Bash · 前端契约全量回归`）。
 *
 * 摘要缺失或全空白时原样返回，避免行尾多出一个孤零零的「·」。
 */
export function appendToolSummary(baseTitle: string, summary?: string): string {
  const text = String(summary ?? "").trim();
  if (!text) return baseTitle;
  return `${baseTitle} · ${text}`;
}

/**
 * 挂起工具行的耗时补上分母：`33.0s` → `33.0s / 180s`。
 *
 * 分母是「本轮工具调用的实际超时」（版本级优先、否则全局），由 `run_config`
 * 下发；缺失或非法时不补分母，宁可只显示已耗时，也不编一个上限出来。
 */
export function appendToolTimeoutSuffix(base: string, timeoutSeconds?: number): string {
  if (!base) return base;
  const seconds = Number(timeoutSeconds);
  return Number.isFinite(seconds) && seconds > 0 ? `${base} / ${Math.round(seconds)}s` : base;
}

/** 已耗时是否已逼近上限（≥90%）：用来决定数字是否染成警示色。 */
export function isToolTimeoutNearLimit(
  elapsedMs: number | null | undefined,
  timeoutSeconds?: number,
): boolean {
  const elapsed = Number(elapsedMs);
  const timeout = Number(timeoutSeconds);
  if (!Number.isFinite(elapsed) || !Number.isFinite(timeout) || timeout <= 0) return false;
  return elapsed >= timeout * 1000 * 0.9;
}

export function timelineHasPending(items: ProcessTimelineItem[] | undefined): boolean {
  return (items || []).some((item) => {
    if (item.kind === "log") {
      if (item.status === "pending") return true;
      return (item.children || []).some((child) => child.status === "pending");
    }
    if (item.kind === "todo") {
      // 已终结的清单不代表「还在跑」：否则思考卡会一直转、历史展开逻辑被卡住。
      if (item.settled) return false;
      return item.todos.some((todo) => todo.status === "pending" || todo.status === "in_progress");
    }
    if (item.pending) return true;
    return (item.children || []).some((child) => {
      if (child.status === "pending") return true;
      return (child.children || []).some((grandChild) => grandChild.status === "pending");
    });
  });
}

/**
 * Return the compact step summary shown in the collapsed timeline header.
 * Prefer the newest pending tool/narration so the header reflects what is
 * happening now instead of only showing the total step count.
 */
export function resolveTimelineCurrentStep(
  items: ProcessTimelineItem[] | undefined,
  active: boolean,
): string {
  if (!active) return "";

  for (const item of [...(items || [])].reverse()) {
    if (item.kind === "log") {
      const pendingSub = [...(item.children || [])].reverse().find((child) => child.status === "pending");
      if (pendingSub) return `${formatTimelineTitle(pendingSub.title)} · 进行中`;
      if (item.status === "pending") return `${formatTimelineTitle(item.title)} · 进行中`;
    }
    if (item.kind === "todo") {
      // 已终结的清单不再代表「当前在做什么」。
      if (item.settled) continue;
      const current = item.todos.find((todo) => todo.status === "in_progress")
        || item.todos.find((todo) => todo.status === "pending");
      if (current) return `${current.content} · 进行中`;
    }
    // 精简档把多轮思考合并成一行，`content` 为空——只看 content 会让标题栏在
    // 生成思考的阶段退回上一句旁白，看不出机器正在想事情。
    if (item.kind === "text" && item.pending && item.mergedReasoning) {
      const previews = item.mergedReasoning.previews;
      const last = previews.length ? previews[previews.length - 1] : "";
      return last ? `深度思考 · ${last}` : "深度思考 · 进行中";
    }
    if (item.kind === "text" && item.pending && item.content.trim()) {
      const pendingChild = [...(item.children || [])].reverse().find((child) => child.status === "pending");
      if (pendingChild) {
        const pendingSub = [...(pendingChild.children || [])].reverse().find((sub) => sub.status === "pending");
        if (pendingSub) return `${formatTimelineTitle(pendingSub.title)} · 进行中`;
        return `${formatTimelineTitle(pendingChild.title)} · 进行中`;
      }
      return item.content.trim();
    }
    if (item.kind === "text") {
      const pendingChild = [...(item.children || [])].reverse().find((child) => child.status === "pending");
      if (pendingChild) {
        const pendingSub = [...(pendingChild.children || [])].reverse().find((sub) => sub.status === "pending");
        if (pendingSub) return `${formatTimelineTitle(pendingSub.title)} · 进行中`;
        return `${formatTimelineTitle(pendingChild.title)} · 进行中`;
      }
    }
  }
  return "";
}

export type ProcessTimelineTarget = {
  processTimeline?: ProcessTimelineItem[];
};

function normalizeTodoItems(rawTodos: unknown): ProcessTimelineTodo[] | undefined {
  if (!Array.isArray(rawTodos)) return undefined;
  const seen = new Set<string>();
  const todos: ProcessTimelineTodo[] = [];
  for (const rawTodo of rawTodos) {
    if (!rawTodo || typeof rawTodo !== "object") return undefined;
    const content = String((rawTodo as { content?: unknown }).content || "").trim();
    const status = (rawTodo as { status?: unknown }).status;
    if (!content || (status !== "pending" && status !== "in_progress" && status !== "completed")) {
      return undefined;
    }
    if (seen.has(content)) return undefined;
    seen.add(content);
    todos.push({ content, status });
  }
  return todos;
}

function todoCounts(todos: ProcessTimelineTodo[]): Record<ProcessTimelineTodoStatus, number> {
  return {
    pending: todos.filter((todo) => todo.status === "pending").length,
    in_progress: todos.filter((todo) => todo.status === "in_progress").length,
    completed: todos.filter((todo) => todo.status === "completed").length,
  };
}

/** Replace the current main-agent checklist while keeping it as a timeline sibling. */
export function upsertTimelineTodo(
  target: ProcessTimelineTarget,
  data: { todos: unknown; title?: unknown; settled?: unknown; settledStatus?: unknown },
): void {
  const todos = normalizeTodoItems(data.todos);
  if (!todos) return;
  if (!target.processTimeline) target.processTimeline = [];
  const items = target.processTimeline;
  const indexes = items
    .map((item, index) => item.kind === "todo" ? index : -1)
    .filter((index) => index >= 0);
  if (!todos.length) {
    for (const index of indexes.reverse()) items.splice(index, 1);
    return;
  }

  const todo: ProcessTimelineTodoItem = {
    kind: "todo",
    id: "todo_current",
    title: String(data.title || "任务清单"),
    todos,
    counts: todoCounts(todos),
  };
  // 终态标记只在后端明确下发时写入；重建对象天然清掉执行中残留的旧标记。
  if (data.settled === true) {
    todo.settled = true;
    todo.settledStatus = String(data.settledStatus || "");
  }
  if (indexes.length) {
    const firstIndex = indexes[0];
    if (firstIndex === undefined) return;
    items[firstIndex] = todo;
    for (const index of indexes.slice(1).reverse()) items.splice(index, 1);
  } else {
    items.push(todo);
  }
  target.processTimeline = [...items];
}

/** 输入框上方任务清单横幅的候选消息（视图层裁剪后的最小结构）。 */
export type TodoBannerSource = {
  role?: string;
  processTimeline?: ProcessTimelineItem[];
  pendingPermission?: { status?: string } | null;
  pendingExternalExecution?: { status?: string } | null;
  businessConfirmation?: { status?: string } | null;
  userQuestion?: { status?: string } | null;
};

const AGENT_TIMELINE_ROLES = new Set(["agent", "assistant"]);

function lastAgentTimelineSource(
  messages: TodoBannerSource[] | undefined,
): TodoBannerSource | undefined {
  const list = messages || [];
  for (let index = list.length - 1; index >= 0; index -= 1) {
    const candidate = list[index];
    if (!candidate) continue;
    if (AGENT_TIMELINE_ROLES.has(String(candidate.role || ""))) return candidate;
  }
  return undefined;
}

function latestTodoItem(
  timeline: ProcessTimelineItem[] | undefined,
): ProcessTimelineTodoItem | undefined {
  return [...(timeline || [])]
    .reverse()
    .find((item): item is ProcessTimelineTodoItem => item.kind === "todo");
}

/** 还在等用户操作的卡片。缺 status 的旧数据按 pending 处理，避免老会话的提示丢失。 */
function isPendingAwaitingCard(card?: { status?: string } | null): boolean {
  if (!card) return false;
  return !card.status || card.status === "pending";
}

/** 等待用户操作（确认/外部执行/业务确认/提问）的卡片：机器没在跑，但清单要留着。 */
function hasAwaitingUserCard(source: TodoBannerSource): boolean {
  return (
    isPendingAwaitingCard(source.pendingPermission)
    || isPendingAwaitingCard(source.pendingExternalExecution)
    || isPendingAwaitingCard(source.businessConfirmation)
    || isPendingAwaitingCard(source.userQuestion)
  );
}

/**
 * 决定是否在输入框上方展示任务清单卡片。
 *
 * 只认「最后一条助手消息」（或本轮在途草稿）。三种情况展示：
 * 1. 本轮仍在跑；
 * 2. 正在等用户操作（确认/外部执行/业务确认/提问）；
 * 3. **清单已终结**——留在原位由卡片显示「已完成 / 已中断」等终态徽标，
 *    并默认折叠成单行；用户点关闭才收掉（关闭按清单指纹持久化，下一轮新清单
 *    会重新出现）。
 *
 * 第 3 条是刻意的：终结后直接消失，清单就只剩执行明细里那份夹在一堆步骤
 * 中间；没有 settled 标记的老快照仍按「本轮是否在跑」判断，避免把几天前的
 * 旧清单当成进行中顶在输入框上方。
 */
export function resolveBannerTodoTimeline(
  messages: TodoBannerSource[] | undefined,
  options: { runActive?: boolean; draft?: TodoBannerSource | null } = {},
): ProcessTimelineItem[] | undefined {
  const source = options.draft ?? lastAgentTimelineSource(messages);
  if (!source) return undefined;
  const todo = latestTodoItem(source.processTimeline);
  if (!todo) return undefined;
  // 已终结的清单常驻，但不再宣称进行中：终态徽标 + 默认折叠由卡片负责。
  if (todo.settled) return source.processTimeline;
  if (options.runActive) return source.processTimeline;
  if (hasAwaitingUserCard(source)) return source.processTimeline;
  return undefined;
}

/**
 * 执行过程时间线要渲染的项。
 *
 * **任务清单一律不进执行明细**，只保留过程记录：
 *
 * - 清单是任务级概览，明细是过程记录，两个层级不该混。它唯一的正式位置是输入框
 *   上方那张横幅（进行中 / 等待用户 / 终态回顾，见 `resolveBannerTodoTimeline`）。
 * - 以前靠 `hideTodo` 开关做到「横幅显示时明细让位」，但横幅只服务**最后一条**回答：
 *   历史轮次的清单就常驻在链路第一条、还带着「N 项未完成」，看着像整轮没收尾；
 *   提问轮更糟——它不会被结算成终态（本轮还可能被回执接着跑），按 `settled` 判断
 *   等于没生效，往回翻永远能看到那张卡。用户两次实测反馈都指向这里。
 * - 代价：历史轮次的清单在界面上**完全不可见**——横幅只服务最后一轮，明细也不渲染。
 *   过程信息不缺（`工具完成 · todo_write` 那条记录仍在明细里），清单快照仍在库里。
 *
 * 顺带失去的作用：以前这里还会对残留的多条 todo（同一 id 的旧快照）去重，
 * 现在一条都不渲染，去重自然不需要了。
 */
/**
 * 同层按事件序号稳定排序（`seq` 由后端 Redis journal 分配，见 `ProcessTimelineLogItem.seq`）。
 *
 * - 有 seq 的按 seq 升序；没有 seq 的项（本地创建的旁白/推理文本、老快照）继承
 *   「前一个已知 seq」跟着它走，不会被甩到别处；
 * - seq 相同时按原始下标兜底，不依赖运行时 sort 的稳定性；
 * - 整层都没有 seq、或本来就有序时**返回原数组引用**：渲染层按引用比较，
 *   没有变化就不该触发重渲染；children 有变化时只复制受影响的那一项。
 */
/**
 * 可参与事件序排序的树节点：只要求 `seq` 与 `children`。
 *
 * 原先把约束写成 `children?: T[]`，`ProcessTimelineItem` 这种 union 推断不出 T，
 * 约束校验随之失败（报「参数字段不兼容」）。用递归接口描述结构后，
 * text / log 的 `children?: ProcessTimelineLogItem[]` 都能结构化匹配。
 */
export interface SeqOrderableNode {
  seq?: number;
  children?: SeqOrderableNode[];
}

export function orderTimelineBySeq<T extends SeqOrderableNode>(
  items: T[] | undefined,
): T[] {
  const list = items || [];
  if (list.length < 2 && !list.some((item) => (item?.children?.length ?? 0) > 1)) return list;

  let working: T[] = list;
  for (let index = 0; index < list.length; index += 1) {
    const item = list[index];
    const children = item?.children;
    if (!children || children.length < 2) continue;
    const orderedChildren = orderTimelineBySeq(children);
    if (orderedChildren === children) continue;
    if (working === list) working = [...list];
    working[index] = { ...item, children: orderedChildren };
  }

  const ordered = orderTimelineLevelBySeq(working);
  if (ordered) return ordered;
  return working;
}

/** 单层排序；无需变动返回 `undefined`（调用方据此保留原引用）。 */
function orderTimelineLevelBySeq<T extends { seq?: number }>(items: T[]): T[] | undefined {
  let lastSeq: number | undefined;
  let sawSeq = false;
  const keyed = items.map((item, index) => {
    let key: number;
    if (typeof item.seq === "number") {
      key = item.seq;
      lastSeq = item.seq;
      sawSeq = true;
    } else {
      key = lastSeq ?? Number.NEGATIVE_INFINITY;
    }
    return { item, key, index };
  });
  if (!sawSeq) return undefined;
  let outOfOrder = false;
  for (let index = 1; index < keyed.length; index += 1) {
    if ((keyed[index]?.key ?? 0) < (keyed[index - 1]?.key ?? 0)) {
      outOfOrder = true;
      break;
    }
  }
  if (!outOfOrder) return undefined;
  keyed.sort((left, right) => left.key - right.key || left.index - right.index);
  return keyed.map((entry) => entry.item);
}

/**
 * 递归读取当前时间线中已记录的最大后端事件序号（无则返回 0）。
 *
 * 用于权限确认 / 外部执行恢复流启动时记录挂起前的序号上限：正常情况下后端恢复流
 * 会保留 `:seq` 继续单调递增，但若等待确认期间 Redis 过期或重启导致序号从 1 起算，
 * 前端可用此上限把恢复流的新序号平移到挂起前之后，避免 `orderTimelineBySeq` 把新卡片
 * 插队到审批前步骤前面。
 *
 * 注意：若用户在审批确认前刷新过页面，历史快照本身不持久化 `seq`，此处会返回 `0`、
 * `createResumeSeqNormalizer(0)` 退化为透传；但此时旧节点在 `orderTimelineLevelBySeq`
 * 中均使用 `-Infinity` 作为排序键，新节点（`seq >= 1`）仍稳定排在旧节点之后，不会乱序。
 */
export function maxTimelineSeq(items: ProcessTimelineItem[] | undefined): number {
  let max = 0;
  const visited = new WeakSet<object>();
  const walk = (list: ProcessTimelineItem[] | undefined) => {
    for (const item of list || []) {
      if (!item || visited.has(item)) continue;
      visited.add(item);
      if ("seq" in item && typeof item.seq === "number" && Number.isFinite(item.seq) && item.seq > max) {
        max = item.seq;
      }
      const children = timelineItemChildren(item);
      if (children.length) walk(children);
    }
  };
  walk(items);
  return max;
}

/**
 * 为单次恢复流构造 `_seq` 防回退归一化器。
 *
 * - 后端正常保留 `:seq`（收到 `_seq > baseSeq`）时零偏移透传，保持恢复流内并发乱序可被
 *   `orderTimelineBySeq` 正常纠偏；
 * - 若因 Redis TTL 过期 / 重启导致后端序号回退到 `<= baseSeq`，则锁定平移偏移量，把本段
 *   恢复流事件整体平移到 `baseSeq` 之后，既保留恢复流内部相对顺序，也防止新步骤插队到
 *   审批前旧步骤前面。
 */
export function createResumeSeqNormalizer(
  baseSeq: number,
): <T extends Record<string, any>>(data: T) => T {
  const floor = Number.isFinite(baseSeq) && baseSeq > 0 ? baseSeq : 0;
  if (floor <= 0) {
    return <T extends Record<string, any>>(data: T): T => data;
  }
  let rebaseOffset: number | null = null;
  let maxSeenSeq = floor;

  return <T extends Record<string, any>>(data: T): T => {
    if (!data || typeof data !== "object") return data;
    const rawSeq = data._seq;
    if (typeof rawSeq !== "number" || !Number.isFinite(rawSeq)) return data;

    if (rebaseOffset === null) {
      rebaseOffset = rawSeq <= floor ? floor : 0;
    } else if (rebaseOffset === 0 && rawSeq <= floor) {
      rebaseOffset = Math.max(floor, maxSeenSeq);
    }

    const effectiveSeq = rebaseOffset > 0 ? rawSeq + rebaseOffset : rawSeq;
    if (effectiveSeq > maxSeenSeq) maxSeenSeq = effectiveSeq;
    if (rebaseOffset === 0) return data;
    return { ...data, _seq: effectiveSeq };
  };
}

export function selectTimelineRenderableItems(
  items: ProcessTimelineItem[],
): ProcessTimelineItem[] {
  return (items || []).filter((item) => item.kind !== "todo");
}

/**
 * 深度优先收集满足条件的 log 条目（含子代理嵌套在 children 里的那些）。
 */
function collectLogsByPredicate(
  items: ProcessTimelineItem[] | undefined,
  match: (log: ProcessTimelineLogItem) => boolean,
): ProcessTimelineLogItem[] {
  const found: ProcessTimelineLogItem[] = [];
  //  防环：这是深度优先递归，且每次 props 变化都会跑（模型 / 工具两套汇总各一次）。
  // 委派场景的树是「旁白 → 子代理容器 → 步骤 → 子步骤」，容器会按 subagent 元数据
  // 合并、按 parent_id 重挂；一旦某节点被挂到自己下面（或两节点互指），没有 visited
  // 就是**主线程无限递归** → Chrome「页面无响应」，刷新后重新 hydrate 继续卡。
  const visited = new WeakSet<object>();
  const walk = (list: ProcessTimelineItem[] | undefined) => {
    for (const item of list || []) {
      if (!item || visited.has(item)) continue;
      visited.add(item);
      if (item.kind === "log") {
        if (match(item)) found.push(item);
        if (item.children?.length) walk(item.children);
      } else if (item.kind === "text") {
        walk(item.children);
      }
    }
  };
  walk(items);
  return found;
}

/** 工具执行条目（`category=tool`）：用于把「工具耗时」从总耗时里单独拎出来。 */
export function isToolCallLog(item: ProcessTimelineItem): item is ProcessTimelineLogItem {
  return item.kind === "log" && item.category === "tool";
}

/** 深度优先收集工具执行条目。 */
export function collectToolCallLogs(items: ProcessTimelineItem[] | undefined): ProcessTimelineLogItem[] {
  return collectLogsByPredicate(items, isToolCallLog);
}

/**
 * 工具执行汇总：次数与已完成工具的合计耗时。
 *
 * 单看「N 次模型调用 · 合计 5.4s」与顶部「耗时 36.2s」并排，用户会以为统计漏了
 * 三十秒；把工具耗时也算出来，才能说明「36.2s = 模型 5.4s + 工具 30.4s + 收尾」。
 */
export function summarizeToolCalls(items: ProcessTimelineItem[] | undefined): {
  count: number;
  totalMs: number;
  pending: boolean;
} {
  const logs = collectToolCallLogs(items);
  return {
    count: logs.length,
    totalMs: logs.reduce((sum, log) => sum + (Number(log.execution_time_ms) || 0), 0),
    pending: logs.some((log) => log.status === "pending"),
  };
}

let textSequence = 0;

function nextTextId(kind: ProcessTimelineTextItem["textKind"]): string {
  textSequence += 1;
  return `${kind}_${Date.now()}_${textSequence}`;
}

function lastTextItem(
  target: ProcessTimelineTarget,
  textKind: ProcessTimelineTextItem["textKind"],
): ProcessTimelineTextItem | undefined {
  const items = target.processTimeline || [];
  const item = items[items.length - 1];
  return item?.kind === "text" && item.textKind === textKind ? item : undefined;
}

function lastPendingTextItem(
  target: ProcessTimelineTarget,
  textKind: ProcessTimelineTextItem["textKind"],
  sourceId?: string,
): ProcessTimelineTextItem | undefined {
  for (const item of [...(target.processTimeline || [])].reverse()) {
    if (item.kind !== "text" || item.textKind !== textKind || !item.pending) continue;
    if (sourceId) {
      if (item.sourceId === sourceId) return item;
      continue;
    }
    return item;
  }
  return undefined;
}

function hasVisibleText(text: string): boolean {
  return Boolean(String(text || "").replace(/[\s\u200b\u200c\u200d\ufeff]/g, ""));
}

/** Keep process narration readable without changing answer or tool details. */
export function normalizeProcessNarrationText(text: string, trimBoundary = false): string {
  let normalized = String(text || "")
    .replace(/\r\n?/g, "\n")
    .replace(/\n[ \t]*\n(?:[ \t]*\n)+/g, "\n\n");
  if (trimBoundary) {
    normalized = normalized
      .replace(/^[ \t]*\n+/, "")
      .replace(/\n+[ \t]*$/, "");
  }
  return normalized;
}

export function appendProcessNarrationText(existing: string, piece: string): string {
  const prev = existing || "";
  const next = piece || "";
  // 增量拼接的快路径：绝大多数流式 delta 不含换行，而两处正则收拾的都是换行/空行。
  // 原先每次都把**整段已累积文本**重新跑一遍多行正则——委派场景里主助手要等子代理，
  // 近 30 秒内持续吐旁白（实测单轮 214 条），于是 214 次全量正则 = O(n²)，
  // 且每次赋值都触发整条时间线重渲染。直连时没有这段等待期旁白，所以碰不到。
  // 只有 delta 自身带换行时才需要走全量规范化。
  // 首条 delta 仍要规范化：它可能自带 \r\n 或多空行，跳过会让时间线残留 CR/空行，
  // 与「首条也走全量 normalize」的旧行为不一致（此时只有一次全量正则，成本可忽略）。
  if (!prev) return normalizeProcessNarrationText(next).replace(/^[ \t]*\n+/, "");
  if (!next.includes("\n") && !next.includes("\r")) return prev + next;
  return normalizeProcessNarrationText(prev + next);
}

/**
 * 「Agent 回复开始 / 结束」是阶段标记，不是一次工具执行。
 *
 * 它们同样带 `category="agent"`，原先被 `isToolLog` 判成工具行，于是在「本轮还没
 * 有已提交旁白」时和工具一起被吸附进上一轮的旁白 children——用户看到的
 * 「主专家开始处理」就落在了上一轮末尾（见 attachableNarrationParent 的说明）。
 */
const AGENT_LIFECYCLE_TITLE = /^(?:\[.*?\]\s*)?[✨\s]*(?:Agent 回复开始|Agent 回复结束)\s*$/;

function isToolLog(data: { title?: string; category?: string; id?: string | number }): boolean {
  const category = String(data.category || "").toLowerCase();
  if (category === "permission" || category === "external") return false;
  if (AGENT_LIFECYCLE_TITLE.test(String(data.title || "").trim())) return false;
  if (category === "tool" || category === "sql" || category === "agent" || category === "tool_resolution") return true;
  if (category) return false;
  const title = String(data.title || "").toLowerCase();
  if (
    title.includes("权限")
    || title.includes("permission")
    || title.includes("确认")
    || title.includes("外部执行")
  ) {
    return false;
  }
  // 思考日志不是工具执行：新数据靠 category="reasoning" 在更上面就返回了，
  // 这里挡住没有 category 的老快照——否则会被前缀判成工具行。
  if (isSubagentReasoningLog(data)) return false;
  const idStr = String(data.id || "").toLowerCase();
  if (idStr.startsWith("subagent_")) return true;
  return title.includes("工具") || title.includes("tool") || title.includes("子代理");
}

function findTimelineLog(
  items: ProcessTimelineItem[],
  id: string | number,
  visited: WeakSet<object> = new WeakSet(),
): ProcessTimelineLogItem | undefined {
  for (const item of items) {
    // 防环：查找同样是递归，环会让它在两条事件之间无限打转。
    if (!item || visited.has(item)) continue;
    visited.add(item);
    if (item.kind === "log") {
      if (item.id === id) return item;
      if (item.children?.length) {
        const found = findTimelineLogInLogs(item.children, id, visited);
        if (found) return found;
      }
    } else if (item.kind === "text") {
      for (const child of item.children || []) {
        if (child.id === id) return child;
        if (child.children?.length) {
          const found = findTimelineLogInLogs(child.children, id, visited);
          if (found) return found;
        }
      }
    }
  }
  return undefined;
}

function findTimelineLogInLogs(
  logs: ProcessTimelineLogItem[],
  id: string | number,
  visited: WeakSet<object> = new WeakSet(),
): ProcessTimelineLogItem | undefined {
  for (const log of logs) {
    if (!log || visited.has(log)) continue;
    visited.add(log);
    if (log.id === id) return log;
    if (log.children?.length) {
      const found = findTimelineLogInLogs(log.children, id, visited);
      if (found) return found;
    }
  }
  return undefined;
}

function findSubagentContainerLog(
  items: ProcessTimelineItem[],
  subagent: SubagentTraceMeta,
): ProcessTimelineLogItem | undefined {
  const targetRunId = subagent.run_id;
  const targetChildTraceId = subagent.child_trace_id;

  /** 精确命中：按 id / run_id / child_trace_id 认人，并行委派下每个子代理只归自己的容器。 */
  const exactMatch = (log: ProcessTimelineLogItem): boolean => {
    if (targetRunId && log.id === `subagent_${targetRunId}`) return true;
    if (targetRunId && log.subagent?.run_id === targetRunId) return true;
    if (targetChildTraceId && log.subagent?.child_trace_id === targetChildTraceId) return true;
    return false;
  };

  /** 兜底：只认标题/工具名，用在容器还没建立（或历史数据缺元数据）的时候。 */
  const looseMatch = (log: ProcessTimelineLogItem): boolean =>
    (log.title.includes("sub_agent_call") ||
      log.title.includes("委派智能体") ||
      log.title.includes("调用子代理") ||
      log.tool_name === "sub_agent_call" ||
      log.tool_name === "sub_agent_batch_call") &&
    (!log.subagent || !targetRunId || log.subagent.run_id === targetRunId);

  const scan = (predicate: (log: ProcessTimelineLogItem) => boolean) => {
    for (const item of items) {
      if (item.kind === "log") {
        if (predicate(item)) return item;
      } else if (item.kind === "text") {
        for (const child of item.children || []) {
          if (predicate(child)) return child;
        }
      }
    }
    return undefined;
  };

  // 先全树找精确容器，找不到才退兜底。
  // 顺序不能反：`sub_agent_batch_call` 开始时 runner 会先发一条没有 subagent 元数据的
  // 「调用工具」日志，而兜底条件把它当成容器；并行派发时它排在所有子代理容器之前，
  // 一旦先命中，几个子代理的内部步骤会全被塞进这条工具日志，各自的容器全空。
  return scan(exactMatch) ?? scan(looseMatch);
}

export function appendTimelineNarrationDelta(
  target: ProcessTimelineTarget,
  piece: string,
  sourceId?: string,
): void {
  const text = String(piece || "");
  if (!text) return;
  if (!target.processTimeline) target.processTimeline = [];
  finishPendingReasoningItems(target);
  // Parallel agent streams can insert a log between two deltas belonging to
  // the same narration. Keep appending to the matching pending narration
  // instead of creating a second fragment that will be finalized independently.
  const current = lastPendingTextItem(target, "narration", sourceId);
  if (current) {
    current.content = appendProcessNarrationText(current.content, text);
    return;
  }
  if (!hasVisibleText(text)) return;
  target.processTimeline.push({
    kind: "text",
    id: nextTextId("narration"),
    textKind: "narration",
    content: appendProcessNarrationText("", text),
    pending: true,
    started_at: Date.now(),
    children: [],
    childrenExpanded: true,
    sourceId,
    sourceLabel: sourceId,
  });
}

export function commitTimelineNarration(
  target: ProcessTimelineTarget,
  piece = "",
  sourceId?: string,
): void {
  if (!target.processTimeline) target.processTimeline = [];
  const current = lastPendingTextItem(target, "narration", sourceId);
  const text = String(piece || "");
  if (current) {
    if (text) current.content = normalizeProcessNarrationText(text, true);
    current.pending = false;
    current.children ||= [];
    current.childrenExpanded ??= true;
    return;
  }
  if (text) {
    target.processTimeline.push({
      kind: "text",
      id: nextTextId("narration"),
      textKind: "narration",
      content: text,
      pending: false,
      children: [],
      childrenExpanded: true,
      sourceId,
      sourceLabel: sourceId,
    });
  }
}

export function promoteTimelineNarration(
  target: ProcessTimelineTarget,
  piece = "",
  sourceId?: string,
): void {
  const items = target.processTimeline || [];
  const current = lastPendingTextItem(target, "narration", sourceId);
  if (!current?.pending) return;
  const text = String(piece || "");
  if (!text) {
    const index = items.indexOf(current);
    if (index >= 0) items.splice(index, 1);
    return;
  }
  // 时间线内容经过 normalize（去首尾空白、\r\n→\n、折叠空行），promote 文本是
  // 后端原文；直接比较会在正文以换行开头或含 \r\n 时匹配失败，留下整段正文的
  // pending 条目，与正文气泡重复展示。两端归一化后再比较。
  const currentNormalized = normalizeProcessNarrationText(current.content, true);
  const pieceNormalized = normalizeProcessNarrationText(text, true);
  if (currentNormalized === pieceNormalized || currentNormalized.endsWith(pieceNormalized)) {
    const index = items.indexOf(current);
    if (index >= 0) items.splice(index, 1);
  }
}

/** Remove a narration candidate when the stream has begun emitting final text. */
export function discardPendingTimelineNarration(target: ProcessTimelineTarget): void {
  const items = target.processTimeline || [];
  for (let index = items.length - 1; index >= 0; index -= 1) {
    const item = items[index];
    if (item?.kind === "text" && item.textKind === "narration" && item.pending) {
      items.splice(index, 1);
    }
  }
}

export function appendTimelineReasoningDelta(target: ProcessTimelineTarget, piece: string): void {
  const text = String(piece || "");
  if (!text) return;
  if (!target.processTimeline) target.processTimeline = [];
  const current = lastTextItem(target, "reasoning");
  if (current?.pending) {
    current.content += text;
    return;
  }
  target.processTimeline.push({
    kind: "text",
    id: nextTextId("reasoning"),
    textKind: "reasoning",
    content: text,
    pending: true,
    started_at: Date.now(),
  });
}

export function finishTimelineReasoning(target: ProcessTimelineTarget): void {
  finishPendingReasoningItems(target);
}

function finishPendingReasoningItems(target: ProcessTimelineTarget): void {
  const now = Date.now();
  for (const item of target.processTimeline || []) {
    if (item.kind !== "text" || item.textKind !== "reasoning" || !item.pending) continue;
    if (!item.execution_time_ms && item.started_at) {
      item.execution_time_ms = Math.max(1, now - item.started_at);
    }
    item.pending = false;
  }
}

export function isReasoningContentExpanded(
  item: ProcessTimelineTextItem,
  options: { density?: import("./reasoningDensity").ReasoningDensity } = {},
): boolean {
  if (item.textKind !== "reasoning") return true;
  // 用户手动点过就以手动为准，密度设置只在「没点过」时给默认值。
  if (item.contentExpanded === true) return true;
  if (item.contentExpanded === false) return false;
  if (options.density === "detailed") return true;
  // compact 与 off 都不展开正文：compact 靠一行汇总代替逐轮正文，
  // off 干脆把整张链路收成标题行（点开后也一样不展开，逐条手动点）。
  if (options.density === "compact" || options.density === "off") return false;
  return item.pending;
}

/**
 * 把同一批并行委派的子代理容器按 `batch_index` 排好。
 *
 * 为什么要排：并行派发时，各子代理的容器是按**事件到达顺序**插进时间线的，
 * 而事件到达本身有抖动——界面上就会出现「并行 3/3」排在「并行 1/3」前面的怪状，
 * 恰好把「并行」读成了「编号错乱」。标签只说明第几个，位置得跟标签一致。
 *
 * 只重排**相邻且同 batch_id** 的一段：不跨条目搬运，避免把旁白或工具行夹进来；
 * 没有 batch 元数据的容器一律不动（老数据没有这个字段）。
 */
export function sortParallelBatchItems(
  items: ProcessTimelineItem[],
): ProcessTimelineItem[] {
  const sorted = sortBatchRun(items);
  return sorted.map((item) => {
    if (item.kind !== "text" || !item.children?.length) return item;
    const children = sortBatchRun(item.children);
    return children === item.children ? item : { ...item, children };
  });
}

function batchMetaOf(item: { kind: string; subagent?: SubagentTraceMeta }):
  | { batchId: string; index: number }
  | undefined {
  if (item.kind !== "log") return undefined;
  const meta = item.subagent;
  if (!meta?.batch_id) return undefined;
  const index = Number(meta.batch_index ?? 0);
  return { batchId: meta.batch_id, index: Number.isFinite(index) ? index : 0 };
}

function sortBatchRun<T extends ProcessTimelineItem | ProcessTimelineLogItem>(
  items: T[],
): T[] {
  let changed = false;
  const result = items.slice();
  let cursor = 0;
  while (cursor < result.length) {
    const current = result[cursor];
    if (!current) break;
    const head = batchMetaOf(current);
    if (!head) {
      cursor += 1;
      continue;
    }
    let end = cursor + 1;
    while (end < result.length) {
      const candidate = result[end];
      if (!candidate || batchMetaOf(candidate)?.batchId !== head.batchId) break;
      end += 1;
    }
    if (end - cursor > 1) {
      // Array.prototype.sort 是稳定排序：序号相同或缺失时保持原有先后。
      const run = result.slice(cursor, end).sort((left, right) => {
        const a = batchMetaOf(left)?.index ?? 0;
        const b = batchMetaOf(right)?.index ?? 0;
        return a - b;
      });
      for (let offset = 0; offset < run.length; offset += 1) {
        const source = run[offset];
        if (!source) continue;
        if (result[cursor + offset] !== source) changed = true;
        result[cursor + offset] = source;
      }
    }
    cursor = end;
  }
  return changed ? result : items;
}

/** 等待用户操作的挂起类别：机器没在跑，不该展示实时秒表。 */
export const NON_LIVE_TIMER_CATEGORIES: ReadonlySet<string> = new Set([
  "permission",
  "external",
  // 向用户追问（user_question）同样是在等人：机器没在跑，秒表一直涨会让用户
  // 以为还在执行；收尾时也不该被标成 success——它停的是「等回答」，不是「已完成」。
  "user_question",
  // 业务数据确认卡（request_user_confirmation）同理：这一轮已经停在等用户点
  // 确定/取消上，不是还在跑，秒表与呼吸灯都不该继续。
  "business_confirmation",
]);

/**
 * 不显示安抚文案的挂起类别。
 *
 * - permission / external：等待用户操作、等待外部执行，机器并没有在跑，
 *   显示「正在…」是误导（与不展示实时秒表同源）；
 * - agent：主专家/智能体阶段行本身就叫「主专家开始处理」，再补一句「正在处理…」
 *   是同义重复。它仍保留实时秒表，故不并入 NON_LIVE_TIMER_CATEGORIES。
 */
const PENDING_HINT_SILENT_CATEGORIES: ReadonlySet<string> = new Set([
  ...NON_LIVE_TIMER_CATEGORIES,
  "agent",
]);

function isEligibleLiveTimerLog(item: ProcessTimelineLogItem): boolean {
  if (item.status !== "pending") return false;
  if (item.category && NON_LIVE_TIMER_CATEGORIES.has(item.category)) return false;
  return typeof item.started_at === "number" && Number.isFinite(item.started_at);
}

/**
 * 返回当前应当在时间线上走实时秒表的那条 log id（深度优先、按视觉顺序取最后一条挂起项）。
 *
 * 只有最后一条挂起项走秒表：历史遗留的 pending 若也计时，会出现多个秒表同时跑。
 * 最后一条挂起项是「等待用户确认/外部执行」时返回 null —— 那时机器并没有在执行。
 */
export function resolveLiveTimerLogId(
  items: ProcessTimelineItem[] | undefined,
): string | null {
  // 用递归返回值而不是在闭包里共享 lastPending：TS 不跟踪闭包内的赋值，
  // 会一直把它当成 `null`，后面就报 `Property 'id' does not exist on type 'never'`。
  // 顺带把 `children` 的读取收进 timelineItemChildren（todo 项没有该字段）。
  const findLastPending = (
    list: ProcessTimelineItem[] | undefined,
  ): ProcessTimelineLogItem | null => {
    let found: ProcessTimelineLogItem | null = null;
    for (const item of list || []) {
      if (!item) continue;
      if (item.kind === "log" && item.status === "pending") found = item;
      // 子树的挂起项更深，按视觉顺序它才是「最后一条」
      const deeper = findLastPending(timelineItemChildren(item));
      if (deeper) found = deeper;
    }
    return found;
  };

  const lastPending = findLastPending(items);
  if (!lastPending) return null;
  if (!isEligibleLiveTimerLog(lastPending)) return null;
  return String(lastPending.id);
}

/**
 * 把时间线里仍挂起的步骤落定，返回落定条数。
 *
 * 一轮结束时必须调用（包括切走页面再回来后的恢复收敛）：秒表和安抚文案都由
 * 「最后一条 pending 项」驱动，没人落定就会一直显示「生成耗时较长，仍在继续…」，
 * 用户会以为后台还在干活。
 *
 * - log 项：pending → success；但等用户操作 / 等外部执行（NON_LIVE_TIMER_CATEGORIES）
 *   保持 pending —— 机器并没有在跑，标成成功是误导。
 * - text 项（旁白/推理）：pending → false，否则旁白会一直停在「思考中」。
 * - todo 项：不动。待办是任务级语义，不受单轮结束影响。
 *
 * 直接就地修改传入的 items（与 upsertTimelineLog 等既有函数同一约定）。
 */
export function settlePendingTimelineSteps(
  items: ProcessTimelineItem[] | undefined,
  settleStatus: Extract<ProcessTimelineStatus, "success" | "interrupted" | "error"> = "success",
): number {
  let settled = 0;

  const walk = (list: ProcessTimelineItem[] | undefined) => {
    for (const item of list || []) {
      if (!item) continue;
      if (item.kind === "log") {
        const waitingOnHuman =
          Boolean(item.category) && NON_LIVE_TIMER_CATEGORIES.has(item.category as string);
        if (item.status === "pending" && !waitingOnHuman) {
          item.status = settleStatus;
          settled += 1;
        }
      } else if (item.kind === "text") {
        if (item.pending) {
          item.pending = false;
          settled += 1;
        }
      }
      // todo 项没有 children；这里只递归真正带子节点的类别。
      walk((item as { children?: ProcessTimelineItem[] }).children);
    }
  };

  walk(items);
  return settled;
}

/**
 * 计算某条 log 此刻应展示的实时耗时（毫秒）。
 *
 * 返回 null 表示这条不该走秒表（已完成 / 不是当前 live 项 / 没有基准），
 * 由调用方回退到冻结的 execution_time_ms。时钟回拨时下限兜到 1ms，
 * 避免出现负数或 0ms。
 */
export function resolveLiveTimerDurationMs(
  item: ProcessTimelineLogItem,
  liveTimerLogId: string | null,
  now: number,
): number | null {
  if (!liveTimerLogId) return null;
  if (item.status !== "pending") return null;
  if (String(item.id) !== liveTimerLogId) return null;
  const startedAt = item.started_at;
  if (typeof startedAt !== "number" || !Number.isFinite(startedAt)) return null;
  return Math.max(1, now - startedAt);
}

/**
 * 写入一条工具进度快照（只更新、绝不新建）。
 *
 * 进度帧是瞬态装饰：工具卡还没出现（例如事件乱序）时应丢弃，否则会凭空多出
 * 一张没有标题、没有结果的卡片。返回是否命中已有条目，方便调用方决定是否
 * 回退到 `msg.logs`。
 */
export function applyTimelineLogProgress(
  target: ProcessTimelineTarget,
  id: string | number,
  progress: number | null,
  total: number | null,
  message: string | null,
): boolean {
  const item = findTimelineLog(target.processTimeline || [], id);
  if (!item) return false;
  item.progress = progress;
  item.total = total;
  item.progressMessage = message;
  return true;
}

/**
 * 子代理思考日志的判定（`subagent_reasoning:{run_id}:{seq}`，后端见
 * `agent_delegate_tool.flush_subagent_reasoning`）。
 *
 * **必须比「认委派容器」先判**。它的 id 前缀和委派容器的 `subagent_*` 撞在一起，
 * 三处按前缀认容器的地方（`upsertTimelineLog` 的生命周期合并、`reorganizeSubagentItems`
 * 的 `isContainer`、Vue 层的 `isSubagentLog`）都会把它当成容器，后果是它被合并进
 * 已有委派卡并把卡片改写：`status` 被思考的 success 覆盖（委派还在跑，卡上已经变绿）、
 * `details` 被最多 4000 字的思考全文覆盖、标题被改成「委派智能体 · [某某] 子代理思考」。
 *
 * 它本来该是个**子步骤**：带 `subagent` 元数据、标题以 `[` 开头，归进
 * `activeContainer.children`，前端默认折叠。
 */
export function isSubagentReasoningLog(log: {
  id?: unknown;
  reasoning?: boolean;
  category?: string;
} | null | undefined): boolean {
  if (!log) return false;
  if (log.reasoning === true) return true;
  if (log.category === "reasoning") return true;
  return String(log.id ?? "").startsWith("subagent_reasoning:");
}

/**
 * 「这一条像不像委派容器」，给 `sub_agent_call` 工具事件找已有容器用。
 *
 * 与 `reorganizeSubagentItems` 的 `isContainer` 同口径但更窄：只认 id 前缀和两种
 * 标题，不认 `tool_name`（这个函数本身就在判断"要不要找一个容器来合并"，
 * 把自己也当成候选会形成自指）。
 */
function isDelegationContainerLike(log: ProcessTimelineLogItem): boolean {
  if (isSubagentReasoningLog(log)) return false;
  return (
    String(log.id).startsWith("subagent_") ||
    log.title.includes("调用子代理") ||
    log.title.includes("委派智能体")
  );
}

export function upsertTimelineLog(
  target: ProcessTimelineTarget,
  data: {
    id: string | number;
    parent_id?: string | number;
    title?: string;
    details?: string;
    status?: ProcessTimelineStatus;
    error_reason?: string;
    category?: string;
    tool_name?: string;
    tool_args?: string;
    tool_summary?: string;
    model?: string;
    temperature?: number;
    tool_result_state?: string;
    timeout_seconds?: number | null;
    file_metadata?: FileToolMetadata;
    invoice_metadata?: InvoiceToolMetadata;
    resolution_status?: ToolResolutionStatus;
    execution_time_ms?: number | null;
    started_at?: number | null;
    /** 后端事件序号（见 `ProcessTimelineLogItem.seq`）。 */
    _seq?: number;
    subagent?: SubagentTraceMeta;
    /** 子代理思考：决定渲染成 Markdown 正文而不是工具输出。 */
    reasoning?: boolean;
    progress?: number | null;
    total?: number | null;
    progressMessage?: string | null;
    /** 工具输出是否被展示层截断、以及截断前的真实字符数（后端 log 事件携带）。 */
    details_truncated?: boolean;
    details_full_chars?: number;
  },
): void {
  // 过滤内部纯技术心跳（例如开始生成回复），避免占用步骤与视觉干扰
  if (data.title && /(?:\[.*?\]\s*)?[✨\s]*开始生成回复\s*$/.test(data.title)) {
    return;
  }

  if (!target.processTimeline) target.processTimeline = [];
  const existing = findTimelineLog(target.processTimeline, data.id);
  if (existing) {
    /** 这一条是不是刚好在本轮从「执行中」收敛成终态。 */
    const wasPending = existing.status === "pending";
    if (data.parent_id !== undefined) existing.parent_id = data.parent_id;
    if (data.title !== undefined) existing.title = data.title;
    if (data.details !== undefined) existing.details = data.details;
    if (data.status !== undefined) existing.status = data.status;
    if (data.error_reason !== undefined) existing.error_reason = data.error_reason;
    if (data.category !== undefined) existing.category = data.category;
    if (data.tool_name !== undefined) existing.tool_name = data.tool_name;
    if (data.tool_args !== undefined) existing.tool_args = data.tool_args;
    if (data.tool_summary !== undefined) existing.tool_summary = data.tool_summary;
    if (data.model !== undefined) existing.model = data.model;
    if (data.temperature !== undefined) existing.temperature = data.temperature;
    if (data.tool_result_state !== undefined) existing.tool_result_state = data.tool_result_state;
    if (data.timeout_seconds !== undefined) existing.timeout_seconds = data.timeout_seconds;
    if (data.file_metadata !== undefined) existing.file_metadata = data.file_metadata;
    if (data.invoice_metadata !== undefined) existing.invoice_metadata = data.invoice_metadata;
    if (data.resolution_status !== undefined) existing.resolution_status = data.resolution_status;
    if (data.execution_time_ms !== undefined) existing.execution_time_ms = data.execution_time_ms;
    if (data.started_at !== undefined) existing.started_at = data.started_at;
    // 工具卡必然是「先 pending 再有完成事件」，永远走这个 existing 分支；
    // 只在新建立时写这两个字段，等于实时流里它们一直是 undefined。
    if (data.details_truncated !== undefined) existing.details_truncated = data.details_truncated;
    if (data.details_full_chars !== undefined) existing.details_full_chars = data.details_full_chars;
    // 位置由首帧决定：已有序号不覆盖，只在缺失时补（首帧可能走在分配序号之前）。
    if (existing.seq === undefined && typeof data._seq === "number") existing.seq = data._seq;
    if (data.subagent !== undefined) existing.subagent = data.subagent;
    if (data.reasoning !== undefined) existing.reasoning = data.reasoning;
    // 进度是执行期装饰：条目一结束就必须清掉，否则会被 process_timeline 快照
    // 一起落库，历史记录里留一堆过期的 progress 字段。
    if (data.status !== undefined && data.status !== "pending") {
      existing.progress = undefined;
      existing.total = undefined;
      existing.progressMessage = undefined;
    }
    if (data.progress !== undefined) existing.progress = data.progress;
    if (data.total !== undefined) existing.total = data.total;
    if (data.progressMessage !== undefined) existing.progressMessage = data.progressMessage;
    // 执行完自动收起详情：一轮多工具跑下来，每张卡都把入参与输出摊着会占满整屏。
    // 只在「本轮从 pending 收敛」时收一次，已收起的重复事件不再打扰；用户手动点开
    // 过的（userToggled）保持原状，否则正看着结果的人会被当场抽走内容。
    if (
      wasPending
      && data.status !== undefined
      && data.status !== "pending"
      && !existing.userToggled
    ) {
      existing.isExpanded = false;
    }
    return;
  }

  // Deduplicate / merge sub_agent_call tool and subagent lifecycle container into a single container
  // 思考日志排除在外：它也带 subagent 元数据，但它是挂在容器里的子步骤，
  // 不是容器本身（见 isSubagentReasoningLog 的注释）。
  const isIncomingSubagentLifecycle =
    !isSubagentReasoningLog(data) &&
    (String(data.id).startsWith("subagent_") ||
      (Boolean(data.subagent) && (data.category === "agent" || Boolean(data.title && data.title.includes("调用子代理")))));

  const isIncomingSubagentTool =
    data.tool_name === "sub_agent_call" ||
    data.tool_name === "sub_agent_batch_call" ||
    Boolean(data.title && (data.title.includes("sub_agent_call") || data.title.includes("委派智能体")));

  if (isIncomingSubagentLifecycle) {
    const targetRunId = data.subagent?.run_id;
    // 有 run_id 时必须**只**按 run_id 认容器：否则同一轮里的第二次委派会命中
    // 「任一派发卡」这条兜底，被并进第一个容器——第二个 run 没有独立容器，还会把
    // 第一个容器的元数据和标题一起覆盖成「续聊 #N」，让首次委派也被标成续聊。
    const matchesDelegationCard = (c: ProcessTimelineLogItem) => {
      if (targetRunId) {
        if (c.subagent?.run_id === targetRunId) return true;
        // 派发卡（sub_agent_call / batch 的工具事件）本身可能不带 subagent 字段。
        // 只认 run_id 的话这类卡永远认领不到：第一次委派留下一张永远 pending 的卡，
        // 生命周期事件又新建一张，用户看到两张委派卡。这里允许「尚无 run_id 的
        // 派发卡」被认领一次——认领后立即写入 subagent（见下方），后续委派不会再抢。
        return (
          !c.subagent?.run_id &&
          (c.tool_name === "sub_agent_call" ||
            c.tool_name === "sub_agent_batch_call" ||
            String(c.title || "").includes("委派智能体") ||
            String(c.title || "").includes("sub_agent_call"))
        );
      }
      return (
        c.tool_name === "sub_agent_call" ||
        c.title.includes("委派智能体") ||
        c.title.includes("sub_agent_call")
      );
    };
    const existingContainer = [...target.processTimeline].reverse().find((item) => {
      if (item.kind === "log") return matchesDelegationCard(item);
      if (item.kind === "text") {
        return (item.children || []).some((c) => matchesDelegationCard(c as ProcessTimelineLogItem));
      }
      return false;
    });
    if (existingContainer) {
      let containerLog: ProcessTimelineLogItem | undefined;
      if (existingContainer.kind === "log") {
        containerLog = existingContainer;
      } else if (existingContainer.kind === "text") {
        // 从后往前取：正向 find 会命中最早的那张委派卡，把新一轮的状态写到
        // 已经结束的第一个子代理头上。
        containerLog = [...(existingContainer.children || [])]
          .reverse()
          .find((c: ProcessTimelineLogItem) => matchesDelegationCard(c));
      }
      if (containerLog) {
        if (data.execution_time_ms !== undefined) containerLog.execution_time_ms = data.execution_time_ms;
        if (data.status !== undefined) containerLog.status = data.status;
        if (data.details) containerLog.details = data.details;
        if (data.subagent) containerLog.subagent = data.subagent;
        const displayName = data.subagent?.display_name || (data.title ? data.title.replace(/^调用子代理[:：]\s*/, "") : "");
        // 续聊序号要进标题：同一轮里两次委派同一位子代理，标题一模一样的话
        // 用户分不清第二次是「接着上次查」还是「重新查了一遍」——后者正是口径打架的来源。
        // 用容器上已合并的元数据算后缀：有些后续事件不带 subagent，直接用
        // data.subagent 会把已经写好的「续聊 #N」又抹掉。
        const mergedSubagent = containerLog.subagent ?? data.subagent;
        // 与 subagentTrace.ts 的徽标同口径（数字归一化 + 双真值），否则数据源给字符串或
        // resume: 1 时会出现「标题写了续聊 #abc、徽标却没有」的错位。
        const resumeSuffix = subagentResumeLabel(mergedSubagent);
        const desiredTitle = `委派智能体 · ${displayName}${resumeSuffix}`;
        if (displayName && containerLog.title !== desiredTitle) {
          containerLog.title = desiredTitle;
        }
        return;
      }
    }
  }

  if (isIncomingSubagentTool) {
    const incomingToolId = String((data as { id?: unknown }).id ?? "");
    const matchToolContainer = (c: ProcessTimelineLogItem) => {
      if (!isDelegationContainerLike(c)) return false;
      // 同一个 tool_call 的后续帧（start → result）按 id 精确命中
      if (incomingToolId && String(c.id) === incomingToolId) return true;
      // 拿不到 id 时**只**认仍在进行中的容器：命中已完成的那张会把第一次委派
      // 的结果反向改回 pending，用户看到第一个子代理又卡住了。
      return c.status === "pending";
    };
    const existingContainer = [...target.processTimeline].reverse().find((item) => {
      if (item.kind === "log") return matchToolContainer(item);
      if (item.kind === "text") {
        return (item.children || []).some((c) => matchToolContainer(c as ProcessTimelineLogItem));
      }
      return false;
    });
    if (existingContainer) {
      let containerLog: ProcessTimelineLogItem | undefined;
      if (existingContainer.kind === "log") {
        containerLog = existingContainer;
      } else if (existingContainer.kind === "text") {
        // 同 lifecycle 分支：取**最后**一张，否则第二次委派的收尾状态会被写到
        // 第一个子代理的卡上（已完成卡被反向改成 pending，第一个结果看起来卡住了）。
        containerLog = [...(existingContainer.children || [])]
          .reverse()
          .find((c: ProcessTimelineLogItem) => matchToolContainer(c));
      }
      if (containerLog) {
        if (data.execution_time_ms !== undefined) containerLog.execution_time_ms = data.execution_time_ms;
        if (data.status !== undefined) containerLog.status = data.status;
        if (data.details) containerLog.details = data.details;
        if (data.tool_name) containerLog.tool_name = data.tool_name;
        if (data.details_truncated !== undefined) containerLog.details_truncated = data.details_truncated;
        if (data.details_full_chars !== undefined) containerLog.details_full_chars = data.details_full_chars;
        return;
      }
    }
  }

  const log: ProcessTimelineLogItem = {
    kind: "log",
    id: data.id,
    parent_id: data.parent_id,
    title: data.title || "处理步骤",
    details: data.details || "",
    status: data.status || "success",
    error_reason: data.error_reason,
    category: data.category,
    tool_name: data.tool_name,
    tool_args: data.tool_args,
    tool_summary: data.tool_summary,
    model: data.model,
    temperature: data.temperature,
    tool_result_state: data.tool_result_state,
    timeout_seconds: data.timeout_seconds,
    file_metadata: data.file_metadata,
    invoice_metadata: data.invoice_metadata,
    resolution_status: data.resolution_status,
    execution_time_ms: data.execution_time_ms,
    // 展示层截断标记必须在白名单里：这里是逐字段挑选，漏了字段前端就只剩文案兜底，
    // 「原始多少字符」这类信息会无声消失。
    details_truncated: data.details_truncated,
    details_full_chars: data.details_full_chars,
    // pending 卡必须在创建时刻留下基准，否则「执行中实时秒表」无从计算：
    // msg.logs 侧已在 EmbedChat 里这么做，processTimeline 侧此前一直缺失。
    started_at: data.started_at ?? (data.status === "pending" ? Date.now() : undefined),
    seq: typeof data._seq === "number" ? data._seq : undefined,
    subagent: data.subagent,
    reasoning: data.reasoning,
    isExpanded: false,
    children: [],
    childrenExpanded: defaultChildrenExpandedForLog(data.id),
  };

  if (data.parent_id !== undefined && data.parent_id !== null && data.parent_id !== data.id) {
    const parent = findTimelineLog(target.processTimeline, data.parent_id);
    if (parent) {
      parent.children ||= [];
      parent.children.push(log);
      parent.childrenExpanded ??= defaultChildrenExpandedForLog(parent.id);
      return;
    }
  }

  // If this is an inner step of a subagent (subagent metadata present, but not the subagent container itself)
  // 思考日志必须算「内部步骤」：它带 subagent 元数据、id 前缀又和容器撞车，
  // 一旦在这里被判成容器，就进不了下面的 `if (data.subagent && !isSubagentContainer)`，
  // 于是本该折进委派卡的思考落到顶层，成了和委派卡并列的一行。
  const isSubagentContainer =
    !isSubagentReasoningLog(data) &&
    (String(data.id).startsWith("subagent_") ||
      Boolean(data.title && (data.title.includes("sub_agent_call") || data.title.includes("委派智能体") || data.title.includes("调用子代理"))) ||
      data.tool_name === "sub_agent_call" ||
      data.tool_name === "sub_agent_batch_call");
  if (data.subagent && !isSubagentContainer) {
    const subagentContainer = findSubagentContainerLog(target.processTimeline, data.subagent);
    if (subagentContainer) {
      subagentContainer.children ||= [];
      subagentContainer.children.push(log);
      subagentContainer.childrenExpanded ??= defaultChildrenExpandedForLog(subagentContainer.id);
      return;
    }
  }

  const parent = isToolLog(data) ? attachableNarrationParent(target.processTimeline) : undefined;
  if (parent) {
    parent.children ||= [];
    parent.children.push(log);
    parent.childrenExpanded ??= defaultChildrenExpandedForLog(parent.id);
    return;
  }
  target.processTimeline.push(log);
}

/**
 * 找「可以承接工具行的旁白」。
 *
 * 规则只有一条：**必须是时间线最后一个顶层条目，且是已提交的旁白**。
 *
 * 早先的判定是「最近一条 narration 且 !pending」，没有任何「本轮 / 本阶段」约束，
 * 于是只要本轮此刻还没有已提交旁白——模型没说就动手、旁白还在流式、或权限确认
 * 挂起恢复后直接重试——工具行就会被塞进**上一轮**那段旁白的 children 里。位置
 * 就此冻结在旧区域，而本轮后续到达的准备类事件（准备容器 / 已启用技能 / 工具预检 /
 * 会话运行时准备 / Agent 回复开始）作为顶层条目继续往后追加。
 *
 * 用户看到的就是：一条「调用工具 · Bash 4ms/300s」卡在中间转圈，下面才是刚发生的
 * 准备序列，像时间倒挂。授权场景尤其容易踩中——需要确认的工具基本都是「不说废话
 * 直接执行」的那种，而挂起恢复也不会把已经放错的卡片搬回来（同 id 更新只改状态）。
 *
 * 收窄成「最后一条」之后，「旁白引出它下面一串工具」的观感不变，跨轮 / 跨阶段的
 * 吸附被切断；旁白之后只要发生过任何别的事，新工具就老老实实留在顶层。
 */
function attachableNarrationParent(
  items: ProcessTimelineItem[],
): ProcessTimelineTextItem | undefined {
  const last = items[items.length - 1];
  if (!last || last.kind !== "text") return undefined;
  if (last.textKind !== "narration" || last.pending) return undefined;
  return last;
}

function cloneNestedTimelineValue<T>(
  value: T,
  seen: WeakMap<object, unknown>,
): T {
  if (!value || typeof value !== "object") return value;
  const cached = seen.get(value as unknown as object) as T | undefined;
  if (cached !== undefined) return cached;
  if (Array.isArray(value)) {
    const copy: unknown[] = [];
    seen.set(value as unknown as object, copy);
    for (const entry of value) {
      copy.push(cloneNestedTimelineValue(entry, seen));
    }
    return copy as unknown as T;
  }
  const copy: Record<string, unknown> = {};
  seen.set(value as unknown as object, copy);
  for (const [k, v] of Object.entries(value as Record<string, unknown>)) {
    copy[k] = cloneNestedTimelineValue(v, seen);
  }
  return copy as T;
}

const LAZY_LOG_FIELDS = new Set(["progress", "total", "progressMessage"]);
const LAZY_TEXT_FIELDS = new Set(["content"]);

/**
 * 在克隆副本上为高频增量字段建立「写隔离 + 惰性读」属性转发。
 *
 * 这样在 Vue `computed` 内构建不可变副本时，不会提前读取 `text.content` 或
 * `log.progress`，避免每次 80ms 思考流式增量或工具进度刷新都导致整棵时间线树
 * 重新深克隆并击穿下游全部 computed；只有实际渲染该节点文本/进度条的模板才会
 * 精准订阅对应字段，同时向副本写入新值依然严格与原对象隔离。
 */
function defineForwardedField<T extends object, K extends keyof T>(
  target: T,
  source: T,
  key: K,
): void {
  let hasOverride = false;
  let overrideValue: T[K] | undefined;
  Object.defineProperty(target, key, {
    enumerable: true,
    configurable: true,
    get() {
      return hasOverride ? overrideValue : source[key];
    },
    set(value: T[K]) {
      hasOverride = true;
      overrideValue = value;
    },
  });
}

function copyOwnFieldsExcluding<T extends object>(
  source: T,
  excludedKeys: ReadonlySet<string>,
): Record<string, unknown> {
  const copy: Record<string, unknown> = {};
  for (const key of Object.keys(source)) {
    if (excludedKeys.has(key)) continue;
    copy[key] = (source as Record<string, unknown>)[key];
  }
  return copy;
}

const LOG_CLONE_EXCLUDED_FIELDS = new Set([
  "subagent",
  "file_metadata",
  "invoice_metadata",
  "user_question",
  "children",
  ...LAZY_LOG_FIELDS,
]);

const TEXT_CLONE_EXCLUDED_FIELDS = new Set([
  "mergedReasoning",
  "children",
  ...LAZY_TEXT_FIELDS,
]);

function cloneTimelineLogItemsForMerge(
  items: ProcessTimelineLogItem[],
  clonedMap: WeakMap<object, unknown>,
): ProcessTimelineLogItem[] {
  return items.map((item) => {
    if (!item || typeof item !== "object") return item;
    const existing = clonedMap.get(item) as ProcessTimelineLogItem | undefined;
    if (existing) return existing;
    const clonedLog = copyOwnFieldsExcluding(item, LOG_CLONE_EXCLUDED_FIELDS) as ProcessTimelineLogItem;
    clonedLog.subagent = item.subagent ? cloneNestedTimelineValue(item.subagent, clonedMap) : undefined;
    clonedLog.file_metadata = item.file_metadata ? cloneNestedTimelineValue(item.file_metadata, clonedMap) : undefined;
    clonedLog.invoice_metadata = item.invoice_metadata ? cloneNestedTimelineValue(item.invoice_metadata, clonedMap) : undefined;
    clonedLog.user_question = item.user_question ? cloneNestedTimelineValue(item.user_question, clonedMap) : item.user_question;
    clonedLog.children = undefined;
    defineForwardedField(clonedLog, item, "progress");
    defineForwardedField(clonedLog, item, "total");
    defineForwardedField(clonedLog, item, "progressMessage");
    clonedMap.set(item, clonedLog);
    if (Array.isArray(item.children)) {
      clonedLog.children = cloneTimelineLogItemsForMerge(item.children, clonedMap);
    }
    return clonedLog;
  });
}

function cloneTimelineItemsForMerge(
  items: ProcessTimelineItem[],
  clonedMap: WeakMap<object, unknown> = new WeakMap(),
): ProcessTimelineItem[] {
  return items.map((item) => {
    if (!item || typeof item !== "object") return item;
    const existing = clonedMap.get(item) as ProcessTimelineItem | undefined;
    if (existing) return existing;
    if (item.kind === "text") {
      const clonedText = copyOwnFieldsExcluding(item, TEXT_CLONE_EXCLUDED_FIELDS) as ProcessTimelineTextItem;
      clonedText.mergedReasoning = item.mergedReasoning
        ? cloneNestedTimelineValue(item.mergedReasoning, clonedMap)
        : undefined;
      clonedText.children = undefined;
      defineForwardedField(clonedText, item, "content");
      clonedMap.set(item, clonedText);
      if (Array.isArray(item.children)) {
        clonedText.children = cloneTimelineLogItemsForMerge(item.children, clonedMap);
      }
      return clonedText;
    }
    if (item.kind === "todo") {
      const clonedTodo: ProcessTimelineTodoItem = {
        ...item,
        todos: Array.isArray(item.todos) ? item.todos.map((t) => ({ ...t })) : [],
        counts: item.counts ? { ...item.counts } : item.counts,
      };
      clonedMap.set(item, clonedTodo);
      return clonedTodo;
    }
    return cloneTimelineLogItemsForMerge([item], clonedMap)[0]!;
  });
}

/**
 * Merge the authoritative event timeline with logs produced by legacy paths.
 * Some router/agent events already enter processTimeline while later tool
 * events still only update msg.logs; dropping the latter makes the card look
 * like it ends and then continues outside the card.
 *
 * 渲染层（Vue computed）调用必须传 `{ clone: true }`：否则直接改写 `props.timeline`
 * 上的响应式 Proxy 节点，一旦同一条卡片在合并过程中被两条日志先后改写字段，
 * 会反复失效 computed 并触发微任务渲染死循环。直接单元测试维持原位语义以兼容已有契约。
 */
export function mergeTimelineLogs(
  timeline: ProcessTimelineItem[] | undefined,
  logs: Array<{
    id: string | number;
    parent_id?: string | number;
    title: string;
    details: string;
    status: ProcessTimelineStatus;
    error_reason?: string;
    category?: string;
    tool_name?: string;
    tool_args?: string;
    /** 模型为本次调用写的意图摘要（沙箱 bash 的 description），用于行标题旁展示。 */
    tool_summary?: string;
    model?: string;
    temperature?: number;
    tool_result_state?: string;
    timeout_seconds?: number | null;
    file_metadata?: FileToolMetadata;
    invoice_metadata?: InvoiceToolMetadata;
    resolution_status?: ToolResolutionStatus;
    execution_time_ms?: number | null;
    started_at?: number | null;
    subagent?: SubagentTraceMeta;
    reasoning?: boolean;
    details_truncated?: boolean;
    details_full_chars?: number;
  }> | undefined,
  options?: { clone?: boolean },
): ProcessTimelineItem[] {
  const items = options?.clone
    ? cloneTimelineItemsForMerge(timeline || [])
    : [...(timeline || [])];
  // 全树 id → 节点索引。原实现对**每条** log 都跑一次 findTimelineLog 深度遍历，
  // 委派时 logs（子代理桥接的每一步）和时间线节点都不少，是稳定的 O(n²)；
  // 这里一次建索引 O(n)，之后每条 log O(1)。
  // 用「首次命中」而不是覆盖，与 findTimelineLog 返回第一个匹配节点的语义一致。
  const logIndexById = new Map<string | number, ProcessTimelineLogItem>();
  const visited = new WeakSet<object>();
  const indexTree = (list?: ProcessTimelineItem[]) => {
    for (const item of list || []) {
      if (!item || visited.has(item)) continue;
      visited.add(item);
      if (item.kind === "log") {
        if (!logIndexById.has(item.id)) logIndexById.set(item.id, item);
        if (item.children?.length) indexTree(item.children);
      } else if (item.kind === "text") {
        indexTree(item.children);
      }
    }
  };
  indexTree(items);

  for (const log of logs || []) {
    const targetLog = logIndexById.get(log.id);
    if (targetLog) {
      targetLog.parent_id = log.parent_id ?? targetLog.parent_id;
      targetLog.title = log.title || targetLog.title;
      targetLog.details = log.details ?? targetLog.details;
      targetLog.status = log.status || targetLog.status;
      targetLog.error_reason = log.error_reason ?? targetLog.error_reason;
      targetLog.category = log.category ?? targetLog.category;
      targetLog.tool_name = log.tool_name ?? targetLog.tool_name;
      targetLog.tool_args = log.tool_args ?? targetLog.tool_args;
      targetLog.tool_summary = log.tool_summary ?? targetLog.tool_summary;
      targetLog.model = log.model ?? targetLog.model;
      targetLog.temperature = log.temperature ?? targetLog.temperature;
      targetLog.tool_result_state = log.tool_result_state ?? targetLog.tool_result_state;
      targetLog.timeout_seconds = log.timeout_seconds ?? targetLog.timeout_seconds;
      targetLog.file_metadata = log.file_metadata ?? targetLog.file_metadata;
      targetLog.invoice_metadata = log.invoice_metadata ?? targetLog.invoice_metadata;
      targetLog.resolution_status = log.resolution_status ?? targetLog.resolution_status;
      targetLog.execution_time_ms = log.execution_time_ms ?? targetLog.execution_time_ms;
      targetLog.started_at = log.started_at ?? targetLog.started_at;
      targetLog.subagent = log.subagent ?? targetLog.subagent;
      targetLog.reasoning = log.reasoning ?? targetLog.reasoning;
      targetLog.details_truncated = log.details_truncated ?? targetLog.details_truncated;
      targetLog.details_full_chars = log.details_full_chars ?? targetLog.details_full_chars;
      continue;
    }
    upsertTimelineLog({ processTimeline: items }, log);
    // 新增条目可能被挂到子代理容器 / 旁白 children 下，回填索引供后续事件命中。
    const inserted = findTimelineLog(items, log.id);
    if (inserted) logIndexById.set(log.id, inserted);
  }
  return items;
}

const ROUTE_TIMELINE_ROOT_ID = "route:target_config";
const ROUTE_TIMELINE_CHILD_IDS = new Set([
  "route:target_selection",
  "route:candidate_catalog",
  "route:knowledge_catalog",
  "route:router_model",
  "route:target_permission",
]);

function isLegacyRouterLog(item: ProcessTimelineItem): boolean {
  if (item.kind !== "log") return false;
  const id = String(item.id || "");
  return id.startsWith("router_") || item.title === "智能路由决策";
}

/** 将自动路由的重叠计时步骤归并到目标专家解析父步骤下。 */
export function groupRouteTimelineItems(
  items: ProcessTimelineItem[],
  routeGroupExpanded?: boolean,
): ProcessTimelineItem[] {
  const rootIndex = items.findIndex(
    (item) => item.kind === "log" && item.id === ROUTE_TIMELINE_ROOT_ID,
  );
  if (rootIndex < 0) return items;

  const root = items[rootIndex];
  if (!root || root.kind !== "log") return items;

  const routeChildren = items.filter(
    (item) => item.kind === "log" && ROUTE_TIMELINE_CHILD_IDS.has(String(item.id)),
  ) as ProcessTimelineLogItem[];
  if (!routeChildren.length) return items;

  // 旧版本把最终 router_log 另存成 router_<timestamp>，历史恢复时会和
  // route:target_selection 同时出现。已有稳定目标选择步骤时，丢弃这个
  // 仅用于调试的重复项，避免父级归并后仍显示一条独立“智能路由决策”。
  const hasTargetSelection = routeChildren.some((item) => item.id === "route:target_selection");
  const legacyRouterLogs = hasTargetSelection
    ? new Set(items.filter(isLegacyRouterLog).map((item) => item.id))
    : new Set<string | number>();

  const existingChildIds = new Set((root.children || []).map((child) => String(child.id)));
  const children = [
    ...(root.children || []),
    ...routeChildren.filter((child) => !existingChildIds.has(String(child.id))),
  ];
  const groupedRoot: ProcessTimelineLogItem = {
    ...root,
    children,
    childrenExpanded: routeGroupExpanded ?? root.childrenExpanded ?? true,
  };

  return items.flatMap((item, index) => {
    if (index === rootIndex) return [groupedRoot];
    if (item.kind === "log" && ROUTE_TIMELINE_CHILD_IDS.has(String(item.id))) return [];
    if (legacyRouterLogs.has(item.id)) return [];
    return [item];
  });
}

/** 统计时间线中的逻辑步骤，路由父级下的子步骤仍计入总数。 */
export function countTimelineSteps(items: ProcessTimelineItem[]): number {
  return items.reduce((count, item) => {
    // 任务清单是任务级概览，不是一次执行步骤：不计入「执行过程 · N 步骤」。
    if (item.kind === "todo") return count;
    // 递归统计子节点：子代理容器（委派 → 子代理内部的每一步）的二级 children
    // 此前完全不计入，于是「执行过程 · 3 步骤」里明明展开了七八行。
    const children = (item as { children?: ProcessTimelineItem[] }).children;
    return count + 1 + countTimelineSteps(children || []);
  }, 0);
}

export function buildLegacyProcessTimeline(input: {
  logs?: Array<{
    id: string | number;
    parent_id?: string | number;
    title: string;
    details: string;
    status: ProcessTimelineStatus;
    error_reason?: string;
    category?: string;
    tool_name?: string;
    tool_args?: string;
    /** 模型为本次调用写的意图摘要（沙箱 bash 的 description），用于行标题旁展示。 */
    tool_summary?: string;
    model?: string;
    temperature?: number;
    tool_result_state?: string;
    timeout_seconds?: number | null;
    file_metadata?: FileToolMetadata;
    resolution_status?: ToolResolutionStatus;
    execution_time_ms?: number | null;
    started_at?: number | null;
    subagent?: SubagentTraceMeta;
  }>;
  reasoningContent?: string;
  processNarration?: string;
  processNarrationPending?: string;
}): ProcessTimelineItem[] {
  const items: ProcessTimelineItem[] = [];
  // 历史消息没有事件序列，只能保留旧页面的兼容顺序：步骤日志在前，
  // 过程/思考文本在后。新消息会直接走 processTimeline，具备精确顺序。
  for (const log of input.logs || []) {
    items.push({
      kind: "log",
      ...log,
      isExpanded: false,
      children: [],
      childrenExpanded: defaultChildrenExpandedForLog(log.id),
    });
  }
  if (input.processNarration) {
    items.push({
      kind: "text",
      id: "legacy_narration",
      textKind: "narration",
      content: input.processNarration,
      pending: false,
    });
  }
  if (input.processNarrationPending) {
    items.push({
      kind: "text",
      id: "legacy_narration_pending",
      textKind: "narration",
      content: input.processNarrationPending,
      pending: true,
    });
  }
  if (input.reasoningContent) {
    items.push({
      kind: "text",
      id: "legacy_reasoning",
      textKind: "reasoning",
      content: input.reasoningContent,
      pending: false,
    });
  }
  return items;
}

function reorganizeSubagentItems(items: ProcessTimelineItem[]): ProcessTimelineItem[] {
  const result: ProcessTimelineItem[] = [];

  const isContainer = (log: ProcessTimelineLogItem): boolean =>
    !isSubagentReasoningLog(log) &&
    (String(log.id).startsWith("subagent_") ||
      log.title.includes("调用子代理") ||
      log.title.includes("委派智能体") ||
      log.title.includes("sub_agent_call") ||
      log.tool_name === "sub_agent_call" ||
      log.tool_name === "sub_agent_batch_call");

  const isNoiseHeartbeatStep = (log: ProcessTimelineLogItem): boolean =>
    /(?:\[.*?\]\s*)?[✨\s]*开始生成回复\s*$/.test(log.title);

  const isInnerSubagentStep = (log: ProcessTimelineLogItem): boolean =>
    !isContainer(log) && (Boolean(log.subagent) || log.title.startsWith("["));

  /**
   * 两张容器是不是同一个子代理。
   *
   * 同一个子代理会产出多条容器形状的日志（工具完成事件 + 生命周期事件），要合并；
   * 并行委派时 `run_id` 不同，必须各自成卡。缺元数据时维持原来的合并行为，
   * 避免影响既有历史数据。
   */
  const isSameSubagentRun = (a: ProcessTimelineLogItem, b: ProcessTimelineLogItem): boolean => {
    const runA = a.subagent?.run_id;
    const runB = b.subagent?.run_id;
    if (!runA || !runB) return true;
    return runA === runB;
  };

  let activeContainer: ProcessTimelineLogItem | undefined = undefined;
  let activeNarration: ProcessTimelineTextItem | undefined = undefined;

  for (const item of items) {
    if (item.kind === "text") {
      if (item.children?.length) {
        const newChildren: ProcessTimelineLogItem[] = [];
        // 每张子代理容器各带一组内部步骤。原来只有一个 `innerSteps` 全局数组，
        // 于是并行委派的几张容器会被并成一张、步骤全堆在最后那张下面，
        // 历史回放里三个并行子代理看起来只剩一个。
        const groups: Array<{ container: ProcessTimelineLogItem; steps: ProcessTimelineLogItem[] }> = [];
        let currentGroup: { container: ProcessTimelineLogItem; steps: ProcessTimelineLogItem[] } | undefined;
        const orphanSteps: ProcessTimelineLogItem[] = [];

        for (const child of item.children) {
          if (isContainer(child)) {
            if (currentGroup && isSameSubagentRun(currentGroup.container, child)) {
              // 同一个子代理的重复容器（工具完成事件 + 生命周期事件）：合并成一张
              const target = currentGroup.container;
              target.execution_time_ms = child.execution_time_ms || target.execution_time_ms;
              target.status = child.status || target.status;
              if (child.details) target.details = child.details;
              if (child.tool_args) target.tool_args = child.tool_args;
              if (child.subagent) target.subagent = child.subagent;
              if (child.title.includes("调用子代理") || child.title.includes("委派智能体") || child.title.includes("sub_agent_call")) {
                target.title = child.title;
              }
              for (const inner of child.children || []) {
                if (!isNoiseHeartbeatStep(inner)) currentGroup.steps.push(inner);
              }
            } else {
              const prev = child.children || [];
              child.children = [];
              currentGroup = {
                container: child,
                steps: prev.filter((inner) => !isNoiseHeartbeatStep(inner)),
              };
              groups.push(currentGroup);
            }
          } else if (isInnerSubagentStep(child)) {
            if (!isNoiseHeartbeatStep(child)) {
              // 没有容器可归时先挂着，循环结束后再回落到更外层的容器
              if (currentGroup) currentGroup.steps.push(child);
              else orphanSteps.push(child);
            }
          } else {
            newChildren.push(child);
          }
        }

        for (const group of groups) {
          group.container.children = group.steps;
          group.container.childrenExpanded = true;
          newChildren.push(group.container);
        }
        const lastGroup = groups[groups.length - 1];
        if (lastGroup) activeContainer = lastGroup.container;
        if (orphanSteps.length && activeContainer) {
          activeContainer.children ||= [];
          activeContainer.children.push(...orphanSteps);
        }
        item.children = newChildren;
      }
      activeNarration = item;
      result.push(item);
      continue;
    }

    if (item.kind === "log" && isContainer(item)) {
      // 必须确认是**同一个子代理**才并进当前容器：裸 `if (activeContainer)` 会把
      // 第二个子代理（run_id 不同）的整张卡并进第一个，界面上少一张卡，元数据
      // 与标题还被覆盖。缺 run_id 时 isSameSubagentRun 返回 true，保持原行为。
      if (activeContainer && isSameSubagentRun(activeContainer, item)) {
        activeContainer.execution_time_ms = item.execution_time_ms || activeContainer.execution_time_ms;
        activeContainer.status = item.status || activeContainer.status;
        if (item.details) activeContainer.details = item.details;
        if (item.tool_args) activeContainer.tool_args = item.tool_args;
        if (item.subagent) activeContainer.subagent = item.subagent;
        if (item.title.includes("调用子代理") || item.title.includes("委派智能体")) {
          activeContainer.title = item.title;
        }
        for (const inner of item.children || []) {
          if (!isNoiseHeartbeatStep(inner)) activeContainer.children?.push(inner);
        }
      } else if (activeNarration) {
        item.children ||= [];
        activeNarration.children ||= [];
        activeNarration.children.push(item);
        activeContainer = item;
      } else {
        item.children ||= [];
        result.push(item);
        activeContainer = item;
      }
      continue;
    }

    if (item.kind === "log" && isInnerSubagentStep(item)) {
      if (isNoiseHeartbeatStep(item)) continue;
      if (activeContainer) {
        activeContainer.children ||= [];
        activeContainer.children.push(item);
        continue;
      }
      if (activeNarration) {
        const c = activeNarration.children?.find(isContainer);
        if (c) {
          c.children ||= [];
          c.children.push(item);
          activeContainer = c;
          continue;
        }
      }
    }

    result.push(item);
  }

  return result;
}

export function hydrateHistoryProcessTimeline(
  stored: ProcessTimelineItem[] | undefined,
  reasoningContent?: string,
): ProcessTimelineItem[] {
  const mapLog = (log: ProcessTimelineLogItem): ProcessTimelineLogItem => ({
    ...log,
    // 历史时间线里残留的 `pending` 必须落定，否则会同时踩两个坑：
    //   1. `thought-status-dot` 是**无限循环**动画，几十条消息叠加后合成器被长期占用
    //      （实测 Animations 连续 15 秒，而 Scripting 只有 24ms —— 正是「不占 CPU 但一直卡」的形态）；
    //   2. `timelineHasPending` 恒为真 → `needsLiveTick` 恒真 → 每 500ms 重渲染整条时间线。
    // 历史消息不可能「正在执行」，pending 只表示落库时缺了终态事件（中断/超时/落库不全），
    // 按「未完成」展示更准确，也不再驱动动画与计时器。
    //
    // 用独立的 `interrupted` 而不是复用 `warning`：`warning` 已用于换模提示，
    // 复用会让历史里未完成的条目被当成换模提示。
    status: log.status === "pending" ? "interrupted" : log.status,
    isExpanded: false,
    // 历史时间线**默认折叠**。
    //
    // 默认展开的代价在长会话里是灾难：36 条消息、每条 20~40 个节点，全部常驻 DOM
    // 并参与布局；用户展开任意一张卡片都会触发整页重排（实测 Rendering 344ms，
    // 观感就是「展开/折叠很卡」）。折叠后只渲染标题行，点开某一条才渲染它的子树。
    //
    // 实时流（upsertTimelineLog）仍沿用 defaultChildrenExpandedForLog 的默认展开，
    // 保证「正在执行」的过程默认可见。
    childrenExpanded: false,
    children: (log.children || []).map(mapLog),
  });

  const rawItems = (Array.isArray(stored) ? stored : []).filter((item) => !(
    item?.kind === "text" && item.textKind === "narration" && item.pending
  )).map((item): ProcessTimelineItem | null => {
    if (item.kind === "text") {
      return {
        ...item,
        pending: false,
        contentExpanded: item.textKind === "reasoning" ? false : item.contentExpanded,
        // 同上：历史的内部步骤默认折叠，点开才渲染。
        childrenExpanded: false,
        children: (item.children || []).map(mapLog),
      };
    }
    if (item.kind === "todo") {
      const todos = normalizeTodoItems(item.todos);
      if (!todos?.length) return null;
      const hydratedTodo: ProcessTimelineTodoItem = {
        kind: "todo",
        id: item.id || "todo_current",
        title: item.title || "任务清单",
        todos,
        counts: todoCounts(todos),
      };
      // 终态标记必须随历史一起回放，否则刷新后又把已结束的清单当进行中。
      if ((item as { settled?: unknown }).settled === true) {
        hydratedTodo.settled = true;
        hydratedTodo.settledStatus = String((item as { settledStatus?: unknown }).settledStatus || "");
      }
      return hydratedTodo;
    }
    return mapLog(item);
  }).filter((item): item is ProcessTimelineItem => item !== null);

  const items = reorganizeSubagentItems(rawItems);

  const hasReasoning = items.some((item) => item.kind === "text" && item.textKind === "reasoning");
  const reasoning = String(reasoningContent || "").trim();
  if (!hasReasoning && reasoning) {
    items.push({
      kind: "text",
      id: "history_reasoning",
      textKind: "reasoning",
      content: reasoning,
      pending: false,
      contentExpanded: false,
    });
  }
  return items;
}
