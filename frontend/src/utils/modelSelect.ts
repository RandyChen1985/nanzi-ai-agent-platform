/**
 * 模型下拉（版本配置 / 工具高级配置 / 系统配置）的纯函数集合。
 *
 * 抽出来的目的：模型列表动辄几十条，搜索、过滤与文案必须有确定行为并被单测锁住，
 * 而不是散落在各处的模板表达式里。
 */

export type SelectableModel = {
  model_id: string;
  name?: string | null;
  type?: string | null;
  is_active?: boolean | null;
  thinking_enable?: boolean | null;
};

export type ModelSelectOption = {
  value: string;
  label: string;
  /** 富展示第一行：模型名称优先，为空时回退 model_id */
  displayName?: string;
  /** 富展示小字：与名称不同的 model_id（相同则为空，避免重复） */
  modelId?: string;
  /** 富展示第二行：类型 / 深度思考等说明 */
  meta?: string;
  /** 是否多模态（用于给 meta 配图标） */
  multimodal?: boolean;
};

/** 模型数量达到该阈值才展示搜索框（与输入框的模型切换器保持一致） */
export const MODEL_SEARCH_THRESHOLD = 6;

/** 平台里视为「多模态」的模型类型（与系统配置页的判定保持一致） */
export const MULTIMODAL_MODEL_TYPES = ['multimodal', 'vision', 'image2text'];

export function isMultimodalModelType(type?: string | null): boolean {
  return MULTIMODAL_MODEL_TYPES.includes(String(type || '').toLowerCase());
}

export type ModelDisplayInfo = {
  /** 主标题：模型名称优先，空名称回退 model_id */
  name: string;
  /** 与主标题不同的 model_id；为空表示不需要重复展示 */
  modelId: string;
  /** 类型 / 深度思考等补充说明 */
  meta: string;
  multimodal: boolean;
};

const MODEL_TYPE_DISPLAY_LABELS: Record<string, string> = {
  llm: '文本',
  multimodal: '多模态',
  vision: '多模态',
  image2text: '多模态',
  embedding: 'Embedding',
  stt: '语音识别',
};

/**
 * 模型展示信息：名称主显示，ID 只在和名称不同时作为小字展示。
 *
 * 模型管理里 name 与 model_id 可能一致（例如模型名为 qwen3.6-35b），
 * 这时再单独显示一行 ID 只是重复；为空 / 纯空白时回退 ID，避免出现空标题。
 */
export function modelDisplayInfo(model: SelectableModel): ModelDisplayInfo {
  const modelId = String(model.model_id ?? '').trim();
  const name = String(model.name ?? '').trim() || modelId;
  const parts: string[] = [];
  const typeLabel = MODEL_TYPE_DISPLAY_LABELS[String(model.type || '').toLowerCase()];
  if (typeLabel) parts.push(typeLabel);
  if (model.thinking_enable) parts.push('深度思考');
  return {
    name,
    modelId: name === modelId ? '' : modelId,
    meta: parts.join(' · '),
    multimodal: isMultimodalModelType(model.type),
  };
}

export type HighlightSegment = { text: string; match: boolean };

/** 把命中片段切成「普通 / 高亮」段，供模板逐段渲染（全部出现都高亮，不区分大小写）。 */
export function highlightMatchSegments(text?: string | null, query?: string | null): HighlightSegment[] {
  const raw = String(text ?? '');
  const needle = String(query ?? '').trim();
  if (!raw) return [];
  if (!needle) return [{ text: raw, match: false }];

  // 用原始字符串上的正则匹配获取真实下标：toLowerCase() 可能改变 UTF-16 长度
  // （如 İ → i + 组合点），再做 slice 会截错位置；同时把查询里的正则元字符转义。
  const pattern = new RegExp(needle.replace(/[.*+?^${}()|[\]\\]/g, '\\$&'), 'gi');
  const segments: HighlightSegment[] = [];
  let cursor = 0;
  let hit: RegExpExecArray | null;
  while ((hit = pattern.exec(raw)) !== null) {
    if (!hit[0]) break;
    if (hit.index > cursor) segments.push({ text: raw.slice(cursor, hit.index), match: false });
    segments.push({ text: raw.slice(hit.index, hit.index + hit[0].length), match: true });
    cursor = hit.index + hit[0].length;
  }
  if (!segments.length) return [{ text: raw, match: false }];
  if (cursor < raw.length) segments.push({ text: raw.slice(cursor), match: false });
  return segments;
}

export type ModelMenuPlacementInput = {
  viewportHeight: number;
  triggerTop: number;
  triggerBottom: number;
  /** 期望的最大菜单高度（含搜索头），默认 380px */
  preferredHeight?: number;
};

export type ModelMenuPlacement = { openUpward: boolean; maxHeight: number };

/**
 * 输入搜索词后键盘高亮项该落在哪一项。
 *
 * - 无搜索词：回到当前已选值（钉住项在 options 里也有，因此已知当前值仍能命中）；
 * - 有搜索词：落在第一条模型候选（跳过「跟随编排模型 / 使用默认模型」等钉住项）；
 * - 搜索后只剩钉住项（无匹配模型）：返回 -1，避免回车误选空选项。
 */
export function resolveModelSearchActiveIndex(
  options: ModelSelectOption[] | null | undefined,
  query: string | null | undefined,
  selectedValue: string | null | undefined,
): number {
  const list = options || [];
  if (!list.length) return 0;
  if (!String(query ?? '').trim()) {
    const selectedIndex = list.findIndex((option) => option.value === String(selectedValue ?? ''));
    return selectedIndex >= 0 ? selectedIndex : 0;
  }
  return list.findIndex((option) => Boolean(option.displayName));
}

const MODEL_MENU_EDGE_GAP = 8;
const MODEL_MENU_PREFERRED_HEIGHT = 380;

/**
 * 模型菜单因名称/类型/ID 三层展示而变高：按触发器的实际位置决定上/下展开，
 * 并把菜单 maxHeight 限制在可用空间内，避免底部选项被视口裁掉却无法滚动。
 */
export function resolveModelMenuPlacement({
  viewportHeight,
  triggerTop,
  triggerBottom,
  preferredHeight = MODEL_MENU_PREFERRED_HEIGHT,
}: ModelMenuPlacementInput): ModelMenuPlacement {
  const spaceBelow = Math.max(0, viewportHeight - triggerBottom - MODEL_MENU_EDGE_GAP);
  const spaceAbove = Math.max(0, triggerTop - MODEL_MENU_EDGE_GAP);
  const openUpward = spaceBelow < preferredHeight && spaceAbove > spaceBelow;
  const available = openUpward ? spaceAbove : spaceBelow;
  return { openUpward, maxHeight: Math.min(preferredHeight, available) };
}

/** 可被版本/工具配置选择的模型：仅启用中的 LLM 与多模态模型 */
export function selectableLlmModels<T extends SelectableModel>(models: T[] | null | undefined): T[] {
  return (models || []).filter(
    (model) => (model.type === 'llm' || model.type === 'multimodal') && Boolean(model.is_active),
  );
}

/**
 * 按名称或 model_id 做大小写不敏感匹配；查询为空时返回全部并保持原始顺序。
 * 名称与 ID 都参与匹配，便于用渠道 ID 直接定位同名模型。
 */
export function filterSelectableModels<T extends SelectableModel>(
  models: T[] | null | undefined,
  query: string,
): T[] {
  const list = models || [];
  const keyword = String(query ?? '').trim().toLowerCase();
  if (!keyword) return [...list];
  return list.filter((model) => {
    const name = String(model.name ?? '').toLowerCase();
    const id = String(model.model_id ?? '').toLowerCase();
    return name.includes(keyword) || id.includes(keyword);
  });
}

/** 是否需要展示搜索框：模型太少时搜索框只会挤占空间 */
export function shouldShowModelSearch(modelCount: number): boolean {
  return Number(modelCount) >= MODEL_SEARCH_THRESHOLD;
}

/** 选项文案：多模态带视觉前缀；按需附带 model_id 与「· 多模态」之类的补充标签 */
export function modelOptionLabel(
  model: SelectableModel,
  options: { showModelId?: boolean; multimodalBadge?: string } = {},
): string {
  const prefix = isMultimodalModelType(model.type) ? '🖼️ ' : '';
  const name = String(model.name ?? '').trim() || String(model.model_id ?? '');
  const base = options.showModelId ? `${prefix}${name} (${model.model_id})` : `${prefix}${name}`;
  const badge = options.multimodalBadge && isMultimodalModelType(model.type) ? ` ${options.multimodalBadge}` : '';
  return `${base}${badge}`;
}

/** 候选模型 → 下拉选项 */
export function buildModelOptions(
  models: SelectableModel[] | null | undefined,
  options: { showModelId?: boolean; multimodalBadge?: string } = {},
): ModelSelectOption[] {
  return (models || []).map((model) => {
    const display = modelDisplayInfo(model);
    return {
      value: model.model_id,
      label: modelOptionLabel(model, options),
      displayName: display.name,
      modelId: display.modelId,
      meta: display.meta,
      multimodal: display.multimodal,
    };
  });
}

/**
 * 始终置顶、且不参与搜索过滤的「钉住」选项：
 * - 列表外的当前值（例如来自环境变量、已被删除或停用的模型），需保留才能看出当前配置是什么；
 * - 允许空值时清空/跟随上层的选项。
 */
export function buildPinnedModelOptions(
  allModels: SelectableModel[] | null | undefined,
  selectedValue: string,
  options: { allowEmpty?: boolean; emptyLabel?: string; unknownOptionLabel?: string } = {},
): ModelSelectOption[] {
  const pinned: ModelSelectOption[] = [];
  const value = String(selectedValue ?? '');
  const known = (allModels || []).some((model) => model.model_id === value);
  if (value && options.unknownOptionLabel && !known) {
    pinned.push({ value, label: `${value} (${options.unknownOptionLabel})` });
  }
  if (options.allowEmpty) {
    pinned.push({ value: '', label: options.emptyLabel ?? '跟随智能体默认配置' });
  }
  return pinned;
}

export type ModelSelectionLabelOptions = {
  allowEmpty?: boolean;
  emptyLabel?: string;
  placeholder?: string;
  showModelId?: boolean;
  unknownOptionLabel?: string;
};

export interface ChatModelSwitchInput {
  versionAllowsSwitch: boolean;
  chatModels: SelectableModel[];
}

export interface ChatModelSwitchDecision {
  visible: boolean;
  options: ModelSelectOption[];
  emptyHint: string;
}

/** 候选为空时的兜底文案：白名单里勾选的模型后来全被停用。 */
const CHAT_MODEL_EMPTY_HINT = '你的可用模型已全部停用，请联系管理员';

/**
 * 输入框候选 = 白名单候选（后端 scope=chat 已过滤）。
 *
 * **不并入智能体默认模型**：下拉第一项固定是「使用默认模型」（不覆盖 = 跟随智能体/平台默认），
 * 再把默认模型单列成一个可选项是重复的——两者点下去的效果完全一样。
 * 因此只要候选 ≥1（下拉里「使用默认模型」+ 至少一个模型 = 至少两项可选）就显示切换器；
 * 候选为空时返回 emptyHint，让「白名单生效了」与「功能坏了」可区分，而不是静默消失。
 */
export function resolveChatModelSwitch(input: ChatModelSwitchInput): ChatModelSwitchDecision {
  if (!input.versionAllowsSwitch) {
    return { visible: false, options: [], emptyHint: '' };
  }

  const chatModels = input.chatModels || [];
  const options: ModelSelectOption[] = [];
  const seen = new Set<string>();

  for (const model of chatModels) {
    if (seen.has(model.model_id)) continue;
    seen.add(model.model_id);
    options.push({ value: model.model_id, label: modelOptionLabel(model) });
  }

  if (options.length === 0) {
    return { visible: false, options: [], emptyHint: CHAT_MODEL_EMPTY_HINT };
  }
  return { visible: true, options, emptyHint: '' };
}

/**
 * 触发器上显示的文案：
 * - 有值时显示命中模型的标签（找不到定义时回退原始 model_id，避免空白触发器）；
 * - 空值时，允许空选项的下拉显示 emptyLabel（例如「跟随编排模型」），否则显示占位提示。
 */
export function resolveModelSelectionLabel(
  models: SelectableModel[] | null | undefined,
  modelValue: string,
  options: ModelSelectionLabelOptions = {},
): string {
  const emptyLabel = options.emptyLabel ?? '跟随智能体默认配置';
  const placeholder = options.placeholder ?? '选择模型...';
  if (!modelValue) return options.allowEmpty ? emptyLabel : placeholder;
  const matched = (models || []).find((model) => model.model_id === modelValue);
  if (matched) return modelOptionLabel(matched, { showModelId: options.showModelId });
  return options.unknownOptionLabel ? `${modelValue} (${options.unknownOptionLabel})` : modelValue;
}

/** 权限弹窗模型资源项的最小形态：资源接口的 id 即 model_id，name/description 为展示名 */
export interface PermissionModelLike {
  id?: string;
  model_id?: string;
  name?: string | null;
  display_name?: string | null;
  platform_name?: string | null;
}

export interface PermissionModelGroups<T> {
  /** 已勾选：按列表原序返回，且**无论是否匹配搜索词都保留**——搜索时也不能让用户以为配置丢了 */
  selected: T[];
  /** 未勾选且匹配搜索词的；搜索词为空时就是全部未勾选项 */
  others: T[];
}

/**
 * 权限弹窗「可用模型」页的分组：模型动辄几十条，已勾选项若混在原序里会被淹没，
 * 因此拆成「已选」与「其余」两段，由界面各带一个小标题渲染。
 *
 * - 已选段按列表原序（不是勾选顺序），搜索时**不做过滤**；
 * - 其余段按名称（name / display_name / platform_name）与 ID（model_id / id）大小写不敏感匹配；
 * - 不修改入参，`models` 为 null 时返回两个空数组。
 */
export function groupPermissionModels<T extends PermissionModelLike>(
  models: T[] | null | undefined,
  query: string,
  selectedIds?: string[] | null,
): PermissionModelGroups<T> {
  const list = models || [];
  const selected = new Set((selectedIds || []).map((id) => String(id)));

  const idOf = (model: T): string => String(model.model_id ?? model.id ?? '');
  const labelsOf = (model: T): string[] =>
    [model.name, model.display_name, model.platform_name]
      .filter((value) => value !== null && value !== undefined && String(value) !== '')
      .map((value) => String(value).toLowerCase());

  const keyword = String(query ?? '').trim().toLowerCase();
  const chosen: T[] = [];
  const others: T[] = [];

  for (const model of list) {
    if (selected.has(idOf(model))) {
      chosen.push(model);
      continue;
    }
    if (!keyword) {
      others.push(model);
      continue;
    }
    const hit =
      idOf(model).toLowerCase().includes(keyword) ||
      labelsOf(model).some((label) => label.includes(keyword));
    if (hit) others.push(model);
  }

  return { selected: chosen, others };
}
