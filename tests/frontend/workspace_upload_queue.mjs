// 上传队列引擎的运行时行为测试：直接加载真实实现，不复制逻辑。
//
// 为什么必须是行为测试而不是源码字符串断言：并发上限、速率窗口、取消后释放槽位
// 这类时序语义，静态断言完全看不出来。这里注入假上传函数与假时钟，把时间轴握在手里。
import assert from 'node:assert/strict'

import { createWorkspaceUploadQueue, shouldAutoDismissUploads } from '../../frontend/src/utils/workspaceUploadQueue.ts'

let passed = 0
const check = (name, fn) => {
  fn()
  passed += 1
  console.log(`  ✓ ${name}`)
}

/** 造一个手动控制完成时机的假上传函数。 */
function makeUploader() {
  const calls = []
  const upload = (file, options) =>
    new Promise((resolve, reject) => {
      calls.push({ file, options, resolve, reject })
    })
  return { upload, calls }
}

/** 把定时器换成手动推进的假实现，避免测试依赖真实时间。 */
function makeClock() {
  let now = 0
  const timers = new Map()
  let seq = 0
  return {
    now: () => now,
    setTimer: (fn, ms) => {
      const id = ++seq
      timers.set(id, { fn, ms, nextAt: now + ms })
      return id
    },
    clearTimer: (id) => { timers.delete(id) },
    advance: (ms) => {
      now += ms
      for (const timer of [...timers.values()]) timer.nextAt = now + timer.ms
      for (const timer of [...timers.values()]) timer.fn()
    },
  }
}

const fakeFile = (name, size) => ({ name, size, type: 'application/octet-stream' })
const fileAt = (queue, index) => queue.snapshot().tasks[index]
const flush = async () => {
  for (let i = 0; i < 5; i += 1) await Promise.resolve()
}

// --- 1. 并发上限与补位 ---
{
  const clock = makeClock()
  const { upload, calls } = makeUploader()
  const queue = createWorkspaceUploadQueue({
    upload, now: clock.now, setTimer: clock.setTimer, clearTimer: clock.clearTimer,
  })

  queue.enqueue(
    [fakeFile('a.bin', 100), fakeFile('b.bin', 100), fakeFile('c.bin', 100), fakeFile('d.bin', 100), fakeFile('e.bin', 100)],
    '/ws',
  )

  check('并发上限为 3，只启动前 3 个', () => {
    assert.equal(calls.length, 3)
    assert.deepEqual(calls.map((c) => c.file.name), ['a.bin', 'b.bin', 'c.bin'])
  })

  check('未启动的任务处于 queued，已启动的处于 transferring', () => {
    const byName = Object.fromEntries(queue.snapshot().tasks.map((t) => [t.name, t.status]))
    assert.equal(byName['a.bin'], 'transferring')
    assert.equal(byName['d.bin'], 'queued')
  })

  check('目标目录逐任务携带', () => {
    assert.equal(calls[0].options.parentPath, '/ws')
  })

  calls[0].options.onCommit()
  calls[0].resolve({ data: { data: { name: 'a.bin', stored_name: 'a_1a2b.bin', size: 100 } } })
  await flush()

  check('任务完成后释放槽位并补位启动下一个', () => {
    assert.equal(calls.length, 4)
    assert.equal(calls[3].file.name, 'd.bin')
  })

  queue.destroy()
}

// --- 2. 阶段状态：传输结束必须进入 committing，而不是直接 done ---
{
  const clock = makeClock()
  const { upload, calls } = makeUploader()
  const queue = createWorkspaceUploadQueue({
    upload, now: clock.now, setTimer: clock.setTimer, clearTimer: clock.clearTimer,
  })
  queue.enqueue([fakeFile('big.pdf', 1000)], '/ws')

  calls[0].options.onProgress({ loaded: 400, total: 1000 })
  clock.advance(400)

  check('传输中进度按 loaded/total 计算', () => {
    const task = fileAt(queue, 0)
    assert.equal(task.status, 'transferring')
    assert.equal(task.percent, 40)
    assert.equal(task.loadedBytes, 400)
  })

  calls[0].options.onCommit()

  check('请求体发完后进入 committing（服务端写入中）', () => {
    assert.equal(fileAt(queue, 0).status, 'committing')
  })

  check('committing 阶段保持 100% 且不再显示剩余时间', () => {
    const task = fileAt(queue, 0)
    assert.equal(task.percent, 100)
    assert.equal(task.remainingSeconds, null)
  })

  calls[0].resolve({ data: { data: { name: 'big.pdf', stored_name: 'big_9f8e.pdf', size: 1000 } } })
  await flush()

  check('成功后落盘名回填到任务（供 UI 解释重名后缀）', () => {
    const task = fileAt(queue, 0)
    assert.equal(task.status, 'done')
    assert.equal(task.storedName, 'big_9f8e.pdf')
  })

  queue.destroy()
}

// --- 3. 速率滑动窗口 ---
{
  const clock = makeClock()
  const { upload, calls } = makeUploader()
  const queue = createWorkspaceUploadQueue({
    upload, now: clock.now, setTimer: clock.setTimer, clearTimer: clock.clearTimer,
  })
  queue.enqueue([fakeFile('x.bin', 10_000_000)], '/ws')

  calls[0].options.onProgress({ loaded: 1_000_000, total: 10_000_000 })
  clock.advance(400)

  check('首个进度样本不虚报速率', () => {
    assert.equal(fileAt(queue, 0).speedBps, null)
  })

  calls[0].options.onProgress({ loaded: 3_000_000, total: 10_000_000 })
  clock.advance(400)

  check('第二个样本给出滑动窗口平均速率（2MB / 0.4s）', () => {
    assert.equal(fileAt(queue, 0).speedBps, 5_000_000)
  })

  check('给出剩余时间估算（7MB / 5MBps ≈ 2s）', () => {
    assert.equal(fileAt(queue, 0).remainingSeconds, 2)
  })

  queue.destroy()
}

// --- 4. 取消 ---
{
  const clock = makeClock()
  const { upload, calls } = makeUploader()
  const queue = createWorkspaceUploadQueue({
    upload, now: clock.now, setTimer: clock.setTimer, clearTimer: clock.clearTimer,
  })
  const [task] = queue.enqueue(
    [fakeFile('a.bin', 10), fakeFile('b.bin', 10), fakeFile('c.bin', 10), fakeFile('d.bin', 10)],
    '/ws',
  )

  check('取消时把 AbortSignal 传给上传函数', () => {
    assert.ok(calls[0].options.signal)
    assert.equal(calls[0].options.signal.aborted, false)
  })

  queue.cancel(task.id)

  check('取消后 signal 已中止', () => {
    assert.equal(calls[0].options.signal.aborted, true)
  })

  check('取消立即释放槽位并补位启动 d.bin', () => {
    assert.equal(calls.length, 4)
    assert.equal(calls[3].file.name, 'd.bin')
  })

  check('取消是终态', () => {
    assert.equal(queue.snapshot().tasks.find((t) => t.id === task.id).status, 'canceled')
  })

  queue.destroy()
}

// --- 5. 失败与重试 ---
{
  const clock = makeClock()
  const { upload, calls } = makeUploader()
  const queue = createWorkspaceUploadQueue({
    upload, now: clock.now, setTimer: clock.setTimer, clearTimer: clock.clearTimer,
  })
  const [task] = queue.enqueue([fakeFile('a.bin', 10)], '/ws')

  calls[0].options.onCommit()
  calls[0].reject({ response: { status: 413, data: { detail: '文件大小超出 200MB 上限' } } })
  await flush()

  check('失败任务保留服务端 detail 文案', () => {
    const t = fileAt(queue, 0)
    assert.equal(t.status, 'failed')
    assert.equal(t.error, '文件大小超出 200MB 上限')
  })

  queue.retry(task.id)

  check('重试重新回到 transferring 并重新调用上传', () => {
    assert.equal(fileAt(queue, 0).status, 'transferring')
    assert.equal(calls.length, 2)
    assert.equal(calls[1].file.name, 'a.bin')
  })

  queue.destroy()
}

// --- 6. 前端预检：超限不入队发起请求 ---
{
  const clock = makeClock()
  const { upload, calls } = makeUploader()
  const queue = createWorkspaceUploadQueue({
    upload, now: clock.now, setTimer: clock.setTimer, clearTimer: clock.clearTimer, maxBytes: 1000,
  })
  queue.enqueue([fakeFile('huge.bin', 2000)], '/ws')

  check('超限任务被标记 failed 且不发起请求', () => {
    assert.equal(calls.length, 0)
    const t = fileAt(queue, 0)
    assert.equal(t.status, 'failed')
    assert.match(t.error, /上限/)
  })

  check('超限任务重试后仍被拦截', () => {
    queue.retry(fileAt(queue, 0).id)
    assert.equal(calls.length, 0)
    assert.equal(fileAt(queue, 0).status, 'failed')
  })

  queue.destroy()
}

// --- 7. 汇总与活动判定 ---
{
  const clock = makeClock()
  const { upload, calls } = makeUploader()
  const queue = createWorkspaceUploadQueue({
    upload, now: clock.now, setTimer: clock.setTimer, clearTimer: clock.clearTimer,
  })
  queue.enqueue([fakeFile('a.bin', 100), fakeFile('b.bin', 300)], '/ws')

  check('汇总统计总数与总字节', () => {
    const agg = queue.snapshot().aggregate
    assert.equal(agg.total, 2)
    assert.equal(agg.totalBytes, 400)
    assert.equal(agg.done, 0)
    assert.equal(agg.active, true)
  })

  calls[0].options.onProgress({ loaded: 100, total: 100 })
  calls[0].options.onCommit()
  calls[0].resolve({ data: { data: { name: 'a.bin', stored_name: 'a_1.bin' } } })
  await flush()

  queue.cancel(fileAt(queue, 1).id)

  check('全部进入终态后 active 为 false（据此触发一次目录刷新）', () => {
    assert.equal(queue.snapshot().aggregate.active, false)
  })

  check('汇总区分成功与取消数', () => {
    const agg = queue.snapshot().aggregate
    assert.equal(agg.done, 1)
    assert.equal(agg.canceled, 1)
  })

  check('clearFinished 移除全部终态任务', () => {
    queue.clearFinished()
    assert.equal(queue.snapshot().tasks.length, 0)
  })

  queue.destroy()
}

// --- 8. 订阅与销毁 ---
{
  const clock = makeClock()
  const { upload } = makeUploader()
  const queue = createWorkspaceUploadQueue({
    upload, now: clock.now, setTimer: clock.setTimer, clearTimer: clock.clearTimer,
  })
  let notifications = 0
  queue.subscribe(() => { notifications += 1 })
  queue.enqueue([fakeFile('a.bin', 10)], '/ws')

  check('入队即通知订阅者', () => {
    assert.ok(notifications > 0)
  })

  const before = notifications
  queue.destroy()
  queue.enqueue([fakeFile('z.bin', 10)], '/ws')

  check('destroy 后不再通知订阅者', () => {
    assert.equal(notifications, before)
  })
}

// --- 9. 边界：0 字节文件不应被算成 0% 而卡住 ---
{
  const clock = makeClock()
  const { upload, calls } = makeUploader()
  const queue = createWorkspaceUploadQueue({
    upload, now: clock.now, setTimer: clock.setTimer, clearTimer: clock.clearTimer,
  })
  queue.enqueue([fakeFile('empty.txt', 0)], '/ws')
  calls[0].resolve({ data: { data: { name: 'empty.txt', stored_name: 'empty_ab.bin' } } })
  await flush()

  check('0 字节文件完成后为 100% 而不是 0%', () => {
    assert.equal(fileAt(queue, 0).percent, 100)
    assert.equal(fileAt(queue, 0).status, 'done')
  })

  queue.destroy()
}

// --- 10. 面板自动清除判定：只有「全部成功」才允许自动消失 ---
// 这条产品规则的代价很高：一旦误判，失败条目会在用户重试前被静默清掉、
// 「已取消，可能已保存」的提示也会一起消失。所以逐种终态组合都钉死。
{
  const agg = (over) => ({
    total: 1, done: 1, failed: 0, canceled: 0,
    totalBytes: 1, loadedBytes: 1, active: false, ...over,
  })

  check('全部成功时允许自动清除面板', () => {
    assert.equal(shouldAutoDismissUploads(agg({ total: 3, done: 3 })), true)
  })

  check('仍有任务在途时不自动清除', () => {
    assert.equal(shouldAutoDismissUploads(agg({ active: true })), false)
  })

  check('存在失败任务时不自动清除（失败条目要留给用户重试）', () => {
    assert.equal(shouldAutoDismissUploads(agg({ total: 2, done: 1, failed: 1 })), false)
  })

  check('存在取消任务时不自动清除（要让用户看到「可能已保存」）', () => {
    assert.equal(shouldAutoDismissUploads(agg({ total: 2, done: 1, canceled: 1 })), false)
  })

  check('全部取消时不自动清除', () => {
    assert.equal(shouldAutoDismissUploads(agg({ total: 1, done: 0, canceled: 1 })), false)
  })

  check('空队列不自动清除（避免清除动作空转）', () => {
    assert.equal(shouldAutoDismissUploads(agg({ total: 0, done: 0, loadedBytes: 0, totalBytes: 0 })), false)
  })
}

// --- 10b. 与真实队列快照对接：手造 aggregate 的字段名可能与 snapshot 漂移 ---
{
  const clock = makeClock()
  const { upload, calls } = makeUploader()
  const queue = createWorkspaceUploadQueue({
    upload, now: clock.now, setTimer: clock.setTimer, clearTimer: clock.clearTimer,
  })

  queue.enqueue([fakeFile('a.txt', 10), fakeFile('b.txt', 20)], '/ws')
  calls[0].resolve({ data: { data: { name: 'a.txt' } } })
  calls[1].resolve({ data: { data: { name: 'b.txt' } } })
  await flush()

  check('真实队列全部成功后判定为可自动清除', () => {
    assert.equal(shouldAutoDismissUploads(queue.snapshot().aggregate), true)
  })

  queue.enqueue([fakeFile('c.txt', 30)], '/ws')
  calls[2].reject(new Error('boom'))
  await flush()

  check('真实队列出现失败后判定为不可自动清除', () => {
    assert.equal(shouldAutoDismissUploads(queue.snapshot().aggregate), false)
  })

  queue.destroy()
}

// --- 11. 预检失败不占并发槽：前 N 个超限文件不得拖死其后的合法文件 ---
{
  const clock = makeClock()
  const { upload, calls } = makeUploader()
  const queue = createWorkspaceUploadQueue({
    upload, now: clock.now, setTimer: clock.setTimer, clearTimer: clock.clearTimer,
    concurrency: 3, maxBytes: 100,
  })

  queue.enqueue([
    fakeFile('big1.bin', 200),
    fakeFile('big2.bin', 200),
    fakeFile('big3.bin', 200),
    fakeFile('ok.txt', 10),
  ], '/ws')

  check('超限项预检失败后合法文件仍发起请求（不占并发槽）', () => {
    assert.equal(calls.length, 1)
    assert.equal(calls[0].file.name, 'ok.txt')
    assert.equal(queue.snapshot().aggregate.failed, 3)
  })

  calls[0].resolve({ data: { data: { name: 'ok.txt' } } })
  await flush()

  check('合法文件完成后队列退出 active，不会永久卡在「上传中…」', () => {
    const snap = queue.snapshot()
    assert.equal(snap.aggregate.done, 1)
    assert.equal(snap.aggregate.failed, 3)
    assert.equal(snap.aggregate.active, false)
  })

  queue.destroy()
}


// --- 12. 快照指纹：状态变化不能被漏推（committing → canceled 曾同名碰撞） ---
{
  const clock = makeClock()
  const { upload, calls } = makeUploader()
  const queue = createWorkspaceUploadQueue({
    upload, now: clock.now, setTimer: clock.setTimer, clearTimer: clock.clearTimer,
  })
  let notifications = 0
  queue.subscribe(() => { notifications += 1 })
  queue.enqueue([fakeFile('big.bin', 1000)], '/ws')

  calls[0].options.onProgress({ loaded: 1000, total: 1000 })
  calls[0].options.onCommit()
  const before = notifications
  queue.cancel('upload_1')

  check('写好盘（committing 100%）时取消，订阅者必须收到通知', () => {
    assert.equal(fileAt(queue, 0).status, 'canceled')
    assert.ok(notifications > before, '状态从 committing 变成 canceled 却没通知订阅者')
  })

  check('进度事件本身不再逐条推 UI（刷新交给 400ms 定时器）', () => {
    const pending = notifications
    calls[0]?.options?.onProgress?.({ loaded: 1, total: 1000 })
    assert.equal(notifications, pending, '进度事件不应直接推 UI')
  })

  queue.destroy()
}

// --- 13. 大文件夹：任务上千时面板只需要前 N 条（可见列表在视图层截断） ---
{
  const clock = makeClock()
  const { upload } = makeUploader()
  const queue = createWorkspaceUploadQueue({
    upload, now: clock.now, setTimer: clock.setTimer, clearTimer: clock.clearTimer,
  })
  const many = Array.from({ length: 300 }, (_, i) => fakeFile(`f${i}.txt`, 10))
  queue.enqueue(many, '/ws')

  check('300 个文件入队：快照仍完整（截断只发生在渲染层）', () => {
    assert.equal(queue.snapshot().tasks.length, 300)
    assert.equal(queue.snapshot().aggregate.total, 300)
  })

  queue.destroy()
}

console.log(`工作空间上传队列行为测试全部通过（${passed} 项）`)
