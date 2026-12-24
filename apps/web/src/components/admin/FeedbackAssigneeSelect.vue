<template>
  <div class="assignee-select">
    <el-select
      :model-value="normalizedValue"
      filterable
      remote
      clearable
      :remote-method="handleRemoteSearch"
      :loading="loading"
      :disabled="disabled"
      :placeholder="placeholder"
      loading-text="正在搜索可选负责人…"
      no-data-text="没有匹配的可选负责人"
      data-testid="workflow-assignee"
      style="width:100%"
      @update:model-value="onSelect"
    >
      <el-option
        v-for="opt in options"
        :key="opt.value"
        :label="opt.label"
        :value="opt.value"
      />
    </el-select>

    <div v-if="loadError" class="assignee-error" role="alert" data-testid="assignee-error">
      <span>{{ loadError }}</span>
      <button
        type="button"
        class="assignee-retry"
        data-testid="assignee-retry"
        :disabled="loading"
        @click="retry"
      >重试</button>
    </div>
    <div v-else-if="loading" class="assignee-hint" data-testid="assignee-loading" aria-live="polite">
      正在加载可选负责人…
    </div>
    <div v-else class="assignee-hint" data-testid="assignee-hint">
      仅列出启用中的管理员 / 工程师 / 开发账号；可按用户名或显示名搜索，留空表示不分配负责人。
    </div>
  </div>
</template>

<script setup lang="ts">
/**
 * P2-M5 反馈负责人选择器。
 *
 * - 候选来自 GET /admin/feedbacks/assignees（后端只返回启用中的管理员/工程师/开发账号及未关闭反馈数）。
 * - 下拉支持远程搜索：输入时先用已加载的候选做本地即时过滤，随后调后端按 username/显示名/email 搜索；
 *   远程失败时保留本地匹配并给出可重试的错误提示。
 * - 默认回显既有 assigned_to：候选加载中或当前列表没有该用户时，回退显示「用户 #ID」，不丢原值。
 * - 提交仍传真实数字 id（或 null 表示不分配），由父组件沿用既有 assigned_to 字段。
 */
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { listFeedbackAssignees, type FeedbackAssignee } from '@/api/feedbackOps'

interface AssigneeOption {
  value: number
  label: string
}

const props = withDefaults(defineProps<{
  modelValue: number | null | undefined
  disabled?: boolean
  placeholder?: string
  debounceMs?: number
}>(), {
  disabled: false,
  placeholder: '搜索用户名或显示名选择负责人（可清空）',
  debounceMs: 250,
})

const emit = defineEmits<{
  (e: 'update:modelValue', value: number | null): void
}>()

const items = ref<FeedbackAssignee[]>([])
/** 最近一次无关键字查询的结果：作为本地即时过滤的缓存与清空后的默认列表。 */
const directory = ref<FeedbackAssignee[]>([])
/** 已见过的负责人信息（跨搜索保留），用于已选负责人在当前结果中没有出现时仍尽量人性化回显。 */
const known = ref<Record<number, FeedbackAssignee>>({})
const loading = ref(false)
const loadError = ref('')
const keyword = ref('')

let requestSeq = 0
let timer: ReturnType<typeof setTimeout> | null = null

function normalizeId(raw: unknown): number | null {
  const n = typeof raw === 'number'
    ? raw
    : (typeof raw === 'string' && raw.trim() !== '' ? Number(raw) : NaN)
  return Number.isInteger(n) && (n as number) > 0 ? n as number : null
}

function formatLabel(assignee: FeedbackAssignee): string {
  const username = (assignee.username || '').trim()
  const display = (assignee.display_name || '').trim()
  let name = ''
  if (display && username && display !== username) name = `${display}（@${username}）`
  else if (display) name = display
  else if (username) name = `@${username}`
  else name = `用户 #${assignee.id}`
  const role = (assignee.role_label || assignee.role || '员工').trim()
  const count = Number.isFinite(assignee.open_feedback_count) ? assignee.open_feedback_count : 0
  return `${name} · ${role} · 待办 ${count}`
}

function fallbackLabel(id: number): string {
  const cached = known.value[id]
  if (cached) return formatLabel(cached)
  if (loading.value) return `用户 #${id}（加载中…）`
  if (loadError.value) return `用户 #${id}（候选加载失败，保留原负责人）`
  return `用户 #${id}（不在当前可选负责人列表中，保留原值）`
}

const normalizedValue = computed<number | null>(() => normalizeId(props.modelValue))

const options = computed<AssigneeOption[]>(() => {
  const list: AssigneeOption[] = items.value.map(assignee => ({
    value: assignee.id,
    label: formatLabel(assignee),
  }))
  const id = normalizedValue.value
  if (id !== null && !list.some(option => option.value === id)) {
    list.unshift({ value: id, label: fallbackLabel(id) })
  }
  return list
})

function errorDetail(error: any): string {
  const detail = error?.response?.data?.detail
  if (typeof detail === 'string' && detail.trim()) return detail.trim()
  if (Array.isArray(detail) && detail.length) {
    const first = detail[0]
    return String(typeof first === 'string' ? first : (first?.msg || first)).trim()
  }
  const message = error?.message
  return typeof message === 'string' ? message.trim() : ''
}

/** 已缓存候选的本地过滤（username / display_name / 角色），用于远程搜索返回前的即时反馈与失败降级。 */
function filterLocal(query: string): FeedbackAssignee[] {
  const needle = query.trim().toLowerCase()
  if (!needle) return directory.value
  const seen = new Set<number>()
  const out: FeedbackAssignee[] = []
  for (const assignee of [...directory.value, ...items.value]) {
    if (seen.has(assignee.id)) continue
    seen.add(assignee.id)
    const hay = [
      assignee.username,
      assignee.display_name,
      assignee.role_label,
      assignee.role,
    ].filter(Boolean).join(' ').toLowerCase()
    if (hay.includes(needle)) out.push(assignee)
  }
  return out
}

/**
 * 拉取候选。token 为发起前占用的请求序号：只允许最新请求写入状态，避免慢请求覆盖新搜索结果。
 */
async function fetchAssignees(query: string, token?: number): Promise<void> {
  const current = token ?? ++requestSeq
  loading.value = true
  loadError.value = ''
  try {
    const res = await listFeedbackAssignees(query || undefined, 50)
    if (current !== requestSeq) return
    const list = Array.isArray(res?.items) ? res.items : []
    items.value = list
    if (!query) directory.value = list
    const nextKnown: Record<number, FeedbackAssignee> = { ...known.value }
    for (const assignee of list) nextKnown[assignee.id] = assignee
    known.value = nextKnown
  } catch (error: any) {
    if (current !== requestSeq) return
    const detail = errorDetail(error)
    loadError.value = `加载负责人候选失败${detail ? '：' + detail : ''}`
    // 远程失败时退回本地缓存过滤结果（没有匹配则为空），不伪造候选人。
    items.value = query ? filterLocal(query) : directory.value
  } finally {
    if (current === requestSeq) loading.value = false
  }
}

function handleRemoteSearch(raw: unknown): void {
  const query = typeof raw === 'string' ? raw.trim() : ''
  keyword.value = query
  if (timer) {
    clearTimeout(timer)
    timer = null
  }
  // 作废在途请求并立即给出本地过滤结果，等防抖到期后再发远程查询。
  requestSeq += 1
  const token = requestSeq
  loadError.value = ''
  loading.value = true
  items.value = query ? filterLocal(query) : directory.value
  const delay = Math.max(0, Number(props.debounceMs) || 0)
  timer = setTimeout(() => {
    timer = null
    void fetchAssignees(keyword.value, token)
  }, delay)
}

function onSelect(raw: unknown): void {
  const id = normalizeId(raw)
  emit('update:modelValue', id)
  // 清空负责人时同时退出搜索态，恢复默认候选；若默认列表尚未加载成功则补拉一次。
  if (id === null && keyword.value) {
    keyword.value = ''
    if (timer) {
      clearTimeout(timer)
      timer = null
    }
    requestSeq += 1
    loading.value = false
    items.value = directory.value
    if (!directory.value.length) void fetchAssignees('')
  }
}

function retry(): void {
  if (timer) {
    clearTimeout(timer)
    timer = null
  }
  void fetchAssignees(keyword.value)
}

onMounted(() => {
  void fetchAssignees('')
})

onBeforeUnmount(() => {
  if (timer) {
    clearTimeout(timer)
    timer = null
  }
  requestSeq += 1
})
</script>

<style scoped>
.assignee-select { width: 100%; }
.assignee-hint {
  margin-top: 6px;
  font-size: 12px;
  line-height: 1.5;
  color: var(--el-text-color-secondary, #909399);
}
.assignee-error {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
  margin-top: 6px;
  font-size: 12px;
  line-height: 1.5;
  color: var(--el-color-danger, #f56c6c);
}
.assignee-retry {
  padding: 0;
  border: none;
  background: none;
  color: var(--el-color-primary, #409eff);
  font-size: 12px;
  cursor: pointer;
}
.assignee-retry:disabled { cursor: not-allowed; opacity: 0.6; }
</style>
