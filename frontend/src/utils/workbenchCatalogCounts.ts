import type { WorkbenchWidget } from "@/types/workbench"

export type WorkbenchWidgetTypeCounts = Partial<Record<WorkbenchWidget["type"], number>>

export function countWorkbenchWidgetsByType(
  widgets: ReadonlyArray<Pick<WorkbenchWidget, "type">>,
): WorkbenchWidgetTypeCounts {
  const counts: WorkbenchWidgetTypeCounts = {}
  for (const widget of widgets) {
    counts[widget.type] = (counts[widget.type] ?? 0) + 1
  }
  return counts
}
