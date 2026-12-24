<template>
  <el-dialog :model-value="modelValue" title="版本对比" width="min(1040px, 96vw)" top="5vh" append-to-body
    @update:model-value="emit('update:modelValue', $event)" @open="prepare">
    <div v-if="!msg || total < 2" class="vc-empty">该回答只有一个版本，暂无可对比的历史版本。</div>
    <template v-else>
      <div class="vc-toolbar">
        <label>左侧版本 <select v-model.number="leftIndex" class="vc-select" aria-label="左侧版本" data-testid="vc-left-select">
          <option v-for="opt in options" :key="opt.value" :value="opt.value">{{ opt.text }}</option>
        </select></label>
        <span class="vc-arrow">→</span>
        <label>右侧版本 <select v-model.number="rightIndex" class="vc-select" aria-label="右侧版本" data-testid="vc-right-select">
          <option v-for="opt in options" :key="opt.value" :value="opt.value">{{ opt.text }}</option>
        </select></label>
        <span class="vc-summary" data-testid="vc-summary">{{ comparison ? comparison.summary : '' }}</span>
      </div>
      <div class="vc-direction" data-testid="vc-direction">
        差异方向固定为「左侧 → 右侧」：<span class="vc-added-legend">绿色</span>为右侧相对左侧新增的内容，<span class="vc-removed-legend">红色</span>为左侧相对右侧删除的内容。左右两栏严格对应你选择的版本，不会自动调换。
      </div>
      <div v-if="comparison" class="vc-grid">
        <section v-for="side in sides" :key="side" class="vc-col" :data-testid="`vc-col-${side}`">
          <header class="vc-col-head">
            <strong data-testid="vc-col-title">{{ comparison[side].label }} · {{ side === 'left' ? '左侧所选' : '右侧所选' }}</strong>
            <span v-if="comparison.sameVersion" class="vc-tag" data-testid="vc-same-version">同一版本</span>
            <span v-if="isCurrent(side)" class="vc-tag vc-current" data-testid="vc-current-badge">当前显示版本</span>
            <div class="vc-meta">模型：{{ comparison[side].model }}</div>
            <div class="vc-meta">时间：{{ comparison[side].time }}<span v-if="comparison[side].timeUnknown" class="vc-unknown">（该版本记录未包含时间）</span></div>
          </header>
          <div class="vc-label">问题</div>
          <div class="vc-question" :class="{ changed: comparison.question.changed }">{{ comparison.question[side] || '未知（未找到对应问题）' }}</div>
          <div class="vc-label">回答（<span class="vc-added-legend">绿色：右侧新增</span> / <span class="vc-removed-legend">红色：左侧删除</span>）</div>
          <pre class="vc-answer"><span v-for="(part, i) in comparison.answer[side]" :key="i" :class="part.changed ? (side === 'right' ? 'vc-added' : 'vc-removed') : ''">{{ part.text }}</span></pre>
          <div class="vc-label">引用来源</div>
          <div class="vc-sources">{{ comparison[side].sources.join('、') || '无' }}</div>
          <div class="vc-col-actions">
            <button v-if="!isCurrent(side)" type="button" class="vc-btn primary" data-testid="vc-set-current" @click="setCurrent(side === 'left' ? leftIndex : rightIndex)">设为当前版本</button>
          </div>
        </section>
      </div>
    </template>
    <template v-if="msg && total >= 2" #footer>
      <button type="button" class="vc-btn" @click="exportDiff">导出差异摘要</button>
      <button type="button" class="vc-btn" @click="emit('update:modelValue', false)">关闭</button>
    </template>
  </el-dialog>
</template>

<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { ElMessage } from 'element-plus'
import {
  compareMessageVersions,
  defaultVersionPair,
  buildVersionDiffMarkdown,
  explicitActiveVersionIndex,
  toComparableVersion,
} from '@/utils/versionCompare'
import { safeFilenamePart } from '@/utils/feedbackReceipt'

const props = defineProps<{ modelValue: boolean; msg: any; userMsg?: any }>()
const emit = defineEmits<{ (e: 'update:modelValue', value: boolean): void; (e: 'switchVersion', msg: any, index: number): void }>()

const total = computed(() => Array.isArray(props.msg?.versions) ? props.msg.versions.length : 0)
const sides = ['left', 'right'] as const
const leftIndex = ref(0)
const rightIndex = ref(1)

function prepare() {
  const [a, b] = defaultVersionPair(total.value)
  leftIndex.value = a
  rightIndex.value = b
}
// 同一实例切换对比目标时重新取默认下标，避免沿用上一条消息的 index。
watch(() => props.msg, () => { if (props.modelValue) prepare() })

/** 显式有效的 activeVersion/active_version 下标；缺失时返回 null（不把任何一版标成"当前"）。 */
const activeIndex = computed(() => explicitActiveVersionIndex(props.msg, total.value))
const options = computed(() => {
  const list: Array<{ value: number; text: string }> = []
  for (let i = 0; i < total.value; i += 1) {
    const v = toComparableVersion(props.msg, i, props.userMsg)
    const parts = [v.label, v.timeUnknown ? '时间未知' : v.time, v.model]
    if (activeIndex.value === i) parts.push('当前显示')
    list.push({ value: i, text: parts.join(' · ') })
  }
  return list
})
function isCurrent(side: 'left' | 'right') {
  if (activeIndex.value === null) return false
  return activeIndex.value === (side === 'left' ? leftIndex.value : rightIndex.value)
}
const comparison = computed(() => {
  if (!props.msg || total.value < 2) return null
  try { return compareMessageVersions(props.msg, leftIndex.value, rightIndex.value, props.userMsg) } catch { return null }
})
function setCurrent(index: number) {
  if (index === activeIndex.value) return
  emit('switchVersion', props.msg, index)
  ElMessage.success(`已切换到 v${index + 1}`)
}
function exportDiff() {
  if (!comparison.value) return
  const markdown = buildVersionDiffMarkdown(props.msg, comparison.value)
  const blob = new Blob([markdown], { type: 'text/markdown;charset=utf-8' })
  const url = URL.createObjectURL(blob)
  const a = document.createElement('a')
  const id = props.msg?._dbId ?? props.msg?.id ?? 'message'
  a.href = url
  a.download = `version-diff-${safeFilenamePart(id)}-${comparison.value.left.label}-${comparison.value.right.label}.md`
  a.style.display = 'none'
  document.body.appendChild(a)
  a.click()
  a.remove()
  setTimeout(() => URL.revokeObjectURL(url), 1000)
  ElMessage.success('差异摘要已导出')
}
</script>

<style scoped>
.vc-empty { color: #6b7280; padding: 16px 0; }
.vc-toolbar { display: flex; flex-wrap: wrap; gap: 10px; align-items: center; margin-bottom: 8px; font-size: 13px; }
.vc-select { margin-left: 4px; padding: 4px 8px; border: 1px solid #d1d5db; border-radius: 6px; background: var(--el-bg-color, #fff); color: inherit; max-width: 100%; }
.vc-summary { color: #2563eb; margin-left: auto; }
.vc-direction { font-size: 12px; color: #6b7280; margin-bottom: 12px; line-height: 1.6; }
.vc-grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 14px; }
.vc-col { border: 1px solid #e5e7eb; border-radius: 10px; padding: 12px; min-width: 0; display: flex; flex-direction: column; }
.vc-col-head { font-size: 14px; line-height: 1.7; margin-bottom: 8px; }
.vc-meta, .vc-sources { font-size: 12px; color: #6b7280; word-break: break-word; }
.vc-unknown { color: #9ca3af; }
.vc-tag, .vc-current { display: inline-block; font-size: 11px; padding: 1px 7px; border-radius: 999px; background: #dbeafe; color: #1d4ed8; margin: 0 4px 0 6px; }
.vc-tag:not(.vc-current) { background: #f3f4f6; color: #374151; }
.vc-label { font-size: 12px; color: #6b7280; margin: 8px 0 4px; }
.vc-question { font-size: 13px; background: #f8fafc; border-radius: 6px; padding: 6px 8px; white-space: pre-wrap; word-break: break-word; }
.vc-question.changed { background: #fff7ed; }
.vc-answer { margin: 0; padding: 10px; background: #f8fafc; border-radius: 6px; white-space: pre-wrap; word-break: break-word; font-family: inherit; font-size: 13px; line-height: 1.7; flex: 1; overflow: auto; max-height: 42vh; }
.vc-added { background: #dcfce7; color: #166534; }
.vc-removed { background: #fee2e2; color: #991b1b; text-decoration: line-through; }
.vc-added-legend { color: #166534; } .vc-removed-legend { color: #991b1b; }
.vc-col-actions { margin-top: 10px; display: flex; justify-content: flex-end; }
.vc-btn { border: 1px solid #d1d5db; background: var(--el-bg-color, #fff); color: inherit; border-radius: 6px; padding: 5px 12px; cursor: pointer; }
.vc-btn.primary { background: #2563eb; border-color: #2563eb; color: #fff; }
@media (max-width: 760px) { .vc-grid { grid-template-columns: 1fr; } }
</style>
