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

const acquireLock = () => {
  if (typeof document === 'undefined') return
  if (activeLocks === 0) {
    savedOverflow = document.body.style.overflow
    document.body.style.overflow = 'hidden'
  }
  activeLocks += 1
}

const releaseLock = () => {
  if (typeof document === 'undefined' || activeLocks <= 0) return
  activeLocks -= 1
  if (activeLocks === 0 && savedOverflow !== null) {
    document.body.style.overflow = savedOverflow
    savedOverflow = null
  }
}

export function useBodyScrollLock(locked: WatchSource<boolean>) {
  let holding = false

  const sync = (next: boolean) => {
    if (next && !holding) {
      acquireLock()
      holding = true
    } else if (!next && holding) {
      releaseLock()
      holding = false
    }
  }

  watch(locked, sync, { immediate: true })

  onUnmounted(() => {
    sync(false)
  })
}
