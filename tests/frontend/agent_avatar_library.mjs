// 智能体头像图标库的纯函数行为验证：用 Node 真跑 agentAvatarLibrary.ts，
// 不只看源码里有没有某个字符串。
//
// 固定口径（与原型一致）：
// - 100 个预设，6 个业务分组：通用与官方 14 / 技术研发 20 / 数据洞察 16 /
//   办公与业务 18 / 内容与创意 18 / 生活与服务 14；
// - 常用位 12 个，其余收进「更多」；
// - 搜索同时匹配名称、分组名与 id；搜索与当前分组叠加；
// - 智能体头像地址上限是 255（全局 AI 形象另为 2048），所有预设必须走短路径。
import assert from 'node:assert/strict';

import {
  AGENT_AVATAR_GROUPS,
  PRESET_AGENT_AVATAR_RECORDS,
  QUICK_AGENT_AVATAR_IDS,
  agentAvatarUrl,
  buildAgentAvatarGroupTabs,
  filterAgentAvatars,
  findAgentAvatarPresetIdByValue,
  getAgentAvatarGroupName,
  getVisibleAgentAvatarCount,
  isAgentAvatarPresetSelected,
} from '../../frontend/src/utils/agentAvatarLibrary.ts';

const records = PRESET_AGENT_AVATAR_RECORDS;

// --- 1. 100 个预设、id / 名称唯一、分组齐全 ---
assert.equal(records.length, 100, '预设总数应为 100');
assert.equal(new Set(records.map((entry) => entry.id)).size, 100, 'id 不得重复');
assert.equal(new Set(records.map((entry) => entry.name)).size, 100, '名称不得重复');
assert.equal(AGENT_AVATAR_GROUPS.length, 6, '应有 6 个场景分组');
assert.deepEqual(
  AGENT_AVATAR_GROUPS.map((group) => group.id),
  ['official', 'tech', 'data', 'work', 'create', 'life'],
);

const groupCounts = records.reduce((acc, entry) => {
  acc[entry.group] = (acc[entry.group] || 0) + 1;
  return acc;
}, {});
assert.deepEqual(groupCounts, {
  official: 14,
  tech: 20,
  data: 16,
  work: 18,
  create: 18,
  life: 14,
});

// 原有 18 款（官方默认 + 17 款风格化）必须原样保留
for (const legacyId of [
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
  'legal',
  'finance',
  'medical',
  'devops',
  'marketing',
  'assistant',
]) {
  assert.ok(records.some((entry) => entry.id === legacyId), `原有预设不能丢：${legacyId}`);
}

const defaultRecord = records.find((entry) => entry.isDefault);
assert.equal(defaultRecord?.id, 'default');
assert.equal(records.filter((entry) => entry.isDefault).length, 1, '只能有一个官方默认');

// --- 2. 常用位 12 个，顺序与旧字段前 12 个一致 ---
assert.deepEqual(QUICK_AGENT_AVATAR_IDS, [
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
]);
assert.equal(new Set(QUICK_AGENT_AVATAR_IDS).size, 12);
for (const id of QUICK_AGENT_AVATAR_IDS) {
  assert.ok(records.some((entry) => entry.id === id), `常用位必须存在于预设中：${id}`);
}

// --- 3. 短路径与分组名 ---
assert.equal(agentAvatarUrl('robot'), '/agent-avatars/nanzi-agent-avatar-robot.svg');
assert.equal(agentAvatarUrl('crown'), '/agent-avatars/nanzi-agent-avatar-crown.svg');
assert.equal(getAgentAvatarGroupName('official'), '通用与官方');
assert.equal(getAgentAvatarGroupName('life'), '生活与服务');

// --- 4. 分组标签：全部在首位，计数与记录一致 ---
const tabs = buildAgentAvatarGroupTabs(records);
assert.equal(tabs.length, 7);
assert.equal(tabs[0].id, 'all');
assert.equal(tabs[0].name, '全部');
assert.equal(tabs[0].count, 100);
assert.deepEqual(
  Object.fromEntries(tabs.slice(1).map((tab) => [tab.id, tab.count])),
  { official: 14, tech: 20, data: 16, work: 18, create: 18, life: 14 },
);
assert.equal(
  buildAgentAvatarGroupTabs(records, false).length,
  6,
  '不传全部时只返回 6 个真实分组',
);

// --- 5. 过滤：分组与搜索叠加；搜索匹配名称 / 分组名 / id ---
assert.equal(filterAgentAvatars(records, 'all', '').length, 100);
assert.equal(filterAgentAvatars(records, 'official', '').length, 14);
assert.equal(filterAgentAvatars(records, 'tech', '').length, 20);
assert.equal(filterAgentAvatars(records, 'data', '数据').length, 16, '分组名命中时整组返回');
assert.equal(filterAgentAvatars(records, 'all', '数据').length, 17, '名称里的数据 + 数据洞察整组');
assert.equal(filterAgentAvatars(records, 'all', '数据洞察').length, 16);
assert.equal(filterAgentAvatars(records, 'official', '数据').length, 0, '搜索不能越过当前分组');
assert.deepEqual(
  filterAgentAvatars(records, 'all', '客服').map((entry) => entry.id),
  ['service'],
);
assert.deepEqual(
  filterAgentAvatars(records, 'all', '智能小机').map((entry) => entry.id),
  ['robot'],
);
assert.deepEqual(
  filterAgentAvatars(records, 'all', 'ROBOT').map((entry) => entry.id),
  ['robot'],
  'id 搜索忽略大小写',
);
assert.deepEqual(
  filterAgentAvatars(records, 'all', 'A/B').map((entry) => entry.id),
  ['abtest'],
);
assert.equal(filterAgentAvatars(records, 'all', '  数据  ').length, 17, '查询词需要 trim');
assert.equal(filterAgentAvatars(records, 'all', 'zzz').length, 0);

// --- 6. 当前值反查预设 / 选中判断 ---
const samplePresets = [
  { id: 'default', url: '/assets/default.svg', isDefault: true },
  { id: 'robot', url: '/agent-avatars/nanzi-agent-avatar-robot.svg' },
  { id: 'crown', url: '/agent-avatars/nanzi-agent-avatar-crown.svg' },
];
assert.equal(findAgentAvatarPresetIdByValue(samplePresets, ''), 'default', '空值选中官方默认');
assert.equal(findAgentAvatarPresetIdByValue(samplePresets, '   '), 'default');
assert.equal(findAgentAvatarPresetIdByValue(samplePresets, null), 'default');
assert.equal(findAgentAvatarPresetIdByValue(samplePresets, undefined), 'default');
assert.equal(
  findAgentAvatarPresetIdByValue(samplePresets, ' /agent-avatars/nanzi-agent-avatar-robot.svg '),
  'robot',
);
assert.equal(findAgentAvatarPresetIdByValue(samplePresets, '/assets/default.svg'), 'default');
assert.equal(findAgentAvatarPresetIdByValue(samplePresets, 'https://cdn.example.com/a.png'), null);

assert.equal(isAgentAvatarPresetSelected(samplePresets[0], ''), true);
assert.equal(isAgentAvatarPresetSelected(samplePresets[0], null), true);
assert.equal(isAgentAvatarPresetSelected(samplePresets[0], samplePresets[1].url), false);
assert.equal(isAgentAvatarPresetSelected(samplePresets[0], samplePresets[0].url), true);
assert.equal(isAgentAvatarPresetSelected(samplePresets[1], samplePresets[1].url), true);
assert.equal(isAgentAvatarPresetSelected(samplePresets[1], ` ${samplePresets[1].url} `), true);
assert.equal(isAgentAvatarPresetSelected(samplePresets[1], '/assets/default.svg'), false);
assert.equal(isAgentAvatarPresetSelected(samplePresets[1], 'https://cdn.example.com/a.png'), false);

// --- 7. 快选区数量：按容器宽度收缩，至少 1 个 ---
assert.equal(getVisibleAgentAvatarCount(936, 12), 12, '宽容器最多展示全部 12 个常用');
assert.equal(getVisibleAgentAvatarCount(640, 12), 10);
assert.equal(getVisibleAgentAvatarCount(304, 12), 3, '390 移动端窄容器回落到 3 个');
assert.equal(getVisibleAgentAvatarCount(200, 12), 1, '极窄容器至少保留 1 个，避免把「更多」裁掉');
assert.equal(getVisibleAgentAvatarCount(0, 12), 12, '容器尚未测量时先展示全部，挂载后再收缩');
assert.equal(getVisibleAgentAvatarCount(936, 8), 8, '常用位不足 12 时不超过总数');
assert.equal(getVisibleAgentAvatarCount(100, 0), 0, '没有预设时返回 0');
assert.equal(getVisibleAgentAvatarCount(304, 12, { itemSize: 32, gap: 8, moreWidth: 104 }), 5);

console.log('agent_avatar_library: all assertions passed');
