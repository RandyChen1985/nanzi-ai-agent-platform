/**
 * 真跑 KnowledgeBaseManagement 的 fetchDatasets / fetchLibraryList 片段：
 * 连接代数与请求序号是竞态修复的唯一保护，串成字符串断言看不到“旧响应后到”
 * 时到底谁写了状态。
 *
 * 不启动 Vue / 浏览器：抽取页面的连接失败 helper 与两个列表函数，使用可控
 * deferred axios mock 驱动真实实现。
 */
const assert = require('node:assert/strict')
const fs = require('node:fs')
const path = require('node:path')

const ROOT = path.resolve(__dirname, '../..')
const PAGE = path.join(ROOT, 'frontend/src/views/KnowledgeBaseManagement.vue')
const esbuild = require(require.resolve('esbuild', { paths: [path.join(ROOT, 'frontend')] }))

const source = fs.readFileSync(PAGE, 'utf8')
const pageScript = source.slice(source.indexOf('<script setup lang="ts">'), source.indexOf('</script>'))

function slice(startMarker, endMarker) {
  const start = pageScript.indexOf(startMarker)
  const end = pageScript.indexOf(endMarker, start)
  assert.ok(start >= 0, `找不到片段：${startMarker}`)
  assert.ok(end > start, `找不到片段终点：${endMarker}`)
  return pageScript.slice(start, end)
}

const requestCode = [
  slice('let datasetRequestSeq = 0', 'const retryConnection = async'),
  slice('const fetchDatasets = async', '// 只读部门目录'),
].join('\n')
const js = esbuild.transformSync(requestCode, { loader: 'ts', format: 'cjs', target: 'node18' }).code
const libraryCode = [
  requestCode,
  'let libraryRequestSeq = 0',
  slice('const fetchLibraryList = async', 'const onLibraryQueryInput'),
].join('\n')
const libraryJs = esbuild.transformSync(libraryCode, { loader: 'ts', format: 'cjs', target: 'node18' }).code

function deferred() {
  let resolve
  let reject
  const promise = new Promise((ok, fail) => {
    resolve = ok
    reject = fail
  })
  return { promise, resolve, reject }
}

function makeHarness(initialStatus = 'connected') {
  const state = {
    isKnowledgeEnabled: { value: true },
    datasets: { value: [{ id: 'old' }] },
    engineStatus: { value: initialStatus },
    loading: { value: false },
    errorMessage: { value: '' },
    selectedDataset: { value: null },
    selectedType: { value: null },
    selectedId: { value: '' },
    listScope: { value: null },
  }
  const calls = []
  const effects = { quotas: 0, recent: 0, overview: 0 }
  const axios = {
    get(url, config) {
      assert.equal(url, '/api/portal/ragflow/datasets')
      const d = deferred()
      calls.push({ config, ...d })
      return d.promise
    },
  }
  const factory = new Function(
    'isKnowledgeEnabled', 'datasets', 'engineStatus', 'loading', 'errorMessage',
    'axios', 'apiData', 'listScope', 'fetchLibraryList', 'loadOwnedDatasetQuota',
    'loadRecentVisits', 'selectedType', 'selectedId', 'selectedDataset', 'showOverview',
    'extractError',
    `${js}
     return {
       fetchDatasets,
       snapshot: () => ({ connectionAttempt, datasetRequestSeq }),
     }`,
  )
  const api = factory(
    state.isKnowledgeEnabled,
    state.datasets,
    state.engineStatus,
    state.loading,
    state.errorMessage,
    axios,
    (response) => response.data.data,
    state.listScope,
    () => {},
    () => { effects.quotas += 1 },
    () => { effects.recent += 1 },
    state.selectedType,
    state.selectedId,
    state.selectedDataset,
    () => { effects.overview += 1 },
    (err) => err?.message || String(err),
  )
  return { state, calls, effects, ...api }
}

function makeLibraryHarness(initialStatus = 'connected') {
  const state = {
    isKnowledgeEnabled: { value: true },
    datasets: { value: [{ id: 'old-dataset' }] },
    engineStatus: { value: initialStatus },
    loading: { value: false },
    errorMessage: { value: '' },
    selectedDataset: { value: null },
    selectedType: { value: null },
    selectedId: { value: '' },
    listScope: { value: 'all' },
    libraryLoading: { value: false },
    libraryPage: { value: 1 },
    libraryPageSize: { value: 20 },
    librarySort: { value: 'updated' },
    libraryQuery: { value: '' },
    libraryScope: { value: 'all' },
    recentIds: { value: [] },
    libraryRows: { value: [{ id: 'old-row' }] },
    libraryTotal: { value: 1 },
  }
  const calls = []
  const toasts = []
  const axios = {
    get(url, config) {
      assert.equal(url, '/api/portal/ragflow/datasets')
      const d = deferred()
      calls.push({ config, ...d })
      return d.promise
    },
  }
  const factory = new Function(
    'isKnowledgeEnabled', 'datasets', 'engineStatus', 'loading', 'errorMessage',
    'axios', 'apiData', 'listScope', 'loadOwnedDatasetQuota', 'loadRecentVisits',
    'selectedType', 'selectedId', 'selectedDataset', 'showOverview', 'extractError',
    'libraryLoading', 'libraryPage', 'libraryPageSize', 'librarySort', 'libraryQuery',
    'libraryScope', 'recentIds', 'libraryRows', 'libraryTotal', 'showToast',
    `${libraryJs}
     return { fetchDatasets, fetchLibraryList }`,
  )
  const api = factory(
    state.isKnowledgeEnabled,
    state.datasets,
    state.engineStatus,
    state.loading,
    state.errorMessage,
    axios,
    (response) => response.data.data,
    state.listScope,
    () => {},
    () => {},
    state.selectedType,
    state.selectedId,
    state.selectedDataset,
    () => {},
    (err) => err?.message || String(err),
    state.libraryLoading,
    state.libraryPage,
    state.libraryPageSize,
    state.librarySort,
    state.libraryQuery,
    state.libraryScope,
    state.recentIds,
    state.libraryRows,
    state.libraryTotal,
    (message, type) => { toasts.push({ message, type }) },
  )
  return { state, calls, toasts, ...api }
}

async function flush() {
  await Promise.resolve()
  await Promise.resolve()
}

async function run() {
  // 1. 已确认连接后的刷新不能掉回 checking；响应未回来时仍保留原工作台数据
  {
    const h = makeHarness('connected')
    const promise = h.fetchDatasets(true)
    assert.equal(h.state.engineStatus.value, 'connected', 'connected 刷新应保留工作台')
    assert.equal(h.state.loading.value, true)
    assert.equal(h.calls.length, 1)
    assert.equal(h.calls[0].config.params.refresh, 1)
    h.calls[0].resolve({ data: { data: [{ id: 'new' }] } })
    await promise
    assert.equal(h.state.engineStatus.value, 'connected')
    assert.equal(h.state.loading.value, false)
    assert.deepEqual(h.state.datasets.value.map((d) => d.id), ['new'])
    assert.equal(h.effects.quotas, 1)
    assert.equal(h.effects.recent, 1)
  }

  // 2. 初次/断连重试才进入 checking
  {
    const h = makeHarness('disconnected')
    const promise = h.fetchDatasets(true)
    assert.equal(h.state.engineStatus.value, 'checking', '断连重试应进入 checking')
    h.calls[0].resolve({ data: { data: [], stale: false } })
    await promise
    assert.equal(h.state.engineStatus.value, 'connected')
  }

  // 3. 旧请求的 stale 响应后到，不得把新请求已经恢复的连接改回断连
  {
    const h = makeHarness('connected')
    const older = h.fetchDatasets(true)
    const newer = h.fetchDatasets(true)
    assert.equal(h.state.engineStatus.value, 'connected')
    h.calls[1].resolve({ data: { data: [{ id: 'fresh' }], stale: false } })
    await newer
    assert.equal(h.state.engineStatus.value, 'connected')
    assert.equal(h.state.loading.value, false)
    h.calls[0].resolve({ data: { data: [{ id: 'old' }], stale: true } })
    await older
    assert.equal(h.state.engineStatus.value, 'connected', '旧 stale 响应不能覆盖新连接状态')
    assert.deepEqual(h.state.datasets.value.map((d) => d.id), ['fresh'])
    assert.equal(h.state.errorMessage.value, '')
    assert.equal(h.state.loading.value, false)
  }

  // 4. 旧请求的失败也不能覆盖新请求的成功；旧请求 finally 不得提前关 loading
  {
    const h = makeHarness('connected')
    const older = h.fetchDatasets(true)
    const newer = h.fetchDatasets(true)
    h.calls[0].reject(new Error('old timeout'))
    await older
    assert.equal(h.state.engineStatus.value, 'connected')
    assert.equal(h.state.loading.value, true, '旧请求收尾不能把新请求的 loading 关掉')
    h.calls[1].resolve({ data: { data: [{ id: 'latest' }], stale: false } })
    await newer
    assert.equal(h.state.engineStatus.value, 'connected')
    assert.equal(h.state.loading.value, false)
    assert.equal(h.state.errorMessage.value, '')
  }

  // 5. 最新请求 stale / 失败才进入断连；stale 快照不会写入 datasets
  {
    const h = makeHarness('connected')
    const p = h.fetchDatasets(true)
    h.calls[0].resolve({ data: { data: [{ id: 'cached' }], stale: true } })
    await p
    assert.equal(h.state.engineStatus.value, 'disconnected')
    assert.match(h.state.errorMessage.value, /RAGFlow/)
    assert.deepEqual(h.state.datasets.value.map((d) => d.id), ['old'])
    assert.equal(h.state.loading.value, false)
  }
  {
    const h = makeHarness('connected')
    const p = h.fetchDatasets(true)
    h.calls[0].reject(new Error('offline'))
    await p
    assert.equal(h.state.engineStatus.value, 'disconnected')
    assert.equal(h.state.errorMessage.value, 'offline')
    assert.equal(h.state.loading.value, false)
  }

  // 6. 断连状态下重试失败仍停在 disconnected（checking -> disconnected）
  {
    const h = makeHarness('disconnected')
    const p = h.fetchDatasets(true)
    assert.equal(h.state.engineStatus.value, 'checking')
    h.calls[0].reject(new Error('still offline'))
    await p
    assert.equal(h.state.engineStatus.value, 'disconnected')
  }

  // 7. 置为禁用后的早退也不能被更早的响应改回 connected
  {
    const h = makeHarness('connected')
    const older = h.fetchDatasets(true)
    h.state.isKnowledgeEnabled.value = false
    await h.fetchDatasets(true)
    assert.equal(h.state.engineStatus.value, 'disconnected')
    h.calls[0].resolve({ data: { data: [{ id: 'stale-after-disable' }], stale: false } })
    await older
    assert.equal(h.state.engineStatus.value, 'disconnected', '禁用后旧响应不能重新打开工作台')
    assert.deepEqual(h.state.datasets.value, [], '禁用早退应清空旧数据')
  }

  // 8.「全部知识库」数据源自己的 stale 响应也要进入断连，并清掉旧库行
  {
    const h = makeLibraryHarness('connected')
    const p = h.fetchLibraryList()
    assert.equal(h.state.libraryLoading.value, true)
    h.calls[0].resolve({ data: { data: [{ id: 'stale-row' }], total: 1, stale: true } })
    await p
    assert.equal(h.state.engineStatus.value, 'disconnected')
    assert.match(h.state.errorMessage.value, /RAGFlow/)
    assert.deepEqual(h.state.libraryRows.value, [])
    assert.equal(h.state.libraryTotal.value, 0)
    assert.equal(h.state.libraryLoading.value, false)
    assert.deepEqual(h.state.datasets.value.map((d) => d.id), ['old-dataset'])
  }

  // 9.「全部知识库」普通失败也进断连；不能只弹 toast 还继续展示旧工作台
  {
    const h = makeLibraryHarness('connected')
    const p = h.fetchLibraryList()
    h.calls[0].reject(new Error('list offline'))
    await p
    assert.equal(h.state.engineStatus.value, 'disconnected')
    assert.equal(h.state.errorMessage.value, 'list offline')
    assert.deepEqual(h.state.libraryRows.value, [])
    assert.equal(h.toasts.length, 1)
    assert.equal(h.toasts[0].message, 'list offline')
  }

  // 10. 两个数据源共用连接代数：列表 stale 后，旧的 datasets 成功回包不能重新打开工作台
  {
    const h = makeLibraryHarness('connected')
    const datasetReq = h.fetchDatasets(true)
    const libraryReq = h.fetchLibraryList()
    assert.equal(h.calls.length, 2)
    h.calls[1].resolve({ data: { data: [], total: 0, stale: true } })
    await libraryReq
    assert.equal(h.state.engineStatus.value, 'disconnected')
    h.calls[0].resolve({ data: { data: [{ id: 'late-dataset' }], total: 1, stale: false } })
    await datasetReq
    assert.equal(h.state.engineStatus.value, 'disconnected', '旧的 datasets 成功回包不能覆盖已断连状态')
    assert.deepEqual(h.state.datasets.value.map((d) => d.id), ['old-dataset'])
    assert.equal(h.state.loading.value, false)
  }

  console.log('knowledge connection request probe ok')
}

run().catch((error) => {
  console.error(error)
  process.exit(1)
})
