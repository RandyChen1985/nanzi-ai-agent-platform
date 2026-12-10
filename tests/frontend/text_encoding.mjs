// 工作区文本解码探测的行为测试（真跑 `decodeTextBytes`，不断言源码文本）。
//
// 背景：用户上传 GBK 编码的 CSV，画布预览中文全是 `�`，点编辑保存还把这串乱码写回
// 原文件（U+FFFD 不可逆，原文彻底丢失）。修复的关键是预览一律取原始字节再探测编码。
//
// 这里用的样例与后端 `tests/utils/test_encoding.py::GBK_SAMPLE` 保持同一份，
// 两边判定必须逐字节一致：前端判 gb18030、后端也判 gb18030，否则「预览显示正常、
// 保存后编码却变了」这种更难查的问题就会冒出来。
import assert from 'node:assert/strict'

import {
  decodeAxiosTextData,
  decodeTextBytes,
  describeTextEncoding,
  hasLoneEuroByte,
  isLegacyTextEncoding,
  looksLikeBinaryText,
  WORKSPACE_TEXT_ENCODINGS,
} from '../../frontend/src/utils/textEncoding.ts'

const GBK_SAMPLE = '姓名,部门,备注\n张三,研发部,测试中文\n'
const UTF8_SAMPLE = '姓名,部门\n李四,产品部\n'

// 手写 GBK 字节：Node 的 Buffer 不支持 gbk，只能把「姓名」等样例的字节固定下来
const GBK_BYTES = Uint8Array.from([
  0xd0, 0xd5, 0xc3, 0xfb, 0x2c, 0xb2, 0xbf, 0xc3, 0xc5, 0x2c, 0xb1, 0xb8, 0xd7, 0xa2, 0x0a,
])

const utf8 = (text) => new TextEncoder().encode(text)

// --- 1. GBK：必须判成 gb18030 并还原中文 ---
const gbkDecoded = decodeTextBytes(GBK_BYTES.buffer)
assert.equal(gbkDecoded.encoding, 'gb18030')
assert.equal(gbkDecoded.lossy, false, 'GBK 能被正确解码，不该标记为有损')
assert.equal(gbkDecoded.text, '姓名,部门,备注\n')

// --- 2. UTF-8 不能被 GB18030 抢走判定 ---
// GB18030 几乎能把任意 UTF-8 字节解释成「合法」汉字，顺序反了这里就会挂
const utf8Decoded = decodeTextBytes(utf8(UTF8_SAMPLE).buffer)
assert.equal(utf8Decoded.encoding, 'utf-8')
assert.equal(utf8Decoded.text, UTF8_SAMPLE)

// --- 3. 旧行为的对照：按 UTF-8 硬解 GBK 会得到不可逆的替换字符 ---
const lossyUtf8 = new TextDecoder('utf-8').decode(GBK_BYTES)
assert.ok(lossyUtf8.includes('\uFFFD'), '对照组：UTF-8 硬解 GBK 必然出现 U+FFFD')
assert.ok(lossyUtf8 !== gbkDecoded.text, '对照组：错误解码的结果与正确结果不同')

// --- 4. BOM：UTF-8 BOM 要剥掉，不能留在正文（CSV 表头会多一个不可见字符）---
const bomDecoded = decodeTextBytes(Uint8Array.from([0xef, 0xbb, 0xbf, ...utf8('姓名')]).buffer)
assert.equal(bomDecoded.encoding, 'utf-8-sig')
assert.equal(bomDecoded.text, '姓名')
assert.equal(bomDecoded.text.includes('\uFEFF'), false, 'BOM 不得残留')

// --- 5. UTF-16LE 带 BOM（Excel「Unicode 文本」的形态）---
const toUtf16leWithBom = (text) => {
  const buffer = new Uint8Array(2 + text.length * 2)
  buffer[0] = 0xff
  buffer[1] = 0xfe
  for (let i = 0; i < text.length; i += 1) {
    const code = text.charCodeAt(i)
    buffer[2 + i * 2] = code & 0xff
    buffer[2 + i * 2 + 1] = (code >> 8) & 0xff
  }
  return buffer
}
const utf16Decoded = decodeTextBytes(toUtf16leWithBom(UTF8_SAMPLE).buffer)
assert.equal(utf16Decoded.encoding, 'utf-16-le')
assert.equal(utf16Decoded.text, UTF8_SAMPLE)

// --- 6. 无 BOM 的 UTF-16LE：靠 NUL 密度兜住，不能当成 UTF-8 放过去 ---
const asciiUtf16 = new Uint8Array(2 * 'name,dept\n'.length)
for (let i = 0; i < 'name,dept\n'.length; i += 1) {
  asciiUtf16[i * 2] = 'name,dept\n'.charCodeAt(i)
}
const asciiUtf16Decoded = decodeTextBytes(asciiUtf16.buffer)
assert.equal(asciiUtf16Decoded.encoding, 'utf-16-le')
assert.equal(asciiUtf16Decoded.text, 'name,dept\n')

// --- 7. 判不动的内容：容错显示并标记 lossy（调用方据此禁用保存）---
// 注意别选以 FF FE 开头的样例——那是 UTF-16LE BOM，会被正常解码
const binaryGarbage = Uint8Array.from([0x80, 0xbf, 0x80, 0xbf])
assert.equal(decodeTextBytes(binaryGarbage.buffer).lossy, true, '无法识别的字节必须标记有损')

// 二进制头（JPEG）不能被 NUL 启发式当成 UTF-16：否则显示乱码却不算 lossy，
// 用户一保存就按 utf-16 写回，把文件彻底改坏
const jpegHeader = Uint8Array.from([0xff, 0xd8, 0xff, 0xe0, 0x00, 0x10, 0x4a, 0x46])
const jpegDecoded = decodeTextBytes(jpegHeader.buffer)
assert.notEqual(jpegDecoded.encoding, 'utf-16-be', 'JPEG 头不得被判成 UTF-16BE')
assert.notEqual(jpegDecoded.encoding, 'utf-16-le', 'JPEG 头不得被判成 UTF-16LE')
assert.equal(jpegDecoded.lossy, true)

// --- 8. 边界输入不得抛错 ---
assert.deepEqual(decodeTextBytes(new ArrayBuffer(0)), { text: '', encoding: 'utf-8', lossy: false })
assert.deepEqual(decodeTextBytes(null), { text: '', encoding: 'utf-8', lossy: false })
assert.deepEqual(decodeTextBytes(undefined), { text: '', encoding: 'utf-8', lossy: false })
assert.equal(decodeTextBytes(utf8('')).text, '')

// --- 9. axios 适配器返回的三种形态都要能吃 ---
assert.equal(decodeAxiosTextData(GBK_BYTES.buffer).text, '姓名,部门,备注\n', 'ArrayBuffer')
assert.equal(decodeAxiosTextData(GBK_BYTES).text, '姓名,部门,备注\n', 'Uint8Array 视图')
assert.equal(decodeAxiosTextData('已是字符串').text, '已是字符串', '字符串原样返回')
assert.equal(decodeAxiosTextData(null).text, '', 'null 返回空文本')

// 带 byteOffset 的切片视图：只能解视图覆盖的那段
const padded = new Uint8Array(GBK_BYTES.length + 6)
padded.set(GBK_BYTES, 3)
assert.equal(
  decodeAxiosTextData(padded.subarray(3, 3 + GBK_BYTES.length)).text,
  '姓名,部门,备注\n',
  'subarray 必须按其 byteOffset/byteLength 精确解码',
)

// --- 10. 展示与判定辅助 ---
assert.equal(describeTextEncoding('gb18030'), 'GBK/GB18030')
assert.equal(describeTextEncoding('utf-16-le'), 'UTF-16 LE')
assert.equal(isLegacyTextEncoding('gb18030'), true)
assert.equal(isLegacyTextEncoding('utf-16-le'), true)
assert.equal(isLegacyTextEncoding('utf-8'), false)
assert.equal(isLegacyTextEncoding('utf-8-sig'), false, 'UTF-8 带 BOM 仍是 UTF-8 系，不该提示用户')

// 编码白名单必须与后端 `/chat/fs/write` 的接收集合一致，否则保存会被 400 拒掉
assert.deepEqual(
  [...WORKSPACE_TEXT_ENCODINGS].sort(),
  ['gb18030', 'utf-16-be', 'utf-16-le', 'utf-8', 'utf-8-sig'],
)

// --- 11. 疑似二进制的判定（与后端 looks_like_binary_text 同口径）---
// `.csv` 下塞二进制时 UTF-8 / GB18030 都可能「成功」解出乱码；不识别就会允许保存，
// 一次保存把原文件覆盖成乱码。
assert.equal(looksLikeBinaryText('姓名,部门\n张三,研发部\n'), false)
assert.equal(looksLikeBinaryText('a\tb\r\n'), false, '制表符/回车不算控制字符噪音')
assert.equal(looksLikeBinaryText('\u0001\u0002\u0003'.repeat(40)), true)
assert.equal(looksLikeBinaryText('\u0001abcdef'), false, '样本太短不下结论')
assert.equal(
  decodeTextBytes(utf8('\u0001\u0002\u0003'.repeat(40)).buffer).lossy,
  true,
  '疑似二进制的解码结果必须标记 lossy（画布据此禁用保存）',
)

// --- 12. 边界输入不得抛错（跨 realm / 传错类型）---
assert.deepEqual(decodeTextBytes({}).text, '', '传对象应返回空文本而不是抛错')
assert.deepEqual(decodeTextBytes(new DataView(new ArrayBuffer(0))).text, '')
// 但「拿错东西」必须按不可信处理：空文本 + 允许保存 = 一次保存清空原文件
assert.equal(decodeTextBytes({}).lossy, true, '非字节输入必须标记 lossy')
assert.equal(decodeTextBytes(42).lossy, true)
assert.equal(decodeTextBytes(null).lossy, false, 'null 表示「没有数据」，不是「不可信」')

// --- 13. BOM 声明不等于内容真的是该编码（S1 回归）---
// 「UTF-8 BOM + GBK 正文」：非严格解码会产出 U+FFFD，若不标 lossy 就允许保存，
// 保存即把原文永久写坏，而且后端「原文含 U+FFFD 才拒写」的比较也失效（原文本来就有）。
const bomGbk = new Uint8Array([0xef, 0xbb, 0xbf, ...GBK_BYTES.slice(0, -1)])
const bomGbkDecoded = decodeTextBytes(bomGbk.buffer)
assert.equal(bomGbkDecoded.encoding, 'utf-8-sig')
assert.equal(bomGbkDecoded.lossy, true, 'BOM 说有 UTF-8、正文却是 GBK，必须标记 lossy')
assert.ok(bomGbkDecoded.text.includes('\uFFFD'))

// BOM 与内容匹配时不能被误伤
assert.equal(decodeTextBytes(Uint8Array.from([0xef, 0xbb, 0xbf, ...utf8('姓名')]).buffer).lossy, false)

// --- 14. ANSI 颜色日志不能被判成二进制 ---
const ansiLog = '\u001b[32mINFO\u001b[0m 2026-12-10 service started\n'.repeat(20)
const ansiDense = '\u001b[1m\u001b[31mERR\u001b[0m\n'.repeat(20)
assert.equal(looksLikeBinaryText(ansiLog), false, 'ANSI 日志是正常文本')
assert.equal(looksLikeBinaryText(ansiDense), false, 'ESC 密度高也不算二进制')

// --- 15. 孤立 0x80：必须与后端一致地按「不可信」处理（S1 回归）---
// WHATWG 把孤立 0x80 解成 €、Python 判非法。若前端当作正常文本，用户会遇到
// 「表格显示完全正常、保存按钮亮着、但每次保存都 409」的永久阻塞。
const loneEuro = new Uint8Array([0xbd, 0xf0, 0xb6, 0xee, 0x0a, 0x31, 0x30, 0x30, 0x80, 0x2c])
assert.equal(hasLoneEuroByte(loneEuro), true)
const loneEuroDecoded = decodeTextBytes(loneEuro.buffer)
assert.equal(loneEuroDecoded.encoding, 'gb18030')
assert.equal(loneEuroDecoded.lossy, true, '孤立 0x80 解出来的内容不可信（后端解不了）')

// 0x80 作为双字节序列的第二字节是**合法** GBK，不能误判
const legitGbSecondByte = new Uint8Array([0x81, 0x80, 0x0a])
assert.equal(hasLoneEuroByte(legitGbSecondByte), false)
assert.equal(decodeTextBytes(legitGbSecondByte.buffer).lossy, false)

// --- 16. NUL 就是「这不是文本」的强信号（不看长度）---
assert.equal(looksLikeBinaryText('a\u0000b'), true, '含 NUL 的短串同样不可写回')
assert.equal(decodeTextBytes(utf8('id\u0000name')).lossy, true)

console.log('工作区文本解码探测测试全部通过')
