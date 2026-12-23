/**
 * 上下文管理 · 可视化说明（数据与场景定义）
 *
 * 与 `configSchema.ts` 中 `agent_context` 分组的全部 14 项配置一一对应：
 *   - 上下文预算（2 项）：① agent_context_max_tokens / ② agent_max_context_messages
 *   - 历史压缩（3 项）：③ agent_context_compaction_enabled / ④ agent_context_compaction_max_chars / ⑤ agent_context_llm_summary_enabled
 *   - 技能目录（3 项）：⑫ skill_catalog_max_chars / ⑬ skill_catalog_desc_chars /
 *     ⑭ skill_catalog_max_entries
 *   - 工具结果配额（6 项）：⑥ tool_log_display_max_chars / ⑦ tool_run_text_plain_max_chars /
 *     ⑧ tool_run_text_catalog_max_chars / ⑨ tool_run_text_total_max_chars /
 *     ⑩ agentscope_tool_result_limit / ⑪ tool_result_hard_max_chars
 *
 * 纯只读说明数据，供 ContextManagementGuideModal 与前端契约测试共用。
 */

import { CONFIG_ITEM_META, CONFIG_SECTIONS } from './configSchema'

export type ContextGuideTabId = 'overview' | 'budget' | 'compaction' | 'tools' | 'skills'
export type ContextGuideGroupId = 'budget' | 'compaction' | 'tools' | 'skills'
export type ContextGuideUnitType = 'token' | 'char' | 'count' | 'toggle'

export interface ContextGuideParamDef {
  /** 图中编号（1~14） */
  num: number
  /** 系统配置键 */
  key: string
  /** 所属三大分组 */
  group: ContextGuideGroupId
  groupLabel: string
  /** 胶囊短名称 */
  shortLabel: string
  /** 中文标题（与 CONFIG_ITEM_META 保持一致） */
  title: string
  /** 单位文案 */
  unit: string
  unitType: ContextGuideUnitType
  /** 编号圆点色系 */
  badgeTone: 'budget' | 'compaction' | 'tools' | 'tools-token' | 'skills'
  /** 展示用默认值 */
  defaultDisplay: string
  /** 大白话说明 */
  plain: string
  /** 调大 / 开启的影响 */
  tuneUp: string
  /** 调小 / 关闭的影响 */
  tuneDown: string
  /** 常见误解提醒 */
  myth: string
}

export interface ContextGuideTabDef {
  id: ContextGuideTabId
  label: string
  badge: string
}

export interface ContextGuideTroubleDef {
  id: 'forgot' | 'ui-cut' | 'followup' | 'huge-tool'
  label: string
  title: string
  caption: string
  keys: string[]
  /** 联动展示的情景消息排布索引（0~3） */
  storyMsgIndex: number
}

export interface ContextGuideStoryMsg {
  kind: 'sys' | 'old' | 'summary' | 'recent' | 'curr' | 'out-reserve'
  title: string
  sub: string
}

export interface ContextGuideStoryDef {
  index: number
  pillLabel: string
  title: string
  caption: string
  keys: string[]
  msgs: ContextGuideStoryMsg[]
}

export const CONTEXT_GUIDE_TABS: ContextGuideTabDef[] = [
  { id: 'overview', label: '全景一张图', badge: '全部 14 项' },
  { id: 'budget', label: '上下文预算', badge: '2 项 · ①②' },
  { id: 'compaction', label: '历史压缩', badge: '3 项 · ③④⑤' },
  { id: 'tools', label: '工具结果配额', badge: '6 项 · ⑥~⑪' },
  { id: 'skills', label: '技能目录', badge: '3 项 · ⑫~⑭' },
]

export const CONTEXT_GUIDE_GROUPS: Array<{
  id: ContextGuideGroupId
  label: string
  compactLabel: string
  dotClass: string
}> = [
  { id: 'budget', label: '上下文预算（2 项）', compactLabel: '上下文预算（2）', dotClass: 'bg-blue-600' },
  { id: 'compaction', label: '历史压缩（3 项）', compactLabel: '历史压缩（3）', dotClass: 'bg-violet-600' },
  { id: 'tools', label: '工具结果配额（6 项）', compactLabel: '工具结果配额（6）', dotClass: 'bg-orange-600' },
  { id: 'skills', label: '技能目录（3 项）', compactLabel: '技能目录（3）', dotClass: 'bg-cyan-600' },
]

export const CONTEXT_GUIDE_PARAMS: ContextGuideParamDef[] = [
  {
    num: 1,
    key: 'agent_context_max_tokens',
    group: 'budget',
    groupLabel: '上下文预算',
    shortLabel: 'Token 预算',
    title: CONFIG_ITEM_META['agent_context_max_tokens']?.title || '上下文 Token 预算',
    unit: 'token',
    unitType: 'token',
    badgeTone: 'budget',
    defaultDisplay: '65,536 (64k)',
    plain:
      '单个聊天会话（Session）的“记忆容量”默认/兜底值。走「系统默认模型」或模型未登记窗口时，直接由本项生效；只有智能体显式指定了模型或输入框临时切换了模型（且已登记窗口）时，才优先采用该模型自带窗口。',
    tuneUp: '使用系统默认模型或未登记窗口的模型时，单次会话能装下更多历史对话（但请求费用更高）。',
    tuneDown: '使用系统默认模型或未登记窗口的模型时，会话更早触发历史压缩或截断。',
    myth: '常见误解：只要走的是「系统默认模型」，即使注册表里填了模型窗口，依然由本项生效；只有显式指定或切换了模型才会改用模型自身窗口。',
  },
  {
    num: 2,
    key: 'agent_max_context_messages',
    group: 'budget',
    groupLabel: '上下文预算',
    shortLabel: '条数上限',
    title: CONFIG_ITEM_META['agent_max_context_messages']?.title || '历史消息条数上限',
    unit: '条',
    unitType: 'count',
    badgeTone: 'budget',
    defaultDisplay: '60 条',
    plain:
      '即使每句话很短、远没用完 Token，单次聊天会话最多也只带最近 60 条消息给 AI；与 Token 容量谁先到谁生效。',
    tuneUp: '快问快答的多轮闲聊可以记住更早之前的轮次。',
    tuneDown: '强制只看最近几十条，减少久远对话的干扰。',
    myth: '1 轮问答至少含“用户问 + AI 答”2 条，60 条约等于 20~30 轮对话。',
  },
  {
    num: 3,
    key: 'agent_context_compaction_enabled',
    group: 'compaction',
    groupLabel: '历史压缩',
    shortLabel: '压缩开关',
    title: CONFIG_ITEM_META['agent_context_compaction_enabled']?.title || '超预算时压缩历史',
    unit: '开关',
    unitType: 'toggle',
    badgeTone: 'compaction',
    defaultDisplay: '开启',
    plain:
      '总开关：单个会话聊太长超预算时，是把早期对话浓缩成一张“历史摘要卡”留给 AI，还是直接扔掉。',
    tuneUp: '开启（推荐）：长会话里 AI 不会彻底忘掉开头约定的规则和结论。',
    tuneDown: '关闭：超出的旧消息直接丢弃，更省事但长对话容易“失忆”。',
    myth: '关闭本项后，下面 ④ 摘录上限 和 ⑤ LLM 摘要 都不会再生效。',
  },
  {
    num: 4,
    key: 'agent_context_compaction_max_chars',
    group: 'compaction',
    groupLabel: '历史压缩',
    shortLabel: '摘要字数',
    title: CONFIG_ITEM_META['agent_context_compaction_max_chars']?.title || '摘录正文长度上限',
    unit: '字符',
    unitType: 'char',
    badgeTone: 'compaction',
    defaultDisplay: '4,000 字符',
    plain:
      '历史压缩生成的“摘要卡”最多写多少字；每条旧消息最多分到「总额 ÷ 8」字。',
    tuneUp: '摘要卡能完整留住早期查数结论（推荐 4000~6000）。',
    tuneDown: '设太小（如 1200）单条仅约 150 字，工具结论常被切在半句上。',
    myth: '摘要卡只在后台发给模型看，不会修改或删除你聊天界面里的历史记录。',
  },
  {
    num: 5,
    key: 'agent_context_llm_summary_enabled',
    group: 'compaction',
    groupLabel: '历史压缩',
    shortLabel: 'LLM 摘要',
    title: CONFIG_ITEM_META['agent_context_llm_summary_enabled']?.title || 'LLM 语义摘要',
    unit: '开关',
    unitType: 'toggle',
    badgeTone: 'compaction',
    defaultDisplay: '开启',
    plain:
      '压缩早期会话时，是让大模型读懂后“写连贯总结”，还是机械地“掐头去尾拼接”。',
    tuneUp: '开启（推荐）：摘要质量高；即使摘要调用超时/报错，也会自动降级为机械摘录不报错。',
    tuneDown: '关闭：零额外摘要模型调用、速度快，但摘录内容偏碎片化。',
    myth: '只在会话真的超预算触发压缩时才调用，普通短对话零额外费用。',
  },
  {
    num: 6,
    key: 'tool_log_display_max_chars',
    group: 'tools',
    groupLabel: '工具结果配额',
    shortLabel: '页面展示',
    title: CONFIG_ITEM_META['tool_log_display_max_chars']?.title || '执行过程展示上限',
    unit: '字符',
    unitType: 'char',
    badgeTone: 'tools',
    defaultDisplay: '4,000 字符',
    plain:
      '纯前端展示参数！只决定聊天界面「执行过程」卡片里直接展示多少字，超出点「查看完整输出」看。',
    tuneUp: '页面直接铺开更多字，但大结果会把聊天时间线拉得很长。',
    tuneDown: '界面更清爽；完全不会减少 AI 实际看到的数据量！',
    myth: '最常见误解：看到界面写“日志预览已截断”，以为 AI 也没看全——其实 AI 看到的是完整数据。',
  },
  {
    num: 7,
    key: 'tool_run_text_plain_max_chars',
    group: 'tools',
    groupLabel: '工具结果配额',
    shortLabel: '下轮单条',
    title: CONFIG_ITEM_META['tool_run_text_plain_max_chars']?.title || '单条工具结果带入上限',
    unit: '字符',
    unitType: 'char',
    badgeTone: 'tools',
    defaultDisplay: '8,000 字符',
    plain:
      '你在同一个会话里发出“下一轮追问”时，上一轮单个普通工具（SQL/API/MCP）的结果最多带多少字给 AI 回顾。',
    tuneUp: '追问上一轮明细数据时更准，不用反复重新调工具。',
    tuneDown: '更省下一轮会话空间，但追问细节时 AI 可能需要重查。',
    myth: '不影响“当前这一轮”内 AI 多步推理看到的内容（那是 ⑩ ⑪ 管的）。',
  },
  {
    num: 8,
    key: 'tool_run_text_catalog_max_chars',
    group: 'tools',
    groupLabel: '工具结果配额',
    shortLabel: '下轮清单',
    title: CONFIG_ITEM_META['tool_run_text_catalog_max_chars']?.title || '清单类结果带入上限',
    unit: '字符',
    unitType: 'char',
    badgeTone: 'tools',
    defaultDisplay: '8,000 字符',
    plain:
      '专管“列表型”工具结果（技能清单、数据集目录、知识库列表）带入下一轮的上限，按完整条目裁剪。',
    tuneUp: '数据集/技能很多时，AI 下一轮能看全所有名称。',
    tuneDown: '列表后半截被裁掉时，AI 容易理直气壮地回答“没有这个数据集”。',
    myth: '单独给配额是为了防止列表缺项导致 AI 误判“资源不存在”。',
  },
  {
    num: 9,
    key: 'tool_run_text_total_max_chars',
    group: 'tools',
    groupLabel: '工具结果配额',
    shortLabel: '下轮合计',
    title: CONFIG_ITEM_META['tool_run_text_total_max_chars']?.title || '一轮工具结果合计上限',
    unit: '字符',
    unitType: 'char',
    badgeTone: 'tools',
    defaultDisplay: '32,000 字符',
    plain:
      '上一轮如果调了好几个工具，带进下一轮的总字数封顶；超了之后，靠后的工具结果会被整条跳过。',
    tuneUp: '多工具轮次带入更全，但会更快占满会话容量、更早触发压缩。',
    tuneDown: '防止某一轮调 10 个工具把后续会话的记忆空间全挤爆。',
    myth: '超限时整条淘汰并告知 AI “另有 N 条未保留”，不会把某条 JSON 拦腰砍断。',
  },
  {
    num: 10,
    key: 'agentscope_tool_result_limit',
    group: 'tools',
    groupLabel: '工具结果配额',
    shortLabel: '框架 token',
    title: CONFIG_ITEM_META['agentscope_tool_result_limit']?.title || 'AgentScope 单条工具结果 token 上限',
    unit: 'token',
    unitType: 'token',
    badgeTone: 'tools-token',
    defaultDisplay: '65,536 (64k)',
    plain:
      '【当前轮 · 第 2 道安检门】单条工具结果直接塞进 AI 上下文的 token 上限；超过的部分会自动存成工作区文件，AI 需要时自己读！',
    tuneUp: '更多数据直接进上下文、少一次读文件，但单次 token 成本更高。',
    tuneDown: '更早写文件卸载、更省上下文空间，但 AI 可能需要多一步读文件。',
    myth: '单位是 token（不是字符），且只管“单条工具结果”，不是整场会话的总容量。',
  },
  {
    num: 11,
    key: 'tool_result_hard_max_chars',
    group: 'tools',
    groupLabel: '工具结果配额',
    shortLabel: '平台字符兜底',
    title: CONFIG_ITEM_META['tool_result_hard_max_chars']?.title || '平台侧工具结果字符兜底上限',
    unit: '字符',
    unitType: 'char',
    badgeTone: 'tools',
    defaultDisplay: '1,000,000 (1000k)',
    plain:
      '【当前轮 · 第 1 道安检门】防超大返回撑爆内存的最后防线！在 ⑩ 之前执行；超过 100 万字的部分直接丢弃，不会写入文件。',
    tuneUp: '允许极大返回值进入下一道安检门，但内存占用也更大。',
    tuneDown: '设太小会抢在 ⑩ 之前把尾部直接扔掉（没机会写文件），一般不建议低于默认。',
    myth: '页面顺序 ⑩ 在 ⑪ 上方，但实际运行是 ⑪ 先执行、⑩ 后执行；且只对平台包装工具生效。',
  },
  {
    num: 12,
    key: 'skill_catalog_max_chars',
    group: 'skills',
    groupLabel: '技能目录',
    shortLabel: '目录总预算',
    title: CONFIG_ITEM_META['skill_catalog_max_chars']?.title || '技能目录总字符预算',
    unit: '字符',
    unitType: 'char',
    badgeTone: 'skills',
    defaultDisplay: '4,000 字符',
    plain:
      '每轮 system prompt 里的 [Available Skills Catalog] 整个文本的硬上限，默认 4000 字符，含标题、条目与末尾提示。',
    tuneUp: '目录能多列技能或多留描述，但会占用上下文预算、增加首轮 token。',
    tuneDown: '目录更短、更省 token，但更多技能会只留名称或落到「未列出」提示里。',
    myth: '它不是单条描述上限（那是 ⑬），也不改变 SKILL.md 正文；未列出的技能仍可用 list_available_skills 搜。',
  },
  {
    num: 13,
    key: 'skill_catalog_desc_chars',
    group: 'skills',
    groupLabel: '技能目录',
    shortLabel: '单条描述',
    title: CONFIG_ITEM_META['skill_catalog_desc_chars']?.title || '单条描述上限',
    unit: '字符',
    unitType: 'char',
    badgeTone: 'skills',
    defaultDisplay: '100 字符',
    plain:
      '目录里每条技能 description 最多保留多少字符，默认 100（上限包含末尾的省略号）。',
    tuneUp: '模型更能判断技能是否相关，但描述也会吃 ⑫ 的总字符预算。',
    tuneDown: '目录更紧凑，但描述可能只剩半句，模型更可能把可用技能误判为无关。',
    myth: '只截目录里的展示描述，不改技能名称与 skill_id，也不缩短 read_skill_instruction 读到的全文。',
  },
  {
    num: 14,
    key: 'skill_catalog_max_entries',
    group: 'skills',
    groupLabel: '技能目录',
    shortLabel: '最多条数',
    title: CONFIG_ITEM_META['skill_catalog_max_entries']?.title || '最多列出条数',
    unit: '条',
    unitType: 'count',
    badgeTone: 'skills',
    defaultDisplay: '50 条',
    plain:
      '目录最多列出多少条技能，默认 50。超出的部分会显示「另有 N 个未列出」，并提示模型用 list_available_skills(keyword=...) 搜索。',
    tuneUp: '更多技能能直接看到，但通常先在 ⑫ 的总字符预算下压缩单条描述。',
    tuneDown: '目录更短，但排在后面的技能会落到未列出提示里。',
    myth: '未列出 ≠ 不存在；实际可列条数还受 ⑫ 总字符预算约束，两个上限谁先到谁生效。',
  },
]

export const CONTEXT_GUIDE_PARAM_KEYS: string[] = CONTEXT_GUIDE_PARAMS.map((item) => item.key)

export const CONTEXT_GUIDE_PARAM_MAP: Record<string, ContextGuideParamDef> = Object.fromEntries(
  CONTEXT_GUIDE_PARAMS.map((item) => [item.key, item]),
)

export const CONTEXT_GUIDE_TROUBLES: ContextGuideTroubleDef[] = [
  {
    id: 'forgot',
    label: '聊久了 AI 忘掉前面规则',
    title: '排查：聊久了 AI 忘掉前面定好的规则 / 结论',
    caption:
      '先看 ③ 压缩开关 和 ⑤ LLM 摘要 是否开启，再适当调大 ④ 摘要字数（推荐 4000~6000）；若对话特别多轮，也检查 ② 条数上限（60 条）和 ① 容量兜底。',
    keys: [
      'agent_context_compaction_enabled',
      'agent_context_llm_summary_enabled',
      'agent_context_compaction_max_chars',
      'agent_max_context_messages',
      'agent_context_max_tokens',
    ],
    storyMsgIndex: 1,
  },
  {
    id: 'ui-cut',
    label: '界面提示「日志预览已截断」',
    title: '说明：界面写「日志预览已截断」，AI 是不是也没看全？',
    caption:
      '放心，AI 看到的是完整数据！这只是 ⑥ 执行过程展示上限（默认 4000 字）把页面卡片折叠了，点卡片里的「查看完整输出」即可看全文；嫌折叠太早调大 ⑥ 即可。',
    keys: ['tool_log_display_max_chars'],
    storyMsgIndex: 2,
  },
  {
    id: 'followup',
    label: '下一轮追问总重查 / 说没数据',
    title: '排查：下一轮追问时 AI 总重新查数 / 说“没有这个数据集”',
    caption:
      '这是上一轮工具结果带进下一轮时被裁短了！普通查数调大 ⑦ 单条上限，数据集/技能列表缺失调大 ⑧ 清单上限，一轮调了很多工具则调大 ⑨ 一轮合计上限。',
    keys: [
      'tool_run_text_plain_max_chars',
      'tool_run_text_catalog_max_chars',
      'tool_run_text_total_max_chars',
    ],
    storyMsgIndex: 3,
  },
  {
    id: 'huge-tool',
    label: '工具返回超大，怕撑爆或丢尾巴',
    title: '排查：MCP / API 返回超大结果，怕撑爆上下文或丢尾部',
    caption:
      '两道安检门分工明确：⑪ 平台字符兜底（默认 100 万字）别设太小，否则超了直接丢且不写文件；想控制上下文成本就调 ⑩ 框架 token 上限（默认 64k），超了会自动落盘到工作区文件，AI 随时可读！',
    keys: ['tool_result_hard_max_chars', 'agentscope_tool_result_limit'],
    storyMsgIndex: 2,
  },
]

export const CONTEXT_GUIDE_STORIES: ContextGuideStoryDef[] = [
  {
    index: 0,
    pillLabel: '1. 正常聊天',
    title: '第 1 幕 · 正常聊天（未超限）',
    caption:
      '单个聊天会话刚开始，系统指令 + 前 4 轮对话轻松装进会话空间，离 ① Token 容量 和 ② 60 条上限 都很远，一切原样保留。',
    keys: ['agent_context_max_tokens', 'agent_max_context_messages'],
    msgs: [
      { kind: 'sys', title: '系统指令', sub: '角色与工具说明' },
      { kind: 'old', title: '第 1~2 轮', sub: '确认华东区口径' },
      { kind: 'recent', title: '第 3 轮', sub: '拉取异常客户' },
      { kind: 'curr', title: '第 4 轮（当前）', sub: '继续提问中…' },
      { kind: 'out-reserve', title: '输出预留', sub: '留给 AI 写回复' },
    ],
  },
  {
    index: 1,
    pillLabel: '2. 聊太长 → 压缩',
    title: '第 2 幕 · 聊太长 → 启动历史压缩',
    caption:
      '会话装不下早期对话，触发历史压缩：③ 压缩开关 + ⑤ LLM 语义摘要 把第 1~5 轮浓缩成 1 张紫色摘要卡（长度受 ④ 4000 字 控制），最近几轮原样保留，腾出大片空间。',
    keys: [
      'agent_context_compaction_enabled',
      'agent_context_llm_summary_enabled',
      'agent_context_compaction_max_chars',
    ],
    msgs: [
      { kind: 'sys', title: '系统指令', sub: '固定开销' },
      { kind: 'summary', title: '✨ 历史摘要卡', sub: '第 1~5 轮浓缩结论（≤ ④ 4000 字）' },
      { kind: 'recent', title: '第 6~7 轮', sub: '最近对话原样留' },
      { kind: 'curr', title: '第 8 轮（当前）', sub: '会话空间瞬间宽裕' },
      { kind: 'out-reserve', title: '输出预留', sub: '留给 AI 写回复' },
    ],
  },
  {
    index: 2,
    pillLabel: '3. 工具查出大表（当前轮）',
    title: '第 3 幕 · 工具查回 18 万字大表（当前轮）',
    caption:
      '页面只显示前 ⑥ 4000 字；喂给 AI 时先过 ⑪ 平台 100 万字兜底（通过），再过 ⑩ 框架 64k token 上限（前段进上下文 + 尾部存工作区文件，AI 需要时自己读）。',
    keys: [
      'tool_log_display_max_chars',
      'tool_result_hard_max_chars',
      'agentscope_tool_result_limit',
    ],
    msgs: [
      { kind: 'sys', title: '系统指令', sub: '固定开销' },
      { kind: 'summary', title: '✨ 历史摘要卡', sub: '早期要点' },
      { kind: 'recent', title: '第 6~7 轮', sub: '近期上下文' },
      { kind: 'curr', title: '🔧 当前工具结果', sub: '前 64k token 进脑子 + 尾部文件链接' },
      { kind: 'out-reserve', title: '输出预留', sub: '留给 AI 写回复' },
    ],
  },
  {
    index: 3,
    pillLabel: '4. 下一轮继续追问',
    title: '第 4 幕 · 下一轮继续追问',
    caption:
      '进入第 9 轮时，上一轮工具结果按 ⑦ 普通单条 8000 / ⑧ 清单单条 8000 / ⑨ 一轮合计 32000 字符精简带入，既能回答追问又不撑爆会话空间。',
    keys: [
      'tool_run_text_plain_max_chars',
      'tool_run_text_catalog_max_chars',
      'tool_run_text_total_max_chars',
    ],
    msgs: [
      { kind: 'sys', title: '系统指令', sub: '固定开销' },
      { kind: 'summary', title: '✨ 历史摘要卡', sub: '早期要点' },
      { kind: 'recent', title: '第 8 轮回顾', sub: '工具结论按 ⑦⑧⑨ 精简带入' },
      { kind: 'curr', title: '第 9 轮追问', sub: '“把星辰物流单独拉出来”' },
      { kind: 'out-reserve', title: '输出预留', sub: '留给 AI 写回复' },
    ],
  },
]

/**
 * 格式化展示某个配置项的当前填写值，使其与图解单位一致且直观可读。
 */
export function formatGuideConfigValue(
  param: Pick<ContextGuideParamDef, 'unit' | 'unitType' | 'defaultDisplay'>,
  rawValue: string | null | undefined,
): string {
  if (rawValue === undefined) return param.defaultDisplay
  if (rawValue === null) return '（空）'
  const trimmed = String(rawValue).trim()
  if (!trimmed) return '（空）'
  if (param.unitType === 'toggle') {
    const low = trimmed.toLowerCase()
    if (low === 'true' || low === '1') return '开启'
    if (low === 'false' || low === '0') return '关闭'
    return trimmed
  }
  if (/^\d+$/.test(trimmed)) {
    const formatted = Number(trimmed).toLocaleString('en-US')
    if (param.unitType === 'count') return `${formatted} 条`
    if (param.unitType === 'char') return `${formatted} 字符`
    if (param.unitType === 'token') return `${formatted} token`
    return formatted
  }
  return trimmed
}

/**
 * 读取 configSchema.ts 中 agent_context 分组已声明、但图解尚未登记的兜底键，
 * 避免未来新增参数时弹层漏掉或抛错。
 */
export function listUnregisteredAgentContextKeys(): string[] {
  const sections = CONFIG_SECTIONS['agent_context'] || []
  const declared = sections.flatMap((sec) => sec.items)
  return declared.filter((key) => !CONTEXT_GUIDE_PARAM_MAP[key])
}
