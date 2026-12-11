"""契约：工作空间卡片视图里，图片显示真实缩略图，而不是同一个通用图标。

背景（用户反馈）：`generated/` 目录里堆着生成的图片，卡片视图里每一张都长一样——
`fileEmoji()` 只按扩展名返回 emoji（图片一律 🖼️），这块从来没接过 `<img>`。
用户看到的是 20 个一模一样的图标，分不清哪张是哪张。

为什么现在是原图直链而不是缩略图接口：当前环境没装 Pillow（`requirements.txt`
里也没有），后端生成缩略图要新增依赖并重建镜像。`/api/v1/chat/fs/preview`
本来就会返回原文件，配上 `loading="lazy"` 后只拉可见卡片。

**但只靠 lazy 不够**（实测 `generated/` 已长到 50 张 / 158MB，单张 5~7MB）：原生 lazy
会预取视口外约 1250px，一屏加一屏就能拉掉十几张大图，而同域只有 6 条 HTTP/1.1 连接——
图片占满连接后，列表、未读数、已分享索引全在排队，用户感受就是「点进目录很慢」。
所以加了体积闸：超过 `THUMB_AUTO_MAX_BYTES`（2MB）的图片先出占位，点一下才拉这一张。

这几条锁住的是：出图、只对白名单类型出图、大图不自动加载、失败能退回去、
卡片高度不被撑乱。
"""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PAGE = ROOT / "frontend/src/views/WorkspaceManage.vue"


def _read() -> str:
    return PAGE.read_text(encoding="utf-8")


_GRID_ANCHOR = 'class="grid grid-cols-2 gap-2.5 sm:grid-cols-3 lg:grid-cols-4 xl:grid-cols-5 2xl:grid-cols-6"'


def _grid_block(source: str) -> str:
    """卡片视图的模板片段：从 grid 容器按 <div> 配对截取整块，避免命中列表视图。

    早先用固定 2600 字符窗口截断，模板里加几个属性就会把窗口外的媒体区切掉，
    断言随之变成「找不到媒体区容器」这类假失败。这里按标签配对取真实边界。
    """
    anchor = source.index(_GRID_ANCHOR)
    open_tag = source.rindex("<div", 0, anchor)
    depth = 0
    cursor = open_tag
    while True:
        next_open = source.find("<div", cursor)
        next_close = source.find("</div>", cursor)
        if next_close == -1:
            raise AssertionError("卡片视图的 div 未闭合")
        if next_open != -1 and next_open < next_close:
            depth += 1
            cursor = next_open + 4
            continue
        depth -= 1
        cursor = next_close + len("</div>")
        if depth == 0:
            return source[open_tag:cursor]


def test_grid_card_renders_real_thumbnail_for_images():
    grid = _grid_block(_read())
    assert "<img" in grid, "卡片视图没有渲染图片"
    # 光有 <img> 不够：v-if 条件被改成 false 时它就变成死代码，而标签仍在
    assert 'v-if="shouldAutoLoadThumb(item)"' in grid
    # 条件是「能出图 且 没失败过 且（不是大图 或 用户点过）」——省掉后半句就变成
    # 大图也自动拉，等于白加体积闸
    assert "const shouldAutoLoadThumb" in _read()
    assert "!thumbFailed.value[item.path]" in _read()
    assert "thumbForced.value.has(item.path)" in _read()
    # 缩略图请求也按资源标识走：`itemPreviewUrl(item)` 内部 ref 优先、ref 为 null 才回退 path
    assert ':src="itemPreviewUrl(item)"' in grid
    # 缩略图必须在媒体区里满铺并裁切，否则会被压扁或留白
    assert "object-cover" in grid


def test_thumbnail_is_lazy_and_async():
    """30MB 的目录不能一进页面就全量下载。"""
    grid = _grid_block(_read())
    assert 'loading="lazy"' in grid
    assert 'decoding="async"' in grid


def test_thumbnail_falls_back_to_emoji_on_error():
    """坏文件 / 被移走的文件 / 越权路径都会让 preview 报错，不能留一块空白。"""
    source = _read()
    grid = _grid_block(source)
    assert '@error="onThumbError(item.path)"' in grid
    assert "shouldAutoLoadThumb(item)" in grid, "模板不再用统一判定，失败退回分支会失效"
    assert "const onThumbError = (path: string)" in source
    # 回退分支保留类型图标（文件夹与其它类型都靠它，现在是 SVG 而非 emoji）
    assert 'fileIcon(item.name, item.is_dir)' in grid


def test_only_previewable_extensions_get_a_thumbnail():
    """用 preview 的白名单，而不是 `fileEmoji` 里更宽的那张表。

    `fileEmoji` 把 svg 也算图片，但后端 `IMAGE_PREVIEW_EXTENSIONS` 里没有 svg——
    给 svg 出图只会换来一串注定失败的请求，最后全部退化成 emoji。
    """
    source = _read()
    assert "IMAGE_EXTENSIONS.has(`.${extOf(item.name)}`)" in source
    assert "!item.is_dir" in source, "文件夹不能出图"
    # 白名单本身必须与后端一致（不含 svg）
    formats = (ROOT / "frontend/src/utils/documentPreviewFormats.ts").read_text(encoding="utf-8")
    image_exts = re.search(r"IMAGE_EXTENSIONS = new Set\(\[(.+?)\]\)", formats, re.S)
    assert image_exts, "找不到 IMAGE_EXTENSIONS 定义"
    assert "svg" not in image_exts.group(1).lower()


def test_media_area_keeps_card_heights_uniform():
    """大图相册风：图片、文件夹与文档共用同一个 aspect-[4/3] 满宽媒体区，保证同一行卡片等高。"""
    grid = _grid_block(_read())
    assert "aspect-[4/3] w-full" in grid
    # 类型图标走同一个媒体区，不再单独占一行
    media = re.search(r'class="relative flex aspect-\[4/3\].*?</div>', grid, re.S)
    assert media, "找不到媒体区容器"
    assert 'fileIcon(item.name, item.is_dir)' in media.group(0)


def test_heavy_images_load_only_after_a_click():
    """大图不许自动当缩略图拉：先占位，用户点一下才加载。

    这是「点进图片目录很慢」的正解——不引入 Pillow、不新增接口，只把「自动加载」
    换成「按需加载」。两处缩略图（行视图 + 卡片视图）必须是同一套判定，否则窄屏
    或切换视图后又是一批全量请求。
    """
    source = _read()
    assert "const THUMB_AUTO_MAX_BYTES = 2 * 1024 * 1024" in source
    assert "const isHeavyImage" in source
    assert "const forceLoadThumb" in source

    # 两处 <img> 都走同一判定，且都紧跟一个「点一下才加载」的占位分支
    assert source.count('v-if="shouldAutoLoadThumb(item)"') == 2
    assert source.count('v-else-if="isHeavyImage(item)"') == 2
    assert source.count('@click.stop="forceLoadThumb(item)"') == 2

    # 点击不能冒泡：卡片/行的点击分别是进目录与打开预览，点缩略图不该顺带触发它们
    grid = _grid_block(source)
    assert 'v-else-if="isHeavyImage(item)"' in grid
    assert '@click.stop="forceLoadThumb(item)"' in grid
    # 占位块也要给出体积，用户才知道自己点的是什么
    assert "formatSize(Number(item.size || 0))" in grid
