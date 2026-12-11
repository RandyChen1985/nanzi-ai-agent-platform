# 文件分享：内容模式（快照 / 实时）、纯净访客页、已分享标识

- 状态：已实现，待跑迁移 V234 / V132 与 `./dev.sh` 后实机验收
- 日期：2026-12-10
- 原型：[`prototypes/2026-12-10-file-share-live-and-clean.html`](../../prototypes/2026-12-10-file-share-live-and-clean.html)
- 关联代码：`app/services/file_share_service.py`、`app/models/file_share.py`、
  `app/api/portal/endpoints/file_shares.py`、`app/api/v1/endpoints/file_share.py`、
  `frontend/src/components/ShareFileDialog.vue`、`frontend/src/views/SharedFile.vue`、
  `frontend/src/views/WorkspaceManage.vue`、
  `frontend/src/components/workspace/FileShareListDrawer.vue`、`frontend/src/api/fileShare.ts`

## 1. 背景与目标

三个用户诉求，都指向同一处设计遗留：**文件分享只冻结不跟随，访客页不可配置，工作空间看不见分享状态**。

现状核实（不是推断）：

1. **分享的是"内容指纹"而不是副本**。`create_share()` 落库 `(workspace_key, rel_path, file_size, content_sha256)`，
   `_resolve_shared_file_path()` 在每次预览/文本/下载前重算 size 与 sha256，对不上就抛
   `文件已更新，请重新分享`。语义是"内容不会在对方眼皮底下变"，代价是**源文件一改链接就死**，
   而还在更新的报表（本次诉求的场景）根本没法用。
2. **访客页把不该露的都露了**：平台 logo、`由 xxx 分享`、真实文件名、大小类型、有效期倒计时、
   下载按钮、标签页标题 `文件名 - 品牌名`（`SharedFile.vue` L48–90 / L829–832）。
   分享给外部客户时，用户要的是"内容"，不是"我们平台的账号体系"。
3. **工作空间里看不出哪些文件被分享过**：`GET /api/portal/file-shares` 的 `_serialize()`
   **不返回路径**，前端无法把分享对回文件行；"我的分享"侧栏能看全部链接，但要靠回忆文件名找。

本期目标：

- 分享时可选 `快照`（保持现状，默认）或 `实时跟随`（跟随源文件最新内容）。
- 分享时可配置访客页展示项，一键"纯净页"隐藏平台与分享人信息。
- 工作空间能按"已分享"过滤（跨目录 chip 视图 + 行内标签 + 本目录过滤），文件行上直接看出分享状态。

非目标（本期明确不做）：

- **快照留副本**（源文件删除后链接仍可用）：需要副本存储与生命周期清理，已确认本期不做，
  因此**不建副本表、不存副本路径字段**。代价是文案必须说清"快照 = 指纹冻结，删了原文件链接就没了"。
- 实时模式的"内容更新于 xx"提醒（`content_changed`）：字段位先留，本期不实现。
- 团队空间 / 公共资源分享（一期本来就不支持，这些行不显示"已分享"标签）。
- 会话分享 `conversation_share_service` 的任何改动。

## 2. 不变量

1. **默认快照**。`content_mode` 缺省 `snapshot`，历史行不回填即按快照解释——语义与改造前逐字节一致。
2. **实时模式只放开"内容是否变化"的判定，不放开任何路径/归属校验**。`live` 下仍然做
   `resolve_share_abs_path()` 的 realpath 归属复核与 `isfile` 检查；跳过的只有 `file_size` /
   `content_sha256` 比较。源文件被删除或移出工作区，链接照样失效（重命名等同于删除）。
3. **三条访客通路的校验必须同源**。预览 / 文本 / 下载共用 `_authorize()` + `_resolve_shared_file_path()`，
   本期新增的分支只允许写在这两个函数里，不允许在任何单个端点上另开一条。
4. **纯净页由后端裁剪，不是前端假装隐藏**。`hide_owner` / `hide_name` / `hide_meta` / `hide_expiry`
   必须在 meta 响应里就置空或替换成通用值；只在前端 `v-if` 藏起来的话，打开接口仍然看得到，
   等于骗用户。`hide_brand` / `header_folded` 是纯渲染项（品牌来自前端 `useBranding()`），
   只能前端生效，这一点写进字段注释，不假装是隐私开关。

   **唯一的例外是 `mime_type`**：`hide_meta` 只裁「大小」，不清 `mime_type`。它是 `/raw` 响应
   `Content-Type` 的唯一来源，清掉之后端点只能回落 `application/octet-stream`，而所有访客响应
   都带 `nosniff`——HTML / PDF 的内联预览会直接不渲染。而「纯净页」恰好是 `hide_meta +
   allow_download=false`，两者叠加会让访客**完全看不到内容**。它也不构成额外泄露：`mime_type`
   是 `file_ext` 的函数，而扩展名按设计必须保留（前端靠它选渲染器）。「要不要画类型名」由前端
   读 `viewer_ui.hide_meta` 决定。
5. **`allow_download=false` 时下载端点直接拒绝**（403），不是把按钮藏起来。同时明确局限：
   raw 预览端点仍会返回内容（否则没法在线阅读），截图另存为无法阻止——这是产品口径，不是漏洞。
6. **只有分享人本人能读写这些设置**。访客 meta 只下发**裁剪后的字段值**——真实文件名、分享人账号、
   真实大小、真实有效期一律不出现；同时下发 `viewer_ui`（7 项布尔的最终值），供前端决定"哪一块不用画"。

   为什么开关要给、原始值不能给：`hide_expiry` 会把 `expires_at` 置空，前端若只看到 null 就会把
   「7 天有效期」渲染成「永久有效」——比不隐藏更糟；`hide_meta` 同理只能靠 `file_size===0` 反推，
   脆且隐晦。而"哪些开关被打开"本身不是秘密（页面少了哪块访客一眼就看到），真正必须留在后端的是原始值。
7. **路径归分享人私有**。`rel_path` 只出现在所有者接口（`/api/portal/file-shares`）里，
   访客接口与任何公开响应都不得出现。

## 3. 数据模型与迁移

`ai_file_shares` 新增两列（MySQL `db-prod/V234-add-file-share-content-mode-and-viewer-options.sql`、
PG `db-prod-pg/V132-add-file-share-content-mode-and-viewer-options.sql`，两套各写一份，不混用）：

| 列 | 类型 | 说明 |
| --- | --- | --- |
| `content_mode` | `VARCHAR(16) NOT NULL DEFAULT 'snapshot'` | `snapshot` / `live`；历史行默认即为快照，无需回填 |
| `viewer_options` | `JSON NULL` | 访客页展示项；`NULL` 等价于"全部默认"（标准页） |

`viewer_options` 选 JSON 而不是 7 个布尔列：这些开关**只整组读写、从不参与 SQL 过滤**，
以后加开关不必再改表；且 MySQL 5.7+/PG 均原生支持。默认值在代码里单点定义
（`DEFAULT_VIEWER_OPTIONS`），不依赖列默认值。

`app/models/file_share.py` 同步加两列，并在文件头注明"实时模式只影响内容判定，不影响权限判定"。

## 4. 后端语义

### 4.1 内容模式（`file_share_service.py`）

- `create_share(..., content_mode="snapshot")`：写入模式。两种模式都照常计算并落库
  `file_size` / `content_sha256`——`snapshot` 用它做冻结判定，`live` 只把它当"创建时基线"
  （不参与判定，留给将来的 `content_changed` 用）。这样切模式两个方向都不会遇到空指纹。
- `_resolve_shared_file_path()`：新增分支

  | 模式 | 判定 |
  | --- | --- |
  | `snapshot` | 现状不变：size 或 sha256 不一致 → `FileShareTargetError("文件已更新，请重新分享")` |
  | `live` | 跳过 size / sha256 比较；`realpath` 归属 + `isfile` 照常 |

- `build_download_meta(row, *, live_size=None)`：`live` 时 `file_size` 用当前磁盘值；
  `mime_type` / `preview_kind` 仍按扩展名推导（扩展名不变，判定结果不变）。
- 访客可见文案：`SharedFile.vue` 里"只读快照 · 冻结于 xxx"在 `live` 下改为"内容跟随源文件更新"。
  后端 meta 提供 `content_mode`，前端据此切换，不猜。

### 4.2 访客页展示（`viewer_options`）

字段（7 个布尔，缺省即标准页）：

| key | 默认 | 生效位置 | 说明 |
| --- | --- | --- | --- |
| `hide_owner` | false | 后端裁剪 | meta `owner_display` 置空 |
| `hide_brand` | false | 前端 | 隐藏顶栏 logo 与折叠胶囊 logo；标签页标题去掉品牌名 |
| `hide_name` | false | 后端裁剪 + 下载名 | meta `file_name` 换成 `共享文件.<ext>`；`Content-Disposition` 同步用通用名 |
| `hide_meta` | false | 后端裁剪 | meta `file_size` 置 0；`mime_type` **保留**（`/raw` 的 `Content-Type` 来源，见 §2 不变量 4）；`preview_kind` 保留（渲染仍需要） |
| `hide_expiry` | false | 后端裁剪 | meta `expires_at` 置 null（`status` 保留，过期判定不受影响） |
| `allow_download` | true | 后端拒绝 | false 时 `/download` 返回 403「该分享未开放下载」 |
| `header_folded` | false | 前端 | 落地页顶栏默认收起成悬浮胶囊 |

预设：`标准页`（全默认）/ `纯净页`（`hide_owner/hide_brand/hide_name/hide_meta/hide_expiry` 全开、
`allow_download=false`、`header_folded=true`）。**纯净页不动水印**——水印是保护分享人的
（`watermark_enabled` 独立开关），与"别暴露平台和我是谁"是两件事。

后端入口：`build_download_meta()` 接收 `viewer_options` 并按上表裁剪；`_authorize()` 之后、
`build_download_meta()` 之前不得有任何分支把原始值发出去。

**裁剪顺序固定为「先算真实值、再裁剪」**：`live` 模式下先取磁盘当前 `file_size`（§4.1），
再按 `hide_meta` 置 0——反过来会在实时模式下把库里冻结的旧大小当成"当前大小"发出去。

**传输用的 `Content-Type` 与展示裁剪解耦**：端点的 `_transport_media_type(meta)` 在没有
`mime_type` 时按扩展名重推一次，而不是直接回落 `application/octet-stream`。原因同上——
展示开关不该把「文件能不能被渲染」一起关掉；扩展名本来就是渲器的依据，由它推 mime 不泄露新东西。

### 4.3 已分享索引

- `_serialize()`（所有者接口）新增 `rel_path` / `content_mode` / `viewer_options`。
  `rel_path` 是"相对分享人工作区根"的路径（如 `docs/报表.xlsx`），**不含** `workspace_key`。
- 不需要新增"按路径查分享"的接口：前端一次拉 `GET /api/portal/file-shares?include_revoked=false`
  （单用户几十条量级），按 `rel_path` 建 `Map<path, shares[]>`；创建成功的分享由
  `@created` 事件就地插入，不整页刷新。
- **按路径过滤**：`GET /api/portal/file-shares` 增加可选查询参数 `rel_path`（与 `include_revoked` 同权限、
  同样只查本人），命中既有 `idx_ai_file_shares_owner` 后再精确比对路径。弹窗打开时只拉**这个文件**的
  链接，不必拉全量——这是列表态能秒开的前提。
- **源文件状态**（列表接口每行返回，供列表态打标）：
  - `source_changed`：对每条记录 `stat` 一次，`size` 变化**或** `mtime` 晚于 `created_at` → `true`；
  - `source_missing`：`stat` 失败（已删除 / 已移出工作区）→ `true`。
  - 判定只服务 UI 提示，**不做安全边界**：真正的拦截仍在访客下载时的 size + sha256 比对。
    取舍是"宁可多标一条"（点进去发现其实没变），也不要让用户以为旧链接还能用。
    不逐条算 sha256：单用户几十条链接、每条读全量哈希会让弹窗明显变慢。
- 模式切换：`POST /api/portal/file-shares/{share_id}/content-mode`，body `{"content_mode": "live" | "snapshot"}`。
  - `live → snapshot`：重算并覆盖 `file_size` / `content_sha256` / `file_name` / `file_ext` / `mime_type`
    （相当于"以此刻内容重新冻结"，链接不换）；文件已不在时 409「文件已不存在，无法切回快照」。
  - `snapshot → live`：只改字段，其余不动。
  - 只有所有者可调；非本人一律 404（不暴露存在性）。

## 5. 前端改动

| 文件 | 改什么 |
| --- | --- |
| `components/ShareFileDialog.vue` | 改为**四态** `loading / list / create / result`（见 §5.1）；表单加「内容模式」单选卡 + 两态说明文案；「更多设置」折叠区（预设 pill + chips）；提交带 `content_mode` / `viewer_options`；重置逻辑纳入新字段；新增可选 `relPath` prop——宿主知道路径就直接传，组件自己按 `/agent_workspaces/<user_key>/` 推导只作兜底 |
| `views/SharedFile.vue` | 按 meta 裁剪结果渲染；`live` 改页脚与折叠详情文案；`header_folded` 决定初始收起；`hide_brand` 影响 logo 与 `document.title` |
| `views/WorkspaceManage.vue` | 进页拉一次分享索引；快捷导航新增「已分享 N」chip（跨目录聚合视图）；文件行挂「已分享 · 条数 · 模式」胶囊；「只看已分享」本目录过滤；右侧 `FileShareListDrawer` 抽屉；把自己的 `relPathOf(...)` 传给分享弹窗（与后端 `rel_path` 同口径，避免弹窗按目录名猜） |
| `components/workspace/FileShareListDrawer.vue`（新增） | 按文件分组的分享清单 / 单个文件的链接列表；复制 / 切换模式 / 作废 / 新建全部 `emit` 给父组件，组件本身不发请求 |
| `api/fileShare.ts` | 类型补 `rel_path` / `content_mode` / `viewer_options`；新增 `updateFileShareContentMode()` |

### 5.1 弹窗四态与高度（本次新增的两条要求）

**四态**（骨架与 `ShareConversationDialog.vue` 一致，不再另发明一套）：

| 状态 | 何时进入 | 内容 |
| --- | --- | --- |
| `loading` | 打开弹窗 | 骨架条，同时按 `rel_path` 拉该文件已有链接 |
| `list` | 拉到 ≥1 条 `active` 链接 | 头部「N 条生效中」+ 绿点提示 + 链接卡片列表（状态 / 访问方式 / 内容模式 / 源文件是否已更新 / 水印 / 纯净页 / 有效期 / 浏览与下载 / 链接+密码槽 / 操作栏）+ 历史链接折叠 + 底部「＋ 新建分享」 |
| `create` | 无生效链接，或点「新建分享」 | 表单态（含 `返回已有分享` 入口） |
| `result` | 创建成功 | 链接、密码、二维码（沿用现有实现） |

`list` 与 `result` 都需要 `rel_path` 过滤（§4.3）与 `source_changed` / `source_missing` 打标。
`list` 里每条卡片额外给一个「改为实时跟随」动作：快照落后时这是最省事的修法，用户不必重新发一条链接。

**高度**：现状表单把 7 个开关平铺，实测 1063px，1366×768 上底部按钮直接出屏。改法两层：

1. **渐进披露**：核心四项（访问方式 / 密码 / 有效期 / 内容模式）留在外面；「页面水印」与「访客页展示」
   收进「更多设置」折叠区，标题行给一句摘要（如 `页面水印开 · 标准页 · 不可下载`），收起时实测 575px；
2. **紧凑 chips**：展开后 7 个开关改成一行 chip（点亮 = 显示），展开态实测 722px，比逐个 `switchrow` 省一半。
3. **兜底**（必须有，与内容高度无关）：容器 `max-height: 80vh` + 内容区内部滚动 + 底部操作栏 `sticky`，
   保证任何屏幕「创建分享」永远点得到。前两条只是让常见屏不用滚，第三条才是不出屏的保证。
4. **「更多设置」必须常驻在滚动区之外**（实机反馈后补的，原设计把它放在滚动区末尾）：
   80vh 只保证"点得到"，管不了"看得见"。表单多一条提示或屏幕矮一点，折叠条就被滚出可视区，
   用户以为没有这个功能。落地时把折叠条与展开内容整块移到滚动区外、贴住底部操作栏，
   展开后滚动区自动缩小；同时删掉与顶部「← 返回已有分享（N 历史）」重复的历史提示条
   （那条正是把它挤出去的一行）。契约 `test_more_settings_sits_outside_the_scroll_area` 钉住位置。

两处尺寸都要在实现后实测一次并记录到 CHECKLIST，避免"以为压下来了其实没有"。

### 5.2 文案去重（也是高度）

原来的实现里有一条常驻黄色警告条：

> ⚠ 分享的是**此刻的文件内容指纹**：之后你再编辑、重命名或删除原文件，本链接会自动失效
> （不会把新内容暴露出去），需重新分享。

加了「内容模式」两张单选卡之后，这句话**每一条信息都能在卡片说明里找到**
（快照卡已写"源文件被改 / 重命名 / 删除后链接自动失效，不会把新内容暴露出去"）。
两处并排说同一件事，除了多占 76px 高度，还会让人以为"是不是还有别的风险"。

因此：**删除常驻警告条**，把失效语义收敛到内容模式卡里；实时卡补一句它独有的信息
（"你保存后对方刷新就能看到"），这句原来只在警告条的实时分支里。

同时保留原来那条**与内容模式无关**的提醒（`ShareFileDialog.vue` 里既有的 `isSensitiveName`）：
文件名命中 `cmdb|资产|明细|清单|名单|客户|合同|财务|工资|薪酬|密码|密钥|token|export` 时，
仍给一次确认。改成**单行紧凑样式**，不命中就不出现。

顺带一处压缩：有效期原来固定两行（预设 + 自定义输入），把「自定义」收成预设行的最后一个
pill，点击才展开输入框。不点自定义时省 44px，且默认状态更干净。

实测（1440 宽、原型内 JS 量 `offsetHeight`）：

| 布局 | 高度 |
| --- | --- |
| ①现状全展开 | 1063px |
| ②折叠 + chips 收起 | 575px |
| ②折叠 + chips 展开 | 722px |
| ③两步式第 1 / 第 2 步 | 550 / 355px |

### 5.3 访客侧「纯净视图」（实机反馈后新增）

分享出去的常常是**整页 HTML 报告**：左上的文件胶囊与右上的操作胶囊正好压在报告页头与右上角，
底部页脚再占一行。分享人的「顶栏默认收起」（`header_folded`）只能收起、不能彻底消失，
而访客自己最清楚此刻要不要看这些入口。

因此给访客三处独立的叉掉按钮 + 一个一键入口：

| 位置 | 隐藏项 | 说明 |
| --- | --- | --- |
| 顶栏态右侧 | 一键隐藏全部 | 收起顶栏 + 两颗胶囊都不出现，一步到纯净视图 |
| 左上文件胶囊 | `hideFileChip` | 文件名 / 类型 / 大小 |
| 右上操作胶囊 | `hideActionChip` | 复制链接 / 下载 / 展开 |
| 页脚 | `hideFooterBar` | 内容模式说明 + 复制链接 |

**必须有唤回路径**（这条是硬要求）：只做"能隐藏"等于把下载与复制链接的入口藏进死路，
比遮挡更糟。所以任一浮层被隐藏后，右下角出现一个默认 **20% 不透明**（hover / 键盘聚焦时恢复 100%）的「⋯ 工具」手柄，点一下全部恢复；`print:hidden` 保证打印时它不出现。**位置要避让页脚**：贴 `bottom-3` 会正好压在页脚右侧「复制链接」上（页脚是静态定位，被 fixed 的手柄盖住，两边都点不到），所以页脚还在时抬到 `bottom-14`，页脚自己被叉掉后才回到底部。「找得回」靠的是 hover / focus 变清晰，而不是常驻可见——纯净视图下它不该再抢注意力。

偏好按 `share_id` 记忆（`file_share_chrome:<share_id>`）：给 A 报告关掉的工具栏不影响 B 报告。
存储不可用（隐私模式 / iframe 禁用 storage）时按「全显示」降级——宁可多显示，也不能让访客
在下次打开时既看不到工具栏、也找不到手柄。

与分享人设置的关系：这是**访客侧临时偏好**，不写回分享记录，也不受 `viewer_options` 约束；
即使分享人关掉了下载（`allow_download=false`），访客仍可隐藏/唤回工具栏。

关键实现约束：

- **「已分享」视图是纯前端聚合**：按 `rel_path` 分组，行上显示文件名、路径、条数、模式、
  最近创建时间；点行跳到该文件所在目录并打开抽屉（`rel_path` → `ref` 复用既有的路径映射，
  映射不到时降级为打开抽屉、不跳转）。
- 计数只算 `status === 'active'` 且未过期；作废/过期链接在抽屉「历史链接」里折叠展示。
- 团队空间行、公共资源行、回收站内不显示「已分享」胶囊（一期不支持这些位置的链接分享）。

## 6. 测试计划

后端（定向）：

- `tests/ai/services/test_file_share_service.py`：扩充——live 跳过 size/sha256 但仍做归属校验；
  snapshot 内容变更仍拒绝；`viewer_options` 裁剪矩阵（7 开关逐个断言 meta 字段）；
  `allow_download=false` 时下载被拒；`hide_name` 下下载文件名为通用名；切模式两个方向。
- `tests/api/portal/`：新增 `test_file_shares_content_mode.py`——创建透传 `content_mode` /
  `viewer_options`、列表返回 `rel_path`、切模式端点 404/409/200 三分支。
- `tests/ai/services/test_file_share_service.py` 内另有端点级断言（下载 403、HEAD 不带
  `Content-Length`、`hide_meta` 保留 `mime_type`），`tests/api/v1/` 未单独加文件。

前端契约：

- `tests/frontend/test_file_share_wiring_contract.py`：扩充——弹窗提交带新字段、`viewer_options`
  预设映射、WorkspaceManage 的索引与 chip 接线、`SharedFile.vue` 按裁剪结果渲染。
- 新增 `tests/frontend/test_file_share_viewer_options_contract.py`（pytest，同一套源码结构断言）：
  预设 → 7 布尔映射、"纯净页不动水印"、弹窗高度与「更多设置」位置。

> 取模板段做否定断言时必须用 `rindex("</template>")`：第一个 `</template>` 是内层
> `<template v-if>` 的结束，用 `index` 截出来的范围只有 1.6k 字符（全文 65k），
> 「某段文案不许回来」这类断言会永远通过。测试文件里有 `_root_template()` 统一处理。

## 7. 遗留与待确认

1. ~~纯净页是否连水印一起关？~~ **已确认：不关**（2026-12-10）。纯净页只动身份类信息，
   水印继续由 `watermark_enabled` 独立控制。
2. 实时模式的 `content_changed` 提示（"内容更新于 12-03 09:12"）本期不做，字段位保留。
3. 已分享视图里"文件已被删除但分享还挂着"的展示（灰显 + "源文件已不存在"）：
   前端能通过跳转失败感知，本期先不做专门标注。
4. ~~弹窗太高 / 要不要像会话分享那样先展示已有链接？~~ **已确认**（2026-12-10）：
   弹窗走「折叠 + chips」布局并加 `80vh` 兜底；点分享先进列表态（四态骨架照会话分享），
   `list` 态用 §4.3 的 `rel_path` 过滤与 `source_changed` 打标。
