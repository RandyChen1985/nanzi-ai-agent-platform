# 智能体头像插画风资源落地实现计划

**Goal:** 把已确认的插画风从 24 个样张推广到全部 82 个新图标，保留原有 18 个老图标与 100 款图标元数据、分组、弹框交互不变。

**Architecture:** 82 份插画定义放入构建期模块 `frontend/scripts/agent-avatar-illustrations.mjs`，由 `frontend/scripts/generate-agent-avatars.mjs` 读取 `agentAvatarLibrary.ts` 的预设清单并确定性生成 `frontend/public/agent-avatars/nanzi-agent-avatar-<id>.svg`。生成器支持 `--check`，供契约测试验证“源码定义 → 资源文件”没有漂移；老图标不在生成范围，测试用 SHA-256 锁定其内容。

**Tech Stack:** Node ESM、Vue 3 工程现有静态资源目录、pytest 前端契约测试、Chrome 无头截图目检。

**边界：** 不改 100 个预设的 id / 名称 / 分组 / 顺序，不改 `AgentAvatarField` 与 `AgentAvatarPickerModal`，不改后端和表结构，不引入外部图标库。插画定义只服务 82 个非老图标；`default` 与 17 个老 public 资源保持逐字节不变。

---

### Task 1：先写资源契约测试（红灯）

**Files:**
- Create: `tests/frontend/test_agent_avatar_illustrated_assets_contract.py`

**Step 1：写契约测试**

测试必须覆盖：

1. 18 个老资源 SHA-256 保持不变：

```
"default": "7628edb726606cbf3e35274f844ac15b44af9048aa324c68f8352a521c5909a9",
"robot": "b0ec7dd73531abed4d9573b8cf7bbf987b7925aeefb2726d2043e67c95b152b8",
"spark": "43fd20e17d9f6540e55b45a0096330016b9f8e4e581965a95d2e413e5645918a",
"cyber": "bd551e08b0dff9780bd56b9f747abaf5b01a1bc2113121d2a7fe73716e9669b1",
"scholar": "e5d5c600210005cff07ff720472dec8c398c41bbb4ab22fcf2bf281ee52a3ec4",
"service": "28ca5d949b3d8dc8186c09b717064baccd944ae6d258e541dde5618d23c1dae2",
"analytics": "246fe61fb230fb995261b3430c7d9c8030a16d9c9926caa63f8b7398d68a03c3",
"shield": "21a45b852d184731cdd589de2e9a51e79be7e0dc878405e0d7ed17ae8d95e302",
"code": "8cddc9a6024e584c8328b5c3a4f4d3741e59396c77871faa7a21824734f042c4",
"creative": "08beab320bb61876242627361b37786bcd869aa4d0cd96b9375190c276ceea36",
"writer": "3828ef3cef69d3da4ae7edbf83a1991b81c621ba7578c57a5c16488343a95b3d",
"translate": "a7cbcc4b4785a314de8e7fbb8d350d95ebfe88a4993623e190ee175e44a070ba",
"legal": "b890b97e63c5410da712b0d0b32bc2a4ae151aa8f3704b7d39fca38ee025c5fc",
"finance": "50870f5025d5febc0d190018cf5c64fff1e032d483a858e6fd4a9647ef4ef2be",
"medical": "bd6329ef8b7a95c32fd5c88f8c6f95c3205b25d269a5b66582388fac9b49b0da",
"devops": "904fc5e999c6ffdf1f4c4bc25670a9d0b6aed97ee3f06fa17336db1189b637b3",
"marketing": "7ec3389bbaffbe2aabddb56950da9889aeb251d418b96cff091983ff2f740678",
"assistant": "777d97d7dff8404625970fdfd430f5151f34a53a4778019da699879e866bea95",
```

2. 82 个非老非默认预设都有 `data-avatar-style="illustrated"` 的 SVG，`viewBox="0 0 128 128"`，背景渐变 `bg-<id>` 恰好 3 个 stop、白色主体渐变 `w-<id>` 有 2 个 stop；除已确认的「智能生成」用粗白描边外，每张至少有 1 处 `fill="url(#w-<id>)"`；art 区域至少 1 种非白色细节色（背景渐变三色不算细节色）；禁止旧细线特征 `scale(2.6667)`；所有 `url(#...)` 都在本文件内有定义；不得含 `<image>`、外部 href 或 data URI；体积小于 4KB；82 张内容哈希互不重复。
3. `node frontend/scripts/generate-agent-avatars.mjs --check` 返回 0，输出 82 张均与源码一致。

**Step 2：确认红灯**

运行：

```bash
pytest --confcutdir=tests/frontend tests/frontend/test_agent_avatar_illustrated_assets_contract.py -q
```

预期：失败，原因是生成器与插画定义文件尚不存在、当前 82 张仍是细线样式。老图标哈希断言应已通过。

### Task 2：补齐 82 份插画定义与确定性生成器

**Files:**
- Create: `frontend/scripts/agent-avatar-illustrations.mjs`
- Create: `frontend/scripts/generate-agent-avatars.mjs`
- Modify: `frontend/public/agent-avatars/nanzi-agent-avatar-*.svg`（仅 82 张非老图标）

**Step 1：录入已确认的 24 个样张定义**

`crown / gem / medal / chat / brain / lock / terminal / database / report / chart / pie / abtest / stamp / kanban / contract / receipt / bulb / image / magic / video / coffee / pet / food / game` 沿用 `prototypes/2027-01-01-agent-avatar-illustrated-style.html` 对应的三色渐变、白色渐变与 `{{W}}` 占位画法。

**Step 2：补齐剩余 58 个定义**

统一画法：128×128 画布、圆形渐变底、白色实心主体（`{{W}}`）、加深色/高光细节、彩色小面积点缀、少量四角星；主形占 60–80px，线宽 4–10px，保证 32px 仍可辨认。按现有配色与分组语义逐组补齐：

- 通用与官方（6）：bolt 闪电、cloud 云服务、compass 指南针、heart 爱心、leaf 叶片、cube 立方体。
- 技术研发（11）：server 双层服务器、chip 芯片、branch 分支节点、rocket 火箭、bug 甲虫、plug 插头、flow 流程节点、laptop 笔记本、wifi 信号、sliders 滑杆、upload 云上传。
- 数据洞察（11）：line 曲线节点、funnel 漏斗、radar 雷达、gauge 仪表、table 表格、search 搜索、calculator 计算器、forecast 预测上升箭头、scatter 散点、heatmap 热力方格、cluster 聚类圆盘。
- 办公与业务（11）：doc 文档、mail 信封、calendar 日历、checklist 勾选清单、users 三人团队、briefcase 公文包、target 靶心、presentation 投影屏、feedback 星级气泡、meeting 会议记录、recruit 人才徽章。
- 内容与创意（11）：pen 钢笔、camera 相机、music 音符、book 打开的书、mic 麦克风、film 场记板、audio 波形面板、slide 幻灯片、edit 记事本加铅笔、color 调色盘、podcast 耳机播客。
- 生活与服务（8）：cart 购物车、plane 飞机、clock 时钟、home 房子、car 汽车、fitness 哑铃、map 折叠地图、weather 太阳云。

每个 id 必须有且仅有一条定义；不要在生成器里内联艺术字符串。允许在 art 内使用 `clipPath` 等局部 defs，但 id 需带图标 id，且不能与 `bg-<id>` / `w-<id>` 冲突。

**Step 3：写生成器**

生成器行为：

- 从 `frontend/src/utils/agentAvatarLibrary.ts` 解析 100 条记录；
- 明确排除 18 个老图标，剩余 82 个必须与定义 id 集合完全一致，多一个少一个都报错；
- 为每条记录拼出 `<svg ... data-avatar-style="illustrated">`，`<defs>` 内含 `bg-<id>`（3 stop）和 `w-<id>`（2 stop），替换 `{{W}}` 为 `url(#w-<id>)`；
- 校验所有 `url(#...)` 引用已定义、文件体积 < 4096，再写入；
- `--check` 只比较不写入，不符合时以非 0 退出；
- 无 `--check` 才写文件。

**Step 4：生成并确认真实绿灯**

```bash
node frontend/scripts/generate-agent-avatars.mjs
node frontend/scripts/generate-agent-avatars.mjs --check
pytest --confcutdir=tests/frontend tests/frontend/test_agent_avatar_illustrated_assets_contract.py -q
```

预期：生成器的写入与检查均通过；契约测试全部通过；老 18 张哈希不变。

### Task 3：真实渲染目检与回归

**Files:**
- 不改源码；临时 QA 页面只用于目检，不进入仓库提交。

**Step 1：生成联系表并逐组检查**

用本地 Chrome 无头渲染 82 张新图标 + 18 张老图标，至少检查 64px 与 32px 两档。检查：主体是否够粗、装饰细节是否糊成一团、白形是否被裁切、圆形底是否一致、新老图标混排是否协调。

**Step 2：按目检修正**

对辨识度差的图标调整坐标、尺寸、对比色和细节数量，重新生成并复跑契约测试；直到全部组通过目检。

**Step 3：跑相关回归**

```bash
node --experimental-strip-types --no-warnings tests/frontend/agent_avatar_library.mjs
pytest --confcutdir=tests/frontend tests/frontend -k "avatar" -q
node tests/frontend/compile_vue_templates.cjs
```

预期：纯函数行为测试通过；avatar 相关契约全绿；模板编译 0 problems。资产替换未改组件代码，类型检查按需可不跑，投递时说明。

### Task 4：登记与收尾

- 更新 `tests/CHECKLIST.md`：记录插画风资源落地、82 张资源与生成器、验证范围与状态。
- 不改原型文件（它是已确认的评审记录）。
- 不执行 `git commit` / `git push`；工作区改动仅包含本次资源、定义、生成器、测试、计划、检查清单。
