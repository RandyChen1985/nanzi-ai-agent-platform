/**
 * 公开分享页的宿主环境守卫（会话分享页与文件分享页共用）。
 *
 * 解决两件跨组件污染：
 * 1. 固定浅色：同标签页若曾打开深色模式的聊天页，`<html>` 上会残留 `.dark`，导致分享页内
 *    复用的 `MessageRenderer` / `MermaidRenderer` / 全局表单规则走暗色分支（白底浅字）。
 *    进入分享页时剥离 `.dark` 并用 MutationObserver 守住，离开时按原状恢复。
 * 2. 防搜索引擎收录：除后端 HTML / API 响应头带 `X-Robots-Tag: noindex, nofollow` 外，
 *    同步在 `<head>` 注入 `<meta name="robots" content="noindex, nofollow">` 双保险。
 */

export function installSharePageGuard(): () => void {
  if (typeof document === 'undefined') return () => {}

  const root = document.documentElement
  const hadDark = root.classList.contains('dark')
  if (hadDark) root.classList.remove('dark')

  let observer: MutationObserver | null = null
  if (typeof MutationObserver !== 'undefined') {
    observer = new MutationObserver(() => {
      if (root.classList.contains('dark')) {
        root.classList.remove('dark')
      }
    })
    observer.observe(root, { attributes: true, attributeFilter: ['class'] })
  }

  const existingMeta = document.head?.querySelector<HTMLMetaElement>('meta[name="robots"]') || null
  const previousRobots = existingMeta ? existingMeta.getAttribute('content') : null
  let createdMeta: HTMLMetaElement | null = null
  if (existingMeta) {
    existingMeta.setAttribute('content', 'noindex, nofollow')
  } else if (document.head) {
    createdMeta = document.createElement('meta')
    createdMeta.setAttribute('name', 'robots')
    createdMeta.setAttribute('content', 'noindex, nofollow')
    document.head.appendChild(createdMeta)
  }

  return () => {
    observer?.disconnect()
    if (hadDark) root.classList.add('dark')
    if (createdMeta && createdMeta.parentNode) {
      createdMeta.parentNode.removeChild(createdMeta)
    } else if (existingMeta) {
      if (previousRobots === null) existingMeta.removeAttribute('content')
      else existingMeta.setAttribute('content', previousRobots)
    }
  }
}
