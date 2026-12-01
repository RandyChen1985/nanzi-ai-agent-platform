/**
 * 事件来源「配置 Markdown」新建模板与业务预设。
 * 给用户可改的完整 starter，避免空白空想 schema。
 */

export interface EventSourceMdPreset {
  id: string
  label: string
  description: string
  markdown: string
}

const STARTER_MARKDOWN = `---
schema: nanzi.event_source/v1
source_key: my-webhook
name: 我的回调来源
enabled: true
verify:
  header: x-signature
  prefix: null
  secret:
    mode: ref
    hint: missing
mapping:
  external_id: $.id
  type_template: event.default
  subject: null
  summary: $.message
  detail: null
  link: null
routes:
- type_pattern: event.*
  dispatch_mode: direct
  target_agent_id: sys-agent-chat
  priority: 100
  enabled: true
  prompt_template: null
description: 请改成对方系统的真实说明
---

# 使用说明（可删）

1. 改 \`source_key\` / \`name\` 为业务名（创建后标识勿轻易改）。
2. \`mapping\` 按对方 JSON 字段改路径；\`type_template\` 决定路由匹配。
3. \`routes[].target_agent_id\` 改成你要派发的智能体 ID。
4. 点「预览」核对后再创建；映射会进草稿，试投通过后再发布。
`

const ORDER_MARKDOWN = `---
schema: nanzi.event_source/v1
source_key: order-callback
name: 订单回调
enabled: true
verify:
  header: x-signature
  prefix: sha256=
  secret:
    mode: ref
    hint: missing
mapping:
  external_id: $.data.order_id
  type_template: order.{$.data.status}
  subject: $.data.order_id
  summary: $.data.summary
  detail: null
  link: null
routes:
- type_pattern: order.*
  dispatch_mode: direct
  target_agent_id: sys-agent-chat
  priority: 100
  enabled: true
  prompt_template: null
description: 对方系统订单状态回调；业务单号在 data.order_id
---

# 订单回调配置模板

对方报文示例字段：\`data.order_id\`、\`data.status\`、\`data.summary\`。
把 \`target_agent_id\` 换成实际智能体后预览创建。
`

const SIMPLE_JSON_MARKDOWN = `---
schema: nanzi.event_source/v1
source_key: simple-json-hook
name: 简单 JSON 回调
enabled: true
verify:
  header: x-signature
  prefix: null
  secret:
    mode: ref
    hint: missing
mapping:
  external_id: $.id
  type_template: hook.notify
  subject: null
  summary: $.message
  detail: null
  link: null
routes:
- type_pattern: hook.*
  dispatch_mode: direct
  target_agent_id: sys-agent-chat
  priority: 100
  enabled: true
  prompt_template: null
description: 最简 JSON Webhook：id + message
---

# 简单 JSON 回调

适合对方只推 \`{"id":"...","message":"..."}\` 的场景。
`

/** 默认打开「用配置模板」时预填的完整 starter。 */
export function getDefaultEventSourceMdTemplate(): string {
  return STARTER_MARKDOWN
}

/** 业务预设芯片（点一下整份替换）。 */
export const EVENT_SOURCE_MD_PRESETS: EventSourceMdPreset[] = [
  {
    id: 'starter',
    label: '通用起步',
    description: '含注释的完整骨架，改占位符即可',
    markdown: STARTER_MARKDOWN,
  },
  {
    id: 'simple-json',
    label: '简单 JSON 回调',
    description: 'id + message 的最小报文',
    markdown: SIMPLE_JSON_MARKDOWN,
  },
  {
    id: 'order',
    label: '带业务单号的订单事件',
    description: 'order_id / status 路径与 order.* 路由',
    markdown: ORDER_MARKDOWN,
  },
]
