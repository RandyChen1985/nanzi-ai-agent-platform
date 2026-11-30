// 文件预览整形的行为测试：CSV 截断与字号档位必须能被 node 直接跑，
// 否则「大表只渲染前 N 行」这种约束只能靠肉眼看页面，改回全量渲染也不会有人发现。
import assert from 'node:assert/strict'

import {
  PREVIEW_MAX_ROWS,
  TEXT_SCALES,
  clampTextScale,
  parseCsvPreview,
} from '../../frontend/src/utils/shareFilePreview.ts'

assert.equal(PREVIEW_MAX_ROWS, 300)

// ---- 基础解析：表头 + 数据行 ----
const basic = parseCsvPreview('a,b,c\n1,2,3\n4,5,6\n')
assert.deepEqual(basic.rows, [['a', 'b', 'c'], ['1', '2', '3'], ['4', '5', '6']])
assert.equal(basic.truncated, false)
assert.equal(basic.totalRows, 3)

// 末尾没有换行也要算进最后一行
const noTrailing = parseCsvPreview('a,b\n1,2')
assert.deepEqual(noTrailing.rows, [['a', 'b'], ['1', '2']])
assert.equal(noTrailing.totalRows, 2)

// CRLF：\r 不该留在单元格里
const crlf = parseCsvPreview('a,b\r\n1,2\r\n')
assert.deepEqual(crlf.rows, [['a', 'b'], ['1', '2']])

// ---- 引号：字段里可以有分隔符、转义引号与换行 ----
const quoted = parseCsvPreview('name,note\n"张三, 李四","他说 ""好"" 的"\n')
assert.deepEqual(quoted.rows, [
  ['name', 'note'],
  ['张三, 李四', '他说 "好" 的'],
])

const multiline = parseCsvPreview('a,b\n"第一行\n第二行",2\n')
assert.deepEqual(multiline.rows, [['a', 'b'], ['第一行\n第二行', '2']])

// TSV 用 \t 当分隔符
const tsv = parseCsvPreview('a\tb\n1\t2\n', '\t')
assert.deepEqual(tsv.rows, [['a', 'b'], ['1', '2']])

// ---- 截断：只收集前 maxRows 行，但行数统计要覆盖全文 ----
const many = Array.from({ length: 10 }, (_, i) => `r${i},x`).join('\n') + '\n'
const capped = parseCsvPreview(many, ',', 3)
assert.equal(capped.rows.length, 3)
assert.equal(capped.truncated, true)
assert.equal(capped.totalRows, 10)

// 恰好等于上限时不算截断，也不该丢掉最后一行
const exact = parseCsvPreview('a\nb\nc\n', ',', 3)
assert.equal(exact.rows.length, 3)
assert.equal(exact.truncated, false)
assert.equal(exact.totalRows, 3)

// 上限是 1 时至少保留一行（不能返回空数组，那样页面会以为文件是空的）
const single = parseCsvPreview('a\nb\nc\n', ',', 1)
assert.equal(single.rows.length, 1)
assert.equal(single.truncated, true)
assert.equal(single.totalRows, 3)

// ---- 脏输入 ----
assert.deepEqual(parseCsvPreview('').rows, [])
assert.equal(parseCsvPreview('').truncated, false)
assert.deepEqual(parseCsvPreview(null).rows, [])
assert.deepEqual(parseCsvPreview(undefined).rows, [])

// ---- 字号档位 ----
assert.deepEqual([...TEXT_SCALES], [0.9, 1, 1.12])
assert.equal(clampTextScale(0), 0)
assert.equal(clampTextScale(1), 1)
assert.equal(clampTextScale(2), 2)
assert.equal(clampTextScale(-5), 0)
assert.equal(clampTextScale(99), 2)
assert.equal(clampTextScale(undefined), 1)
assert.equal(clampTextScale('abc'), 1)
assert.equal(clampTextScale(1.4), 1)

console.log('文件预览整形测试全部通过')
