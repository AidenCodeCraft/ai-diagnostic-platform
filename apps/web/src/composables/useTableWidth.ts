import { onBeforeUnmount, ref, watch, type Ref } from 'vue'

/**
 * 表格可用宽度探测：把返回的 `tableWrapRef` 挂到表格外层容器上，
 * `tableWidth` 会随容器尺寸变化（窗口缩放、侧栏折叠）实时更新。
 *
 * 容器在首次渲染前、或被隐藏（如未激活的 el-tabs 页签）时测得 0，
 * 此时调用方用 `tableWidth.value || fallback` 兜底。
 *
 * 用 `watch` 而不是只在 `onMounted` 里测一次：`el-tab-pane` 默认懒渲染，
 * 非激活页签的容器要到切换过去才挂载，挂载后再补上监听才能真正跟随宽度。
 *
 * 宽度一律**向下取整**：列宽之和会按实测值平铺填满，若取整后比 el-table 自己的
 * `clientWidth` 大 1px，就会多出一条横向滚动条。宁可少 1px（看不出来），不可多 1px。
 */
export function useTableWidth(fallback = 1184): {
  tableWrapRef: Ref<HTMLElement | null>
  tableWidth: Ref<number>
} {
  const tableWrapRef = ref<HTMLElement | null>(null)
  const tableWidth = ref(0)
  let observer: ResizeObserver | null = null

  function detach() {
    observer?.disconnect()
    observer = null
  }

  function attach(el: HTMLElement | null) {
    detach()
    if (!el) return
    tableWidth.value = el.clientWidth
    if (typeof ResizeObserver === 'undefined') return
    observer = new ResizeObserver((entries) => {
      const width = entries[0]?.contentRect?.width
      if (width) tableWidth.value = Math.floor(width)
    })
    observer.observe(el)
  }

  watch(tableWrapRef, (el) => attach(el), { flush: 'post', immediate: true })

  onBeforeUnmount(detach)

  // fallback 仅在调用方读取时使用，这里不做赋值，避免把兜底值当成实测值。
  void fallback
  return { tableWrapRef, tableWidth }
}
