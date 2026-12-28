import { onScopeDispose, ref } from "vue"
import axios from "@/utils/axios"
import type { WorkbenchTemplate, WorkbenchWidget } from "@/types/workbench"

function templateErrorText(err: any, fallback: string): string {
  const detail = err?.response?.data?.detail
  return typeof detail === "string" && detail.trim() ? detail : fallback
}

/**
 * 「我的模板」独立于 layout 主数据：列表和保存都走后端接口，避免多设备保存时
 * 被布局 revision 冲突挡住。布局保存本来就会做整份校验，模板只是新建视图时的一份
 * widgets 来源，不参与当前布局的乐观锁。
 */
export function useWorkbenchTemplates() {
  const templates = ref<WorkbenchTemplate[]>([])
  const loading = ref(false)
  const error = ref("")
  const storageReady = ref(true)
  let loadSeq = 0
  let generation = 0

  async function loadTemplates(): Promise<void> {
    const seq = ++loadSeq
    const requestGeneration = generation
    loading.value = true
    error.value = ""
    try {
      const response = await axios.get("/api/portal/workbench/templates")
      if (seq !== loadSeq || requestGeneration !== generation) return
      const data = response.data?.data as
        | { items?: WorkbenchTemplate[]; storage_ready?: boolean }
        | undefined
      templates.value = Array.isArray(data?.items) ? data.items : []
      storageReady.value = data?.storage_ready !== false
      if (!storageReady.value) {
        error.value = "我的模板存储尚未就绪，请先执行数据库迁移脚本（V247 / V145）"
      }
    } catch (err: any) {
      if (seq !== loadSeq || requestGeneration !== generation) return
      error.value = templateErrorText(err, "加载我的模板失败，请稍后重试。")
    } finally {
      if (seq === loadSeq && requestGeneration === generation) loading.value = false
    }
  }

  async function saveTemplate(name: string, widgets: WorkbenchWidget[]): Promise<WorkbenchTemplate> {
    const requestGeneration = generation
    const response = await axios.post("/api/portal/workbench/templates", { name, widgets })
    const created = response.data?.data as WorkbenchTemplate | undefined
    if (!created || typeof created.id !== "number") {
      throw new Error("保存我的模板响应异常")
    }
    if (requestGeneration !== generation) return created
    // 使仍在途的列表 GET 失效：否则它晚回来后会把刚保存的模板覆盖掉。
    loadSeq += 1
    loading.value = false
    templates.value = [created, ...templates.value.filter((tpl) => tpl.id !== created.id)]
    error.value = ""
    storageReady.value = true
    return created
  }

  async function deleteTemplate(templateId: number): Promise<void> {
    const requestGeneration = generation
    await axios.delete(`/api/portal/workbench/templates/${templateId}`)
    if (requestGeneration !== generation) return
    // 同上：旧列表响应不能把刚删除的模板原样“复活”。
    loadSeq += 1
    loading.value = false
    templates.value = templates.value.filter((tpl) => tpl.id !== templateId)
  }

  /**
   * 身份切换或组件销毁时让在途列表/保存/删除响应全部失效；清空展示内容，
   * 避免换号瞬间仍能打开旧账号的“我的模板”。
   */
  function clearTemplates(): void {
    generation += 1
    loadSeq += 1
    templates.value = []
    loading.value = false
    error.value = ""
    storageReady.value = true
  }

  onScopeDispose(() => {
    generation += 1
    loadSeq += 1
  })

  return {
    templates,
    loading,
    error,
    storageReady,
    loadTemplates,
    saveTemplate,
    deleteTemplate,
    clearTemplates,
  }
}
