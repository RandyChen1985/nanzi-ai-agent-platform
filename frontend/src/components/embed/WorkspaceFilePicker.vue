<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from "vue";
import axios from "@/utils/axios";
import { listTeamSpaces, type TeamSpace } from "@/api/fsTeam";
import { isTeamRootEntry } from "@/utils/workspaceTeamRoot";

interface FileItem {
  name: string;
  path: string;
  is_dir: boolean;
  size: number;
  mtime: number;
  is_public?: boolean;
  readonly?: boolean;
  /** 资源标识（团队条目才用得上：`team/<space_id>/<rel>`）。 */
  ref?: string | null;
  /** 团队空间条目所属空间 id；非团队路径为空。 */
  team_space_id?: string | null;
  my_permission?: string | null;
}

interface RecentItem {
  path: string;
  name: string;
  mtime: number;
}

interface PickerRow {
  path: string;
  name: string;
  isDir: boolean;
  size: number;
  section: "recent" | "dir" | "search";
  /** 搜索结果来源标签（团队条目显示「团队 · 开发部」）。 */
  sourceLabel?: string;
  /** 团队空间条目：用于进入目录时同步顶部 tab。 */
  isTeam?: boolean;
  /** 该条目的权限（团队目录用来显示可编辑/只读）。 */
  permission?: string | null;
}

const props = withDefaults(
  defineProps<{
    /** 打开 @ 选择器时输入框里 @ 后面的词，作为搜索框初值并触发一次搜索 */
    initialKeyword?: string;
    /** 已挂到输入框的本地路径，用于置灰 */
    mountedPaths?: string[];
  }>(),
  { initialKeyword: "", mountedPaths: () => [] },
);

const emit = defineEmits<{
  (
    e: "select",
    payload: {
      type: "local_file" | "local_dir";
      path: string;
      name: string;
      size: number;
      ext: string;
    },
  ): void;
  (e: "open-workspace"): void;
  (e: "close"): void;
}>();

const RECENT_LIMIT = 5;
const SEARCH_MAX = 30;
/** 我的目录 tab 多取一些再过滤掉团队条目，避免团队结果占满 30 个名额。 */
const SEARCH_FETCH_MAX = 200;
const SEARCH_DEBOUNCE_MS = 250;

const keyword = ref(props.initialKeyword);
const loading = ref(false);
const failed = ref(false);
const truncated = ref(false);
const items = ref<FileItem[]>([]);
const recent = ref<RecentItem[]>([]);
const activeIndex = ref(0);
const breadcrumbs = ref<{ name: string; path: string }[]>([]);
const searchInput = ref<HTMLInputElement | null>(null);
const listEl = ref<HTMLElement | null>(null);

const resetListScroll = () => {
  if (listEl.value) listEl.value.scrollTop = 0;
};

/* ── 团队空间 ──
 *
 * 后端其实早就支持了：`get_allowed_fs_roots()` 含团队根，所以虚拟根里会出现一个
 * `team` 目录、搜索（不带 path）也**已经会命中**团队文件并返回 `ref=team/<id>/...`。
 * 问题是用户看不懂：`team` 是内部名，点进去是一串 slug，也没有读写标识。
 *
 * 所以这里不改后端，只把「本来就能用」变成「本来就能懂」：
 * - 虚拟根里的 `team` 条目隐藏，改由顶部「团队空间」tab 承载；
 * - 团队 tab 先列**空间名**（带可编辑/只读徽标），不出现 slug；
 * - 进空间后复用现有目录浏览（用 `<teamRoot>/<slug>` 作 path）；
 * - 搜索命中的团队文件加「团队 · 空间名」来源标签。
 */
const teamSpaces = ref<TeamSpace[]>([]);
/** 团队根绝对路径：从虚拟根里那条 `team` 条目取，不自己拼。 */
const teamRoot = ref("");
const spaceListMode = ref(false);
const activeTab = ref<"workspace" | "team">("workspace");
const teamSpacesLoading = ref(false);
/** 当前所在团队空间（面包屑上用空间名而不是 slug）。 */
const activeSpace = ref<TeamSpace | null>(null);
let teamSpacesPromise: Promise<void> | null = null;

const loadTeamSpaces = async () => {
  if (teamSpaces.value.length) return;
  if (!teamSpacesPromise) {
    teamSpacesLoading.value = true;
    teamSpacesPromise = (async () => {
      try {
        teamSpaces.value = await listTeamSpaces();
      } catch {
        // 保留已有数据并允许下次调用重试；并发请求不能把成功结果覆盖成空列表。
      } finally {
        teamSpacesLoading.value = false;
        teamSpacesPromise = null;
      }
    })();
  }
  await teamSpacesPromise;
};

/** 搜索结果里团队条目的「团队 · 空间名」标签。 */
const spaceNameById = computed(() => {
  const map = new Map<string, string>();
  for (const space of teamSpaces.value) map.set(space.id, space.name);
  return map;
});

const sourceLabelOf = (item: FileItem): string | undefined => {
  const id = item.team_space_id;
  if (!id) return undefined;
  return `团队 · ${spaceNameById.value.get(id) || "未知空间"}`;
};

/** 进某个团队空间：path 用 `<teamRoot>/<slug>`，目录浏览逻辑完全复用。 */
const enterSpace = (space: TeamSpace) => {
  spaceListSeq += 1;
  activeTab.value = "team";
  spaceListMode.value = false;
  activeSpace.value = space;
  breadcrumbs.value = [{ name: space.name, path: `${teamRoot.value}/${space.slug}` }];
  clearKeywordSilently();
  void loadDir(`${teamRoot.value}/${space.slug}`);
  focusSearch();
  resetListScroll();
};

const dirCache = new Map<string, FileItem[]>();
let searchTimer: ReturnType<typeof setTimeout> | null = null;
let searchSeq = 0;
let suppressKeywordReset = false;

/** 导航切换目录/空间时程序化清空搜索词，阻止 watch(keyword) 微任务覆盖 loadDir 正在进行的 loading 态。 */
const clearKeywordSilently = () => {
  if (searchTimer) {
    clearTimeout(searchTimer);
    searchTimer = null;
  }
  searchSeq += 1;
  truncated.value = false;
  if (keyword.value !== "") {
    suppressKeywordReset = true;
    keyword.value = "";
  }
};

const isSearching = computed(() => keyword.value.trim().length > 0);
const isMobileViewport = () => window.innerWidth < 640;

/**
 * 是否是虚拟根里那条「团队根」。
 *
 * 判据本体在 `@/utils/workspaceTeamRoot`：聊天抽屉的「我的空间」列表也要摘掉同一条
 * 内部目录，两处必须同一份口径（一份只认名字的实现会把真实的 `team` 目录误伤）。
 */
const isTeamRootItem = (item: FileItem) => isTeamRootEntry(item);
const normalizePickerPath = (value: string) => value.replace(/\\/g, "/").replace(/\/+$/, "");
/** 路径是否落在团队根下，用于进入搜索结果里的目录时同步顶部 tab。 */
const isTeamPath = (path: string) => {
  const root = normalizePickerPath(teamRoot.value || "");
  const target = normalizePickerPath(path || "");
  return Boolean(root) && (target === root || target.startsWith(`${root}/`));
};
/** 列表/搜索项是否属于团队空间：team_space_id 最可靠，path/ref 兜底。 */
const isTeamFileItem = (item: FileItem) =>
  Boolean(item.team_space_id) || isTeamPath(item.path) || String(item.ref || "").startsWith("team/");

const sortItems = (list: FileItem[]) =>
  [...list].sort(
    (a, b) => Number(b.is_dir) - Number(a.is_dir) || a.name.localeCompare(b.name, "zh"),
  );

/** 过滤掉停用空间（status=0）：停用后无法列目录/选文件，团队 tab 角标与列表计数必须一致。 */
const enabledTeamSpaces = computed(() =>
  teamSpaces.value.filter((space) => space.status !== 0),
);

const rows = computed<PickerRow[]>(() => {
  // 空间列表层：只列空间名（带权限徽标），不出现 slug
  if (spaceListMode.value && !isSearching.value) {
    // 停用空间（status=0）不进选择器：选进去只会列出空目录 / 直接 403，
    // 用户会以为文件丢了（review H14）。空间管理页里仍能看到并重新启用它。
    return enabledTeamSpaces.value
      .map((space) => ({
        path: `${teamRoot.value}/${space.slug}`,
        name: space.name,
        isDir: true,
        size: 0,
        section: "dir" as const,
        isTeam: true,
        permission: space.my_permission ?? null,
      }));
  }
  if (isSearching.value) {
    return sortItems(items.value).map((item) => ({
      path: item.path,
      name: item.name,
      isDir: item.is_dir,
      size: item.size,
      section: "search" as const,
      sourceLabel: sourceLabelOf(item),
      isTeam: isTeamFileItem(item),
      permission: item.my_permission ?? null,
    }));
  }
  const recentRows: PickerRow[] =
    breadcrumbs.value.length === 0
      ? recent.value.slice(0, RECENT_LIMIT).map((item) => ({
          path: item.path,
          name: item.name,
          isDir: false,
          size: 0,
          section: "recent" as const,
        }))
      : [];
  const dirRows: PickerRow[] = sortItems(items.value).map((item) => ({
    path: item.path,
    name: item.name,
    isDir: item.is_dir,
    size: item.size,
    section: "dir" as const,
    isTeam: isTeamFileItem(item),
    permission: item.my_permission ?? null,
  }));
  return [...recentRows, ...dirRows];
});

const footerLabel = computed(() => {
  if (loading.value || teamSpacesLoading.value) return "加载中…";
  if (spaceListMode.value && !isSearching.value) {
    return enabledTeamSpaces.value.length
      ? `共 ${enabledTeamSpaces.value.length} 个团队空间`
      : "还没有可访问的团队空间";
  }
  if (isSearching.value) {
    return truncated.value && rows.value.length > 0
      ? `结果较多，仅显示 ${rows.value.length} 项`
      : `搜索到 ${rows.value.length} 项`;
  }
  if (breadcrumbs.value.length === 0 && recent.value.length > 0) {
    return `最近 ${Math.min(recent.value.length, RECENT_LIMIT)} 个 · 当前目录 ${items.value.length} 项`;
  }
  return `当前目录 ${items.value.length} 项`;
});

const isMounted = (path: string) => props.mountedPaths.includes(path);

const extOf = (name: string) => {
  const idx = name.lastIndexOf(".");
  return idx > 0 ? name.slice(idx).toLowerCase() : "";
};

const formatSize = (bytes: number) => {
  if (!bytes) return "";
  const units = ["B", "KB", "MB", "GB"];
  let value = bytes;
  let unit = 0;
  while (value >= 1024 && unit < units.length - 1) {
    value /= 1024;
    unit += 1;
  }
  return `${value >= 10 || unit === 0 ? Math.round(value) : value.toFixed(1)} ${units[unit]}`;
};

/**
 * 目录/根加载的请求序号（review H17）。
 *
 * 选择器打开时同时有「根目录预热」和「用户已经在敲 @ 搜索」，导航与搜索是两套数据源
 * 却共用 `items`：慢返回的根加载会把搜索结果整体盖掉，表现为「搜到一半列表突然变成目录」。
 *
 * 同时为 `loadRoot` 维护独立的 `rootLoadSeq` + `rootLoading`：
 * 带 `initialKeyword` 打开时 `onMounted` 会紧接着调 `runSearch`（推进 `pickerLoadSeq`），
 * 若用户在 `loadRoot` 返回前清空搜索词，根视图仍需在 `loadRoot` 返回时回填 `items`，
 * 不能因为 `pickerLoadSeq` 已被 `runSearch` 推进而丢弃回包导致永久空白。
 */
let pickerLoadSeq = 0;
let spaceListSeq = 0;
let rootLoadSeq = 0;
const rootLoading = ref(false);
const dirLoading = ref(false);

const loadRoot = async () => {
  spaceListSeq += 1;
  const seq = ++rootLoadSeq;
  const navSeq = ++pickerLoadSeq;
  rootLoading.value = true;
  if (!isSearching.value) {
    loading.value = true;
    failed.value = false;
  }
  try {
    const [recentRes, listRes] = await Promise.all([
      axios.get("/api/v1/chat/fs/recent-files"),
      axios.get("/api/v1/chat/fs/list"),
    ]);
    if (seq !== rootLoadSeq) return;
    // 分离「元数据缓存」与「列表展示」：打开时若带 initialKeyword，onMounted 会紧接着
    // 触发 runSearch（递增 pickerLoadSeq）；元数据（recent / teamRoot / teamSpaces /
    // 根缓存）仍必须落盘，否则清空搜索词回到根视图时会看到一片空白且缺少团队 tab 数据。
    recent.value = recentRes.data?.data?.items ?? [];
    const rawItems: FileItem[] = listRes.data?.data?.items ?? [];
    // 虚拟根里那条 `team` 是内部根：路径留着当拼 `<teamRoot>/<slug>` 的基准，
    // 本身不显示（用户不该看到 `team` 这个名字，更不该点进去看到一串 slug）。
    const teamEntry = rawItems.find((item) => isTeamRootItem(item));
    if (teamEntry) {
      teamRoot.value = teamEntry.path.replace(/[\\/]+$/, "");
      void loadTeamSpaces();
    }
    const rootVisibleItems = rawItems.filter((item) => !isTeamRootItem(item));
    dirCache.set("", rootVisibleItems);
    const inRootView = !isSearching.value && !spaceListMode.value && breadcrumbs.value.length === 0;
    if (inRootView && (seq === rootLoadSeq || navSeq === pickerLoadSeq)) {
      items.value = rootVisibleItems;
      failed.value = false;
      activeIndex.value = 0;
    }
  } catch {
    if (
      seq === rootLoadSeq &&
      !isSearching.value &&
      !spaceListMode.value &&
      breadcrumbs.value.length === 0
    ) {
      failed.value = true;
    }
  } finally {
    if (seq === rootLoadSeq) {
      rootLoading.value = false;
      if (!isSearching.value && !spaceListMode.value && breadcrumbs.value.length === 0) {
        loading.value = false;
      }
    }
  }
};

const loadDir = async (path: string) => {
  const cached = dirCache.get(path);
  if (cached) {
    // 缓存命中也要作废在途请求：否则刚切到的目录会被上一个慢请求覆盖回去。
    // 同时必须复位 `loading`：被作废的那个请求 `finally` 里会因为序号不匹配而跳过，
    // 否则 loading 会永久卡在 true（review P1 复核）。
    pickerLoadSeq += 1;
    dirLoading.value = false;
    items.value = cached;
    activeIndex.value = 0;
    loading.value = false;
    failed.value = false;
    return;
  }
  const seq = ++pickerLoadSeq;
  dirLoading.value = true;
  loading.value = true;
  failed.value = false;
  items.value = [];
  try {
    const res = await axios.get("/api/v1/chat/fs/list", { params: { path } });
    if (seq !== pickerLoadSeq) return;
    items.value = res.data?.data?.items ?? [];
    dirCache.set(path, items.value);
    activeIndex.value = 0;
  } catch {
    if (seq !== pickerLoadSeq) return;
    failed.value = true;
  } finally {
    if (seq === pickerLoadSeq) {
      dirLoading.value = false;
      loading.value = false;
    }
  }
};

const enterSpaceList = async () => {
  const seq = ++spaceListSeq
  activeTab.value = "team";
  pickerLoadSeq += 1
  searchSeq += 1
  dirLoading.value = false
  // teamSpaces 可能还在加载：先把 tab 切到空间列表并显示加载态，避免 await 窗口里
  // 团队 tab 下仍显示「我的目录」的旧文件夹。
  spaceListMode.value = true;
  breadcrumbs.value = [];
  activeSpace.value = null;
  activeIndex.value = 0;
  loading.value = teamSpaces.value.length === 0;
  failed.value = false
  clearKeywordSilently();
  focusSearch();
  resetListScroll();
  await loadTeamSpaces();
  if (seq !== spaceListSeq || isSearching.value) return;
  loading.value = false;
  focusSearch();
  resetListScroll();
};

const enterDir = (row: PickerRow, options?: { resetBreadcrumbs?: boolean }) => {
  spaceListSeq += 1;
  activeTab.value = row.isTeam || isTeamPath(row.path) ? "team" : "workspace";
  spaceListMode.value = false;
  breadcrumbs.value = options?.resetBreadcrumbs
    ? [{ name: row.name, path: row.path }]
    : [...breadcrumbs.value, { name: row.name, path: row.path }];
  clearKeywordSilently();
  void loadDir(row.path);
  focusSearch();
  resetListScroll();
};

/**
 * 当前目录对应的面包屑（根视图为 undefined）。
 *
 * `breadcrumbs.value[len - 1]` 在 `noUncheckedIndexedAccess` 下是 `Crumb | undefined`，
 * 直接取 `.path` 三处都报「可能为 undefined」。收口成一个取值函数。
 */
const lastCrumb = () => breadcrumbs.value[breadcrumbs.value.length - 1];

const goToCrumb = (index: number) => {
  focusSearch();
  resetListScroll();
  spaceListSeq += 1;
  if (index < 0 && activeTab.value === "team") {
    // 团队 tab 的根是空间列表；进入空间后由面包屑根按钮返回列表。
    void enterSpaceList();
    return;
  }
  // index < 0 表示回到根视图（我的目录：公共目录 + 本人工作区）
  breadcrumbs.value = index < 0 ? [] : breadcrumbs.value.slice(0, index + 1);
  clearKeywordSilently();
  activeSpace.value = null;
  if (index < 0) {
    // 回到根视图：作废在途目录/搜索请求并复位 loading，避免旧请求回来盖掉根列表或卡死 loading
    pickerLoadSeq += 1;
    searchSeq += 1;
    dirLoading.value = false;
    loading.value = rootLoading.value && !dirCache.has("");
    failed.value = false;
    spaceListMode.value = false;
    items.value = dirCache.get("") ?? [];
    activeIndex.value = 0;
    return;
  }
  const crumb = breadcrumbs.value[index];
  // 索引来自 UI 点击，正常不会越界；守卫让类型成立，越界时退化为不跳转
  if (crumb) void loadDir(crumb.path);
};

const switchTab = (tab: "workspace" | "team") => {
  // teamRoot 来自根列表；还没拿到时团队空间行没有可用的绝对 path，先不允许切过去。
  if (tab === "team" && !teamRoot.value) return;
  if (activeTab.value === tab) return;
  activeTab.value = tab;
  if (tab === "team") {
    void enterSpaceList();
  } else {
    goToCrumb(-1);
  }
};

const runSearch = async (query: string) => {
  const seq = ++searchSeq;
  const scope = activeTab.value;
  spaceListSeq += 1;
  // 两套计数器必须互相作废：目录请求回来时会写 `items`，若不把在途目录请求打掉，
  // 搜索结果会被它整体覆盖（review P1 复核）；同时复位 dirLoading，避免原 loadDir 的
  // finally 被跳过后 dirLoading 永久卡在 true 导致清空搜索词后死锁在「加载中…」。
  pickerLoadSeq += 1;
  dirLoading.value = false;
  // 搜索结果返回前不展示上一次目录/搜索的旧条目（否则加载窗口内可误点钟旧文件）
  items.value = [];
  loading.value = true;
  failed.value = false;
  try {
    const params: Record<string, string | number> = {
      q: query,
      max_results: scope === "team" ? SEARCH_MAX : SEARCH_FETCH_MAX,
    };
    // 团队 tab 把搜索限制在团队根内；根路径还没拿到时至少用返回项的 team_space_id 过滤。
    if (scope === "team" && teamRoot.value) params.path = teamRoot.value;
    const res = await axios.get("/api/v1/chat/fs/search", {
      params,
    });
    if (seq !== searchSeq) return; // 过期响应直接丢弃，避免旧结果盖掉新结果

    let resultItems: FileItem[] = res.data?.data?.items ?? [];
    if (scope === "team") {
      resultItems = resultItems.filter(isTeamFileItem);
    } else {
      resultItems = resultItems.filter((item) => !isTeamFileItem(item));
    }
    items.value = resultItems.slice(0, SEARCH_MAX);
    // 命中团队文件时要显示「团队 · 空间名」：空间列表可能还没拉过（用户没进过团队 tab），
    // 这里按需补一次，`sourceLabelOf` 是 computed，拉到后会自动重渲染。
    if (!teamSpaces.value.length && items.value.some((item) => item.team_space_id)) {
      void loadTeamSpaces();
    }
    truncated.value = res.data?.data?.truncated === true || resultItems.length > SEARCH_MAX;
    activeIndex.value = 0;
  } catch {
    if (seq !== searchSeq) return;
    failed.value = true;
  } finally {
    if (seq === searchSeq) loading.value = false;
  }
};

const currentDirItems = () =>
  breadcrumbs.value.length === 0
    ? (dirCache.get("") ?? [])
    : (dirCache.get(lastCrumb()?.path ?? "") ?? []);

watch(keyword, (value) => {
  if (searchTimer) {
    clearTimeout(searchTimer);
    searchTimer = null;
  }
  // 由 enterDir / enterSpace / goToCrumb 触发的程序化清空：不得覆盖新目录正在进行的 loading 态
  if (suppressKeywordReset) {
    suppressKeywordReset = false;
    if (!value.trim()) return;
  }
  const query = value.trim();
  if (!query) {
    searchSeq += 1; // 让在途搜索失效，回到目录视图
    failed.value = false;
    truncated.value = false;
    const crumb = lastCrumb();
    const waitingRootLoad =
      breadcrumbs.value.length === 0 && !spaceListMode.value && rootLoading.value && !dirCache.has("");
    if (dirLoading.value || waitingRootLoad) {
      loading.value = true;
      items.value = [];
    } else if (!spaceListMode.value && breadcrumbs.value.length === 0 && !dirCache.has("")) {
      // 根目录请求在搜索期间被作废/失败：重新加载根目录，避免回到空列表且没有重试入口
      loading.value = true;
      items.value = [];
      void loadRoot();
    } else if (!spaceListMode.value && crumb && !dirCache.has(crumb.path)) {
      // 慢目录加载被 runSearch 作废后回包被丢弃（未进 dirCache）：重新加载该目录，
      // 避免清空搜索词时把未加载成功的目录误显示成空目录
      loading.value = true;
      items.value = [];
      void loadDir(crumb.path);
    } else {
      loading.value = false;
      items.value = currentDirItems();
    }
    activeIndex.value = 0;
    return;
  }
  // 输入搜索词后在防抖/请求窗口内不展示旧目录条目；runSearch 开始时会再清一次
  // 同时作废上一轮在途搜索/目录请求，避免 250ms 防抖窗口内旧回包把 items 填回来
  searchSeq += 1;
  pickerLoadSeq += 1;
  dirLoading.value = false;
  items.value = [];
  failed.value = false;
  loading.value = true;
  activeIndex.value = 0;
  searchTimer = setTimeout(() => void runSearch(query), SEARCH_DEBOUNCE_MS);
});

// 移动端不把焦点从 textarea 挪到搜索框：用户继续输入的 @ 关键字只会更新父级 prop。
// 若不同步，列表会一直停在打开时的旧关键字，用户越输越对不上。
watch(
  () => props.initialKeyword,
  (value) => {
    if (value === keyword.value) return;
    keyword.value = value ?? "";
  },
);

const handleReset = () => {
  failed.value = false;
  if (isSearching.value) {
    void runSearch(keyword.value.trim());
    return;
  }
  // 空间列表层没有面包屑，`lastCrumb()` 是 undefined；不单独处理会掉回根视图
  // 但仍停在 spaceListMode，画面与状态对不上。
  if (spaceListMode.value) {
    void enterSpaceList();
    return;
  }
  const crumb = lastCrumb();
  if (crumb) {
    void loadDir(crumb.path);
    return;
  }
  void loadRoot();
};

const pickRow = (row: PickerRow) => {
  if (isMounted(row.path)) return;
  if (row.isDir) {
    // 目录也走既有的 local_dir 附件通道（抽屉里早已支持），只是此前 @ 选择器不暴露。
    emit("select", {
      type: "local_dir",
      path: row.path,
      name: row.name,
      size: 0,
      ext: "",
    });
    return;
  }
  emit("select", {
    type: "local_file",
    path: row.path,
    name: row.name,
    size: row.size,
    ext: extOf(row.name),
  });
};

/** 只有「进入目录」这件事走这里：Tab 或点击目录行右侧的进入按钮。 */
const enterDirRow = (row: PickerRow) => {
  if (!row.isDir) return;
  // 团队 tab 的空间列表层：这些行代表团队空间本身；搜索态下命中的是普通目录，直接进入
  if (spaceListMode.value && !isSearching.value) {
    const space = teamSpaces.value.find((item) => `${teamRoot.value}/${item.slug}` === row.path);
    if (space) enterSpace(space);
    return;
  }
  // 搜索结果可能来自任意子树，不能盲目追加到当前子目录面包屑后面
  enterDir(row, { resetBreadcrumbs: isSearching.value });
};

const scrollActiveIntoView = () => {
  nextTick(() => {
    if (!listEl.value) return;
    const el = listEl.value.querySelector(
      `[data-picker-index="${activeIndex.value}"]`,
    ) as HTMLElement | null;
    if (el && typeof el.scrollIntoView === "function") {
      el.scrollIntoView({ block: "nearest" });
    }
  });
};

const handleKeydown = (e: KeyboardEvent): boolean => {
  // 输入法组合态里的 Enter 是确认候选，不能拿去选定文件/目录。
  if (e.isComposing || e.keyCode === 229) return false;
  if (e.key === "Escape") {
    emit("close");
    return true;
  }
  // 空结果 / 加载中也必须吞掉 Enter 与 Tab：否则会漏成发送消息或把焦点跳走。
  if (e.key === "Enter") {
    const row = rows.value[activeIndex.value];
    if (row) pickRow(row);
    return true;
  }
  if (e.key === "Tab") {
    // Shift+Tab 留给键盘导航（例如从搜索框回到顶部 tab），不用于进入目录。
    if (e.shiftKey) return false;
    const row = rows.value[activeIndex.value];
    if (row?.isDir) enterDirRow(row);
    return true;
  }
  if (!rows.value.length) return false;
  if (e.key === "ArrowDown") {
    activeIndex.value = (activeIndex.value + 1) % rows.value.length;
    scrollActiveIntoView();
    return true;
  }
  if (e.key === "ArrowUp") {
    activeIndex.value = (activeIndex.value - 1 + rows.value.length) % rows.value.length;
    scrollActiveIntoView();
    return true;
  }
  return false;
};

const focusSearch = () => {
  if (isMobileViewport()) return;
  nextTick(() => searchInput.value?.focus());
};

const onSearchKeydown = (e: KeyboardEvent) => {
  if (handleKeydown(e)) e.preventDefault();
};

onMounted(() => {
  void loadRoot();
  const query = keyword.value.trim();
  if (query) void runSearch(query);
  focusSearch();
});

onBeforeUnmount(() => {
  if (searchTimer) clearTimeout(searchTimer);
});

defineExpose({ handleKeydown, focusSearch });
</script>

<template>
  <div class="flex flex-col min-h-0 flex-1">
    <div class="px-3 pt-2 shrink-0">
      <div
        class="flex items-center gap-1 border-b border-gray-100 dark:border-gray-700"
        role="tablist"
        aria-label="目录范围"
      >
        <button
          type="button"
          role="tab"
          :aria-selected="activeTab === 'workspace'"
          class="-mb-px inline-flex items-center gap-1.5 border-b-2 px-2.5 py-1.5 text-[11.5px] font-bold transition-colors focus:outline-none focus-visible:ring-1 focus-visible:ring-primary/40"
          :class="activeTab === 'workspace'
            ? 'border-primary text-primary'
            : 'border-transparent text-gray-400 hover:text-gray-600 dark:hover:text-gray-300'"
          @click="switchTab('workspace')"
        >我的目录</button>
        <button
          type="button"
          role="tab"
          :aria-selected="activeTab === 'team'"
          :disabled="!teamRoot"
          :title="!teamRoot ? '团队空间暂不可用' : '切换团队空间'"
          class="-mb-px inline-flex items-center gap-1.5 border-b-2 px-2.5 py-1.5 text-[11.5px] font-bold transition-colors focus:outline-none focus-visible:ring-1 focus-visible:ring-primary/40 disabled:cursor-not-allowed disabled:opacity-50"
          :class="activeTab === 'team'
            ? 'border-primary text-primary'
            : 'border-transparent text-gray-400 hover:text-gray-600 dark:hover:text-gray-300'"
          @click="switchTab('team')"
        >
          团队空间
          <span
            class="rounded-full px-1 text-[9px] font-semibold leading-4"
            :class="activeTab === 'team' ? 'bg-primary/10 text-primary' : 'bg-gray-100 text-gray-500 dark:bg-gray-800 dark:text-gray-400'"
            :title="`共 ${enabledTeamSpaces.length} 个团队空间`"
          >{{ enabledTeamSpaces.length }}</span>
        </button>
      </div>
    </div>

    <div class="px-3 pt-2 pb-1.5 shrink-0">
      <input
        ref="searchInput"
        v-model="keyword"
        type="search"
        placeholder="搜索文件或目录…"
        class="w-full px-2.5 py-1.5 text-xs rounded-lg border border-gray-200 dark:border-gray-600 bg-gray-50 dark:bg-gray-900 text-gray-900 dark:text-gray-100 placeholder-gray-400 focus:outline-none focus:ring-1 focus:ring-primary/40 focus:border-primary/40"
        @keydown="onSearchKeydown"
      />
    </div>

    <div
      v-if="breadcrumbs.length > 0 && !isSearching"
      class="px-2 pb-1 shrink-0 flex items-center gap-0.5 overflow-x-auto no-scrollbar"
    >
      <button
        type="button"
        class="text-[10px] text-gray-500 dark:text-gray-400 hover:text-primary shrink-0"
        @click="goToCrumb(-1)"
      >{{ activeTab === "team" ? "团队空间" : "我的目录" }}</button>
      <template v-for="(crumb, index) in breadcrumbs" :key="crumb.path">
        <span class="text-[10px] text-gray-300 dark:text-gray-600 shrink-0">/</span>
        <button
          type="button"
          class="text-[10px] shrink-0 truncate max-w-[6rem]"
          :class="index === breadcrumbs.length - 1
            ? 'text-gray-700 dark:text-gray-200 font-medium'
            : 'text-gray-500 dark:text-gray-400 hover:text-primary'"
          :title="crumb.name"
          @click="goToCrumb(index)"
        >{{ crumb.name }}</button>
      </template>
    </div>

    <div
      ref="listEl"
      class="flex-1 overflow-y-auto custom-scrollbar min-h-0 p-1.5 space-y-0.5"
      role="listbox"
      aria-label="文件与目录"
    >
      <div v-if="loading && !rows.length" class="px-2 py-6 text-center text-[11px] text-gray-400">加载中…</div>

      <button
        v-else-if="failed"
        type="button"
        class="w-full px-2 py-6 text-center text-[11px] text-rose-500 hover:underline"
        @click="handleReset"
      >加载失败，点击重试</button>

      <div v-else-if="!rows.length" class="px-2 py-6 text-center text-[11px] text-gray-400">
        <template v-if="isSearching">没有匹配「{{ keyword.trim() }}」的文件或目录</template>
        <template v-else-if="spaceListMode">你还没有可访问的团队空间</template>
        <template v-else>我的目录还没有文件或目录</template>
      </div>

      <template v-else>
        <div
          v-if="rows[0]?.section === 'recent'"
          class="px-2 pt-0.5 pb-1 text-[9px] font-semibold text-gray-400"
        >最近使用</div>

        <div
          v-for="(row, index) in rows"
          :key="`${row.section}_${row.path}`"
          :data-picker-index="index"
          role="option"
          :aria-selected="index === activeIndex"
          tabindex="-1"
          class="w-full flex items-center gap-2 px-2.5 py-1.5 rounded-lg border text-left transition-all"
          :class="[
            index === activeIndex
              ? 'bg-primary/10 border-primary/30 ring-1 ring-primary/20 dark:bg-primary/20 dark:border-primary/40'
              : 'border-transparent hover:bg-gray-50 dark:hover:bg-gray-700/60',
            isMounted(row.path) ? 'opacity-50 cursor-default' : 'cursor-pointer',
          ]"
          :title="row.path"
          @mouseenter="activeIndex = index"
          @click="pickRow(row)"
        >
          <span v-if="spaceListMode && !isSearching" class="shrink-0 text-primary/70">
            <svg class="w-4 h-4" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" aria-hidden="true">
              <path stroke-linecap="round" stroke-linejoin="round" d="M17 20h5v-2a3 3 0 00-5.36-1.86M17 20H7m10 0v-2c0-.66-.13-1.29-.36-1.86M7 20H2v-2a3 3 0 015.36-1.86M7 20v-2c0-.66.13-1.29.36-1.86m0 0a5 5 0 019.28 0M15 7a3 3 0 11-6 0 3 3 0 016 0z" />
            </svg>
          </span>
          <span v-else-if="row.isDir" class="shrink-0 text-amber-500">
            <svg class="w-4 h-4" viewBox="0 0 20 20" fill="currentColor" aria-hidden="true">
              <path d="M2 5.5A1.5 1.5 0 013.5 4h3.6l1.4 1.6h8A1.5 1.5 0 0118 7.1v7.4A1.5 1.5 0 0116.5 16h-13A1.5 1.5 0 012 14.5v-9z" />
            </svg>
          </span>
          <span v-else class="shrink-0 text-slate-400 dark:text-slate-500">
            <svg class="w-4 h-4" viewBox="0 0 20 20" fill="currentColor" aria-hidden="true">
              <path d="M5 2.5A1.5 1.5 0 016.5 1h4.8L17 6.7v10.8A1.5 1.5 0 0115.5 19h-9A1.5 1.5 0 015 17.5v-15z" />
            </svg>
          </span>
          <span class="flex-1 min-w-0">
            <span
              class="block text-[12px] font-medium truncate text-gray-900 dark:text-gray-100"
            >{{ row.name }}</span>
            <!-- 搜索命中团队文件时给出「团队 · 空间名」，否则用户不知道这个文件属于谁 -->
            <span
              v-if="row.sourceLabel"
              class="block text-[9px] text-primary/70 truncate"
            >{{ row.sourceLabel }}</span>
            <span
              v-else-if="row.section === 'search'"
              class="block text-[9px] text-gray-400 truncate"
              :title="row.path"
            >{{ row.path }}</span>
          </span>
          <span
            v-if="spaceListMode && !isSearching && row.permission"
            class="shrink-0 rounded-full border px-1.5 text-[9px] font-normal leading-4"
            :class="row.permission === 'write'
              ? 'border-primary/20 text-primary/70'
              : 'border-gray-300 text-gray-500'"
          >{{ row.permission === 'write' ? '可编辑' : '只读' }}</span>
          <span
            v-else-if="isMounted(row.path)"
            class="shrink-0 text-[9px] text-emerald-600 dark:text-emerald-400"
          >已挂载</span>
          <span
            v-else-if="!row.isDir && row.section !== 'recent' && row.size"
            class="shrink-0 text-[9px] text-gray-400"
          >{{ formatSize(row.size) }}</span>
          <button
            v-if="row.isDir"
            type="button"
            class="ml-0.5 inline-flex h-7 w-7 shrink-0 items-center justify-center rounded-md text-gray-300 transition-colors hover:bg-primary/10 hover:text-primary dark:text-gray-600 dark:hover:bg-primary/20"
            :aria-label="`进入 ${row.name}`"
            :title="'进入目录'"
            tabindex="-1"
            @click.stop="enterDirRow(row)"
          >
            <svg class="h-3.5 w-3.5" viewBox="0 0 20 20" fill="currentColor" aria-hidden="true">
              <path fill-rule="evenodd" d="M7.293 4.293a1 1 0 011.414 0l5 5a1 1 0 010 1.414l-5 5a1 1 0 01-1.414-1.414L11.586 10 7.293 5.707a1 1 0 010-1.414z" clip-rule="evenodd" />
            </svg>
          </button>
        </div>
      </template>
    </div>

    <div
      class="px-3 py-2 border-t border-gray-200 dark:border-gray-700 flex items-center justify-between gap-3 shrink-0 bg-gray-50 dark:bg-gray-900/80"
    >
      <span class="text-[10px] text-gray-500 dark:text-gray-400 truncate">{{ footerLabel }}</span>
      <div class="flex items-center gap-3 shrink-0">
        <div class="hidden sm:flex items-center gap-2.5 text-[10px] text-gray-400 dark:text-gray-500" aria-hidden="true">
          <span class="inline-flex items-center gap-1">
            <kbd class="inline-flex h-[18px] min-w-[18px] items-center justify-center rounded border border-gray-200 bg-white px-1 text-[10px] font-semibold text-gray-500 dark:border-gray-600 dark:bg-gray-800 dark:text-gray-300">↑</kbd>
            <kbd class="inline-flex h-[18px] min-w-[18px] items-center justify-center rounded border border-gray-200 bg-white px-1 text-[10px] font-semibold text-gray-500 dark:border-gray-600 dark:bg-gray-800 dark:text-gray-300">↓</kbd>
            选择
          </span>
          <span class="inline-flex items-center gap-1">
            <kbd class="inline-flex h-[18px] min-w-[18px] items-center justify-center rounded border border-gray-200 bg-white px-1 text-[10px] font-semibold text-gray-500 dark:border-gray-600 dark:bg-gray-800 dark:text-gray-300">Tab</kbd>
            进入目录
          </span>
          <span class="inline-flex items-center gap-1">
            <kbd class="inline-flex h-[18px] min-w-[18px] items-center justify-center rounded border border-gray-200 bg-white px-1 text-[10px] font-semibold text-gray-500 dark:border-gray-600 dark:bg-gray-800 dark:text-gray-300">Enter</kbd>
            选定
          </span>
          <span class="inline-flex items-center gap-1">
            <kbd class="inline-flex h-[18px] min-w-[18px] items-center justify-center rounded border border-gray-200 bg-white px-1 text-[10px] font-semibold text-gray-500 dark:border-gray-600 dark:bg-gray-800 dark:text-gray-300">Esc</kbd>
            关闭
          </span>
        </div>
        <button
          type="button"
          class="text-[10px] text-primary hover:underline shrink-0"
          @click="emit('open-workspace')"
        >打开文件面板 →</button>
      </div>
    </div>
  </div>
</template>
