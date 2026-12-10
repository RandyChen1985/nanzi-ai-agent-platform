// 用 Node 真跑 Blob 错误体解析：responseType=blob 时直接读 .detail 必定是 undefined，
// 必须先把 Blob 还原成文本。这里覆盖 JSON Blob、纯文本 Blob 与普通对象。
import assert from 'node:assert/strict'

import { readErrorDetail } from '../../frontend/src/utils/httpErrorDetail.ts'

assert.equal(
  await readErrorDetail(
    new Blob([JSON.stringify({ detail: '目标不是文件，无法下载。' })], {
      type: 'application/json',
    }),
  ),
  '目标不是文件，无法下载。',
  'JSON Blob 必须能取出 detail',
)

assert.equal(
  await readErrorDetail({ detail: '普通对象错误' }),
  '普通对象错误',
  '非 Blob 的 JSON 响应体应保持原行为',
)

assert.equal(
  await readErrorDetail('  纯文本错误  '),
  '纯文本错误',
  '非 JSON 文本应原样返回并去除首尾空白',
)

assert.equal(
  await readErrorDetail(new Blob(['not json'])),
  'not json',
  '纯文本 Blob 也应返回可读信息',
)

assert.equal(await readErrorDetail(null), undefined)
assert.equal(await readErrorDetail(''), undefined)
assert.equal(await readErrorDetail({}), undefined)
assert.equal(await readErrorDetail({ detail: '' }), undefined)

assert.equal(
  await readErrorDetail('<!DOCTYPE html><html><head><title>404 Not Found</title></head><body>404</body></html>'),
  undefined,
  '反代返回的 DOCTYPE HTML 错误页不得直接回显给用户',
)

assert.equal(
  await readErrorDetail(new Blob(['<html><head><title>502 Bad Gateway</title></head><body>nginx</body></html>'], { type: 'text/html' })),
  undefined,
  'Blob 包装的 HTML 错误页应返回 undefined 交由状态码兜底',
)

assert.equal(
  await readErrorDetail(`<div class="err">${'x'.repeat(520)}</div>`),
  undefined,
  '超长含 HTML 标签的错误片段应返回 undefined',
)

assert.equal(
  await readErrorDetail('文件 <report.md> 不存在'),
  '文件 <report.md> 不存在',
  '普通短文本中偶尔出现尖括号仍应保留原文案',
)

// --- responseType: 'arraybuffer'（文本预览用它自己探测编码）的错误体 ---
// 换了 responseType 之后，4xx 的 response.data 从字符串变成 ArrayBuffer：不还原就会
// 丢掉后端写好的 detail，用户只看到「请求失败」。这条是回归护栏。
const jsonBytes = new TextEncoder().encode(JSON.stringify({ detail: '目标不是文件，无法下载。' }))
assert.equal(
  await readErrorDetail(jsonBytes.buffer),
  '目标不是文件，无法下载。',
  'ArrayBuffer 错误体必须能取出 detail',
)

const gbkLikeView = new Uint8Array(new TextEncoder().encode(JSON.stringify({ detail: '编码探测失败' })))
assert.equal(
  await readErrorDetail(gbkLikeView),
  '编码探测失败',
  'TypedArray 视图（带 byteOffset 的切片）同样要能解出 detail',
)

// 带偏移的视图：只应解码视图覆盖的那一段，不能把整个 buffer 都读进来
const padded = new Uint8Array(jsonBytes.length + 8)
padded.set(jsonBytes, 4)
assert.equal(
  await readErrorDetail(padded.subarray(4, 4 + jsonBytes.length)),
  '目标不是文件，无法下载。',
  'subarray 视图必须按其 byteOffset/byteLength 精确解码',
)

assert.equal(await readErrorDetail(new ArrayBuffer(0)), undefined, '空 ArrayBuffer 应返回 undefined')

console.log('HTTP 错误详情提取测试全部通过')
