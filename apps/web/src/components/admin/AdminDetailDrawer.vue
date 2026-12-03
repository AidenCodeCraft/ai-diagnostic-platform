<template>
  <el-drawer
    v-model="visible"
    :size="drawerSize"
    class="admin-drawer"
    :with-header="false"
    resizable
    :close-on-click-modal="true"
    @resize-end="onResizeEnd"
    @closed="$emit('closed')"
  >
    <div class="admin-drawer-inner">
      <div class="admin-drawer-head">
        <div class="admin-drawer-head-main">
          <div class="admin-drawer-title">{{ title }}</div>
          <div v-if="subtitle" class="admin-drawer-subtitle">{{ subtitle }}</div>
        </div>
        <div class="admin-drawer-head-actions">
          <slot name="head-actions" />
        </div>
        <button type="button" class="admin-drawer-close" title="关闭" @click="close">
          <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
            <line x1="18" y1="6" x2="6" y2="18" />
            <line x1="6" y1="6" x2="18" y2="18" />
          </svg>
        </button>
      </div>

      <div class="admin-drawer-body" :class="{ 'is-plain': !chatLayout }">
        <div v-if="loading" class="empty-hint">加载中…</div>
        <slot v-else />
      </div>
    </div>
  </el-drawer>
</template>

<script setup lang="ts">
/**
 * 后台管理统一的「侧边详情区」抽屉。
 *
 * 三个模块（对话内容 / 用户反馈 / 黄金集）的「查看」共用这一套交互：
 * 页面内从右侧滑出可拖动调整宽度的详情区，不使用弹窗。
 * —— 对话内容页原本就是这个形态，另外两页改为复用它，保证行为一致：
 *    · 顶部固定标题栏 + 右上角关闭按钮（不占用正文滚动区）
 *    · 左侧边缘可拖动改变宽度，宽度按 storageKey 记忆
 *    · 点击遮罩关闭、Esc 关闭
 *    · 正文区自带滚动，内容由调用方通过默认插槽给出
 */
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'

const props = withDefaults(
  defineProps<{
    modelValue: boolean
    title?: string
    subtitle?: string
    /** 宽度记忆用的 localStorage key；不同页面各自独立记忆 */
    storageKey: string
    /** 最小宽度（px） */
    minWidth?: number
    /** 首选宽度（px）；缺省为半屏 */
    preferredWidth?: number
    loading?: boolean
    /**
     * 正文是否采用「对话页式」居中版心（限宽 + 大留白）。
     * 详情表单类内容传 false，正文按普通列表宽度铺满。
     */
    chatLayout?: boolean
  }>(),
  {
    title: '详情',
    subtitle: '',
    minWidth: 420,
    preferredWidth: 0,
    loading: false,
    chatLayout: false,
  },
)

const emit = defineEmits<{ 'update:modelValue': [boolean]; closed: [] }>()

const visible = computed({
  get: () => props.modelValue,
  set: (v: boolean) => emit('update:modelValue', v),
})

const savedWidth = ref(0)
const drawerSize = ref<number | string>('50%')

function clampWidth(width: number): number {
  const viewport = typeof window === 'undefined' ? 1440 : window.innerWidth
  const max = Math.max(props.minWidth, viewport - 120)
  return Math.min(Math.max(width, props.minWidth), max)
}

function loadWidth() {
  const fallback = props.preferredWidth || Math.round((window.innerWidth || 1440) / 2)
  let width = fallback
  try {
    const raw = localStorage.getItem(props.storageKey)
    const parsed = raw ? Number(raw) : NaN
    if (Number.isFinite(parsed) && parsed > 0) width = parsed
  } catch {
    /* localStorage 不可用时用缺省宽度 */
  }
  savedWidth.value = clampWidth(width)
  drawerSize.value = savedWidth.value
}

function onResizeEnd(_evt: unknown, size: string | number) {
  const width = Number(size)
  if (!Number.isFinite(width) || width <= 0) return
  savedWidth.value = clampWidth(width)
  try {
    localStorage.setItem(props.storageKey, String(savedWidth.value))
  } catch {
    /* 忽略写入失败 */
  }
}

function close() {
  visible.value = false
}

function onViewportResize() {
  if (!props.modelValue) return
  drawerSize.value = clampWidth(savedWidth.value)
}

watch(
  () => props.modelValue,
  (open) => {
    if (open) loadWidth()
  },
)

onMounted(() => {
  loadWidth()
  window.addEventListener('resize', onViewportResize)
})

onBeforeUnmount(() => {
  window.removeEventListener('resize', onViewportResize)
})
</script>

<style scoped>
.admin-drawer-inner {
  display: flex;
  flex-direction: column;
  height: 100%;
  background: var(--chat-main-bg);
}

.admin-drawer-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  padding: 14px 24px;
  border-bottom: 1px solid var(--chat-sidebar-border);
  flex-shrink: 0;
}

.admin-drawer-head-main {
  min-width: 0;
}

.admin-drawer-title {
  font-size: 15px;
  font-weight: 600;
  color: var(--chat-layout-text);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.admin-drawer-subtitle {
  margin-top: 4px;
  font-size: 12px;
  color: var(--chat-source-muted);
}

.admin-drawer-head-actions {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-shrink: 0;
}

.admin-drawer-close {
  flex-shrink: 0;
  width: 30px;
  height: 30px;
  border: none;
  border-radius: 6px;
  background: transparent;
  color: var(--chat-copy-text);
  cursor: pointer;
  display: flex;
  align-items: center;
  justify-content: center;
  transition: background 0.15s;
}

.admin-drawer-close:hover {
  background: var(--chat-copy-hover-bg);
  color: var(--chat-copy-hover-text);
}

.admin-drawer-body {
  flex: 1;
  min-height: 0;
  overflow-y: auto;
  padding: 20px 24px 24px;
}

/* 对话式版心：与对话界面一致，内容居中且受 --chat-content-width 约束 */
.admin-drawer-body:not(.is-plain) {
  padding: 42px 24px 24px;
  display: flex;
  flex-direction: column;
  align-items: center;
}

.admin-drawer-body:not(.is-plain) > :deep(*) {
  width: 100%;
  max-width: var(--chat-content-width);
}

.empty-hint {
  text-align: center;
  padding: 40px 0;
  color: var(--chat-copy-text);
  font-size: 14px;
}
</style>

<style>
/* 抽屉本身按设定宽度展示、无骨架线 */
.admin-drawer .el-drawer__body {
  padding: 0;
  overflow: hidden;
  position: relative;
}

/* Element Plus 的 resizable 拖拽手柄：贴左边框，加宽便于抓取 */
.admin-drawer .el-drawer__dragger {
  width: 8px;
  left: 0;
  background: transparent;
  transition: background 0.15s;
}

.admin-drawer .el-drawer__dragger:hover {
  background: var(--chat-sidebar-icon-hover-bg);
}
</style>
