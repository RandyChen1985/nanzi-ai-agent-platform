import { computed, type ComputedRef, type Ref } from "vue"
import type { WorkbenchView } from "@/types/workbench"
import {
  countWorkbenchWidgetsByType,
  type WorkbenchWidgetTypeCounts,
} from "../utils/workbenchCatalogCounts.ts"

export function useWorkbenchCatalogCounts(
  activeView: Readonly<Ref<WorkbenchView>>,
): ComputedRef<WorkbenchWidgetTypeCounts> {
  return computed(() => countWorkbenchWidgetsByType(activeView.value.widgets))
}
