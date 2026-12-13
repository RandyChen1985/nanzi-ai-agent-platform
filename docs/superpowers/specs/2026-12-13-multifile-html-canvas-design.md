# 多文件 HTML 的画布预览：目录级签名托管（方案 A）

- 状态：已评审（原型 [`prototypes/2026-12-13-multifile-html-canvas.html`](../../../prototypes/2026-12-13-multifile-html-canvas.html)），实现中
- 关联代码：`app/api/v1/endpoints/fs.py`、`app/services/fs_serve_ticket.py`、`frontend/src/components/embed/ChatCanvas.vue`、`frontend/src/composables/chat/useWorkspaceCanvas.ts`、`frontend/src/utils/workspaceFilePreview.ts`、`frontend/src/types/canvas.ts`

## 1. 背景

画布的 HTML 预览只有一条渲染路径：把 HTML 源码塞进 `srcdoc` iframe（`ChatCanvas.vue`）。
打开工作区里落盘的多文件站点（`index.html` 引用 `./css/style.css`、`./js/app.js`）时会三处同时失效：

1. **相对路径基准错**：预览前会把 `src=` / `href=` 改写成 `?path=<原值>`，后端按「用户 docs / 会话目录 / 工作区根」解析相对路径，不是按 `index.html` 所在目录 → 404。
2. **MIME 不对**：预览端点把一切文本声明为 `text/plain`，全站响应带 `X-Content-Type-Options: nosniff` → 浏览器拒绝把 js 当脚本、css 当样式执行。
3. **重写覆盖不全**：`url()`、`@import`、module `import`、`fetch()`、`srcset` 全都没改写；而 `srcdoc` 的 base URL 继承父页面（`/dashboard/chat`），这些引用打到 SPA 路由。iframe 又是 opaque origin（`sandbox="allow-scripts"` 无 `allow-same-origin`），带 Cookie 的接口请求也拿不到凭据。

## 2. 目标

- 工作区里**已落盘**的 `.html` / `.htm` 在画布里按「目录级静态站点」渲染：相对引用由浏览器按入口文件所在目录解析，资源按扩展名拿到真实 MIME。
- 不改变其它预览类型；**AI 直出、未落盘**的 HTML 继续走 `srcdoc`（单文件，无外部引用可依赖）。

## 3. 非目标

- 目录列举 / 目录索引（`/serve/.../<dir>/` 一律 404，必须给到文件名）。
- 靠 Cookie 鉴权调本站接口的 SPA（iframe 不带凭据；「同源信任模式」本期不做）。
- 服务端渲染、WebSocket / SSE 连接本站接口。
- 复用 `/static/uploads` 静态挂载：工作区在 `agent_workspaces/` 下，那是**带 ACL 的私有区**，不能被无鉴权静态目录整体暴露。

## 4. 不变量

1. **票据签「目录前缀 + 过期」，不签单文件**。签单文件时同目录 css/js 一个都取不到；前缀才能让同一入口页的全部相对引用一起通过。
2. **签名放在路径里，不放 query**。`new URL('css/a.css', '/serve/x/index.html?exp=…&sig=…')` 会丢掉 query，相对引用随即 401；`/serve/<sig>/<exp>/<prefix>/index.html` 的前缀在相对解析后保持不变。
3. **serve 端点免鉴权，能力只由签名承载**；签发点必须走与 `/preview` 完全一致的授权链（`_resolve_fs_file_path` + `is_path_allowed` + 软链约束），不为预览新开一条放宽的判定。
4. **serve 只服务文件**，realpath 必须同时落在 `data` 根与被签目录内；`.trash` / `.versions` / 内部保留项硬拒（否则删除副本、覆盖前历史可被读取）。
5. **iframe 不给 `allow-same-origin`**：碰不到父页面 DOM、读不到 localStorage、不带 Cookie。被签名的静态读取是它唯一能做的事。
6. **票据失败不阻断预览**：取不到票据就回退 `srcdoc`，单文件 HTML 仍可看，只是多文件失效（与今天一致）。

## 5. 接口

### 5.1 `POST /api/v1/chat/fs/serve-ticket`（鉴权：`require_api_key` + 路由级 ACL 快照）

```jsonc
// 请求：与 /preview 同一套寻址（ref 优先，path 兜底）
{ "path": "mine/demo/index.html", "ref": null, "conversation_id": "…" }

// 响应
{
  "base_url":  "/api/v1/chat/fs/serve/<sig>/<exp>/agent_workspaces/u1/demo",
  "entry_url": "/api/v1/chat/fs/serve/<sig>/<exp>/agent_workspaces/u1/demo/index.html",
  "prefix":    "agent_workspaces/u1/demo",
  "expires_at": 1765596600
}
```

- `prefix` 是**入口文件所在目录**相对 `data` 根的路径；`sig = HMAC-SHA256(secret, "fs-serve:v1:{prefix}:{real_root}:{exp}")`。
  `real_root` 是该目录**签发那一刻的物理真实路径**（realpath）—— 只签字符串会让「被签目录换成软链」变成任意读取，见 §7。
- `secret` 取 `ARTIFACT_TOKEN_SECRET`，未配置回退 `ENCRYPTION_KEY`（与产物下载 token 同源，但用 `fs-serve:v1:` 域隔离，两种 token 不能互用）。
- TTL 600 秒。签发时：入口文件 `must_exist` 校验 → `_assert_workspace_symlink_contained` →
  **`_assert_serve_dir_readable`**（被签目录本身要整体可读；团队授权落在单个文件上时拒绝，否则目录签名会放大成同目录全可读）。

### 5.2 `GET /api/v1/chat/fs/serve/{sig}/{exp}/{rel_path}`（免鉴权）

校验链（依次短路）：

1. 长度闸门（`MAX_REL_PATH_LENGTH`，先于验签，避免未授权请求触发逐级 HMAC）；
2. `exp` 未过期；
3. `rel_path` 不含 `..`、不以 `/` 开头、不含控制字符（`%00` 会让 `realpath` 抛 `ValueError` → 500）；
4. 逐级祖先前缀**重算真实路径**并验 HMAC，命中任一即取得 `(prefix, real_root)`；
5. 词法拼接 `data_root + rel_path`（**不用** `normalize_under_base`：它带「幻觉前缀重映射」，会把
   `docs/agent_workspaces/...` 这类合法路径改写到别处 → 静默 403），再 `realpath` 复核；
6. `realpath(候选)` 落在 `real_root`（**验签返回的那份**，不是现场重算的）内，且仍在 `data` 根内；
7. 是文件；`.trash` / `.versions` / 内部保留项在**请求串**与**解析后的真实路径**上各判一次。

响应头：

| 头 | 值 |
| --- | --- |
| `Content-Type` | 按扩展名（html/css/js/mjs/json/svg/图片/字体/wasm/map）；未命中 `application/octet-stream`。文本类**复用 `/preview` 的编码探测**补 `; charset=<真实编码>`（GBK 存盘的 HTML/CSS 不能硬写 utf-8），探测无结论时不声明 |
| `Cache-Control` | `private, no-cache`：目录预览的常态是「改完再看一眼」，强缓存会让保存后的 css/js 继续是旧的（`?v=` 不会被相对引用带到子资源）。配 ETag 走条件请求，未改动仍 304 |
| `Access-Control-Allow-Origin` | `null` + `Vary: Origin`：iframe 是 opaque origin，`fetch()` 与 `<script type="module">` 都以 CORS 模式发出。全局中间件只在 `ALLOWED_ORIGINS=*` 时回显 `null`，收敛成真实域名后不会 —— 不显式给，模块与数据请求会在「推荐配置」下静默失败 |
| `Content-Security-Policy` | **文档类**（html / svg / xml）：`sandbox allow-scripts allow-forms allow-modals allow-popups`。SVG 与 XML 同样能执行脚本，只给 HTML 加等于给「带 `<script>` 的 SVG」留了同源 XSS 口子（iframe 的 sandbox 属性管不到顶层导航） |
| `Content-Disposition` | 未命中 MIME 表时 `attachment`，否则不设（`FileResponse` 不传 filename 即为 inline） |
| `X-Content-Type-Options` | `nosniff`，由全局 `SecurityHeadersMiddleware` 提供，保留 |
| `X-Frame-Options` | **不设**（`SecurityHeadersMiddleware` 把 `/api/v1/chat/fs/serve/` 与 `/embed/` 一样豁免）。嵌入形态下画布 iframe 的祖先链顶端是第三方站点，按祖先逐级判定后 `SAMEORIGIN` 会把整块预览拒绝成白屏；安全边界由签名 + `CSP sandbox` 承担 |

相对引用实测：

```
/serve/<sig>/<exp>/agent_workspaces/u1/demo/index.html
  ├─ ./css/style.css      → /serve/<sig>/<exp>/agent_workspaces/u1/demo/css/style.css
  ├─ ../img/logo.svg      → /serve/<sig>/<exp>/agent_workspaces/u1/img/logo.svg   ← 越出被签目录 → 403
  └─ fetch("data/v.json") → 同前缀，响应带 CORS 头由全局中间件处理
```

`../` 越出被签目录属预期失败：票据只覆盖入口页所在子树，这是刻意的收敛。

### 5.3 两条链路的服务口径（刻意不同，别当不一致来"修"）

| | `/chat/fs/serve`（画布） | `/share/file/{id}/site`（分享） |
| --- | --- | --- |
| 受众 | **文件属主自己的浏览器**（票据由已鉴权请求签发） | 拿到分享链接的**访客** |
| 允许的文件 | 目录内**非点文件**全部可取；未命中 MIME 表 → `attachment` | **静态资源白名单**（css/js/json/图片/字体/wasm/svg/其它 html） |
| 点文件 / 保留项 | 一律 403（`.env`、`.env.local`、`.git/config`、`.hidden/`、`.trash/`、`.versions/`） | 同上（同一份 `is_blocked_asset_path`） |

为什么 `/serve` 不也用白名单：真实站点会引用 `.glb`（3D 模型）、`.data`（wasm 数据包）、
`.bin` 这类扩展名，按白名单卡死会误伤；而它只发给属主自己的浏览器，目录内的文件属主本来
就能通过 `/preview` 读。**共同底线是点文件与平台保留项**——能力 URL 会进截图与访问日志，
`.env` 这类文件从来不是网页资源，两条链路都关掉。

## 6. 前端接线

| 文件 | 改动 |
| --- | --- |
| `types/canvas.ts` | `CanvasPanelData` 增可选 `serveUrl?: string` |
| `utils/workspaceFilePreview.ts` | 新增 `requestWorkspaceServeTicket()`；`openWorkspaceFileInCanvas()` 的 `.html/.htm` 分支带上 `serveUrl`；新增 `isWorkspaceHtmlPreview()` 判扩展名 |
| `composables/chat/useWorkspaceCanvas.ts` | `canvas://file` 的 html 分支在解码文本之后、同一 `previewSeq` 内取票据，带上 `serveUrl`；失败仅告警 |
| `components/embed/ChatCanvas.vue` | HTML 分支：有 `serveUrl` 走 `<iframe :src>`（sandbox 不含 `allow-same-origin`），否则沿用 `srcdoc`；`resolvedContent` 的 `src/href` 重写只在 srcdoc 路径生效 |

源码视图与保存逻辑不变：正文仍由 `/preview` 解码取得，`sourcePath` / 编码仍按原样回传。

## 7. 安全

- **能力窗口 10 分钟**：签名 URL 泄露（截图、转发）只能在该窗口内读取被签目录下的已知文件；协议里没有目录列表。
- **目录必须是「整体可读」的**：签发点除了对入口文件走与 `/preview` 一致的 ACL，还要求被签目录本身
  可读（`_assert_serve_dir_readable`：`is_path_allowed(dir)` + 团队路径再过 `team_path_permission`）。
  团队授权允许落在**单个文件**上（`rel_path: docs/report.html`），此时目录签名会把同目录兄弟文件一起
  放开 —— 这类场景一律拒绝，前端回退 srcdoc 单文件预览。
- **票据绑定物理目录**：`sig` 覆盖签发时的 `real_root`，serve 用验签返回的 `real_root` 做包含判定，
  不再现场重算。只签相对路径字符串时，把 `demo/` 换成 `demo -> ../../team/acme` 软链就能让 serve
  把「被签目录」解析成团队空间，`data/` 内任意已知路径可读（跨租户 / `.trash` / `.versions` 一起破）。
  这条是 review 阶段实测确认过的真实越权，`test_ticket_binds_physical_directory_so_symlink_swap_is_rejected` 守着它。
- **删除副本与历史副本**：`.trash` / `.versions` 在 serve 侧硬拒，避免「我能预览」变成「我能读别人删掉的文件」。
- **软链**：`realpath` 双重前缀比较 + 签发时的 `_assert_workspace_symlink_contained`，避免 `ln -s /etc/passwd x.css` 这类外逃。
- **iframe 隔离**：不给 `allow-same-origin`，页面无法读取父页面、localStorage 或 Cookie；它发出的接口请求不带凭据。
- **框架限制**：serve 响应**不加** `X-Frame-Options`（中间件按路径前缀豁免）。嵌入形态下画布 iframe 的祖先链
  顶端是第三方站点，`SAMEORIGIN` 会被浏览器逐级判定后拒绝，整块预览白屏。
- **CORS**：页面内 `fetch()` 的 `Origin` 是 `null`（opaque origin），serve 端点**显式**回
  `Access-Control-Allow-Origin: null`。不能依赖全局中间件：它只在 `ALLOWED_ORIGINS=*` 时回显
  `null`，而配置本身建议收敛成真实域名（收敛后 `<script type="module">` 与 `fetch()` 会被 CORS 拒）。
  通配符部署下中间件会用自己的值覆盖本条，不会产生重复头。
- **Referrer 泄漏**：全局 `Referrer-Policy: strict-origin-when-cross-origin` 保证跨站请求只带 origin，
  签名不会随 referrer 外泄。
- **超长路径 / 段数**：签发点用 `MAX_REL_PATH_LENGTH`（512，只管入口）；serve 侧独立用
  `MAX_SERVE_PATH_LENGTH`（2048）+ `MAX_SERVE_PATH_SEGMENTS`（16），且在**验签之前**拦。
- **验签不阻塞事件循环**：祖先前缀验签要逐级 `realpath` + HMAC（O(段数²) 的同步磁盘调用），
  实测 64 段错误签名路径比短路径慢约 48 倍 —— 现在整个验签走 `run_in_threadpool`。
- **先打开、再核对**：`realpath` 判定与按路径 `open` 之间存在窗口，攻击者可在中间把某段换成软链，
  读到 `/proc/self/environ` 这类服务器密文。两个端点都改为
  `open_verified_file()`（`O_NOFOLLOW` 打开 → 用 `/proc/self/fd/<fd>` 反查真实路径 → 只从这个 fd
  流式下发；编码探测也读同一个 fd）。**遗留**：既有的 `/chat/fs/preview`、`/download` 仍是
  路径校验 + `FileResponse`，同类窗口未收口，建议后续统一切到这个工具。
- **审计脱敏**：`/chat/fs/serve/*` 与 `/share/file/*` 的响应体就是文件内容，审计中间件不再抓
  （否则每份内容副本都进审计表）；`serve` 路径段里的签名落库前替换成 `<sig>`，`endpoint` 截断到
  列宽 255（原来长路径会 INSERT 失败、重试 5 次后丢日志）。
- **部署基线**：`fs.protected_hardlinks=1`（默认值）。硬链接没有 realpath 语义，目录收敛的
  「目录内软链一律拒」挡不住它；该 sysctl 关掉时，能写目录的人可把外部文件硬链进来。

## 8. 测试

后端（`tests/api/v1/test_fs_serve_ticket_unit.py`，`no_infrastructure`）：

- 票据：同目录 / 子目录可用；别的目录、被篡改的 `exp`、过期、空签名一律拒绝；
- **P0 回归**：被签目录替换成软链后票据失效（403）；
- MIME：css/js/mjs/json/svg/字体/wasm/map/未知扩展名；GBK 文本声明真实 charset、纯 ASCII 不硬写 utf-8；
- serve 处理器：真实 MIME + `private, no-cache` + `ACAO: null`；`..` 外逃、越前缀、目录、`.trash`、控制字符（`%00`）全部拒绝；
- 响应头：文档类（html/svg/xml）带 `CSP sandbox`（无 `allow-same-origin`）；serve 响应**没有** `X-Frame-Options`，普通页面仍有；
- 签发点：只授权单文件的团队场景拒绝出票（`_assert_serve_dir_readable`）；
- 票据载荷：`prefix` 相对 `data` 根、URL 里签名在**路径**段中、`exp` 与返回值一致。

前端（`tests/frontend/test_multifile_html_canvas_contract.py`）：

- `CanvasPanelData` 有 `serveUrl`；
- 画布 HTML 分支存在 `:src` 分支且 sandbox **不含** `allow-same-origin`，`srcdoc` 分支保留；
- 两个打开入口（composable / `openWorkspaceFileInCanvas`）都在 html 分支请求票据，失败回退；
- 票据请求打到 `serve-ticket` 且是 POST。

## 9. 风险与后续

- **目录级签名**：同目录其它文件在 10 分钟内「知道文件名就能读」。这与「打开目录预览」的产品语义一致
  （且已确认目录整体可读），但要在文档里写明；需要更细粒度时改为「入口文件 + 已引用资源」清单签名。
- **票据续签**：画布在到期前 2 分钟自动换票（`computeServeRenewalDelay` → `serveUrl` 更新 → iframe 重载一次）。
  不续的话停留超过 10 分钟后 iframe 内任何相对链接/懒加载都是 403，且没有恢复入口。重载会丢页面内状态，
  这是「换票」的必然代价。
- **签名会进浏览器历史与访问日志**：能力 URL 的固有取舍；`Referrer-Policy` 已保证跨站不泄露，但同机日志里可见。
  因此 `/serve` 也拒绝点文件（见 §5.3），把「截图/日志泄露即等于 `.env` 泄露」这条面收掉。
- **不带 Cookie 的应用**：真 SPA 调后端接口会 401。后续可选「同源信任模式」开关（逐次显式开启，默认关），代价是恶意 HTML 可以借用户身份打接口。
- **字体 / Worker / Range**：字体走 MIME 表已支持；`new Worker()` 与 `Range` 请求本期未验证，若需要再补。
- **AI 产物 HTML**：`/generated-files/<id>` 这类无工作区路径的入口仍走 srcdoc（单文件），
  需要多文件渲染时再给它一条「产物目录」的票据路径。

## 10. 追加：分享页的同目录资源（`/s/<share_id>`）

画布修好之后暴露出的第二个断点：**文件分享页**仍把分享的 HTML 当单文件发给 iframe
（`/api/v1/share/file/<id>/raw`），`./css/style.css` 会被解析成 `/<id>/css/style.css` → 404，
访客看到一份裸 HTML。

### 10.1 做法

`GET /api/v1/share/file/{share_id}/site/{rel_path}`（免鉴权，令牌同 `/raw`）：

- 入口 `rel_path` 为空 = 分享的文件本身；其余落在**入口文件所在目录**的子树内；
- 授权与 `/raw` 完全同源（`_authorize`：密码 / 有效期 / 作废 / realpath 归属复核 / `hide_*` 裁剪）；
- **只对 `preview_kind == "html"` 的分享开放**，否则等于给下载开一条替代旁路；
- **不计预览次数**：一次打开几十个资源请求，按请求计数会把浏览量灌成假数据；
- 分享弹窗对 HTML 明确披露「同目录（含子目录）静态资源会一并公开」（`ShareFileDialog.vue`）；
- 路径收口见 `file_share_service.resolve_site_asset_path`：**资源路径上任何软链一律拒绝**
  （候选路径的 `realpath` 必须等于字面路径）——只拒「逃出 root」的软链不够：
  `style.css -> .env` 能绕过扩展名白名单、`assets -> .trash` 能绕过保留项黑名单；
  入口路径本身不再重复判（它已由 `resolve_share_abs_path` realpath + 归属复核，
  且对 `/var -> /private/var` 这类系统软链强判会让整条预览 404）；同时拒绝 `..`/绝对路径/控制字符，
  只按**静态资源白名单**（css/js/json/图片/字体/wasm/svg/其它 html）下发 —— `README.md`、`.env`、
  `.secret.css`、压缩包一律 404；保留项判定与画布共用 `static_asset_mime.is_blocked_asset_path`；
- **同目录里另一条分享管着的文件不服务**：`/site/` 只对入口那条分享授权，若同目录的
  `secret.html` 另有「加密 / 已作废 / 已过期」的分享记录，直接 404（否则 `/site/` 会绕过
  那条分享的密码与有效期）；另一条分享「公开且可达」时不算冲突（本来就人人可读）；
- **只有入口验指纹**：快照模式下整文件 SHA-256 只在入口做一次，资源请求跳过——一次页面打开
  有 N 个资源，每个都哈希等于把 CPU 放大 N 倍；
- 资源同样走 `open_verified_file()`（fd 校验 + 流式），避免「校验用路径、打开还用路径」的窗口；
- 冲突分享判定按 **NFC + casefold** 后的 rel_path 比较：SQL 等值在大小写不敏感文件系统或
  NFC/NFD 不同的中文名上会漏判；
- 响应头与画布侧同一套判定：真实 MIME + 编码探测补 charset（GBK 页面不乱码）、
  `private, no-cache`（改完立刻可见；**不承诺 304**：Starlette 的 `FileResponse` 不处理
  `If-None-Match`）、`ACAO: null`（iframe 内 `fetch` / module）、
  文档类带 `CSP: sandbox`（HTML 用 `HTML_SANDBOX_CSP`，SVG 用 `SVG_SANDBOX_CSP`，
  其它 XML 用 `sandbox; default-src 'none'`——与 `/raw` 同一权限口径）。

### 10.2 已知限制

- **设了访问密码的分享**仍走 `/raw`（单文件）：令牌只能走 query，而 iframe 内的相对引用会丢掉
  query —— 入口能开、资源全 401 比现在更迷惑。前端据 `access_mode === 'secret'` 分流。
- 同目录的**其它 HTML 页面与 JSON 数据**也会随站点可读：分享一个页面本就是「分享这个站点」，
  但这确实比「只分享一个文件」宽，已在分享页说明；要更严格就得上「已引用资源清单」签名。
- 预览计数只记入口那一次（`/site/` 的入口请求），资源请求不计。
- **快照模式只冻结入口文件**：`content_mode = snapshot` 的指纹校验仍只比对待分享文件本身，
  同目录资源是**实时**的（改 css 立刻生效）。要一起冻结只能连资源一起复制/存清单，本期不做。
