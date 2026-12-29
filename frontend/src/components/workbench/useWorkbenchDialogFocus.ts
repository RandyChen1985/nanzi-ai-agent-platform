import { nextTick, onBeforeUnmount, onMounted, watch, type Ref } from "vue"

const FOCUSABLE_SELECTOR = [
  "a[href]",
  "button:not([disabled])",
  "input:not([disabled]):not([type='hidden'])",
  "select:not([disabled])",
  "textarea:not([disabled])",
  '[tabindex]:not([tabindex="-1"])',
].join(",")

interface WorkbenchDialogFocusOptions {
  visible: () => boolean
  dialog: Ref<HTMLElement | null>
  initialFocus?: () => HTMLElement | null | undefined
}

let scrollLockCount = 0
let previousBodyOverflow = ""
const activeDialogTrapStack: symbol[] = []

/** 供 ConfirmModal 等顶层弹窗登记自己处于最顶层，暂停底层工作台弹窗的 Tab 焦点劫持。 */
export function pushExternalDialogTrap(token: symbol): void {
  const idx = activeDialogTrapStack.indexOf(token)
  if (idx >= 0) activeDialogTrapStack.splice(idx, 1)
  activeDialogTrapStack.push(token)
}

export function popExternalDialogTrap(token: symbol): void {
  const idx = activeDialogTrapStack.indexOf(token)
  if (idx >= 0) activeDialogTrapStack.splice(idx, 1)
}

function lockBodyScroll(): void {
  if (typeof document === "undefined") return
  if (scrollLockCount === 0) {
    previousBodyOverflow = document.body.style.overflow
    document.body.style.overflow = "hidden"
  }
  scrollLockCount += 1
}

function unlockBodyScroll(): void {
  if (typeof document === "undefined" || scrollLockCount === 0) return
  scrollLockCount -= 1
  if (scrollLockCount === 0) {
    document.body.style.overflow = previousBodyOverflow
    previousBodyOverflow = ""
  }
}

/**
 * 工作台弹窗共用的焦点与滚动管理：打开时聚焦弹窗内、Tab 在弹窗内循环、
 * 关闭后把焦点还给触发入口；同时统计并锁定 body 滚动，避免嵌套弹窗提前解锁。
 */
export function useWorkbenchDialogFocus(options: WorkbenchDialogFocusOptions): void {
  let active = false
  let returnFocus: HTMLElement | null = null
  const trapToken = Symbol("workbench-dialog-trap")

  const focusableElements = (): HTMLElement[] => {
    const dialog = options.dialog.value
    if (!dialog) return []
    return Array.from(dialog.querySelectorAll<HTMLElement>(FOCUSABLE_SELECTOR)).filter((element) => {
      if (element.hasAttribute("disabled") || element.hidden || element.tabIndex < 0) return false
      if (typeof window === "undefined") return true
      const style = window.getComputedStyle(element)
      return style.display !== "none" && style.visibility !== "hidden"
    })
  }

  const focusInitial = (): void => {
    if (!active || !options.visible()) return
    const candidate = options.initialFocus?.()
    if (candidate && options.dialog.value?.contains(candidate)) {
      candidate.focus()
      return
    }
    const first = focusableElements()[0]
    if (first) first.focus()
    else options.dialog.value?.focus()
  }

  const activate = (): void => {
    if (active || typeof document === "undefined") return
    active = true
    pushExternalDialogTrap(trapToken)
    returnFocus = document.activeElement instanceof HTMLElement ? document.activeElement : null
    lockBodyScroll()
    void nextTick(focusInitial)
  }

  const deactivate = (): void => {
    if (!active) return
    active = false
    popExternalDialogTrap(trapToken)
    unlockBodyScroll()
    const target = returnFocus
    returnFocus = null
    if (!target || !target.isConnected) return
    void nextTick(() => {
      if (target.isConnected) target.focus()
    })
  }

  const handleKeydown = (event: KeyboardEvent): void => {
    if (!active || event.key !== "Tab" || event.isComposing) return
    // 仅栈顶弹窗响应焦点陷阱，防止底层弹窗把焦点从顶层 ConfirmModal 中抢走。
    if (activeDialogTrapStack[activeDialogTrapStack.length - 1] !== trapToken) return
    const dialog = options.dialog.value
    if (!dialog) return
    const elements = focusableElements()
    if (!elements.length) {
      event.preventDefault()
      dialog.focus()
      return
    }
    const first = elements[0]!
    const last = elements[elements.length - 1]!
    const current = document.activeElement instanceof HTMLElement ? document.activeElement : null
    if (!current || !dialog.contains(current)) {
      event.preventDefault()
      ;(event.shiftKey ? last : first).focus()
      return
    }
    if (event.shiftKey && (current === first || current === dialog)) {
      event.preventDefault()
      last.focus()
    } else if (!event.shiftKey && current === last) {
      event.preventDefault()
      first.focus()
    }
  }

  watch(
    options.visible,
    (visible, wasVisible) => {
      if (visible) activate()
      else if (wasVisible) deactivate()
    },
    { immediate: true, flush: "post" },
  )

  onMounted(() => {
    document.addEventListener("keydown", handleKeydown)
    if (options.visible()) activate()
  })

  onBeforeUnmount(() => {
    document.removeEventListener("keydown", handleKeydown)
    deactivate()
  })
}
