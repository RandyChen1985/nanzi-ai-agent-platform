/**
 * 事件中心对外对接手册（Markdown）生成。
 * 与「来源配置 MD 导入/导出」分离：本模块只描述 HTTP 入站与结局查询闭环。
 */

import { buildIngestUrl, buildOutcomePath, buildOutcomeUrl } from '../api/eventIngress'

export const SOURCE_SECRET_PLACEHOLDER = '<SOURCE_SECRET>'
export const EVENT_ID_PLACEHOLDER = '<event_id>'

export interface EventIntegrationSourceContext {
  name: string
  source_key: string
  verify_header: string
  verify_prefix?: string | null
  /** 站内 origin；测试可注入 */
  origin?: string
}

export const EVENT_OUTCOME_STATE_ROWS: Array<{ state: string; meaning: string }> = [
  { state: 'queued', meaning: '已入队，等待派发' },
  { state: 'claimed', meaning: 'Worker 已领取，智能体执行中' },
  { state: 'done', meaning: '派发成功；看 summary 取最终摘要' },
  { state: 'cancelled', meaning: '失败终态（含重试用尽）' },
]

function normalizePrefix(prefix?: string | null): string {
  const p = (prefix || '').trim()
  return p || '（无前缀）'
}

function baseSectionsIntro(): string[] {
  return [
    '# NanZi 事件中心 · 对接手册',
    '',
    '> 给外部系统开发者：如何把 Webhook 推送到 NanZi，以及如何拿到智能体跑完后的最终结果。',
    '',
    '## 闭环一览',
    '',
    '```text',
    'POST /api/v1/events/in/{source_key}  →  200 { event, duplicate, routed }',
    '… 平台异步映射、路由、派发智能体 …',
    'GET  /api/v1/events/{event}          →  200 eventOutcome（含 runs[].summary）',
    '     Authorization: Bearer <来源密钥>',
    '```',
    '',
    '**平台不提供主动回调对方 URL。** 对接方须用入站应答里的 `event` 编号轮询结局。',
    '',
    '> **IP 策略**：须在事件来源详情配置 IP 策略后，对方才能入站与查结局；支持单 IP、`10.10.*.*` 通配，或用 `0.0.0.0` 放行全部 IPv4。未配置时请求返回 **403**。',
    '',
  ]
}

function authAndParamsSection(generic: boolean): string[] {
  if (generic) {
    return [
      '## 开始前向平台管理员索取',
      '',
      '- `source_key`（来源键）',
      '- 验签请求头名与可选前缀（如 `sha256=`）',
      '- 来源 HMAC 密钥（仅在创建/轮换时出示一次）',
      '- 平台站点 Origin（拼完整 Webhook URL）',
      '',
    ]
  }
  return [
    '## 本源身份',
    '',
    '请向平台管理员确认本源密钥（创建或轮换时出示）。**切勿把密钥提交到 Git 或写进公开文档。**',
    '',
  ]
}

function ingestSection(opts: {
  ingestUrl: string
  sourceKey: string
  verifyHeader: string
  verifyPrefixLabel: string
}): string[] {
  const { ingestUrl, sourceKey, verifyHeader, verifyPrefixLabel } = opts
  return [
    '## 1. 推送入站事件',
    '',
    `- **方法 / 路径**：\`POST ${ingestUrl.includes('://') ? ingestUrl : `/api/v1/events/in/${sourceKey}`}\``,
    `- **完整 URL 示例**：\`${ingestUrl}\``,
    `- **验签头**：\`${verifyHeader}\``,
    `- **验签前缀**：${verifyPrefixLabel}`,
    '- **Body**：对方系统的 JSON 报文（平台按已发布映射抽取字段）',
    '',
    '验签：对原始 body 做 HMAC-SHA256，按前缀拼到验签头（无前缀则直接放 hex/签名串，以管理员配置为准）。',
    '',
    '成功应答关键字段：',
    '',
    '- `event`：平台事件编号（后续查结局用）',
    '- `routed`：命中的路由名列表',
    '- `duplicate`：是否幂等重复',
    '',
  ]
}

function outcomeSection(outcomeExampleUrl: string): string[] {
  return [
    '## 2. 查询最终结果（outcome）',
    '',
    `- **方法 / 路径**：\`GET ${buildOutcomePath(EVENT_ID_PLACEHOLDER)}\``,
    `- **示例**：\`${outcomeExampleUrl}\``,
    `- **鉴权**：\`Authorization: Bearer ${SOURCE_SECRET_PLACEHOLDER}\``,
    '',
    '仅该来源的密钥能读到本源事件；错误密钥或其它来源事件表现为 401/404（不可枚举）。',
    '',
    '### 响应要点',
    '',
    '| 字段 | 说明 |',
    '| --- | --- |',
    '| `event` | 平台事件 id |',
    '| `routed` | 命中路由 |',
    '| `runs[].state` | 见下表 |',
    '| `runs[].summary` | 智能体最终正文摘要（成功后可读） |',
    '| `runs[].error` | 失败原因 |',
    '| `runs[].finishedAt` | 终态时间 |',
    '',
    '### `runs[].state`',
    '',
    '| state | 含义 |',
    '| --- | --- |',
    ...EVENT_OUTCOME_STATE_ROWS.map((r) => `| \`${r.state}\` | ${r.meaning} |`),
    '',
    '建议：入站成功后隔数秒开始轮询；`state` 为 `done` / `cancelled` 或 `runs` 已终态后再停。',
    '',
  ]
}

function curlSection(opts: {
  ingestUrl: string
  outcomeExampleUrl: string
  verifyHeader: string
}): string[] {
  const { ingestUrl, outcomeExampleUrl, verifyHeader } = opts
  return [
    '## 3. curl 示例',
    '',
    '### 入站',
    '',
    '```bash',
    `curl -sS -X POST '${ingestUrl}' \\`,
    `  -H 'Content-Type: application/json' \\`,
    `  -H '${verifyHeader}: ${SOURCE_SECRET_PLACEHOLDER}' \\`,
    `  -d '{"id":"demo-1","message":"hello from partner"}'`,
    '```',
    '',
    '> 注意：上例验签头值为占位。真实对接须按管理员约定计算 HMAC（头里通常是签名，不是裸密钥）。',
    '',
    '### 查结局',
    '',
    '```bash',
    `curl -sS '${outcomeExampleUrl}' \\`,
    `  -H 'Authorization: Bearer ${SOURCE_SECRET_PLACEHOLDER}'`,
    '```',
    '',
  ]
}

function troubleshootingSection(): string[] {
  return [
    '## 4. 常见问题',
    '',
    '| 现象 | 可能原因 |',
    '| --- | --- |',
    '| 401 / 验签失败 | 密钥错误、未按 raw body 签名、前缀不一致 |',
    '| 入站成功但无路由 | 映射未发布、type 未命中路由、路由停用 |',
    '| 查结局 404 | event 号错误、用了其它来源密钥 |',
    '| summary 为空 | 仍在执行中；稍后再查 |',
    '',
    '---',
    '',
    '_由 NanZi 事件中心页面导出。配置交换请使用「导出/导入 MD」；本文件仅描述 HTTP 对接与结果查询。_',
    '',
  ]
}

/** 平台通用对接手册（不绑定具体来源）。 */
export function buildGenericIntegrationMarkdown(origin = typeof window !== 'undefined' ? window.location.origin : 'https://example.com'): string {
  const sourceKey = '{source_key}'
  const ingestUrl = `${origin}/api/v1/events/in/${sourceKey}`
  const outcomeExampleUrl = buildOutcomeUrl(EVENT_ID_PLACEHOLDER, origin)
  return [
    ...baseSectionsIntro(),
    ...authAndParamsSection(true),
    ...ingestSection({
      ingestUrl,
      sourceKey,
      verifyHeader: '{verify_header}',
      verifyPrefixLabel: '{verify_prefix 或空}',
    }),
    ...outcomeSection(outcomeExampleUrl),
    ...curlSection({
      ingestUrl,
      outcomeExampleUrl,
      verifyHeader: '{verify_header}',
    }),
    ...troubleshootingSection(),
  ].join('\n')
}

/** 某一事件来源的专属对接手册。 */
export function buildSourceIntegrationMarkdown(source: EventIntegrationSourceContext): string {
  const origin = source.origin || (typeof window !== 'undefined' ? window.location.origin : 'https://example.com')
  const ingestUrl = buildIngestUrl(source.source_key, origin)
  const outcomeExampleUrl = buildOutcomeUrl(EVENT_ID_PLACEHOLDER, origin)
  const verifyPrefixLabel = normalizePrefix(source.verify_prefix)
  return [
    ...baseSectionsIntro(),
    `## 本源：${source.name}`,
    '',
    `- **显示名称**：${source.name}`,
    `- **source_key**：\`${source.source_key}\``,
    `- **验签头**：\`${source.verify_header}\``,
    `- **验签前缀**：${verifyPrefixLabel}`,
    '',
    ...authAndParamsSection(false),
    ...ingestSection({
      ingestUrl,
      sourceKey: source.source_key,
      verifyHeader: source.verify_header,
      verifyPrefixLabel,
    }),
    ...outcomeSection(outcomeExampleUrl),
    ...curlSection({
      ingestUrl,
      outcomeExampleUrl,
      verifyHeader: source.verify_header,
    }),
    ...troubleshootingSection(),
  ].join('\n')
}

export function integrationGuideFilename(sourceKey?: string | null): string {
  const stamp = new Date().toISOString().slice(0, 10)
  if (sourceKey) return `nanzi-event-integration-${sourceKey}-${stamp}.md`
  return `nanzi-event-integration-guide-${stamp}.md`
}

export function downloadIntegrationMarkdown(filename: string, content: string): void {
  const blob = new Blob([content], { type: 'text/markdown;charset=utf-8' })
  const url = URL.createObjectURL(blob)
  const a = document.createElement('a')
  a.href = url
  a.download = filename
  a.click()
  URL.revokeObjectURL(url)
}
