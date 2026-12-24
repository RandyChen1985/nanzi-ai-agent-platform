import assert from 'node:assert/strict'

import {
  isDefinitiveProtocolUnsupportedStatus,
  resolveModelActionMenuFocusIndex,
  resolveModelApiProtocolProbeVerdict,
  resolveModelApiProtocolSwitch,
} from '../../frontend/src/utils/modelRegistryHelpers.ts'

const result = (status, httpStatus = null) => ({
  status,
  httpStatus,
  elapsedMs: 10,
  message: '',
})
const probe = (chatStatus, chatHttpStatus, responsesStatus, responsesHttpStatus) => ({
  chat_completions: result(chatStatus, chatHttpStatus),
  responses: result(responsesStatus, responsesHttpStatus),
})

assert.equal(isDefinitiveProtocolUnsupportedStatus(404), true)
assert.equal(isDefinitiveProtocolUnsupportedStatus(405), true)
assert.equal(isDefinitiveProtocolUnsupportedStatus(501), true)
assert.equal(isDefinitiveProtocolUnsupportedStatus(400), false)
assert.equal(isDefinitiveProtocolUnsupportedStatus(429), false)
assert.equal(isDefinitiveProtocolUnsupportedStatus(null), false)

// 单边成功 + 另一边是非确定性失败（限流/超时/鉴权/服务端错误）不能被当成协议不支持。
for (const httpStatus of [400, 401, 403, 429, 500, 502, null]) {
  const value = probe('ok', 200, 'error', httpStatus)
  assert.equal(resolveModelApiProtocolSwitch(value), null)
  const verdict = resolveModelApiProtocolProbeVerdict(value, 'chat_completions', false)
  assert.equal(verdict.tone, 'warn')
  assert.equal(verdict.title, '无法判定，协议未更改')
  assert.equal(verdict.switchTo, null)
}

// 只有明确的 404/405/501 才能认定「仅另一种协议可用」并建议切换。
for (const httpStatus of [404, 405, 501]) {
  const chatOnly = probe('ok', 200, 'error', httpStatus)
  assert.equal(resolveModelApiProtocolSwitch(chatOnly), 'chat_completions')
  assert.equal(
    resolveModelApiProtocolProbeVerdict(chatOnly, 'chat_completions', false).title,
    '仅 Chat Completions 可用',
  )
  const responsesOnly = probe('error', httpStatus, 'ok', 200)
  assert.equal(resolveModelApiProtocolSwitch(responsesOnly), 'responses')
  assert.equal(
    resolveModelApiProtocolProbeVerdict(responsesOnly, 'chat_completions', false).title,
    '当前选择与检测结果不一致',
  )
}

const bothOk = probe('ok', 200, 'ok', 200)
assert.equal(resolveModelApiProtocolSwitch(bothOk), null)
assert.equal(
  resolveModelApiProtocolProbeVerdict(bothOk, 'responses', false).title,
  '两种协议都可用',
)

assert.equal(resolveModelApiProtocolSwitch(probe('error', 404, 'error', 404)), null)
assert.equal(
  resolveModelApiProtocolProbeVerdict(probe('error', 404, 'error', 404), 'chat_completions', false)
    .title,
  '两种协议都未通过',
)
assert.equal(
  resolveModelApiProtocolProbeVerdict(probe('error', 401, 'error', 403), 'chat_completions', false)
    .title,
  '无法判定，协议未更改',
)
assert.equal(
  resolveModelApiProtocolProbeVerdict(probe('pending', null, 'queued', null), 'chat_completions', true)
    .tone,
  'info',
)

// 菜单方向键循环（打开菜单后首项先获得焦点，再交给这里计算下一项）。
assert.equal(resolveModelActionMenuFocusIndex('ArrowDown', 0, 3), 1)
assert.equal(resolveModelActionMenuFocusIndex('ArrowDown', 2, 3), 0)
assert.equal(resolveModelActionMenuFocusIndex('ArrowUp', 0, 3), 2)
assert.equal(resolveModelActionMenuFocusIndex('Home', 2, 3), 0)
assert.equal(resolveModelActionMenuFocusIndex('End', 0, 3), 2)
assert.equal(resolveModelActionMenuFocusIndex('ArrowDown', -1, 3), 0)
assert.equal(resolveModelActionMenuFocusIndex('ArrowUp', -1, 3), 2)
assert.equal(resolveModelActionMenuFocusIndex('Tab', 0, 3), null)
assert.equal(resolveModelActionMenuFocusIndex('ArrowDown', 0, 0), null)

console.log('ok')
