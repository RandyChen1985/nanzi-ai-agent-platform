/**
 * 智能体头像图标库：分组元数据、100 条预设定义与纯函数检索。
 *
 * 为什么单独拆出来：
 * - `presetAgentAvatars.ts` 需要 import 默认头像 SVG，Node 侧无法直接跑行为测试；
 * - 把纯数据与纯函数放在这里后，过滤 / 选中 / 快选数量可以在 Node 中真跑
 *   （`tests/frontend/agent_avatar_library.mjs`），组件只做渲染与事件。
 *
 * 约束：
 * - 非默认预设一律使用 `/agent-avatars/nanzi-agent-avatar-<id>.svg` 短路径，
 *   不内联 data URI（智能体头像字段只有 255 字符上限）；
 * - id 与名称必须唯一：前端按 id / URL 判定选中态，重复会让两个头像同时高亮；
 * - 快选区布局参数与 `AgentAvatarField.vue` 的尺寸保持一致，改样式时一起改。
 */

export type AgentAvatarGroupId = 'official' | 'tech' | 'data' | 'work' | 'create' | 'life';
export type AgentAvatarGroupFilter = AgentAvatarGroupId | 'all';

export interface AgentAvatarGroup {
  id: AgentAvatarGroupId;
  name: string;
}

export const AGENT_AVATAR_GROUPS: ReadonlyArray<AgentAvatarGroup> = [
  { id: 'official', name: '通用与官方' },
  { id: 'tech', name: '技术研发' },
  { id: 'data', name: '数据洞察' },
  { id: 'work', name: '办公与业务' },
  { id: 'create', name: '内容与创意' },
  { id: 'life', name: '生活与服务' },
];

export interface PresetAgentAvatarRecord {
  id: string;
  name: string;
  group: AgentAvatarGroupId;
  isDefault?: boolean;
}

/** 100 个预设的元数据（顺序即弹框「全部」里的展示顺序，按分组排列）。 */
export const PRESET_AGENT_AVATAR_RECORDS: ReadonlyArray<PresetAgentAvatarRecord> = [
  { id: "default", name: "官方默认", group: "official", isDefault: true },
  { id: "spark", name: "智慧星火", group: "official" },
  { id: "scholar", name: "博识专家", group: "official" },
  { id: "assistant", name: "日程助理", group: "official" },
  { id: "gem", name: "宝石专家", group: "official" },
  { id: "bolt", name: "高效执行", group: "official" },
  { id: "cloud", name: "云端服务", group: "official" },
  { id: "compass", name: "探索向导", group: "official" },
  { id: "heart", name: "贴心伙伴", group: "official" },
  { id: "leaf", name: "绿色办公", group: "official" },
  { id: "crown", name: "领航旗舰", group: "official" },
  { id: "cube", name: "通用模块", group: "official" },
  { id: "medal", name: "荣誉认证", group: "official" },
  { id: "chat", name: "通用对话", group: "official" },
  { id: "robot", name: "智能小机", group: "tech" },
  { id: "cyber", name: "赛博科技", group: "tech" },
  { id: "shield", name: "安全守护", group: "tech" },
  { id: "code", name: "代码开发", group: "tech" },
  { id: "devops", name: "运维监控", group: "tech" },
  { id: "terminal", name: "命令行", group: "tech" },
  { id: "database", name: "数据库", group: "tech" },
  { id: "server", name: "服务器", group: "tech" },
  { id: "chip", name: "芯片算力", group: "tech" },
  { id: "branch", name: "代码分支", group: "tech" },
  { id: "rocket", name: "发布上线", group: "tech" },
  { id: "bug", name: "缺陷排查", group: "tech" },
  { id: "lock", name: "访问控制", group: "tech" },
  { id: "plug", name: "插件接入", group: "tech" },
  { id: "flow", name: "工作流编排", group: "tech" },
  { id: "laptop", name: "开发终端", group: "tech" },
  { id: "wifi", name: "网络连接", group: "tech" },
  { id: "sliders", name: "参数配置", group: "tech" },
  { id: "brain", name: "AI 模型", group: "tech" },
  { id: "upload", name: "云端同步", group: "tech" },
  { id: "analytics", name: "数据分析", group: "data" },
  { id: "chart", name: "柱状图表", group: "data" },
  { id: "line", name: "趋势曲线", group: "data" },
  { id: "pie", name: "占比分析", group: "data" },
  { id: "funnel", name: "转化漏斗", group: "data" },
  { id: "radar", name: "雷达扫描", group: "data" },
  { id: "gauge", name: "指标监控", group: "data" },
  { id: "table", name: "数据表格", group: "data" },
  { id: "search", name: "信息检索", group: "data" },
  { id: "calculator", name: "计算核算", group: "data" },
  { id: "report", name: "分析报表", group: "data" },
  { id: "forecast", name: "趋势预测", group: "data" },
  { id: "scatter", name: "散点分布", group: "data" },
  { id: "abtest", name: "A/B 实验", group: "data" },
  { id: "heatmap", name: "热力分布", group: "data" },
  { id: "cluster", name: "聚类分群", group: "data" },
  { id: "legal", name: "法务合规", group: "work" },
  { id: "finance", name: "财务金融", group: "work" },
  { id: "marketing", name: "营销增长", group: "work" },
  { id: "doc", name: "文档撰写", group: "work" },
  { id: "mail", name: "邮件处理", group: "work" },
  { id: "calendar", name: "日程安排", group: "work" },
  { id: "checklist", name: "任务清单", group: "work" },
  { id: "users", name: "团队协作", group: "work" },
  { id: "briefcase", name: "商务方案", group: "work" },
  { id: "target", name: "目标管理", group: "work" },
  { id: "stamp", name: "审批盖章", group: "work" },
  { id: "receipt", name: "票据报销", group: "work" },
  { id: "kanban", name: "项目看板", group: "work" },
  { id: "presentation", name: "方案宣讲", group: "work" },
  { id: "contract", name: "合同签署", group: "work" },
  { id: "feedback", name: "客户反馈", group: "work" },
  { id: "meeting", name: "会议纪要", group: "work" },
  { id: "recruit", name: "招聘面试", group: "work" },
  { id: "creative", name: "创意设计", group: "create" },
  { id: "writer", name: "文案写作", group: "create" },
  { id: "translate", name: "多语翻译", group: "create" },
  { id: "pen", name: "文字润色", group: "create" },
  { id: "camera", name: "图像识别", group: "create" },
  { id: "music", name: "音乐音频", group: "create" },
  { id: "video", name: "视频剪辑", group: "create" },
  { id: "book", name: "知识阅读", group: "create" },
  { id: "mic", name: "语音播报", group: "create" },
  { id: "film", name: "影视创意", group: "create" },
  { id: "bulb", name: "灵感创意", group: "create" },
  { id: "magic", name: "智能生成", group: "create" },
  { id: "image", name: "图片生成", group: "create" },
  { id: "audio", name: "音频波形", group: "create" },
  { id: "slide", name: "演示幻灯片", group: "create" },
  { id: "edit", name: "内容编辑", group: "create" },
  { id: "color", name: "配色方案", group: "create" },
  { id: "podcast", name: "播客节目", group: "create" },
  { id: "service", name: "智能客服", group: "life" },
  { id: "medical", name: "医疗健康", group: "life" },
  { id: "cart", name: "电商导购", group: "life" },
  { id: "coffee", name: "咖啡休闲", group: "life" },
  { id: "plane", name: "差旅出行", group: "life" },
  { id: "clock", name: "时间管理", group: "life" },
  { id: "home", name: "智能家居", group: "life" },
  { id: "car", name: "汽车出行", group: "life" },
  { id: "food", name: "美食菜谱", group: "life" },
  { id: "fitness", name: "运动健身", group: "life" },
  { id: "pet", name: "萌宠陪伴", group: "life" },
  { id: "map", name: "地图导航", group: "life" },
  { id: "weather", name: "天气查询", group: "life" },
  { id: "game", name: "游戏娱乐", group: "life" },
];

/** 字段里常用位直接展示的顺序；与旧字段前 12 个保持一致，避免用户肌肉记忆变化。 */
export const QUICK_AGENT_AVATAR_IDS: ReadonlyArray<string> = [
  'default',
  'robot',
  'spark',
  'cyber',
  'scholar',
  'service',
  'analytics',
  'shield',
  'code',
  'creative',
  'writer',
  'translate',
];

export const AGENT_AVATAR_DIR = '/agent-avatars';
export const AGENT_AVATAR_FILE_PREFIX = 'nanzi-agent-avatar-';

/** 快选区布局参数（px）：40 图标 + 8 间距 + 约 122 的「更多 +NN」胶囊。 */
export const AGENT_AVATAR_QUICK_ITEM_SIZE = 40;
export const AGENT_AVATAR_QUICK_GAP = 8;
export const AGENT_AVATAR_MORE_WIDTH = 122;

export interface AgentAvatarGroupTab {
  id: AgentAvatarGroupFilter;
  name: string;
  count: number;
}

/** 非默认预设的头像地址：短路径，放在 public 下避免被 Vite 内联成 base64。 */
export function agentAvatarUrl(id: string): string {
  return `${AGENT_AVATAR_DIR}/${AGENT_AVATAR_FILE_PREFIX}${id}.svg`;
}

export function getAgentAvatarGroupName(groupId: AgentAvatarGroupId): string {
  return AGENT_AVATAR_GROUPS.find((group) => group.id === groupId)?.name ?? groupId;
}

/** 弹框顶部标签：第一项为「全部」，后面按固定顺序列出 6 个分组及计数。 */
export function buildAgentAvatarGroupTabs(
  items: ReadonlyArray<{ group: AgentAvatarGroupId }>,
  includeAll = true,
): AgentAvatarGroupTab[] {
  const tabs: AgentAvatarGroupTab[] = includeAll
    ? [{ id: 'all', name: '全部', count: items.length }]
    : [];
  for (const group of AGENT_AVATAR_GROUPS) {
    tabs.push({
      id: group.id,
      name: group.name,
      count: items.filter((item) => item.group === group.id).length,
    });
  }
  return tabs;
}

/**
 * 搜索与分组叠加：先按当前分组过滤，再匹配名称 / 分组名 / id。
 * 搜分组名会命中整组（例如「数据」能搜到数据洞察下的全部图标）。
 */
export function filterAgentAvatars<
  T extends { id: string; name: string; group: AgentAvatarGroupId }
>(items: ReadonlyArray<T>, group: AgentAvatarGroupFilter, query: string): T[] {
  const keyword = String(query || '').trim().toLowerCase();
  return items.filter((item) => {
    if (group !== 'all' && item.group !== group) return false;
    if (!keyword) return true;
    const haystack = `${item.name} ${getAgentAvatarGroupName(item.group)} ${item.id}`.toLowerCase();
    return haystack.includes(keyword);
  });
}

/** 打开弹框时把当前头像值还原成预设 id；空值 = 官方默认，外部地址 = null。 */
export function findAgentAvatarPresetIdByValue(
  items: ReadonlyArray<{ id: string; url: string; isDefault?: boolean }>,
  value: string | null | undefined,
): string | null {
  const current = String(value || '').trim();
  if (!current) {
    return items.find((item) => item.isDefault)?.id ?? null;
  }
  const matched = items.find((item) => String(item.url || '').trim() === current);
  return matched ? matched.id : null;
}

/** 与旧字段的选中判定保持一致：空值高亮官方默认，其它按 URL 精确匹配。 */
export function isAgentAvatarPresetSelected(
  preset: { url: string; isDefault?: boolean },
  value: string | null | undefined,
): boolean {
  const current = String(value || '').trim();
  if (preset.isDefault && !current) return true;
  if (!current) return false;
  return current === String(preset.url || '').trim();
}

/**
 * 根据容器宽度决定常用位展示几个：至少 1 个、最多 total 个。
 * 宽度 0（尚未测量）时先返回全部，挂载后再由 ResizeObserver 收缩。
 */
export function getVisibleAgentAvatarCount(
  containerWidth: number,
  total: number,
  options: { itemSize?: number; gap?: number; moreWidth?: number } = {},
): number {
  if (!Number.isFinite(total) || total <= 0) return 0;
  const itemSize = options.itemSize ?? AGENT_AVATAR_QUICK_ITEM_SIZE;
  const gap = options.gap ?? AGENT_AVATAR_QUICK_GAP;
  const moreWidth = options.moreWidth ?? AGENT_AVATAR_MORE_WIDTH;
  if (!Number.isFinite(containerWidth) || containerWidth <= 0 || itemSize <= 0) {
    return total;
  }
  const fit = Math.floor((containerWidth - moreWidth + gap) / (itemSize + gap));
  return Math.max(1, Math.min(total, fit));
}
