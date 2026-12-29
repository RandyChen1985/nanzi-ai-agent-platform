import { computed, onUnmounted, reactive, ref, type Ref } from "vue";
import axios from "@/utils/axios";
import type { ToastType } from "@/composables/useToast";
import { isSkillEnabled } from "@/utils/skillEnabled";
import { isSkillForbidden } from "@/utils/skillForbidden";
import { skillScopeIdentityKey } from "@/utils/skillFlowBadges";

export type ResourceScopeGroupKey = "datasets" | "knowledge_bases" | "skills" | "mcp_tools";

export interface ResourceScopeState {
  project_name: string;
  datasets: any[];
  knowledge_bases: any[];
  skills: any[];
  mcp_tools: any[];
}

export const emptyResourceScopeState = (): ResourceScopeState => ({
  project_name: "",
  datasets: [] as any[],
  knowledge_bases: [] as any[],
  skills: [] as any[],
  mcp_tools: [] as any[],
});

export const resourceOptionGroups: {
  key: ResourceScopeGroupKey;
  label: string;
  shortLabel?: string;
  hint: string;
}[] = [
  {
    key: "datasets",
    label: "数据集",
    shortLabel: "数据集",
    hint: "不选则数据门户与 ChatBI 仍按默认权限；选中后仅允许所列数据集。",
  },
  {
    key: "knowledge_bases",
    label: "知识库",
    shortLabel: "知识库",
    hint: "不选则沿用会话内已选知识库；选中后检索仅限列表内知识库。",
  },
  {
    key: "skills",
    label: "技能 (Skills)",
    shortLabel: "技能",
    hint: "不选则仍可按问题自动匹配技能；选中后仅加载已挂载技能。",
  },
  {
    key: "mcp_tools",
    label: "我的 MCP",
    shortLabel: "MCP",
    hint: "仅可选择个人已发布 MCP；平台公共 MCP 请在智能体版本中配置。选中后与版本 tools 叠加注入本会话。",
  },
];

export interface UseEmbedResourceScopeOptions {
  conversationId: Ref<string>;
  isEmbedUnmounted: () => boolean;
  getEffectiveAgentId: () => string;
  getAuthHeaders: () => Record<string, string> | undefined;
  getKnowledgeDatasets: () => any[];
  getActiveDatasetIds: () => string[];
  getPortalNavigationPayload: () => any;
  showToast: (message: string, type?: ToastType) => void;
}

export function useEmbedResourceScope(options: UseEmbedResourceScopeOptions) {
  const showResourceScopeModal = ref(false);
  const resourceScope = ref<ResourceScopeState>(emptyResourceScopeState());
  const resourceScopeDraft = reactive({
    project_name: "",
    datasets: "",
    knowledge_bases: "",
    skills: "",
    mcp_tools: "",
  });
  const resourceOptionsLoading = ref(false);
  const resourceOptionsLoaded = ref(false);
  const resourceOptionSearch = reactive<Record<string, string>>({
    datasets: "",
    knowledge_bases: "",
    skills: "",
    mcp_tools: "",
  });
  const resourceOptions = reactive<Record<ResourceScopeGroupKey, any[]>>({
    datasets: [],
    knowledge_bases: [],
    skills: [],
    mcp_tools: [],
  });
  const resourceScopeModalDraft = ref<ResourceScopeState>(emptyResourceScopeState());
  const resourceScopeSaving = ref(false);
  const resourceScopeActiveTab = ref<ResourceScopeGroupKey>("datasets");

  let resourceOptionsRequestSeq = 0;
  let resourceScopeLoadSequence = 0;
  let resourceScopeMutationEpoch = 0;
  let resourceScopeSavingSeq = 0;
  let resourceScopeWriteAbortController: AbortController | null = null;

  const resourceScopeCount = computed(
    () =>
      resourceScope.value.datasets.length +
      resourceScope.value.knowledge_bases.length +
      resourceScope.value.skills.length +
      resourceScope.value.mcp_tools.length
  );
  const projectSessionHasDatasetScope = computed(
    () => Boolean(resourceScope.value.project_name) && resourceScope.value.datasets.length > 0
  );
  const projectSessionHasKnowledgeScope = computed(
    () =>
      Boolean(resourceScope.value.project_name) && resourceScope.value.knowledge_bases.length > 0
  );
  const sessionMountedMetadataDatasetIds = computed(() =>
    resourceScope.value.datasets.map((item: any) => String(item.id || "").trim()).filter(Boolean)
  );
  const scopedKnowledgeDatasets = computed(() => {
    const knowledgeDatasets = options.getKnowledgeDatasets();
    if (!resourceScope.value.project_name) return knowledgeDatasets;
    if (!projectSessionHasKnowledgeScope.value) return knowledgeDatasets;
    const allowed = new Set(
      resourceScope.value.knowledge_bases.flatMap((item: any) =>
        [item.id, item.name, item.dataset_id, item.ragflow_dataset_id]
          .filter(Boolean)
          .map((value: any) => String(value))
      )
    );
    return knowledgeDatasets.filter((item: any) =>
      [item.id, item.ragflow_dataset_id, item.dataset_id, item.name, item.platform_name]
        .filter(Boolean)
        .some((value: any) => allowed.has(String(value)))
    );
  });
  const scopedActiveDatasetIds = computed(() => {
    const activeDatasetIds = options.getActiveDatasetIds();
    if (!resourceScope.value.project_name) return activeDatasetIds;
    const allowed = new Set(
      scopedKnowledgeDatasets.value.map((item: any) =>
        String(item.id || item.ragflow_dataset_id || item.dataset_id)
      )
    );
    return activeDatasetIds.filter((id: string) => allowed.has(String(id)));
  });

  /**
   * 加号菜单「数据&知识库」浮层的可见范围：
   * 与知识库面板 / 数据门户同口径——会话设了项目资源范围时只列范围内的资源，
   * 否则传 `null` 表示不限制（`null` 与「空数组」语义不同，空数组会把列表过滤成空）。
   *
   * 这里直接取 `resourceScope` 的字段并集，**不能**从 `knowledgeDatasets` 反推：
   * 用户没打开过知识库面板时那份列表还是空的，会把这个浮层过滤成空。
   */
  const mountableDatasetScopeIds = computed<string[] | null>(() => {
    if (!projectSessionHasDatasetScope.value) return null;
    return Array.from(
      new Set(
        resourceScope.value.datasets
          .flatMap((item: any) => [item.id, item.name, item.dataset_name, item.display_name])
          .filter(Boolean)
          .map((value: any) => String(value).trim())
          .filter(Boolean)
      )
    );
  });
  const mountableKnowledgeScopeIds = computed<string[] | null>(() => {
    if (!projectSessionHasKnowledgeScope.value) return null;
    return Array.from(
      new Set(
        resourceScope.value.knowledge_bases
          .flatMap((item: any) => [item.id, item.name, item.dataset_id, item.ragflow_dataset_id])
          .filter(Boolean)
          .map((value: any) => String(value).trim())
          .filter(Boolean)
      )
    );
  });
  const scopedPortalNavigationPayload = computed(() => {
    const portalNavigationPayload = options.getPortalNavigationPayload();
    if (!projectSessionHasDatasetScope.value || !portalNavigationPayload) {
      return portalNavigationPayload;
    }
    const allowed = new Set(
      resourceScope.value.datasets.flatMap((item: any) =>
        [item.id, item.name, item.dataset_name, item.display_name]
          .filter(Boolean)
          .map((value: any) => String(value))
      )
    );
    return {
      ...portalNavigationPayload,
      groups: (portalNavigationPayload.groups || [])
        .map((group: any) => ({
          ...group,
          related_data: (group.related_data || []).filter((item: any) =>
            [item.dataset, item.dataset_name, item.display_name, item.name, item.id]
              .filter(Boolean)
              .some((value: any) => allowed.has(String(value)))
          ),
        }))
        .filter((group: any) => (group.related_data || []).length > 0),
      dataset_count: resourceScope.value.datasets.length,
    };
  });

  const resourceScopeEntryKey = (type: ResourceScopeGroupKey | string, item: any, index = 0) => {
    if (type === "skills") {
      return `skills:${skillScopeIdentityKey(item?.scope, item?.id || item?.name)}`;
    }
    const id = String(item?.id || item?.name || index);
    const scope = String(item?.scope || "").trim();
    return scope ? `${type}:${scope}:${id}` : `${type}:${id}`;
  };

  const resourceScopeEntriesMatch = (
    type: ResourceScopeGroupKey | string,
    left: any,
    right: any
  ) => {
    if (type === "skills") {
      return (
        skillScopeIdentityKey(left?.scope, left?.id || left?.name) ===
        skillScopeIdentityKey(right?.scope, right?.id || right?.name)
      );
    }
    if (String(left?.id || "") !== String(right?.id || "")) return false;
    const leftScope = String(left?.scope || "").trim();
    const rightScope = String(right?.scope || "").trim();
    if (leftScope && rightScope) return leftScope === rightScope;
    return true;
  };

  const resourceEntryMatchesOption = (
    type: ResourceScopeGroupKey | string,
    entry: any,
    option: any
  ) => {
    if (type === "skills") {
      return (
        skillScopeIdentityKey(entry?.scope, entry?.id || entry?.name) ===
        skillScopeIdentityKey(option?.scope, option?.id || option?.name)
      );
    }
    if (entry?.scope && option?.scope && String(entry.scope) !== String(option.scope)) {
      return false;
    }
    const eid = String(entry?.id ?? "").trim();
    const oid = String(option?.id ?? "").trim();
    const ename = String(entry?.name ?? "").trim();
    const oname = String(option?.name ?? "").trim();
    if (eid && oid && eid === oid) return true;
    if (ename && oname && ename === oname) return true;
    if (eid && oname && eid === oname) return true;
    if (ename && oid && ename === oid) return true;
    const edn = String(entry?.dataset_name ?? "").trim();
    const odn = String(option?.dataset_name ?? option?.name ?? "").trim();
    if (edn && odn && edn === odn) return true;
    return false;
  };

  const remapScopeSelections = (
    items: any[],
    optionList: any[],
    type?: ResourceScopeGroupKey | string
  ) =>
    (items || []).map((selected: any) => {
      const matched = optionList.find((option: any) =>
        resourceEntryMatchesOption(type || "", selected, option)
      );
      return matched
        ? {
            ...selected,
            id: matched.id,
            name: matched.name || selected.name,
            ...(matched.scope ? { scope: matched.scope } : {}),
            ...(matched.dataset_name ? { dataset_name: matched.dataset_name } : {}),
          }
        : selected;
    });

  const syncResourceScopeDraftStrings = (scope: ResourceScopeState) => {
    resourceScopeDraft.project_name = scope.project_name || "";
    resourceScopeDraft.datasets = scope.datasets.map((item: any) => item.name || item.id).join(",");
    resourceScopeDraft.knowledge_bases = scope.knowledge_bases
      .map((item: any) => item.name || item.id)
      .join(",");
    resourceScopeDraft.skills = scope.skills.map((item: any) => item.name || item.id).join(",");
    resourceScopeDraft.mcp_tools = (scope.mcp_tools || [])
      .map((item: any) => item.name || item.id)
      .join(",");
  };

  const cloneResourceScope = (scope: ResourceScopeState): ResourceScopeState => ({
    project_name: scope.project_name || "",
    datasets: scope.datasets.map((item: any) => ({ ...item })),
    knowledge_bases: scope.knowledge_bases.map((item: any) => ({ ...item })),
    skills: scope.skills.map((item: any) => ({ ...item })),
    mcp_tools: (scope.mcp_tools || []).map((item: any) => ({ ...item })),
  });

  const modalDraftSelections = (type: ResourceScopeGroupKey) =>
    resourceScopeModalDraft.value[type] || [];

  const modalOrphanSelections = (type: ResourceScopeGroupKey) => {
    if (!resourceOptionsLoaded.value) return [];
    const list = resourceOptions[type] || [];
    if (!list.length) return [];
    return modalDraftSelections(type).filter(
      (item) => !list.some((option) => resourceEntryMatchesOption(type, item, option))
    );
  };

  const modalResourceOrphanCount = computed(() =>
    resourceOptionGroups.reduce((sum, group) => sum + modalOrphanSelections(group.key).length, 0)
  );

  const modalSelectedCount = (type: ResourceScopeGroupKey) => modalDraftSelections(type).length;

  const modalOptionTotalCount = (type: ResourceScopeGroupKey) =>
    (resourceOptions[type] || []).length;

  const isPersonalSkillItem = (item: any) => String(item?.scope || "").toLowerCase() === "personal";

  const modalSkillScopeSelectedCount = (scope: "global" | "personal") =>
    modalDraftSelections("skills").filter((item: any) =>
      scope === "personal" ? isPersonalSkillItem(item) : !isPersonalSkillItem(item)
    ).length;

  const modalSkillScopeTotalCount = (scope: "global" | "personal") =>
    (resourceOptions.skills || []).filter((item: any) =>
      scope === "personal" ? isPersonalSkillItem(item) : !isPersonalSkillItem(item)
    ).length;

  const modalSelectedChips = (type: ResourceScopeGroupKey) => {
    const orphans = new Set(modalOrphanSelections(type));
    return modalDraftSelections(type).map((item: any, index: number) => ({
      key: resourceScopeEntryKey(type, item, index),
      item,
      label: item.name || item.id || "未命名",
      orphan: orphans.has(item),
    }));
  };

  const resourceModalOptionSelected = (type: ResourceScopeGroupKey, option: any) =>
    modalDraftSelections(type).some((item) => resourceEntryMatchesOption(type, item, option));

  const resourceOptionInitial = (option: any) =>
    String(option.name || option.id || "?")
      .trim()
      .charAt(0)
      .toUpperCase();
  const resourceOptionAccent = (index: number) =>
    ["bg-primary", "bg-lime-500", "bg-violet-500", "bg-green-500", "bg-teal-500"][index % 5] ||
    "bg-primary";

  const filteredResourceOptions = (type: ResourceScopeGroupKey) => {
    const query = (resourceOptionSearch[type] || "").trim().toLowerCase();
    return (resourceOptions[type] || []).filter(
      (item: any) =>
        !query ||
        `${item.name || ""} ${item.id || ""} ${item.description || ""} ${item.server_name || ""} ${item.server_remark || ""}`
          .toLowerCase()
          .includes(query)
    );
  };

  const sortedModalResourceOptions = (type: ResourceScopeGroupKey) => {
    const list = filteredResourceOptions(type);
    // MCP 按服务分组展示，组内按名称排序即可，不再把已选顶到列表最前
    if (type === "mcp_tools") {
      return list.slice().sort((a: any, b: any) => {
        const serverCmp = String(a.server_name || "").localeCompare(
          String(b.server_name || ""),
          "zh-CN"
        );
        if (serverCmp !== 0) return serverCmp;
        return String(a.name || a.id || "").localeCompare(String(b.name || b.id || ""), "zh-CN");
      });
    }
    const selected: any[] = [];
    const rest: any[] = [];
    for (const option of list) {
      if (resourceModalOptionSelected(type, option)) selected.push(option);
      else rest.push(option);
    }
    return [...selected, ...rest];
  };

  const buildModalDraftOptionItem = (option: any) => ({
    id: option.id,
    name: option.name || option.id,
    ...(option.dataset_name ? { dataset_name: option.dataset_name } : {}),
    ...(option.scope ? { scope: option.scope } : {}),
    ...(option.server_name ? { server_name: option.server_name } : {}),
    ...(option.server_remark ? { server_remark: option.server_remark } : {}),
    ...(option.description ? { description: option.description } : {}),
  });

  const toggleModalResourceOption = (type: ResourceScopeGroupKey, option: any) => {
    const selected = resourceModalOptionSelected(type, option);
    // 被禁技能：选中方向必须拦住——后端会把这次挂载丢掉，界面若显示已选就是静默失效；
    // 取消方向放行，否则禁用前保存过的历史项在弹窗里再也去不掉（禁用不该让人无法收拾现场）
    if (!selected && type === "skills" && isSkillForbidden(option)) return;
    const items = selected
      ? modalDraftSelections(type).filter(
          (item) => !resourceEntryMatchesOption(type, item, option)
        )
      : [...modalDraftSelections(type), buildModalDraftOptionItem(option)];
    resourceScopeModalDraft.value = { ...resourceScopeModalDraft.value, [type]: items };
  };

  const toggleModalResourceGroup = (
    type: ResourceScopeGroupKey,
    optionList: any[],
    selectAll: boolean
  ) => {
    let items = [...modalDraftSelections(type)];
    for (const option of optionList || []) {
      const isSelected = items.some((item) => resourceEntryMatchesOption(type, item, option));
      if (selectAll && !isSelected) {
        items.push(buildModalDraftOptionItem(option));
      } else if (!selectAll && isSelected) {
        items = items.filter((item) => !resourceEntryMatchesOption(type, item, option));
      }
    }
    resourceScopeModalDraft.value = { ...resourceScopeModalDraft.value, [type]: items };
  };

  const removeModalDraftResource = (type: ResourceScopeGroupKey, item: any) => {
    const items = modalDraftSelections(type).filter(
      (entry) => entry !== item && !resourceScopeEntriesMatch(type, entry, item)
    );
    resourceScopeModalDraft.value = { ...resourceScopeModalDraft.value, [type]: items };
  };

  const syncResourceScopeActiveTabForDraft = () => {
    const withOrphans = resourceOptionGroups.find(
      (group) => modalOrphanSelections(group.key).length > 0
    );
    if (withOrphans) {
      resourceScopeActiveTab.value = withOrphans.key;
      return;
    }
    const withSelection = resourceOptionGroups.find(
      (group) => modalSelectedCount(group.key) > 0
    );
    resourceScopeActiveTab.value = withSelection?.key ?? "datasets";
  };

  const loadResourceOptions = async () => {
    const requestSeq = ++resourceOptionsRequestSeq;
    const requestedAgentId = options.getEffectiveAgentId();
    resourceOptionsLoading.value = true;
    try {
      const [datasets, knowledge, globalSkills, personalSkills, mcpTools] =
        await Promise.allSettled([
          axios.get("/api/portal/metadata/datasets/accessible"),
          axios.get("/api/portal/ragflow/datasets", {
            params: { page: 1, page_size: 100, include_missing: false },
          }),
          // 与发消息时的 agent_id 同源（effectiveEmbedChatAgentId），保证「看到的禁用态」
          // 与「实际生效的禁用」是同一个作用域。
          axios.get("/api/portal/skills", {
            params: { agent_id: requestedAgentId || undefined },
          }),
          axios.get("/api/portal/skills/personal"),
          axios.get("/api/portal/tools/mcp"),
        ]);
      if (requestSeq !== resourceOptionsRequestSeq) return;
      if (datasets.status === "fulfilled") {
        const raw = datasets.value.data;
        const list = Array.isArray(raw) ? raw : raw?.data || raw?.datasets || [];
        resourceOptions.datasets = list
          .filter(
            (item: any) =>
              item.status === undefined ||
              item.status === 1 ||
              item.status === "1" ||
              item.status === "active"
          )
          .map((item: any) => ({
            id: String(item.id || item.name),
            name: item.display_name || item.name || item.dataset_name,
            dataset_name: item.name || item.dataset_name,
            description:
              item.description ||
              item.remark ||
              item.notes ||
              `数据源：${item.data_source || "默认"}`,
          }));
      }
      if (knowledge.status === "fulfilled") {
        const data = knowledge.value.data?.data;
        const list = Array.isArray(data) ? data : data?.datasets || data?.items || [];
        resourceOptions.knowledge_bases = list
          .filter(
            (item: any) =>
              item.status === undefined ||
              item.status === "active" ||
              item.status === 1 ||
              item.status === "1"
          )
          .map((item: any) => ({
            id: String(item.id || item.dataset_id),
            name: item.name || item.display_name || item.dataset_name,
            dataset_name: item.id || item.dataset_id,
            description: item.description || item.summary || item.notes || "暂无知识库描述",
          }));
      }
      resourceOptions.skills = [];
      for (const [result, scope] of [
        [globalSkills, "global"],
        [personalSkills, "personal"],
      ] as const) {
        if (result.status === "fulfilled") {
          resourceOptions.skills.push(
            ...(result.value.data?.data || [])
              .filter((item: any) => isSkillEnabled(item.enabled))
              // forbidden 由公共技能清单接口下发（个人技能接口不带该字段，按「未禁用」处理）；
              // 归一成布尔后带下去，弹窗据此置灰——被禁技能仍要显示，只是不能勾选
              .map((item: any) => ({
                id: String(item.id),
                name: item.name,
                description: item.description,
                scope,
                forbidden: isSkillForbidden(item),
              }))
          );
        }
      }
      if (mcpTools.status === "fulfilled") {
        const raw = mcpTools.value.data;
        const list = Array.isArray(raw) ? raw : raw?.data || [];
        resourceOptions.mcp_tools = list
          .map((item: any) => ({
            id: String(item.id || ""),
            name: String(item.name || ""),
            description: item.description || "",
            server_name: item.server_name || "",
            server_remark: item.server_remark || "",
            scope: item.scope || "global",
          }))
          .filter(
            (item: any) => item.id && item.name && String(item.scope || "").toLowerCase() === "personal"
          );
      } else {
        resourceOptions.mcp_tools = [];
      }
      for (const group of resourceOptionGroups) {
        const optionList = resourceOptions[group.key] || [];
        const key = group.key;
        resourceScope.value[key] = remapScopeSelections(resourceScope.value[key], optionList, key);
        if (showResourceScopeModal.value) {
          resourceScopeModalDraft.value[key] = remapScopeSelections(
            resourceScopeModalDraft.value[key],
            optionList,
            key
          );
        }
      }
      resourceOptionsLoaded.value = true;
    } finally {
      if (requestSeq === resourceOptionsRequestSeq) {
        resourceOptionsLoading.value = false;
      }
    }
  };

  /** 仅拉元数据集，供数据门户挂载匹配；避免顺带等待 RAGFlow/Skills。 */
  const ensureMountableMetadataDatasets = async () => {
    if (resourceOptions.datasets.length) return;
    try {
      const res = await axios.get("/api/portal/metadata/datasets/accessible");
      const raw = res.data;
      const list = Array.isArray(raw) ? raw : raw?.data || raw?.datasets || [];
      resourceOptions.datasets = list
        .filter(
          (item: any) =>
            item.status === undefined ||
            item.status === 1 ||
            item.status === "1" ||
            item.status === "active"
        )
        .map((item: any) => ({
          id: String(item.id || item.name),
          name: item.display_name || item.name || item.dataset_name,
          dataset_name: item.name || item.dataset_name,
          description:
            item.description ||
            item.remark ||
            item.notes ||
            `数据源：${item.data_source || "默认"}`,
        }));
    } catch (error) {
      console.warn("Failed to load mountable metadata datasets", error);
    }
  };

  const closeResourceScopeModal = () => {
    if (resourceScopeSaving.value) return;
    showResourceScopeModal.value = false;
  };

  const openResourceScopeModal = () => {
    resourceScopeModalDraft.value = cloneResourceScope(resourceScope.value);
    syncResourceScopeActiveTabForDraft();
    showResourceScopeModal.value = true;
    if (!resourceOptionsLoaded.value) void loadResourceOptions();
  };

  const refreshResourceOptions = async () => {
    resourceOptionsLoaded.value = false;
    await loadResourceOptions();
  };

  const loadResourceScope = async () => {
    if (!options.conversationId.value) return;
    const requestedId = options.conversationId.value;
    const mutationEpoch = resourceScopeMutationEpoch;
    const requestId = ++resourceScopeLoadSequence;
    try {
      const res = await axios.get(
        `/api/v1/chat/conversation/${encodeURIComponent(requestedId)}/resource-scope`,
        { headers: options.getAuthHeaders() }
      );
      if (
        requestId !== resourceScopeLoadSequence
        || mutationEpoch !== resourceScopeMutationEpoch
        || options.conversationId.value !== requestedId
      ) {
        return;
      }
      resourceScope.value = {
        ...emptyResourceScopeState(),
        ...(res.data?.data || {}),
        mcp_tools: Array.isArray(res.data?.data?.mcp_tools) ? res.data.data.mcp_tools : [],
      };
      syncResourceScopeDraftStrings(resourceScope.value);
    } catch (error) {
      console.warn("[ResourceScope] load failed", error);
    }
  };

  const buildPersistableScope = (source: ResourceScopeState) => {
    const normalizeItems = (items: any[]) =>
      items
        .filter((item) => item?.id !== undefined && item?.id !== null && String(item.id).trim())
        .map((item) => ({
          id: String(item.id).trim(),
          name: item.name || String(item.id).trim(),
          ...(item.dataset_name ? { dataset_name: item.dataset_name } : {}),
          ...(item.scope ? { scope: item.scope } : {}),
          ...(item.description ? { description: item.description } : {}),
          ...(item.server_name ? { server_name: item.server_name } : {}),
          ...(item.server_remark ? { server_remark: item.server_remark } : {}),
        }));
    return {
      project_name: (source.project_name || "").trim(),
      datasets: normalizeItems(source.datasets),
      knowledge_bases: normalizeItems(source.knowledge_bases),
      skills: normalizeItems(source.skills),
      mcp_tools: normalizeItems(source.mcp_tools || []),
    };
  };

  const beginResourceScopeMutation = (): number | null => {
    if (resourceScopeSaving.value) {
      options.showToast("资源范围正在更新，请稍候", "info");
      return null;
    }
    resourceScopeSavingSeq += 1;
    resourceScopeSaving.value = true;
    return resourceScopeSavingSeq;
  };

  const endResourceScopeMutation = (savingSeq: number) => {
    // 切会话/换身份会把保存态作废并允许下一次操作：旧请求的 finally 不能清掉新请求的保存态。
    if (savingSeq === resourceScopeSavingSeq) resourceScopeSaving.value = false;
  };

  const persistResourceScope = async (scope: ReturnType<typeof buildPersistableScope>) => {
    const targetConversationId = options.conversationId.value;
    const mutationEpoch = resourceScopeMutationEpoch;
    // 旧请求必须真正 abort：仅靠响应后的 epoch 丢弃只能保护界面，旧 PUT 仍会在服务端
    // 晚于新请求落库，切走再切回后保存就会被旧值覆盖。新保存开始前也先断掉任何旧写。
    resourceScopeWriteAbortController?.abort();
    const abortController = new AbortController();
    resourceScopeWriteAbortController = abortController;
    try {
      const res = await axios.put(
        `/api/v1/chat/conversation/${encodeURIComponent(targetConversationId)}/resource-scope`,
        scope,
        { headers: options.getAuthHeaders(), signal: abortController.signal }
      );
      if (
        options.isEmbedUnmounted()
        || options.conversationId.value !== targetConversationId
        || mutationEpoch !== resourceScopeMutationEpoch
      ) {
        // 旧会话/旧身份的响应不能覆盖当前会话的资源范围。
        return null;
      }
      const saved = res.data?.data || scope;
      // 在途的 GET 可能携带保存前的旧范围：保存成功后作废它，防止晚到的响应把刚写回的
      // 范围再覆盖回旧值。
      resourceScopeLoadSequence += 1;
      resourceScope.value = saved;
      syncResourceScopeDraftStrings(saved);
      return saved;
    } catch (error) {
      // 切会话/换身份/卸载时主动 abort 是正常取消，不当作保存失败弹错。
      if (abortController.signal.aborted) return null;
      throw error;
    } finally {
      if (resourceScopeWriteAbortController === abortController) {
        resourceScopeWriteAbortController = null;
      }
    }
  };

  const mountMcpToolToSession = async (
    toolsInput:
      | Array<{
          id: string;
          name: string;
          description?: string;
          server_name?: string;
          server_remark?: string;
          scope?: string;
        }>
      | {
          id: string;
          name: string;
          description?: string;
          server_name?: string;
          server_remark?: string;
          scope?: string;
        }
  ) => {
    if (!options.conversationId.value) {
      options.showToast("请先开始会话", "error");
      return;
    }
    const tools = (Array.isArray(toolsInput) ? toolsInput : [toolsInput])
      .map((tool) => ({
        id: String(tool?.id || "").trim(),
        name: String(tool?.name || "").trim(),
        description: tool?.description || "",
        server_name: tool?.server_name || "",
        server_remark: tool?.server_remark || "",
        scope: tool?.scope || "global",
      }))
      .filter((tool) => tool.id && tool.name);
    if (!tools.length) return;

    const existing = resourceScope.value.mcp_tools || [];
    const existingNames = new Set(
      existing.map((item: any) => String(item.name || "").trim()).filter(Boolean)
    );
    const existingIds = new Set(
      existing.map((item: any) => String(item.id || "").trim()).filter(Boolean)
    );
    const toAdd = tools.filter(
      (tool) => !existingNames.has(tool.name) && !existingIds.has(tool.id)
    );
    if (!toAdd.length) {
      options.showToast(
        tools.length === 1 ? "该 MCP 工具已挂载到本会话" : "所选 MCP 工具均已挂载到本会话",
        "info"
      );
      return;
    }

    const nextScope = {
      ...resourceScope.value,
      mcp_tools: [...existing, ...toAdd],
    };
    const savingSeq = beginResourceScopeMutation();
    if (savingSeq === null) return;
    try {
      const saved = await persistResourceScope(buildPersistableScope(nextScope));
      if (!saved) return;
      options.showToast(
        toAdd.length === 1
          ? `已挂载 MCP 工具：${toAdd[0]?.name || ""}`
          : `已挂载 ${toAdd.length} 个 MCP 工具`,
        "success"
      );
    } catch {
      options.showToast("挂载 MCP 工具失败", "error");
    } finally {
      endResourceScopeMutation(savingSeq);
    }
  };

  const pinMetadataDatasetToSession = async (datasetId: string) => {
    if (!options.conversationId.value) {
      options.showToast("请先开始会话", "error");
      return;
    }
    const id = String(datasetId || "").trim();
    if (!id) return;
    if (resourceScope.value.datasets.some((item: any) => String(item.id) === id)) {
      options.showToast("该数据集已设为本会话默认", "info");
      return;
    }
    const selected = (resourceOptions.datasets || []).find(
      (item: any) => String(item.id) === id
    ) || { id, name: id };
    const nextScope = {
      ...resourceScope.value,
      datasets: [...resourceScope.value.datasets, selected],
    };
    const savingSeq = beginResourceScopeMutation();
    if (savingSeq === null) return;
    try {
      const saved = await persistResourceScope(buildPersistableScope(nextScope));
      if (!saved) return;
      const dsName = selected.name || selected.display_name || selected.dataset_name || id;
      options.showToast(`已设为本会话默认：后续提问将默认锁定在【${dsName}】`, "success");
    } catch {
      options.showToast("设置会话默认范围失败", "error");
    } finally {
      endResourceScopeMutation(savingSeq);
    }
  };

  const unpinMetadataDatasetFromSession = async (datasetId: string) => {
    if (!options.conversationId.value) {
      options.showToast("请先开始会话", "error");
      return;
    }
    const id = String(datasetId || "").trim();
    if (!id) return;
    const nextScope = {
      ...resourceScope.value,
      datasets: resourceScope.value.datasets.filter((item: any) => String(item.id) !== id),
    };
    const savingSeq = beginResourceScopeMutation();
    if (savingSeq === null) return;
    try {
      const saved = await persistResourceScope(buildPersistableScope(nextScope));
      if (!saved) return;
      options.showToast("已取消本会话默认，问数将恢复默认权限范围", "info");
    } catch {
      options.showToast("取消会话默认失败", "error");
    } finally {
      endResourceScopeMutation(savingSeq);
    }
  };

  const saveResourceScope = async () => {
    if (!options.conversationId.value) {
      options.showToast("请先开始会话", "error");
      return;
    }
    const draft = resourceScopeModalDraft.value;
    if (!draft.project_name.trim()) {
      options.showToast("请先填写项目名称", "warning");
      return;
    }
    const savingSeq = beginResourceScopeMutation();
    if (savingSeq === null) return;
    try {
      const saved = await persistResourceScope(buildPersistableScope(draft));
      if (!saved) return;
      showResourceScopeModal.value = false;
      options.showToast("项目会话资源已保存", "success");
    } catch {
      options.showToast("资源范围更新失败", "error");
    } finally {
      endResourceScopeMutation(savingSeq);
    }
  };

  const resetResourceScopeForSessionSwitch = () => {
    resourceScopeWriteAbortController?.abort();
    resourceScopeWriteAbortController = null;
    resourceScopeMutationEpoch += 1;
    resourceScopeSavingSeq += 1;
    resourceScopeSaving.value = false;
    resourceScope.value = emptyResourceScopeState();
    Object.assign(resourceScopeDraft, {
      project_name: "",
      datasets: "",
      knowledge_bases: "",
      skills: "",
      mcp_tools: "",
    });
    resourceScopeLoadSequence += 1;
    // 弹窗草稿和展开状态也属于旧会话：切会话后若还开着，用户可能把 A 的草稿保存进 B。
    showResourceScopeModal.value = false;
    resourceScopeModalDraft.value = emptyResourceScopeState();
    resourceScopeActiveTab.value = "datasets";
  };

  /** 换身份：账号级的可选资源缓存/弹窗也属于上一位用户，不能只在 agent 变化时才清。 */
  const resetResourceOptionsForIdentityChange = () => {
    resourceScopeWriteAbortController?.abort();
    resourceScopeWriteAbortController = null;
    resourceOptionsRequestSeq += 1;
    resourceOptionsLoading.value = false;
    resourceOptionsLoaded.value = false;
    resourceOptions.datasets = [];
    resourceOptions.knowledge_bases = [];
    resourceOptions.skills = [];
    resourceOptions.mcp_tools = [];
    for (const key of resourceOptionGroups) {
      resourceOptionSearch[key.key] = "";
    }
    showResourceScopeModal.value = false;
    resourceScopeModalDraft.value = emptyResourceScopeState();
    resourceScopeActiveTab.value = "datasets";
    resourceScopeMutationEpoch += 1;
    resourceScopeSavingSeq += 1;
    resourceScopeSaving.value = false;
  };

  const invalidateResourceOptionsOnAgentChange = () => {
    resourceOptionsRequestSeq += 1;
    resourceOptionsLoading.value = false;
    resourceOptionsLoaded.value = false;
    if (showResourceScopeModal.value) void loadResourceOptions();
  };

  onUnmounted(() => {
    resourceScopeWriteAbortController?.abort();
    resourceScopeWriteAbortController = null;
  });

  return {
    showResourceScopeModal,
    resourceScope,
    resourceScopeDraft,
    resourceOptionsLoading,
    resourceOptionsLoaded,
    resourceOptionSearch,
    resourceOptions,
    resourceOptionGroups,
    resourceScopeModalDraft,
    resourceScopeSaving,
    resourceScopeActiveTab,
    resourceScopeCount,
    projectSessionHasDatasetScope,
    projectSessionHasKnowledgeScope,
    sessionMountedMetadataDatasetIds,
    scopedKnowledgeDatasets,
    scopedActiveDatasetIds,
    mountableDatasetScopeIds,
    mountableKnowledgeScopeIds,
    scopedPortalNavigationPayload,
    modalResourceOrphanCount,
    modalOrphanSelections,
    modalSelectedCount,
    modalOptionTotalCount,
    modalSkillScopeSelectedCount,
    modalSkillScopeTotalCount,
    modalSelectedChips,
    resourceModalOptionSelected,
    resourceOptionInitial,
    resourceOptionAccent,
    sortedModalResourceOptions,
    toggleModalResourceOption,
    toggleModalResourceGroup,
    removeModalDraftResource,
    loadResourceOptions,
    ensureMountableMetadataDatasets,
    closeResourceScopeModal,
    openResourceScopeModal,
    refreshResourceOptions,
    loadResourceScope,
    persistResourceScope,
    mountMcpToolToSession,
    pinMetadataDatasetToSession,
    unpinMetadataDatasetFromSession,
    saveResourceScope,
    resetResourceScopeForSessionSwitch,
    resetResourceOptionsForIdentityChange,
    invalidateResourceOptionsOnAgentChange,
  };
}
