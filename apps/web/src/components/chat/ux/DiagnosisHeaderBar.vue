<template>
  <div class="dh-bar" data-testid="diagnosis-header" :class="{ 'dh-bar--filled': hasAny, 'dh-bar--open': editing }">
    <div class="dh-row">
      <span class="dh-title">诊断抬头</span>
      <template v-if="hasAny">
        <span v-for="f in fields" :key="f.key" class="dh-chip" :data-testid="`diagnosis-header-chip-${f.key}`"><span class="dh-chip-label">{{ f.label }}：</span>{{ f.value }}</span>
      </template>
      <span v-else class="dh-empty" data-testid="diagnosis-header-empty">未填写（可选）</span>
      <button type="button" class="dh-toggle" data-testid="diagnosis-header-toggle" :aria-expanded="editing"
        @click="toggle">{{ editing ? '收起' : hasAny ? '编辑' : '填写' }}</button>
    </div>
    <div v-if="editing" class="dh-editor" data-testid="diagnosis-header-editor">
      <label class="dh-field">
        <span>设备型号</span>
        <input v-model="form.deviceModel" type="text" maxlength="40" placeholder="如 DT-100" aria-label="设备型号"
          data-testid="diagnosis-header-device" />
      </label>
      <label class="dh-field">
        <span>故障码</span>
        <input v-model="form.faultCode" type="text" maxlength="40" placeholder="如 P0A1F" aria-label="故障码"
          data-testid="diagnosis-header-faultcode" />
      </label>
      <label class="dh-field dh-field--wide">
        <span>场景或标题</span>
        <input v-model="form.faultTitle" type="text" maxlength="80" placeholder="如上电异常排查" aria-label="场景或标题"
          data-testid="diagnosis-header-faulttitle" />
      </label>
      <div class="dh-actions">
        <button type="button" class="dh-btn dh-btn--primary" data-testid="diagnosis-header-save" @click="save">保存</button>
        <button type="button" class="dh-btn" data-testid="diagnosis-header-clear" :disabled="!hasAny && !hasDraft"
          @click="clearAll">清空</button>
        <button type="button" class="dh-btn" data-testid="diagnosis-header-cancel" @click="cancel">取消</button>
      </div>
      <p class="dh-hint">仅保存在本机当前浏览器，按账号与会话隔离，不上传云端；导出时随当前会话带入。</p>
    </div>
  </div>
</template>

<script setup lang="ts">
import { computed, reactive, ref, watch } from 'vue'
import {
  diagnosisHeaderFields, emptyDiagnosisHeader, normalizeDiagnosisHeader, type DiagnosisHeader,
} from '@/utils/diagnosisHeader'

/**
 * 输入区附近的折叠式“诊断抬头”编辑条。
 * 纯受控组件：父级负责按当前会话/用户加载与持久化后的抬头；这里只收集用户明确保存或清空的值。
 */
const props = defineProps<{ modelValue?: Partial<DiagnosisHeader> | null }>()
const emit = defineEmits<{ (e: 'update:modelValue', value: DiagnosisHeader): void }>()

const editing = ref(false)
const form = reactive<DiagnosisHeader>(emptyDiagnosisHeader())
const current = computed(() => normalizeDiagnosisHeader(props.modelValue))
const fields = computed(() => diagnosisHeaderFields(current.value))
const hasAny = computed(() => fields.value.length > 0)
const hasDraft = computed(() => fields.value.length > 0 || !isFormEmpty())

function isFormEmpty(): boolean {
  const f = normalizeDiagnosisHeader(form)
  return !f.deviceModel && !f.faultCode && !f.faultTitle
}

// 父级当前会话的已保存抬头变化（切换会话 / 账号 / 保存 / 清空）时，收起编辑并同步表单，
// 不会把正在编辑的内容带入另一个会话。
watch(() => JSON.stringify(current.value), () => {
  editing.value = false
  Object.assign(form, current.value)
})

function toggle() {
  if (editing.value) {
    editing.value = false
    Object.assign(form, current.value)
    return
  }
  Object.assign(form, current.value)
  editing.value = true
}
function save() {
  const normalized = normalizeDiagnosisHeader(form)
  Object.assign(form, normalized)
  emit('update:modelValue', normalized)
  editing.value = false
}
function clearAll() {
  const empty = emptyDiagnosisHeader()
  Object.assign(form, empty)
  emit('update:modelValue', empty)
  editing.value = false
}
function cancel() {
  Object.assign(form, current.value)
  editing.value = false
}
</script>

<style scoped>
.dh-bar { display: flex; flex-direction: column; gap: 6px; font-size: 12px; color: #374151; }
.dh-row { display: flex; flex-wrap: wrap; align-items: center; gap: 6px 8px; min-height: 24px; }
.dh-title { font-weight: 600; color: #1f2937; flex-shrink: 0; }
.dh-chip { border: 1px solid #bfdbfe; background: #eff6ff; color: #1e3a8a; border-radius: 999px; padding: 1px 9px; line-height: 1.7; max-width: 100%; overflow-wrap: anywhere; }
.dh-chip-label { color: #6b7280; }
.dh-empty { color: #6b7280; }
.dh-toggle { border: 0; background: transparent; color: #2563eb; cursor: pointer; font-size: 12px; padding: 1px 4px; border-radius: 4px; }
.dh-toggle:hover { text-decoration: underline; }
.dh-toggle:focus-visible, .dh-btn:focus-visible { outline: 2px solid #93c5fd; outline-offset: 1px; }
.dh-editor { border: 1px solid #dbeafe; background: #f8fafc; border-radius: 8px; padding: 8px 10px; display: flex; flex-wrap: wrap; gap: 8px 12px; align-items: flex-end; }
.dh-field { display: flex; flex-direction: column; gap: 3px; font-size: 12px; color: #4b5563; min-width: 120px; flex: 1 1 120px; }
.dh-field--wide { flex: 2 1 200px; }
.dh-field input { border: 1px solid #d1d5db; border-radius: 6px; padding: 5px 8px; font: inherit; font-size: 12px; color: #111827; background: var(--el-bg-color, #fff); box-sizing: border-box; width: 100%; }
.dh-field input:focus { outline: 2px solid #93c5fd; outline-offset: 0; border-color: #60a5fa; }
.dh-actions { display: flex; gap: 6px; align-items: center; }
.dh-btn { border: 1px solid #d1d5db; background: var(--el-bg-color, #fff); color: inherit; border-radius: 6px; padding: 4px 11px; cursor: pointer; font-size: 12px; }
.dh-btn--primary { background: #2563eb; border-color: #2563eb; color: #fff; }
.dh-btn:disabled { opacity: .5; cursor: not-allowed; }
.dh-hint { flex-basis: 100%; margin: 0; color: #6b7280; font-size: 11px; line-height: 1.5; }
</style>
