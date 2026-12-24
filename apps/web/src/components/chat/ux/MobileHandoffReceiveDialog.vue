<template>
  <el-dialog
    :model-value="modelValue"
    title="跨设备交接"
    width="560px"
    top="6vh"
    append-to-body
    :close-on-click-modal="false"
    @update:model-value="emit('update:modelValue', $event)"
  >
    <div class="mh-root" data-testid="handoff-receive-dialog">
      <p class="mh-intro">
        在手机「移动现场入口」上传并识别完成后生成一次性交接码，然后在电脑端登录同一账号领取。
        领取后会在新对话草稿中引用已上传的截图/日志并带入校对后的 OCR 文本，不复制原始文件。
      </p>

      <section class="mh-section" aria-labelledby="mh-pending-title">
        <div class="mh-section-head">
          <h4 id="mh-pending-title">本人待接收</h4>
          <button type="button" class="mh-link" data-testid="handoff-refresh" :disabled="listLoading" @click="refreshList()">
            {{ listLoading ? '刷新中…' : '刷新列表' }}
          </button>
        </div>
        <p v-if="listError" class="mh-error" role="alert" data-testid="handoff-list-error">{{ listError }}</p>
        <p v-else-if="!pending.length && !listLoading" class="mh-empty" data-testid="handoff-empty">
          当前账号没有待接收的交接。请先在手机“移动现场入口”上传/识别完成后生成交接码。
        </p>
        <ul v-if="pending.length" class="mh-list" data-testid="handoff-pending-list">
          <li v-for="h in pending" :key="h.id">
            <label class="mh-item" :class="{ 'mh-item--selected': selectedId === h.id, 'mh-item--expired': isExpired(h) }">
              <input
                v-model="selectedId"
                type="radio"
                name="mh-target"
                :value="h.id"
                :disabled="isExpired(h)"
              />
              <span class="mh-item-main">
                <strong class="mh-item-title">{{ h.title || '现场交接' }}</strong>
                <span class="mh-item-meta">
                  {{ h.device_model || h.scene || '移动现场' }} · 创建于 {{ formatHandoffClock(h.created_at) }}
                </span>
                <span class="mh-item-meta" :class="{ 'mh-item-meta--warn': isExpired(h) }">
                  {{ isExpired(h) ? '已过期，无法领取（请在手机上重新生成）' : '剩余 ' + formatHandoffRemaining(remainingOf(h)) }}
                </span>
              </span>
            </label>
          </li>
        </ul>
      </section>

      <section class="mh-section" aria-labelledby="mh-code-title">
        <label id="mh-code-title" class="mh-label" for="mh-handoff-code">交接码或领取链接</label>
        <input
          id="mh-handoff-code"
          v-model="codeInput"
          class="mh-input"
          data-testid="handoff-code-input"
          type="text"
          autocomplete="one-time-code"
          spellcheck="false"
          placeholder="输入一次性交接码，或粘贴手机上复制的领取链接"
          :disabled="claiming"
          @keyup.enter="claimAndReceive"
        />
        <p class="mh-hint">交接码只能领取一次；过期、已撤销或已被领取时会明确提示。没有选中记录时，只输入交接码会自动匹配唯一的待接收交接。</p>
        <p v-if="claimError" class="mh-error" role="alert" data-testid="handoff-claim-error">{{ claimError }}</p>
        <p v-if="claimNotice" class="mh-notice" role="status" data-testid="handoff-claim-notice">{{ claimNotice }}</p>
        <div class="mh-actions">
          <button
            type="button"
            class="mh-primary"
            data-testid="handoff-claim"
            :disabled="claiming || !codeInput.trim()"
            @click="claimAndReceive"
          >
            {{ claiming ? '正在领取…' : '领取并接收' }}
          </button>
          <button type="button" class="mh-ghost" :disabled="claiming" @click="close">取消</button>
        </div>
      </section>
    </div>
  </el-dialog>
</template>

<script setup lang="ts">
import { onUnmounted, ref, watch } from 'vue'
import {
  claimMobileHandoff,
  describeMobileHandoffError,
  isMobileHandoffExpired,
  listMyMobileHandoffs,
  type MobileHandoffView,
} from '@/api/mobileHandoff'
import {
  formatHandoffClock,
  formatHandoffRemaining,
  handoffSnapshotToPendingEvidence,
  parseHandoffClaimInput,
  type MobileHandoffReceivedPayload,
} from '@/utils/mobileHandoff'

const props = withDefaults(defineProps<{
  modelValue: boolean
  /** 深链/手机领取链接带入的交接 id 与一次性码（只用于预填，不落存储） */
  initialHandoffId?: string
  initialCode?: string
}>(), { initialHandoffId: '', initialCode: '' })

const emit = defineEmits<{
  (e: 'update:modelValue', value: boolean): void
  (e: 'received', payload: MobileHandoffReceivedPayload): void
}>()

const POLL_MS = 30_000

const pending = ref<MobileHandoffView[]>([])
const listLoading = ref(false)
const listError = ref('')
const listLoaded = ref(false)
const selectedId = ref('')
const codeInput = ref('')
const claimError = ref('')
const claimNotice = ref('')
const claiming = ref(false)
const now = ref(Date.now())

let tickTimer: ReturnType<typeof setInterval> | null = null
let pollTimer: ReturnType<typeof setInterval> | null = null
let listToken = 0
let applyingInitialOnOpen = false

function remainingOf(h: MobileHandoffView): number {
  const at = Date.parse(String(h.expires_at || ''))
  return Number.isFinite(at) ? Math.max(0, Math.floor((at - now.value) / 1000)) : 0
}

function isExpired(h: MobileHandoffView): boolean {
  return h.status === 'expired' || isMobileHandoffExpired(h, now.value)
}

async function refreshList(silent = false): Promise<void> {
  if (listLoading.value && !silent) return
  const token = ++listToken
  if (!silent) {
    listError.value = ''
    listLoading.value = true
  }
  try {
    const res = await listMyMobileHandoffs(50)
    if (token !== listToken) return
    listError.value = ''
    pending.value = Array.isArray(res?.items) ? res.items : []
    listLoaded.value = true
    // 已选中的交接若已不在待接收列表（已被领取/撤销/过期），清掉选择但保留用户输入
    if (selectedId.value && !pending.value.some((h) => h.id === selectedId.value)) selectedId.value = ''
  } catch (e: any) {
    if (token !== listToken) return
    if (!silent) listError.value = describeMobileHandoffError(e)
  } finally {
    if (token === listToken) listLoading.value = false
  }
}

function applyInitial(): void {
  const initialCode = String(props.initialCode || '').trim()
  if (!initialCode) return
  const parsed = parseHandoffClaimInput(initialCode)
  codeInput.value = parsed.code || initialCode
  const handoffId = parsed.handoffId || String(props.initialHandoffId || '').trim()
  if (handoffId) {
    selectedId.value = handoffId
    claimError.value = ''
    claimNotice.value = '已从领取链接填入交接码，请点击“领取并接收”。'
  }
}

function startTimers(): void {
  stopTimers()
  now.value = Date.now()
  tickTimer = setInterval(() => { now.value = Date.now() }, 1000)
  pollTimer = setInterval(() => { if (!claiming.value) void refreshList(true) }, POLL_MS)
}

function stopTimers(): void {
  if (tickTimer) { clearInterval(tickTimer); tickTimer = null }
  if (pollTimer) { clearInterval(pollTimer); pollTimer = null }
}

watch(() => props.modelValue, (open) => {
  if (open) {
    claimError.value = ''
    claimNotice.value = ''
    applyingInitialOnOpen = true
    if (!props.initialCode) codeInput.value = ''
    applyInitial()
    startTimers()
    void refreshList()
    applyingInitialOnOpen = false
  } else {
    stopTimers()
    listToken += 1 // 忽略关闭后迟到的列表响应
    listLoading.value = false
  }
}, { immediate: true })

// 打开期间父组件带入新的深链参数时同步预填
watch(() => [props.initialCode, props.initialHandoffId], () => {
  if (props.modelValue && !applyingInitialOnOpen) applyInitial()
})

function resolveTarget(): { handoffId: string; code: string } | { error: string } {
  const parsed = parseHandoffClaimInput(codeInput.value)
  if (parsed.error || !parsed.code) return { error: parsed.error || '请输入一次性交接码，或粘贴领取链接。' }
  const code = parsed.code
  const fromLink = String(parsed.handoffId || '').trim()
  if (fromLink) return { handoffId: fromLink, code }
  const selected = selectedId.value
  if (selected) return { handoffId: selected, code }
  if (pending.value.length === 1) return { handoffId: pending.value[0].id, code }
  if (pending.value.length === 0) {
    return { error: '当前账号没有待接收的交接，可能已被领取、撤销或过期；请刷新列表或在手机上重新生成交接码。' }
  }
  return { error: '当前有多条待接收交接，请先在上方列表选择要领取的一条，再点击“领取并接收”。' }
}

async function claimAndReceive(): Promise<void> {
  if (claiming.value) return
  claimError.value = ''
  claimNotice.value = ''
  const target = resolveTarget()
  if ('error' in target) {
    claimError.value = target.error
    return
  }
  claiming.value = true
  try {
    const res = await claimMobileHandoff(target.handoffId, target.code)
    const snapshot = res.handoff
    const evidence = handoffSnapshotToPendingEvidence(snapshot)
    if (!evidence) {
      claimError.value = '交接内容里没有可引用的已上传材料，无法生成对话草稿；请在手机上重新生成交接码。'
      return
    }
    // 一次性码用完即清；只把快照与证据交给父级，不持久化交接码
    codeInput.value = ''
    claimNotice.value = '领取成功，已在新对话草稿中载入引用材料与识别文本。'
    emit('received', { snapshot, evidence })
    emit('update:modelValue', false)
  } catch (e: any) {
    claimError.value = describeMobileHandoffError(e)
  } finally {
    claiming.value = false
    // 无论成功与否都刷新待接收列表：成功项应已从列表消失，失败可能是已被领取/撤销/过期
    if (props.modelValue) void refreshList(true)
    else listToken += 1
  }
}

function close(): void {
  emit('update:modelValue', false)
}

onUnmounted(stopTimers)
</script>

<style scoped>
.mh-root { display: flex; flex-direction: column; gap: 14px; font-size: 13px; color: #1f2937; }
.mh-intro { margin: 0; color: #4b5563; font-size: 12px; line-height: 1.7; }
.mh-section { display: flex; flex-direction: column; gap: 8px; border: 1px solid #e5e7eb; border-radius: 10px; padding: 10px 12px; }
.mh-section-head { display: flex; align-items: center; justify-content: space-between; gap: 8px; }
.mh-section-head h4 { margin: 0; font-size: 13px; font-weight: 700; }
.mh-link { border: 0; background: transparent; color: #2563eb; cursor: pointer; font-size: 12px; padding: 2px 4px; }
.mh-link:disabled { opacity: .55; cursor: not-allowed; }
.mh-empty { margin: 0; color: #6b7280; font-size: 12px; line-height: 1.7; }
.mh-list { list-style: none; margin: 0; padding: 0; display: flex; flex-direction: column; gap: 6px; max-height: 220px; overflow: auto; }
.mh-item { display: flex; align-items: flex-start; gap: 8px; padding: 8px 9px; border: 1px solid #e5e7eb; border-radius: 8px; cursor: pointer; background: #fff; }
.mh-item--selected { border-color: #2563eb; background: #f5f9ff; }
.mh-item--expired { opacity: .65; cursor: not-allowed; }
.mh-item input { margin-top: 3px; }
.mh-item-main { display: flex; flex-direction: column; gap: 2px; min-width: 0; }
.mh-item-title { font-size: 13px; font-weight: 650; word-break: break-word; }
.mh-item-meta { font-size: 11px; color: #6b7280; line-height: 1.5; word-break: break-word; }
.mh-item-meta--warn { color: #b91c1c; }
.mh-label { font-size: 12px; font-weight: 650; color: #374151; }
.mh-input { width: 100%; box-sizing: border-box; padding: 9px 10px; border: 1px solid #d1d5db; border-radius: 8px; font-size: 13px; font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, 'Microsoft YaHei', monospace; }
.mh-input:focus { outline: 2px solid #dbeafe; border-color: #2563eb; }
.mh-hint { margin: 0; color: #6b7280; font-size: 11px; line-height: 1.6; }
.mh-error { margin: 0; color: #b91c1c; background: #fef2f2; border-radius: 6px; padding: 6px 8px; font-size: 12px; line-height: 1.6; word-break: break-word; }
.mh-notice { margin: 0; color: #166534; background: #f0fdf4; border-radius: 6px; padding: 6px 8px; font-size: 12px; line-height: 1.6; word-break: break-word; }
.mh-actions { display: flex; flex-wrap: wrap; gap: 8px; margin-top: 2px; }
.mh-primary { border: 1px solid #2563eb; background: #2563eb; color: #fff; border-radius: 8px; padding: 7px 14px; cursor: pointer; font-size: 13px; font-weight: 650; }
.mh-primary:disabled { opacity: .55; cursor: not-allowed; }
.mh-ghost { border: 1px solid #d1d5db; background: #fff; color: #374151; border-radius: 8px; padding: 7px 14px; cursor: pointer; font-size: 13px; }
</style>
