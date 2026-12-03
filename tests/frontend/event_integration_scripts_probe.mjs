/**
 * 执行生成脚本的行为探针：编译 TS → 生成 bash/python → 语法检查 + 占位密钥短路。
 */
import fs from 'fs'
import path from 'path'
import { createRequire } from 'module'
import { spawnSync } from 'child_process'
import { fileURLToPath } from 'url'

const require = createRequire(import.meta.url)
const __dirname = path.dirname(fileURLToPath(import.meta.url))
const root = path.resolve(__dirname, '../..')
const tsPath = path.join(root, 'frontend/src/utils/eventIntegrationScripts.ts')
const guidePath = path.join(root, 'frontend/src/utils/eventIntegrationGuide.ts')
const ts = require(path.join(root, 'frontend/node_modules/typescript'))

function loadModule(filePath) {
  const source = fs.readFileSync(filePath, 'utf8')
  const { outputText } = ts.transpileModule(source, {
    compilerOptions: {
      module: ts.ModuleKind.CommonJS,
      target: ts.ScriptTarget.ES2022,
      esModuleInterop: true,
    },
    fileName: filePath,
  })
  const moduleRef = { exports: {} }
  const localRequire = (id) => {
    const name = String(id)
    if (name.includes('eventIntegrationGuide')) return loadModule(guidePath)
    // guide 依赖 api/eventIngress；探针只需占位符常量，给空 stub
    if (name.includes('eventIngress') || name.includes('../api/')) {
      return {
        buildIngestUrl: () => 'http://example/in/x',
        buildOutcomeUrl: () => 'http://example/events/x',
      }
    }
    return require(id)
  }
  // eslint-disable-next-line no-new-func
  new Function('module', 'exports', 'require', outputText)(
    moduleRef,
    moduleRef.exports,
    localRequire,
  )
  return moduleRef.exports
}

const api = loadModule(tsPath)
const opts = {
  origin: 'http://127.0.0.1:8002',
  sourceKey: 'demo-oa-approval',
  verifyHeader: 'x-signature',
  verifyPrefix: 'sha256=',
  sampleBodyJson: '{"id":"demo-1","message":"hello"}',
  pollTimeoutSec: 5,
}

const bash = api.buildIntegrationBashScript(opts)
const py = api.buildIntegrationPythonScript(opts)

function assertIncludes(label, text, needles) {
  for (const n of needles) {
    if (!text.includes(n)) {
      console.error(`[${label}] missing: ${n}`)
      process.exit(1)
    }
  }
}

assertIncludes('bash', bash, [
  'openssl dgst -sha256 -hmac',
  "awk '{print $NF}'",
  'Authorization: Bearer',
  '/api/v1/events/in/demo-oa-approval',
  '入站验签失败（401）',
  '查结局鉴权失败（401）',
  'exit 11',
  'exit 21',
  '<SOURCE_SECRET>',
])
assertIncludes('python', py, [
  'Authorization',
  'Bearer',
  '/api/v1/events/in/demo-oa-approval',
  '入站验签失败（401）',
  '查结局鉴权失败（401）',
  'sys.exit(11)',
  'sys.exit(21)',
  '<SOURCE_SECRET>',
])

const tmpDir = fs.mkdtempSync(path.join(root, '.tmp-probe-'))
const shPath = path.join(tmpDir, 'probe.sh')
const pyPath = path.join(tmpDir, 'probe.py')
fs.writeFileSync(shPath, bash, { mode: 0o755 })
fs.writeFileSync(pyPath, py)

const shSyn = spawnSync('bash', ['-n', shPath], { encoding: 'utf8' })
if (shSyn.status !== 0) {
  console.error('bash -n failed', shSyn.stderr)
  process.exit(1)
}
const pySyn = spawnSync('python3', ['-m', 'py_compile', pyPath], { encoding: 'utf8' })
if (pySyn.status !== 0) {
  console.error('py_compile failed', pySyn.stderr)
  process.exit(1)
}

// openssl 签名非空（防 awk $2 在裸 hex 下取空 → 永远 401）
const sigScript = [
  'BODY=\'{"id":"x"}\'',
  'SECRET=\'unit-test-secret\'',
  'SIG=$(printf %s "$BODY" | openssl dgst -sha256 -hmac "$SECRET" | awk \'{print $NF}\')',
  'echo -n "$SIG"',
  'test $(printf %s "$SIG" | wc -c | tr -d " ") -eq 64',
].join('; ')
const sigCheck = spawnSync('bash', ['-lc', sigScript], { encoding: 'utf8' })
if (sigCheck.status !== 0 || !(sigCheck.stdout || '').trim()) {
  console.error('openssl SIG empty or bad', sigCheck)
  process.exit(1)
}

const shRun = spawnSync('bash', [shPath], {
  encoding: 'utf8',
  env: { ...process.env, SECRET: '' },
})
if (shRun.status !== 2) {
  console.error('expected bash exit 2 without SECRET, got', shRun.status, shRun.stderr, shRun.stdout)
  process.exit(1)
}

const pyRun = spawnSync('python3', [pyPath], {
  encoding: 'utf8',
  env: { ...process.env, SECRET: '<SOURCE_SECRET>' },
})
if (pyRun.status !== 2) {
  console.error('expected python exit 2 for placeholder SECRET, got', pyRun.status, pyRun.stderr)
  process.exit(1)
}

assertIncludes('bash-exit-codes', bash, ['exit 12', 'exit 22', 'exit 3'])
assertIncludes('py-exit-codes', py, ['sys.exit(12)', 'sys.exit(22)', 'sys.exit(3)'])

fs.rmSync(tmpDir, { recursive: true, force: true })
process.stdout.write(JSON.stringify({ ok: true, bashBytes: bash.length, pyBytes: py.length }))
