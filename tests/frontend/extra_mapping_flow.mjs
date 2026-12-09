/**
 * LdapFieldMapping 扩展字段行状态的纯逻辑回放。
 *
 * 这类「输入即 emit → 父组件回填 → watch 重建」的交互 bug，读源码的文本契约
 * 抓不到，只能把状态机单独跑一遍。这里复刻 emitExtra / loadExtraRows / watch
 * 三条路径，断言用户的实际操作序列不会丢行。
 */
let extraRows, lastEmitted, rowSeq
const base = () => ({ user_name: 'sAMAccountName' })

// 与组件里一致：全局递增的 rowSeq，保证 uid 永不复用
const nextUid = () => ++rowSeq
const mkRow = (json_key = '', attr = '') => ({ uid: nextUid(), json_key, attr })

function reset(initialJson = JSON.stringify(base())) {
  lastEmitted = ''
  rowSeq = 0
  const extra = (JSON.parse(initialJson).extra_data) || {}
  extraRows = Object.entries(extra).map(([k, a]) => mkRow(k, String(a)))
}

function emitExtra() {
  const extra = {}
  for (const r of extraRows) {
    const k = (r.json_key || '').trim()
    const a = (r.attr || '').trim()
    if (k && a) extra[k] = a
  }
  const map = base()
  if (Object.keys(extra).length) map.extra_data = extra
  const s = JSON.stringify(map)
  lastEmitted = s
  return s
}
function onModelValueChanged(v) {
  if (v === lastEmitted) return 'skip'
  const extra = (JSON.parse(v).extra_data) || {}
  extraRows = Object.entries(extra).map(([k, a]) => mkRow(k, String(a)))
  return 'rebuild'
}
const typeKey = (i, text) => { extraRows[i].json_key += text; return onModelValueChanged(emitExtra()) }
const pickAttr = (i, attr) => {
  extraRows[i].attr = attr
  if (!extraRows[i].json_key.trim()) extraRows[i].json_key = attr
  return onModelValueChanged(emitExtra())
}

const results = []
const check = (name, ok, extra = '') => {
  results.push({ name, ok })
  console.log(`${ok ? '✓' : '✗'} ${name}${extra ? ' — ' + extra : ''}`)
}

// ① 先填键名（B1 的复现路径）
reset()
extraRows.push(mkRow())
typeKey(extraRows.length - 1, 'm')
check('先填键名后行不消失', extraRows.length === 1 && extraRows[0].json_key === 'm', JSON.stringify(extraRows))

// ② 再选属性 → 写入 JSON
pickAttr(0, 'telephoneNumber')
check('选属性后写入 extra_data', JSON.parse(emitExtra()).extra_data?.m === 'telephoneNumber')

// ③ 先选属性 → 自动兜底填键名
reset()
extraRows.push(mkRow())
pickAttr(0, 'title')
check('先选属性自动填键名', extraRows[0].json_key === 'title')

// ④ 外部回填（保存后父组件给新值）要重建
reset()
const rebuilt = onModelValueChanged(JSON.stringify({ ...base(), extra_data: { mobile: 'mobile', title: 'title' } }))
check('外部回填时重建', rebuilt === 'rebuild' && extraRows.length === 2, JSON.stringify(extraRows))

// ⑤ 删除中间行后 uid 稳定（模拟 v-for key）
reset()
extraRows.push(mkRow('a', 'x'))
extraRows.push(mkRow('b', 'y'))
const uidsBefore = extraRows.map((r) => r.uid)
extraRows.splice(0, 1)
check('删中间行后剩余行 uid 不变', JSON.stringify(extraRows.map((r) => r.uid)) === JSON.stringify(uidsBefore.slice(1)))

// ⑥ 未选属性的行不写进 JSON（但不能从界面消失，①已覆盖）
reset()
extraRows.push(mkRow('orphan'))
const json = JSON.parse(emitExtra())
check('未选属性的行不落库', json.extra_data === undefined)

// ⑦ 回填后每行 uid 唯一（v-for key 必须唯一）
reset()
onModelValueChanged(JSON.stringify({ ...base(), extra_data: { a: 'x', b: 'y', c: 'z' } }))
const uids = extraRows.map((r) => r.uid)
check('回填后 uid 唯一', new Set(uids).size === uids.length, JSON.stringify(uids))

const failed = results.filter((r) => !r.ok)
console.log(`\n${results.length - failed.length}/${results.length} passed`)
process.exit(failed.length ? 1 : 0)
