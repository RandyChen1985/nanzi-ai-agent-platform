// 宿主业务上下文合并与回执的行为测试（Node 真跑纯函数）。
//
// 调试台点击「注入 UPDATE_CONTEXT」后之所以「没感觉」，是因为组件端只把内容合并进
// injectedContext，没有回执；而身份/权限字段还会被静默剔除。这里锁定两件事：
//   1. 合并语义与安全过滤保持不变（身份字段递归剔除，业务字段保留，运行时字段不进业务上下文）；
//   2. 合并结果能说清楚「哪些路径生效、哪些路径被忽略」，供回执给宿主/调试台展示。
import assert from 'node:assert/strict'

import {
  buildContextUpdatedAck,
  mergeEmbedBusinessContext,
} from '../../frontend/src/utils/embedBusinessContext.ts'

const PREVIOUS = {
  device_type: '桌面端(大屏幕)',
  business_context: {
    ticket_id: 'OLD-1',
    account: { id: 'acc-1' },
  },
}

// --- 1. 嵌套 business_context + 直接业务字段：浅合并保留旧 key，结果可列出生效路径 ---
{
  const merged = mergeEmbedBusinessContext(PREVIOUS, {
    business_context: { ticket_id: 'INC-1001', current_page: 'ticket-detail' },
    priority: 'high',
  })

  assert.deepEqual(merged.context.business_context, {
    ticket_id: 'INC-1001',
    account: { id: 'acc-1' },
    current_page: 'ticket-detail',
    priority: 'high',
  })
  assert.equal(merged.context.device_type, '桌面端(大屏幕)')
  assert.deepEqual([...merged.appliedKeys].sort(), [
    'business_context.current_page',
    'business_context.priority',
    'business_context.ticket_id',
  ])
  assert.deepEqual(merged.ignoredKeys, [])
  // 不能原地修改调用方传入的旧上下文（否则回执与下一次合并会互相污染）
  assert.notEqual(merged.context, PREVIOUS)
  assert.notEqual(merged.context.business_context, PREVIOUS.business_context)
  assert.deepEqual(PREVIOUS.business_context, {
    ticket_id: 'OLD-1',
    account: { id: 'acc-1' },
  })
}

// --- 2. 身份/权限/令牌字段递归剔除，并报告被忽略的路径 ---
{
  const merged = mergeEmbedBusinessContext(
    { business_context: { page: 'home' } },
    {
      business_context: {
        ticket_id: 'INC-1001',
        user: 'alice',
        user_id: 7,
        meta: { role: 'admin', ok: true },
        items: [{ name: 'a', token: 'secret' }],
      },
    },
  )

  assert.deepEqual(merged.context.business_context, {
    page: 'home',
    ticket_id: 'INC-1001',
    meta: { ok: true },
    items: [{ name: 'a' }],
  })
  assert.deepEqual([...merged.appliedKeys].sort(), [
    'business_context.items',
    'business_context.meta',
    'business_context.ticket_id',
  ])
  assert.deepEqual([...merged.ignoredKeys].sort(), [
    'business_context.items[0].token',
    'business_context.meta.role',
    'business_context.user',
    'business_context.user_id',
  ])
  // 被忽略的值既不能进入上下文，也不能出现在回执里（回执只带字段路径）
  assert.equal(JSON.stringify(merged.context).includes('secret'), false)
  assert.equal(JSON.stringify(merged.ignoredKeys).includes('secret'), false)
}

// --- 3. 大小写/空白变体的保留字段同样要被识别 ---
{
  const merged = mergeEmbedBusinessContext({}, {
    business_context: { ' User_Name ': 'alice', 'Access_Token ': 'x', ticket_id: 'T-1' },
  })
  assert.deepEqual(merged.context.business_context, { ticket_id: 'T-1' })
  assert.deepEqual([...merged.ignoredKeys].sort(), [
    'business_context. User_Name ',
    'business_context.Access_Token ',
  ])
}

// --- 4. 运行时字段写顶层、不混进 business_context，但算作生效路径 ---
{
  const merged = mergeEmbedBusinessContext(PREVIOUS, {
    device_type: '移动端(小屏幕)',
    display_hint: '窄屏排版优化',
    business_context: { page: 'x' },
  })
  assert.equal(merged.context.device_type, '移动端(小屏幕)')
  assert.equal(merged.context.display_hint, '窄屏排版优化')
  assert.deepEqual(merged.context.business_context, {
    ticket_id: 'OLD-1',
    account: { id: 'acc-1' },
    page: 'x',
  })
  assert.deepEqual([...merged.appliedKeys].sort(), [
    'business_context.page',
    'device_type',
    'display_hint',
  ])
}

// --- 5. 非法整体 payload / business_context 类型不对：不崩、保留旧上下文、给出原因 ---
{
  const unchanged = mergeEmbedBusinessContext(PREVIOUS, 'not-an-object')
  assert.deepEqual(unchanged.context, PREVIOUS)
  assert.deepEqual(unchanged.appliedKeys, [])
  assert.deepEqual(unchanged.ignoredKeys, [])

  const badNested = mergeEmbedBusinessContext(PREVIOUS, {
    business_context: 'not-an-object',
    page: 'x',
  })
  assert.equal(badNested.context.business_context.page, 'x')
  assert.deepEqual(badNested.appliedKeys, ['business_context.page'])
  assert.deepEqual(badNested.ignoredKeys, ['business_context'])

  const arrayPayload = mergeEmbedBusinessContext(PREVIOUS, [{ ticket_id: 'T-1' }])
  assert.deepEqual(arrayPayload.context, PREVIOUS)
  assert.deepEqual(arrayPayload.appliedKeys, [])
}

// --- 6. 回执协议：ok / 字段列表 / 失败原因 ---
{
  assert.deepEqual(
    buildContextUpdatedAck('UPDATE_CONTEXT', {
      appliedKeys: ['business_context.ticket_id'],
      ignoredKeys: ['business_context.user_id'],
    }),
    {
      type: 'CONTEXT_UPDATED',
      via: 'UPDATE_CONTEXT',
      ok: true,
      applied_keys: ['business_context.ticket_id'],
      ignored_keys: ['business_context.user_id'],
    },
  )

  const bad = buildContextUpdatedAck('SYNC_STATE', null, 'invalid_payload')
  assert.deepEqual(bad, {
    type: 'CONTEXT_UPDATED',
    via: 'SYNC_STATE',
    ok: false,
    reason: 'invalid_payload',
    applied_keys: [],
    ignored_keys: [],
  })
}

console.log('embed_business_context: all assertions passed')
