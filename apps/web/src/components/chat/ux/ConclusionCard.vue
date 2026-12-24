<template>
  <section class="ux-conclusion" :class="{ open: expanded }" data-testid="conclusion-card">
    <div class="ux-conclusion-head">
      <button type="button" class="ux-conclusion-toggle" :aria-expanded="expanded" @click="toggle">
        <span class="ux-conclusion-badge">结论</span>
        <span>一句话结论</span>
        <span class="ux-chevron">{{ expanded ? '收起' : '展开' }}</span>
      </button>
      <button v-if="expanded && data" type="button" class="ux-link-btn" :disabled="loading" @click.stop="regenerate"
        :title="extractHint">
        {{ loading ? '提取中…' : '重新提取要点' }}
      </button>
    </div>
    <div v-if="expanded" class="ux-conclusion-body">
      <div v-if="loading && !data" class="ux-muted" role="status">正在提取要点…</div>
      <div v-else-if="error" class="ux-error" role="alert">
        {{ error }}
        <button type="button" class="ux-link-btn" @click="load(false)">重试</button>
      </div>
      <template v-else-if="data">
        <div v-if="needsSupplement" class="ux-warning" role="status" data-testid="completeness-reminder">
          <strong>缺失信息提醒：</strong>{{ reminderText }}
        </div>
        <p class="ux-summary">{{ summaryText || '后端未返回可确认的结论摘要' }}</p>
        <div class="ux-conclusion-meta">
          <span class="ux-completeness" :class="completeness.tone" data-testid="completeness-pill">{{ completenessText }}</span>
          <span v-if="data.likely_cause" class="ux-cause"><strong>可能原因：</strong>{{ data.likely_cause }}</span>
        </div>
        <div class="ux-basis" :class="{ missing: !basisText }" data-testid="completeness-basis">
          <strong>判定依据：</strong>{{ basisText || '未提供' }}
        </div>
        <div v-if="steps.length" class="ux-block">
          <div class="ux-block-title">建议排查步骤（最多 3 步）</div>
          <ol class="ux-steps"><li v-for="(s, i) in steps" :key="i">{{ s }}</li></ol>
        </div>
        <div v-else class="ux-muted">暂无可执行的排查步骤。</div>
        <div v-if="evidenceNeeded.length" class="ux-block">
          <div class="ux-block-title">仍需补充的证据</div>
          <ul class="ux-evidence"><li v-for="(e, i) in evidenceNeeded" :key="i">{{ e }}</li></ul>
        </div>
        <div class="ux-conclusion-actions">
          <button type="button" class="ux-btn" @click="copy(data.summary || '')">复制结论</button>
          <button type="button" class="ux-btn" :disabled="!steps.length" @click="copySteps">复制排查步骤</button>
          <button type="button" class="ux-btn" @click="emit('update:bodyCollapsed', !bodyCollapsed)">
            {{ bodyCollapsed ? '展开详细分析' : '只看结论' }}
          </button>
        </div>
        <div v-if="data.generated_at" class="ux-muted ux-generated">生成时间：{{ data.generated_at }}</div>
      </template>
    </div>
  </section>
</template>

<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { ElMessage } from 'element-plus'
import { workspaceApi, type Conclusion } from '@/api/workspace'

const props = defineProps<{
  sessionId: number
  messageId: number | string
  bodyCollapsed: boolean
}>()
const emit = defineEmits<{ (e: 'update:bodyCollapsed', value: boolean): void }>()

const expanded = ref(false)
const loading = ref(false)
const error = ref('')
const data = ref<Conclusion | null>(null)
let requestSeq = 0

const steps = computed(() => {
  const raw = data.value?.next_steps
  const list = Array.isArray(raw) ? raw : (typeof raw === 'string' && raw ? [raw] : [])
  return list.map(s => String(s || '').trim()).filter(Boolean).slice(0, 3)
})
const evidenceNeeded = computed(() => {
  const raw = data.value?.evidence_needed
  if (Array.isArray(raw)) return raw.map(x => String(x || '').trim()).filter(Boolean)
  const s = String(raw || '').trim()
  return s ? [s] : []
})
const basisText = computed(() => String(data.value?.completeness_basis ?? (data.value as any)?.basis ?? '').trim())
const extractHint = computed(() => {
  const notice = String(data.value?.extraction_notice || '').trim()
  return notice || '仅按本地规则重新提取要点，不调用模型，不会生成新诊断'
})
type CompletenessTone = 'high' | 'medium' | 'low' | 'unknown'
function levelTone(raw: string): CompletenessTone {
  const s = raw.trim().toLowerCase()
  if (!s) return 'unknown'
  if (/^(low|insufficient)$/.test(s) || /低|不足|不完整|缺失/.test(s)) return 'low'
  if (/^(medium|partial)$/.test(s) || /中|部分/.test(s)) return 'medium'
  if (/^(high|full|complete)$/.test(s) || /高|完整|充分|充足/.test(s)) return 'high'
  return 'unknown'
}
function displayLabel(raw: string): string {
  const s = raw.trim()
  if (/^high$/i.test(s)) return '高'
  if (/^medium$/i.test(s)) return '中'
  if (/^low$/i.test(s)) return '低'
  if (/^(unknown|none|null)$/i.test(s)) return ''
  return s
}
const completeness = computed<{ tone: CompletenessTone; label: string }>(() => {
  const d = data.value
  if (!d) return { tone: 'unknown', label: '' }
  const level = String(d.completeness_level ?? '').trim()
  const label = String(d.completeness_label ?? '').trim()
  const hasNew = !!(level || label || basisText.value)
  if (hasNew) {
    const tone = level ? levelTone(level) : 'unknown'
    const normalized = displayLabel(label || level)
    return { tone: tone !== 'unknown' ? tone : levelTone(normalized), label: normalized }
  }
  // 旧缓存兼容：只展示旧 label/数值，不将其猜成高完整度。
  const legacyLabel = String(d.confidence_label ?? '').trim()
  if (legacyLabel) {
    const shown = displayLabel(legacyLabel)
    return { tone: levelTone(shown), label: shown }
  }
  if (d.confidence !== null && d.confidence !== undefined && String(d.confidence).trim() !== '') {
    // 旧数值 confidence 不再冒充回答完整度，也不显示成高完整度绿色。
    return { tone: 'unknown', label: '' }
  }
  return { tone: 'unknown', label: '' }
})
const completenessText = computed(() => `回答完整度：${completeness.value.label || '未提供'}`)
const summaryText = computed(() => String(data.value?.summary || '').trim())
const needsSupplement = computed(() =>
  completeness.value.tone === 'low' || !basisText.value || !summaryText.value,
)
const reminderText = computed(() => {
  const reasons: string[] = []
  if (completeness.value.tone === 'low') reasons.push('当前回答完整度较低')
  if (!basisText.value) reasons.push('缺少回答完整度的判定依据')
  if (!summaryText.value) reasons.push('未返回可确认的结论摘要')
  return `${reasons.join('；')}。建议先补充日志、截图或设备信息，再核对回答，不要据此直接操作设备。`
})
function shouldAutoExpand(item: Conclusion | null | undefined): boolean {
  if (!item) return false
  const basis = String(item.completeness_basis ?? (item as any)?.basis ?? '').trim()
  const summary = String(item.summary || '').trim()
  const level = String(item.completeness_level || '').trim()
  const label = String(item.completeness_label || '').trim()
  const hasNew = !!(level || label || basis)
  const rawTone = level ? levelTone(level) : 'unknown'
  const tone = rawTone !== 'unknown' ? rawTone : levelTone(displayLabel(label || level))
  const legacyTone = levelTone(displayLabel(label))
  return tone === 'low' || (!hasNew && legacyTone === 'low') || !basis || !summary
}

function textOfError(e: any): string {
  const d = e?.response?.data?.detail
  if (typeof d === 'string') return d
  return e?.message || '未知错误'
}
async function copy(text: string) {
  if (!text) return
  try {
    await navigator.clipboard.writeText(text)
    ElMessage.success('已复制到剪贴板')
  } catch {
    const ta = document.createElement('textarea')
    ta.value = text
    ta.style.position = 'fixed'
    ta.style.opacity = '0'
    document.body.appendChild(ta)
    ta.select()
    try { document.execCommand('copy'); ElMessage.success('已复制到剪贴板') } catch { ElMessage.error('复制失败，请手动选择文本') }
    document.body.removeChild(ta)
  }
}
function copySteps() {
  const text = steps.value.map((s, i) => `${i + 1}. ${s}`).join('\n')
  if (!text) return ElMessage.info('暂无可复制的排查步骤')
  void copy(text)
}
async function load(force: boolean) {
  if (!props.sessionId || !props.messageId) { error.value = '消息尚未保存，暂时无法生成结论'; return }
  const seq = ++requestSeq
  loading.value = true
  error.value = ''
  try {
    const res = force
      ? await workspaceApi.regenerateConclusion(props.sessionId, props.messageId)
      : await workspaceApi.getConclusion(props.sessionId, props.messageId)
    if (seq !== requestSeq) return
    data.value = res.data
    if (shouldAutoExpand(res.data)) expanded.value = true
  } catch (e: any) {
    if (seq !== requestSeq) return
    error.value = '要点提取失败：' + textOfError(e)
  } finally {
    if (seq === requestSeq) loading.value = false
  }
}
function toggle() {
  expanded.value = !expanded.value
  if (expanded.value && !data.value && !loading.value) void load(false)
}
function regenerate() { void load(true) }

watch(() => [props.sessionId, props.messageId], () => {
  requestSeq += 1
  data.value = null
  error.value = ''
  loading.value = false
  expanded.value = false
})
</script>

<style scoped>
.ux-conclusion { margin: 8px 0 10px; border: 1px solid var(--el-border-color-light, #e5e7eb); border-radius: 10px; background: var(--el-bg-color-overlay, #fff); color: var(--el-text-color-primary, #1f2937); font-size: 13px; overflow: hidden; }
.ux-conclusion-head { display: flex; align-items: center; justify-content: space-between; padding: 7px 10px; }
.ux-conclusion-toggle { display: flex; align-items: center; gap: 8px; border: 0; background: transparent; color: inherit; cursor: pointer; font: inherit; padding: 0; }
.ux-conclusion-badge { background: #2563eb; color: #fff; border-radius: 5px; padding: 1px 6px; font-size: 11px; }
.ux-chevron { color: var(--el-text-color-secondary, #6b7280); font-size: 12px; }
.ux-conclusion-body { padding: 2px 12px 12px; border-top: 1px solid var(--el-border-color-lighter, #f0f2f5); }
.ux-summary { margin: 10px 0 8px; font-weight: 600; line-height: 1.7; }
.ux-conclusion-meta { display: flex; flex-wrap: wrap; gap: 8px; align-items: center; }
.ux-completeness { padding: 1px 8px; border-radius: 999px; font-size: 12px; background: #f3f4f6; color: #4b5563; border: 1px solid #d1d5db; }
.ux-completeness.high { background: #ecfdf5; color: #047857; border-color: #a7f3d0; }
.ux-completeness.medium { background: #fffbeb; color: #b45309; border-color: #fcd34d; }
.ux-completeness.low { background: #fef2f2; color: #b91c1c; border-color: #fca5a5; }
.ux-basis { margin-top: 6px; line-height: 1.6; color: var(--el-text-color-regular, #374151); white-space: pre-wrap; word-break: break-word; }
.ux-basis.missing { color: var(--el-text-color-secondary, #6b7280); }
.ux-cause { line-height: 1.6; }
.ux-block { margin-top: 10px; }
.ux-block-title { font-weight: 600; margin-bottom: 3px; }
.ux-steps, .ux-evidence { margin: 0; padding-left: 20px; line-height: 1.7; }
.ux-conclusion-actions { display: flex; flex-wrap: wrap; gap: 6px; margin-top: 10px; }
.ux-btn, .ux-link-btn { border: 1px solid var(--el-border-color, #d1d5db); background: var(--el-bg-color, #fff); color: inherit; border-radius: 6px; padding: 3px 9px; cursor: pointer; font-size: 12px; }
.ux-link-btn { border: 0; color: #2563eb; background: transparent; padding: 2px 4px; }
.ux-btn:disabled { opacity: .5; cursor: not-allowed; }
.ux-muted { color: var(--el-text-color-secondary, #6b7280); padding: 8px 0; font-size: 12px; }
.ux-generated { padding: 6px 0 0; }
.ux-error { color: #b91c1c; padding-top: 8px; }
.ux-warning { margin-top: 8px; padding: 6px 8px; border-radius: 6px; background: #fff7ed; color: #9a3412; }
</style>
