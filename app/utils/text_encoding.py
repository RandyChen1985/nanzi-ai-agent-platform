"""工作区文本文件的编码判定，以及「按原编码写回」。

## 为什么需要这一层

用户从本地（尤其 Windows 中文 Excel「另存为 CSV」）传来的 ``.csv`` / ``.txt`` / ``.sql``
常常是 **GBK**。上传接口按原字节落盘，文件本身没问题；但读取时若一律按 UTF-8 解码，
中文就会变成一串 ``�``（U+FFFD 替换字符）。而 U+FFFD 是「我不知道这里原本是什么」，
并不是原始字节——这份解码结果一旦被写回文件，原文就永久丢失（私有工作区没有
``.versions`` 可以回滚）。

因此这里同时负责两件事：

1. **判定**：BOM → 严格 UTF-8 → GB18030（GBK 超集）逐个严试。
2. **写回**：按原编码编码，避免「编辑一次 GBK 文件就悄悄变成 UTF-8」——那样用户把文件
   下载回去用 Excel 打开又是一片乱码。

判定顺序与前端 ``frontend/src/utils/textEncoding.ts`` 严格一致：UTF-8 必须排在 GB18030
前面（UTF-8 的多字节序列有结构约束，随机 GBK 字节很难碰巧构成合法 UTF-8；反之 GB18030
几乎能把任意 UTF-8 字节解释成「合法」汉字，顺序反了会把 UTF-8 文件判成 GBK）。
同一套顺序见 ``app/services/workspace_archive.py`` 的成员名解码。两边的一致性由
``tests/frontend/test_text_encoding_parity.py`` 用同一批样例对拍守住。

已知的**标准差异**（不是 bug，两端行为都符合各自规范）：孤立的 ``0x80`` 字节，
WHATWG 的 gb18030 解码器（浏览器 ``TextDecoder``）解作 ``U+20AC``，而 Python 的
``gb18030`` codec 判为非法。于是前端会判出 ``gb18030``、后端判 ``lossy``。方向上后端
更保守（拒绝写回），可以接受；真实 GBK 文本里 ``0x80`` 只会作为双字节的第二字节出现，
那里两端规则一致。
"""

from __future__ import annotations

import codecs
from dataclasses import dataclass
from typing import Optional

__all__ = [
    "GB18030",
    "REPLACEMENT_CHAR",
    "TextEncodeError",
    "TextEncoding",
    "UTF8",
    "UTF8_SIG",
    "decode_text_bytes",
    "detect_text_encoding",
    "encode_text_with_encoding",
    "find_supported_encoding",
    "looks_like_binary_text",
]

#: 解码失败时 UTF-8 产生的替换字符。它的存在意味着「原始字节已丢失」，
#: 因此绝不允许把含它、而原文不含它的内容写回文件。
REPLACEMENT_CHAR = "\ufffd"

_UTF8_BOM = b"\xef\xbb\xbf"
_UTF16_LE_BOM = b"\xff\xfe"
_UTF16_BE_BOM = b"\xfe\xff"

@dataclass(frozen=True)
class TextEncoding:
    """一种可写回的文本编码。

    ``codec`` 是 Python codec 名；``bom`` 需要自己补：``utf-8`` codec 不会写 BOM，
    而原文件带 BOM 时必须原样保留，否则前端下次探测会把它当成另一个编码。
    """

    #: 对外稳定标识，与前端 ``WorkspaceTextEncoding`` 同口径
    name: str
    #: Python codec 名
    codec: str
    #: 写回时需要前置的 BOM 字节（无 BOM 为空）
    bom: bytes = b""

    def decode(self, data: bytes, *, errors: str = "strict") -> str:
        body = data[len(self.bom):] if self.bom and data.startswith(self.bom) else data
        return body.decode(self.codec, errors=errors)


class TextEncodeError(ValueError):
    """新内容无法用原编码表示（例如往 GBK 文件里存 emoji）。"""


UTF8 = TextEncoding("utf-8", "utf-8")
UTF8_SIG = TextEncoding("utf-8-sig", "utf-8", _UTF8_BOM)
UTF16_LE = TextEncoding("utf-16-le", "utf-16-le", _UTF16_LE_BOM)
UTF16_BE = TextEncoding("utf-16-be", "utf-16-be", _UTF16_BE_BOM)
#: 「探测出是无 BOM 的 UTF-16」：name 与上面相同（对调用方是同一个编码），但写回时**不加**
#: BOM——原文没有的字节不应该因为我们编辑过一次就凭空多出来。
_UTF16_LE_NO_BOM = TextEncoding("utf-16-le", "utf-16-le", b"")
_UTF16_BE_NO_BOM = TextEncoding("utf-16-be", "utf-16-be", b"")
GB18030 = TextEncoding("gb18030", "gb18030")

_BY_NAME = {encoding.name: encoding for encoding in (UTF8, UTF8_SIG, UTF16_LE, UTF16_BE, GB18030)}


def find_supported_encoding(name: Optional[str]) -> Optional[TextEncoding]:
    """按标识查编码；不在白名单内返回 ``None``（不要用来路不明的名字去调 codecs）。"""
    if not name:
        return None
    return _BY_NAME.get(str(name).strip().lower())


def _decodes_strictly(data: bytes, codec: str, *, truncated: bool) -> bool:
    """能否**严格**解码成功。

    ``truncated=True``（只读到文件前缀）时用 ``final=False``：末尾那个不完整的字节序列
    会被留在解码器缓冲区，不算错误。这样「截断造成的残字节」与「真正的编码不符」就被精确
    区分开了——早先用「错误起点距末尾 < 4 字节」近似，会把「前 10MB 全 ASCII、非 ASCII
    只在截断点附近」的 GBK 文件判成 UTF-8。
    """
    try:
        decoder = codecs.getincrementaldecoder(codec)(errors="strict")
        decoder.decode(data, final=not truncated)
    except (UnicodeDecodeError, LookupError):
        return False
    return True


#: NUL 字节占比判据：UTF-16 文本远高于这个值，UTF-8 / GBK 文本几乎为 0。
_BOMLESS_UTF16_NUL_RATIO = 0.15
#: NUL 是否集中在同一字节位：真 UTF-16 文本的 NUL 全落在一侧（LE 在奇数位、BE 在偶数位），
#: JPEG / ZIP 之类的二进制里 NUL 随机分布。不看这条就会把二进制头判成 UTF-16——显示乱码
#: 还不算有损，用户一保存就按错的编码写回。
_BOMLESS_UTF16_NUL_SIDE_RATIO = 0.7
#: NUL 个数下限：只有一两个 NUL 时「同侧」是巧合，不足以支持 UTF-16 的判断。
_BOMLESS_UTF16_MIN_NUL_COUNT = 4
#: 采样上限：只回答「这是什么编码」，不需要扫全文。
_BOMLESS_UTF16_SAMPLE_BYTES = 4096


def _guess_bomless_utf16(raw: bytes) -> Optional[TextEncoding]:
    """猜测无 BOM 的 UTF-16（含字节序）。

    UTF-16 的 ASCII 字符每隔一字节就是 ``0x00``，而 UTF-8 / GBK 文本里几乎不会出现
    NUL。不拦下来就会被 GB18030「成功」解释成一堆汉字乱码，用户一保存就把原文件按
    GBK 写坏了。纯中文的 UTF-16 没有 NUL 特征，这条兜不住（业界通病，只能靠 BOM）。
    """
    sample = raw[:_BOMLESS_UTF16_SAMPLE_BYTES]
    if len(sample) < 4:
        return None
    nul_count = sample.count(0)
    if nul_count < _BOMLESS_UTF16_MIN_NUL_COUNT:
        return None
    if nul_count / len(sample) < _BOMLESS_UTF16_NUL_RATIO:
        return None
    even_nul = sum(1 for index in range(0, len(sample), 2) if sample[index] == 0)
    odd_nul = sum(1 for index in range(1, len(sample), 2) if sample[index] == 0)
    if max(even_nul, odd_nul) / nul_count < _BOMLESS_UTF16_NUL_SIDE_RATIO:
        return None
    # 偶数位多为 0 → 大端（高字节在前）；奇数位多为 0 → 小端。
    # 走的是启发式，说明原文**没有 BOM**，所以写回时也不能替它加上。
    return _UTF16_BE_NO_BOM if even_nul > odd_nul else _UTF16_LE_NO_BOM


def detect_text_encoding(data: bytes, *, truncated: bool = False) -> TextEncoding:
    """判定字节流的编码。

    ``truncated=True`` 表示这些字节是文件的一段前缀（按上限截断读取），此时尾部
    不完整的多字节序列不应被当成「编码不符」。
    """
    raw = bytes(data or b"")
    if not raw:
        return UTF8

    if raw.startswith(_UTF8_BOM):
        return UTF8_SIG
    if raw.startswith(_UTF16_LE_BOM):
        return UTF16_LE
    if raw.startswith(_UTF16_BE_BOM):
        return UTF16_BE

    # 无 BOM 的 UTF-16 必须在 UTF-8 之前判：UTF-16LE 的 ASCII 段（``n\x00a\x00``）
    # 是**合法** UTF-8（NUL 也是合法字符），先试 UTF-8 就会把它当普通文本放过去。
    guessed_utf16 = _guess_bomless_utf16(raw)
    if guessed_utf16 is not None and _decodes_strictly(raw, guessed_utf16.codec, truncated=truncated):
        return guessed_utf16

    if _decodes_strictly(raw, "utf-8", truncated=truncated):
        return UTF8

    if _decodes_strictly(raw, "gb18030", truncated=truncated):
        return GB18030

    # 两种都判不动：按 UTF-8 容错处理（调用方据 ``lossy`` 决定是否允许写回）
    return UTF8


def decode_text_bytes(
    data: bytes, *, truncated: bool = False
) -> tuple[str, TextEncoding, bool]:
    """解码字节流，返回 ``(文本, 编码, 是否发生过不可逆替换)``。

    第二个返回值 ``lossy`` 同时覆盖两种情况，因为调用方对它们的处置是一样的
    （**禁止写回**）：

    1. 解码失败、只能替换成 U+FFFD —— 原始字节已经丢了；
    2. 解出来的文本里控制字符占比过高 —— 这根本不是文本（`.csv` 扩展名下塞了二进制），
       把「看起来像乱码」的内容写回去只会覆盖原文件。
    """
    raw = bytes(data or b"")
    encoding = detect_text_encoding(raw, truncated=truncated)
    body = raw[len(encoding.bom):] if encoding.bom and raw.startswith(encoding.bom) else raw

    # 截断读取时用增量解码器（final=False）：末尾那几个不完整的字节留在解码器缓冲区里，
    # 不会被当成「解码失败」。否则一个 10MB+ 的**正常**文件只要截断点恰好落在多字节序列
    # 中间，就会被判 lossy —— 而 `/fs/write` 现在会拒写 lossy 的原文，等于永久禁止编辑
    # 这个本来完全健康的文件。
    text = _decode_incrementally(body, encoding.codec, final=not truncated, errors="strict")
    if text is None:
        text = _decode_incrementally(body, encoding.codec, final=not truncated, errors="replace")
        return text or "", encoding, True
    return text, encoding, looks_like_binary_text(text)


def _decode_incrementally(data, codec: str, *, final: bool, errors: str):
    """增量解码；``errors="strict"`` 时解码失败返回 ``None``。"""
    try:
        decoder = codecs.getincrementaldecoder(codec)(errors=errors)
        return decoder.decode(data, final=final)
    except (UnicodeDecodeError, LookupError):
        return None


#: 控制字符（C0 里除 \t \n \r \f \v \x1b）占比超过这个值就认为「这不是文本」。
#: 真实文本里基本为 0；二进制被当成文本解出来时往往远高于此。
#:
#: 刻意排除 ESC（``\x1b``）：带 ANSI 颜色/光标序列的日志（pytest 彩色输出、``docker logs``、
#: 进度条）里 ESC 密度可以很高，把它算成「二进制信号」会把正常的 `.log` 误判成不可编辑。
#: 二进制的判别力本来就主要来自 NUL 与其余控制字符。
_BINARY_CONTROL_RATIO = 0.05
#: 样本不足时不下结论（太短的串里一两个控制字符不代表什么）。
_BINARY_MIN_CHARS = 64


def looks_like_binary_text(text: str) -> bool:
    """文本是否「其实不是文本」（控制字符占比过高）。

    用途：``.csv`` / ``.txt`` 这类扩展名下塞了二进制时，UTF-8 / GB18030 都可能「成功」
    解码出一堆乱码。若不识别，画布会把它当正常文本展示并且**允许保存**——一次保存就把
    原文件覆盖成乱码。识别出来后按 `lossy` 处理，前端直接禁用保存。
    """
    # NUL 几乎只出现在二进制里（UTF-16 被当成 GBK/UTF-8 解出来时也会带出 \x00）。
    # 这条不看样本长度：短文件被误判成「正常文本」照样允许保存、照样会写坏原文件。
    if "\x00" in text:
        return True
    sample = text[:_BINARY_MIN_CHARS * 8]
    if len(sample) < _BINARY_MIN_CHARS:
        return False
    control = sum(
        1
        for char in sample
        if char < " " and char not in ("\t", "\n", "\r", "\f", "\v", "\x1b")
    )
    return control / len(sample) >= _BINARY_CONTROL_RATIO


def encode_text_with_encoding(text: str, encoding: TextEncoding) -> bytes:
    """按指定编码把文本编码成字节（含 BOM）。

    编码失败抛 :class:`TextEncodeError`：宁可报错让用户处理，也不要静默换编码——
    静默换编码会让文件对用户的其它工具（Excel）突然不可读。
    """
    try:
        return encoding.bom + str(text).encode(encoding.codec)
    except UnicodeEncodeError as exc:
        offender = str(text)[exc.start: exc.start + 1]
        codepoint = f"U+{ord(offender):04X}" if offender else "未知字符"
        raise TextEncodeError(
            f"该文件当前是 {encoding.name} 编码，无法表示要保存内容中的字符（{codepoint}）。"
            f"请先在本地把它另存为 UTF-8 再编辑。"
        ) from exc
