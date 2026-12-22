import { onUnmounted, watch, type WatchSource } from 'vue'

/**
 * 引用计数的 body 滚动锁：避免多个弹层/抽屉各自快照 `document.body.style.overflow`
 * 并在交错关闭时互相覆盖，导致 body 永久锁死在 `hidden` 或提前解锁。
 *
 * 注：Dashboard 主滚动容器为 `<main>`，移动端抽屉自身可滚区还应配合 `overscroll-contain`
 * 阻止触屏链式滚动穿透。
 */
let activeLocks = 0
let savedOverflow: string | null = null
let activeDocumentLocks = 0
let savedDocumentOverflow: string | null = null
let activeMainLocks = 0
let savedMainOverflow: string | null = null
let savedMainEl: HTMLElement | null = null

const acquireLock = (lockDocumentElement: boolean, lockMain: boolean) => {
  if (typeof document === 'undefined') return
  if (activeLocks === 0) {
    savedOverflow = document.body.style.overflow
    document.body.style.overflow = 'hidden'
  }
  activeLocks += 1
  if (lockDocumentElement) {
    if (activeDocumentLocks === 0) {
      savedDocumentOverflow = document.documentElement.style.overflow
      document.documentElement.style.overflow = 'hidden'
    }
    activeDocumentLocks += 1
  }
  if (lockMain) {
    if (activeMainLocks === 0) {
      const main = document.querySelector('main') as HTMLElement | null
      savedMainEl = main
      if (main) {
        savedMainOverflow = main.style.overflow
        main.style.overflow = 'hidden'
      }
    }
    activeMainLocks += 1
  }
}

const releaseLock = (lockDocumentElement: boolean, lockMain: boolean) => {
  if (typeof document === 'undefined' || activeLocks <= 0) return
  activeLocks -= 1
  if (activeLocks === 0 && savedOverflow !== null) {
    document.body.style.overflow = savedOverflow
    savedOverflow = null
  }
  if (lockDocumentElement && activeDocumentLocks > 0) {
    activeDocumentLocks -= 1
    if (activeDocumentLocks === 0 && savedDocumentOverflow !== null) {
      document.documentElement.style.overflow = savedDocumentOverflow
      savedDocumentOverflow = null
    }
  }
  if (lockMain && activeMainLocks > 0) {
    activeMainLocks -= 1
    if (activeMainLocks === 0) {
      if (savedMainEl && savedMainOverflow !== null) {
        savedMainEl.style.overflow = savedMainOverflow
      }
      savedMainEl = null
      savedMainOverflow = null
    }
  }
}

export interface BodyScrollLockOptions {
  /** 同时锁住 `document.documentElement.style.overflow`（移动端抽屉需要，防止页面穿透滚动）。 */
  lockDocumentElement?: boolean
  /** 同时锁住 Dashboard 主滚动容器 `<main>`（抽屉/命令面板需要）。 */
  lockMain?: boolean
}

export function useBodyScrollLock(locked: WatchSource<boolean>, options?: BodyScrollLockOptions) {
  let holding = false
  const lockDocumentElement = Boolean(options?.lockDocumentElement)
  const lockMain = Boolean(options?.lockMain)

  const sync = (next: boolean) => {
    if (next && !holding) {
      acquireLock(lockDocumentElement, lockMain)
      holding = true
    } else if (!next && holding) {
      releaseLock(lockDocumentElement, lockMain)
      holding = false
    }
  }

  watch(locked, sync, { immediate: true })

  onUnmounted(() => {
    sync(false)
  })
}
