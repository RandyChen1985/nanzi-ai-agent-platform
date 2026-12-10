/**
 * 事件中心对外对接手册（Markdown）生成。
 * 与「来源配置 MD 导入/导出」分离：本模块只描述 HTTP 入站与结局查询闭环。
 */

import { buildIngestUrl } from '../api/eventIngress'

export const SOURCE_SECRET_PLACEHOLDER = '<SOURCE_SECRET>'
export const EVENT_ID_PLACEHOLDER = '<event_id>'

/** 文档占位路径：不要走 encodeURIComponent，否则 `<event_id>` 会变成 `%3C…%3E`。 */
function docsOutcomePath(eventId: string = EVENT_ID_PLACEHOLDER): string {
  return `/api/v1/events/${eventId}`
}

function docsOutcomeUrl(
  origin: string,
  eventId: string = EVENT_ID_PLACEHOLDER,
): string {
  return `${origin}${docsOutcomePath(eventId)}`
}

export interface EventIntegrationSourceContext {
  name: string
  source_key: string
  verify_header: string
  verify_prefix?: string | null
  /** 站内 origin；测试可注入 */
  origin?: string
}

/**
 * V1 `runs[].state` 对外口径，须与
 * `app/services/events/event_outcome.build_event_outcome` 一致。
 * 不要写内部 DB 状态名（dispatching 等）。
 */
export const EVENT_OUTCOME_STATE_ROWS: Array<{ state: string; meaning: string }> = [
  { state: 'queued', meaning: '已入队，等待 worker 领取' },
  { state: 'running', meaning: '智能体执行中；继续轮询，勿重复推送' },
  { state: 'paused', meaning: '执行中途暂停（如 awaiting_*）；看 error / agent_status' },
  { state: 'done', meaning: '派发成功终态；读 output 取最终正文' },
  { state: 'cancelled', meaning: '失败终态（含重试用尽）；看 error' },
]

function normalizePrefix(prefix?: string | null): string {
  const p = (prefix || '').trim()
  return p || '（无前缀）'
}

function baseSectionsIntro(): string[] {
  return [
    '# Mozi 事件中心 · 对接手册',
    '',
    '> 给外部系统开发者：如何把 Webhook 推送到 Mozi，以及如何拿到智能体跑完后的最终结果。',
    '',
    '## 推荐三步（先跑脚本）',
    '',
    '1. 向管理员索取：`source_key`、验签头/前缀、来源密钥、站点 Origin，并确认出口 IP 已在本源 IP 策略允许（或 `0.0.0.0` 全放行）。',
    '2. 在事件中心下载/复制「对接脚本」（bash；可附 Python），设置环境变量 `SECRET` 后在本机执行。',
    '3. 脚本会完成入站 HMAC → 拿到 `event_id` → 轮询查结局；看到 `runs[].state=done` 后读 `output`。',
    '',
    '管理员可在来源详情点「一键验通」先确认平台侧签名/IP/路由/查结局可读；**门户自检 IP 与对接方出口 IP 可能不同**，对方仍须跑脚本。',
    '',
    '## 闭环一览',
    '',
    '```text',
    'POST /api/v1/events/in/{source_key}  →  200 { event, event_id, duplicate, routed }',
    '… 平台异步映射、路由、派发智能体 …',
    'GET  /api/v1/events/<event_id>       →  200 eventOutcome（含 runs[].output / runs[].ext）',
    '     Authorization: Bearer <来源密钥>',
    '```',
    '',
    '**平台不提供主动回调对方 URL。** 对接方须用入站应答里的 `event` 编号轮询结局。',
    '',
    '> **IP 策略**：管理员须在事件来源详情配置 IP 策略后，对方才能入站与查结局；支持单 IP、`10.10.*.*` 通配，或用 `0.0.0.0`（不是 CIDR）放行全部 IPv4。未配置或 IP 未命中 allow 时返回 **403**「来源 IP 未在允许范围内」。',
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
      '- 来源 HMAC 密钥（仅在创建/轮换时出示一次；查结局 Bearer 用同一把）',
      '- 平台站点 Origin（拼完整 Webhook URL）',
      '- 确认己方出口 IP 已写入该来源 IP 策略（或管理员已设 `0.0.0.0` 放行）',
      '',
    ]
  }
  return [
    '## 本源身份',
    '',
    '请向平台管理员确认本源密钥（创建或轮换时出示）。**切勿把密钥提交到 Git 或写进公开文档。**',
    '',
    '入站 HMAC 与查结局 Bearer 使用**同一把**来源密钥。出口 IP 须已在本源 IP 策略中允许。',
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
    '- **不要**带平台 `X-API-Key`',
    '',
    '验签：对**原始 body 字节**做 HMAC-SHA256（hex），再按前缀拼到验签头（无前缀则直接放签名串，以管理员配置为准）。',
    '',
    '成功应答关键字段：',
    '',
    '- `event`：平台事件编号（后续查结局用）',
    '- `event_id`：与 `event` 同值的兼容字段',
    '- `routed`：命中的路由 id 列表',
    '- `duplicate`：恒为 false——每请求一次执行一次，重复推送会新建独立事件（external_id 自动追加 `#n` 序号，同单历史按前缀可溯）',
    '',
  ]
}

function outcomeSection(outcomeExampleUrl: string): string[] {
  return [
    '## 2. 查询最终结果（outcome）',
    '',
    `- **方法 / 路径**：\`GET ${docsOutcomePath()}\``,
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
    '| `paused` | 暂停中的 run id 列表（`paused` 状态时有值） |',
    '| `runs[].state` | 见下表 |',
    '| `runs[].output` | 智能体产出正文（`done` 后可读；内容结构由智能体/技能的输出契约决定，常见为 JSON 字符串） |',
    '| `runs[].ext` | 扩展字段（可选，默认 null）；需要机器可读结构时由对接双方约定 |',
    '| `runs[].error` | 失败 / 暂停原因 |',
    '| `runs[].finishedAt` | 终态时间（ISO） |',
    '',
    '### `runs[].state`',
    '',
    '| state | 含义 |',
    '| --- | --- |',
    ...EVENT_OUTCOME_STATE_ROWS.map((r) => `| \`${r.state}\` | ${r.meaning} |`),
    '',
    '### 轮询建议',
    '',
    '1. 入站成功后先隔 **2～5 秒** 再查，之后可指数退避（如 5s → 10s → 20s），设上限。',
    '2. `queued` / `running` 继续轮询；`done` 或 `cancelled` 时停止；`paused` 需人工/业务介入，不要当成成功。',
    '3. 查结局只读，不会触发重跑。若需再跑，再次调用入站即可（每请求一条：会新建独立事件执行，互不影响）。',
    '4. `done` 时解析 `runs[].output`（可能是完整 JSON 字符串，结构由智能体/技能侧的输出契约定义）；为空则稍后再查一次。',
    '',
  ]
}

function curlSection(opts: {
  ingestUrl: string
  outcomeExampleUrl: string
  verifyHeader: string
  verifyPrefix: string
}): string[] {
  const { ingestUrl, outcomeExampleUrl, verifyHeader, verifyPrefix } = opts
  const prefixExpr = verifyPrefix
    ? `PREFIX='${verifyPrefix}'`
    : "PREFIX=''  # 无前缀则留空"
  return [
    '## 3. curl 示例',
    '',
    '### 入站（含 HMAC 计算）',
    '',
    '```bash',
    "BODY='{\"id\":\"demo-1\",\"message\":\"hello from partner\"}'",
    `SECRET='${SOURCE_SECRET_PLACEHOLDER}'`,
    prefixExpr,
    // 兼容 macOS stdin 裸 hex 与「HMAC-SHA256(...)= hex」两种 openssl 输出
    "SIG=$(printf %s \"$BODY\" | openssl dgst -sha256 -hmac \"$SECRET\" | awk '{print $NF}')",
    `curl -sS -X POST '${ingestUrl}' \\`,
    `  -H 'Content-Type: application/json' \\`,
    `  -H '${verifyHeader}: '"\${PREFIX}\${SIG}" \\`,
    '  -d "$BODY"',
    '```',
    '',
    '> 上例中 `SECRET` 为占位。头里放的是 **HMAC 签名**，不是裸密钥。',
    '',
    '### 查结局',
    '',
    '```bash',
    `# 将 <event_id> 换成入站应答里的 event`,
    `curl -sS '${outcomeExampleUrl}' \\`,
    `  -H 'Authorization: Bearer ${SOURCE_SECRET_PLACEHOLDER}'`,
    '```',
    '',
    '期望终态示例（字段可能更多）：',
    '',
    '```json',
    '{',
    '  "event": "<event_id>",',
    '  "routed": ["<route_id>"],',
    '  "paused": [],',
    '  "runs": [{',
    '    "run": "<run_or_trace_id>",',
    '    "rule": "<route_id>",',
    '    "state": "done",',
    '    "attempts": 1,',
    '    "error": null,',
    '    "finishedAt": "2026-12-01T12:00:00Z",',
    '    "output": "<智能体产出正文>",',
    '    "ext": null',
    '  }]',
    '}',
    '```',
    '',
    '> `output` 只是**透传管道**：内容与格式由智能体/技能的**输出契约**决定（例如某技能约定的结论卡 JSON），事件中心不解析、原样返回；格式变更属于技能侧约定，不影响本接口。`ext` 为扩展字段（默认 null），需要机器可读结构时由对接双方另行约定。',
    '',
  ]
}

function troubleshootingSection(): string[] {
  return [
    '## 4. 常见问题',
    '',
    '| 现象 | 可能原因 |',
    '| --- | --- |',
    '| **403**「来源 IP 未在允许范围内」 | 来源未配 IP 策略、出口 IP 未 allow；全放行须用 `0.0.0.0`（不要写 `0.0.0.0/0`） |',
    '| 401 / 验签失败 | 密钥错误、未按 raw body 签名、前缀不一致、把裸密钥塞进了验签头 |',
    '| 查结局 401 | Bearer 缺失/错误；误用了平台 `X-API-Key` |',
    '| 入站成功但无路由 | 映射未发布、type 未命中路由、路由停用 |',
    '| 查结局 404 | event 号错误、用了其它来源密钥 |',
    '| `state=queued` 很久 | 队列/Worker 未领取；继续轮询，勿重复推送 |',
    '| `state=running` 很久 | 智能体仍在执行；继续轮询 |',
    '| `state=paused` | 无人值守卡住或需确认；联系管理员看派发详情 |',
    '| `state=done` 但 output 为空 | 偶发尚未落库完；再查一次；仍空则联系管理员 |',
    '| `state=cancelled` | 派发失败；读 `runs[].error` |',
    '',
    '---',
    '',
    '_由 Mozi 事件中心页面导出。配置交换请使用「导出/导入配置 Markdown」；本文件仅描述 HTTP 对接与结果查询。_',
    '',
  ]
}

/** 平台通用对接手册（不绑定具体来源）。 */
export function buildGenericIntegrationMarkdown(origin = typeof window !== 'undefined' ? window.location.origin : 'https://example.com'): string {
  const sourceKey = '{source_key}'
  const ingestUrl = `${origin}/api/v1/events/in/${sourceKey}`
  const outcomeExampleUrl = docsOutcomeUrl(origin)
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
      verifyPrefix: '{verify_prefix}',
    }),
    ...troubleshootingSection(),
  ].join('\n')
}

/** 某一事件来源的专属对接手册。 */
export function buildSourceIntegrationMarkdown(source: EventIntegrationSourceContext): string {
  const origin = source.origin || (typeof window !== 'undefined' ? window.location.origin : 'https://example.com')
  const ingestUrl = buildIngestUrl(source.source_key, origin)
  const outcomeExampleUrl = docsOutcomeUrl(origin)
  const verifyPrefixLabel = normalizePrefix(source.verify_prefix)
  const verifyPrefix = (source.verify_prefix || '').trim()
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
      verifyPrefix,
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
