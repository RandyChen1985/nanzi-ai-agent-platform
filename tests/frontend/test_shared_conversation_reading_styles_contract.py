"""公开会话分享页（SharedConversation.vue）排版样式切换与按样式打印契约。

锁住五条关键边界：
1. 同源复用且零污染：10 套排版样式元数据复自 `chatLogReadingStyle.ts`，分享页样式表
   `shareConversationReadingThemes.css` 仅由 `SharedConversation.vue` 引入并限定在
   `.share-reading-area` 与 `@media (min-width: 768px), print` 下，不污染 AI 聊天页与聊天日志页；
2. 入口桌面专属与浮层互斥：主题样式表整份限定在 `@media (min-width: 768px), print`，
   移动端切了也不生效，所以按钮 `hidden md:block`（给入口等于给假功能）；展开时临时抬高
   顶栏 `z-30` 避免被 `.toc-pill-wrap`（z-25）遮挡，且与目录浮层互斥、打印前自动收起；
3. 纯净净化三开关同步阅读与打印：隐藏轮次序号 / 隐藏头像 / 隐藏快照页脚 + 一键极致纯净；
4. 偏好读写零鉴权依赖且容忍隐私模式异常：通过 Node 转译真跑 `shareReadingStyle.ts` 校验；
5. 窄屏顶栏不许逐字折行：品牌行单行省略，标题与 chips 跨满整宽（用户截图反馈的挤压）。
"""

import json
import subprocess
from pathlib import Path

import pytest


pytestmark = pytest.mark.no_infrastructure

ROOT = Path(__file__).resolve().parents[2]
SHARE_PAGE = ROOT / "frontend/src/views/SharedConversation.vue"
STYLE_POPOVER = ROOT / "frontend/src/components/share/ShareStylePopover.vue"
STYLE_TS = ROOT / "frontend/src/utils/shareReadingStyle.ts"
STYLE_CSS = ROOT / "frontend/src/styles/shareConversationReadingThemes.css"
EMBED_CHAT = ROOT / "frontend/src/views/EmbedChat.vue"
CHAT_LOGS = ROOT / "frontend/src/views/ChatLogs.vue"


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def test_share_reading_styles_are_isolated_from_chat_and_logs():
    """分享页排版样式表仅作用于 SharedConversation，不污染聊天页与聊天日志页。"""
    assert "shareConversationReadingThemes.css" in _read(SHARE_PAGE)
    assert "shareConversationReadingThemes.css" not in _read(EMBED_CHAT)
    assert "shareConversationReadingThemes.css" not in _read(CHAT_LOGS)
    assert "ShareStylePopover" not in _read(EMBED_CHAT)

    css = _read(STYLE_CSS)
    assert "@media (min-width: 768px), print" in css
    assert ".share-reading-area.share-hide-turn-no .turn-mark" in css
    assert ".share-reading-area.share-hide-avatars .avatar-user" in css
    assert ".share-reading-area.share-hide-footer .share-snapshot-footer" in css
    # 打印态保留颜色、宽表不裁切、长轮次放开整块分页避免大片留白
    assert "-webkit-print-color-adjust: exact !important;" in css
    assert "break-inside: auto !important;" in css
    assert "min-width: 0 !important;" in css


def test_share_style_popover_stays_desktop_only_because_themes_skip_mobile():
    """排版入口保持桌面专属——不是偷懒，是主题样式本身排除移动端。

    `shareConversationReadingThemes.css` 整份包在 `@media (min-width: 768px), print` 里，
    移动端只换了 `data-reading-style` 属性、样式规则根本不匹配：10 套排版与三个净化开关
    在手机上都不会生效。曾试过给移动端加「图标按钮 + 贴底抽屉」，实机反馈「切了没效果」，
    等于一个点了没反应的假功能，于是回滚。要走这条路必须先把主题的媒体查询放开，
    而那是另一件需要重新设计移动端排版密度的事。
    """
    popover = _read(STYLE_POPOVER)
    css = _read(STYLE_CSS)

    # 桌面专属（根节点整块在 md 以上才渲染）
    assert 'class="hidden md:block relative"' in popover
    # 理由必须在两处都留痕，避免后来人又"顺手"给移动端加回来
    assert "移动端" in css.split("@media (min-width: 768px), print", 1)[0]
    assert "移动端" in popover

    assert "SHARE_READING_STYLES" in popover
    assert "选择分享页排版样式" in popover
    assert "隐藏轮次序号" in popover
    assert "隐藏头像" in popover
    assert "隐藏快照页脚" in popover
    assert "一键极致纯净" in popover
    assert "hasCustomReadingPrefs" in popover
    assert "document.addEventListener('pointerdown', handleDocumentPointerDown, true)" in popover


def test_mobile_head_uses_grid_so_brand_and_chips_never_wrap_char_by_char():
    """窄屏顶栏：品牌行单行省略、标题与 chips 跨满整宽。

    用户截图里「晋景·智能体中心」被压成两行、「由 xx 分享」被压成三行，根因是顶栏
    只有「左列 + 右动作区」两栏，窄屏左列仅剩 ~180px；中文可在任意字间断行，于是竖排。
    """
    source = _read(SHARE_PAGE)
    brand_bar = _read(ROOT / "frontend/src/components/share/ShareBrandBar.vue")

    # 第 1 行「品牌 + 动作区」，第 2/3 行标题与 chips 跨满整宽
    assert 'class="head-inner relative mx-auto w-full max-w-[820px] px-5"' in source
    assert ".share-head .head-inner {" in source
    assert "grid-template-columns: minmax(0, 1fr) auto;" in source
    assert ".share-head .hd-title {" in source
    assert ".share-head .hd-chips {" in source
    assert "grid-column: 1 / -1;" in source
    # 窄屏左右内边距收紧，收起态再收一档
    assert "@media (max-width: 767px)" in source
    assert "padding: 10px 14px 12px;" in source

    # 分享人下沉到 chips 行，并用虚线芯片与状态芯片区分
    assert 'class="chip border-dashed"' in source
    assert "由 {{ meta?.owner_display || '匿名用户' }} 分享" in source
    assert "<template #meta>" not in source

    # 品牌条产品名可省略，不再把整行顶成竖排
    assert "min-w-0 truncate text-[11.5px] font-extrabold text-gray-700" in brand_bar

    # 展开态拆成三块后：旧的 hd-full 包裹与其打印规则都要同步
    assert "hd-full" not in source
    assert ".hd-brand,\n  .hd-title,\n  .hd-chips {" in source


def test_shared_conversation_wires_style_popover_zindex_and_print_cleanup():
    source = _read(SHARE_PAGE)
    assert "<ShareStylePopover" in source
    assert ':data-reading-style="readingPrefs.styleId"' in source
    assert ':data-reading-size="readingPrefs.size"' in source
    assert "'share-hide-turn-no': readingPrefs.hideTurnNo" in source
    assert "'share-hide-avatars': readingPrefs.hideAvatars" in source
    assert "'share-hide-footer': readingPrefs.hideFooter" in source
    assert ":class=\"stylePopoverOpen || exportMenuOpen ? 'z-30' : 'z-20'\"" in source
    assert "stylePopoverRef.value?.close()" in source
    # 悬浮目录胶囊放大到 36px 高度且浮层顶距同步下移避免遮盖胶囊下沿
    assert "height: 36px;" in source
    assert "toc-pill-badge" in source
    assert "top: 52px;" in source
    # 顶栏导出下拉（导出 Markdown / 复制全文 / 按排版打印 / 复制带排版链接）与悬停气泡复制浮标
    assert "导出 Markdown" in source
    assert "复制全文 Markdown" in source
    assert "复制带当前排版的链接" in source
    assert "@click=\"copyStyledLink\"" in source
    assert "resolveStyleIdFromQuery(route.query.style)" in source
    assert "bubble-copy-btn" in source
    assert "bubble-user-text" in source
    assert "document.addEventListener('pointerdown', handleExportMenuOutsidePointerDown, true)" in source


def test_shared_conversation_provides_two_column_loading_and_async_renderer_skeleton():
    """首屏加载骨架屏应与双栏布局、排版底色对齐，且 MessageRenderer 懒加载自带内联骨架。"""
    source = _read(SHARE_PAGE)
    skeleton = _read(ROOT / "frontend/src/components/share/ShareMessageSkeleton.vue")

    # 双栏骨架屏结构与主题底色变量衔接、顶部流动条及减动效降级
    assert "share-loading-bar" in source
    assert "share-sk-side" in source
    assert "share-sk-blue" in source
    assert "prefers-reduced-motion: reduce" in source

    # 懒加载渲染内核配置内联 loadingComponent + 防闪烁 delay
    assert "import ShareMessageSkeleton from '@/components/share/ShareMessageSkeleton.vue'" in source
    assert "loadingComponent: ShareMessageSkeleton" in source
    assert "delay: 80" in source
    assert "share-ai-inline-sk" in skeleton
    assert "prefers-reduced-motion: reduce" in skeleton


def test_share_reading_style_runtime_behavior():
    """Node 真转译校验 10 套样式复用、非法值回落与隐私模式安全降级。"""
    ts_runner = r"""
const fs = require('fs');
const ts = require('./frontend/node_modules/typescript');

function loadTs(filePath, deps) {
  const src = fs.readFileSync(filePath, 'utf8');
  const { outputText } = ts.transpileModule(src, {
    compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2020 }
  });
  const mod = { exports: {} };
  const req = (id) => {
    if (deps && deps[id]) return deps[id];
    return require(id);
  };
  new Function('exports', 'require', 'module', outputText)(mod.exports, req, mod);
  return mod.exports;
}

const base = loadTs('./frontend/src/utils/chatLogReadingStyle.ts');
const api = loadTs('./frontend/src/utils/shareReadingStyle.ts', {
  './chatLogReadingStyle': base,
});

const brokenStorage = {
  getItem() { throw new Error('blocked'); },
  setItem() { throw new Error('blocked'); },
};

const out = {
  count: api.SHARE_READING_STYLES.length,
  fallbackStyle: api.getShareReadingStyle('not-exists').id,
  validPrefs: api.normalizeShareReadingPrefs({
    styleId: 'editorial',
    size: 'comfort',
    hideTurnNo: true,
    hideAvatars: true,
    hideFooter: true,
  }),
  invalidPrefs: api.normalizeShareReadingPrefs({ styleId: 'bad', size: 'xl', hideTurnNo: 0 }),
  brokenRead: api.readShareReadingPrefs(brokenStorage),
  queryValid: api.resolveStyleIdFromQuery('tech'),
  queryInvalid: api.resolveStyleIdFromQuery('hack'),
  styledUrl: api.buildStyledShareUrl('https://example.com/share/VxfubI9', 'editorial'),
  defaultUrl: api.buildStyledShareUrl('https://example.com/share/VxfubI9?style=editorial', 'default'),
  mdText: api.buildSharedConversationMarkdown({
    title: '机票对比',
    ownerDisplay: 'admin',
    agentName: '浏览器自动化助手',
    turns: [{ index: 1, question: '查机票', answer: '最低 240 元', stamp: '20:26' }],
  }),
  mdFile: api.buildSharedMarkdownFilename('北京/上海:机票?报告'),
};
api.saveShareReadingPrefs(out.validPrefs, brokenStorage);
console.log(JSON.stringify(out));
"""
    proc = subprocess.run(
        ["node", "-e", ts_runner],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        check=True,
    )
    data = json.loads(proc.stdout.strip())

    assert data["count"] == 10
    assert data["fallbackStyle"] == "default"
    assert data["validPrefs"] == {
        "styleId": "editorial",
        "size": "comfort",
        "hideTurnNo": True,
        "hideAvatars": True,
        "hideFooter": True,
    }
    assert data["invalidPrefs"] == {
        "styleId": "default",
        "size": "normal",
        "hideTurnNo": False,
        "hideAvatars": False,
        "hideFooter": False,
    }
    assert data["brokenRead"] == {
        "styleId": "default",
        "size": "normal",
        "hideTurnNo": False,
        "hideAvatars": False,
        "hideFooter": False,
    }
    assert data["queryValid"] == "tech"
    assert data["queryInvalid"] is None
    assert data["styledUrl"] == "https://example.com/share/VxfubI9?style=editorial"
    assert data["defaultUrl"] == "https://example.com/share/VxfubI9"
    assert "# 机票对比" in data["mdText"]
    assert "### 提问\n\n查机票" in data["mdText"]
    assert "### 回答\n\n最低 240 元" in data["mdText"]
    assert data["mdFile"] == "北京-上海-机票-报告.md"
