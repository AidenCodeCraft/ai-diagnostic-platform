<template>
  <section v-if="images.length" class="sp-root proofread-panel" data-testid="screenshot-proofread">
    <div class="sp-head">
      <strong>截图识别校对</strong>
      <span class="sp-head-hint">{{ images.length }} 张 · 识别为辅助证据，请核对后发送</span>
    </div>
    <article v-for="(img, index) in images" :key="img.id" class="sp-card" :class="{ low: isLow(img) }">
      <div class="sp-thumb-wrap">
        <img :src="img.previewUrl" :alt="img.name" class="sp-thumb" />
        <span class="sp-order">#{{ index + 1 }}</span>
      </div>
      <div class="sp-main">
        <div class="sp-top">
          <span class="sp-name" :title="img.name">{{ img.name }}</span>
          <span class="sp-status" :class="statusClass(img)">{{ statusText(img) }}</span>
        </div>
        <div v-if="isLow(img)" class="sp-low-tip" role="status">
          {{ img.status === 'uploading' ? '识别尚未完成' : img.status === 'error' ? '识别失败，可重新识别或手动填写' : '识别文本为空或较短，已标为低置信，可手动更正' }}
        </div>
        <button type="button" class="sp-link" :aria-expanded="expandedIds.includes(img.id)" @click="toggle(img.id)">
          {{ expandedIds.includes(img.id) ? '收起识别文本与校对' : '展开 OCR 文本 / 手动校对' }}
        </button>
        <div v-if="expandedIds.includes(img.id)" class="sp-editor">
          <div class="sp-ocr-preview" :class="{ low: isLow(img) }">
            <div class="sp-label">原始识别结果{{ img.path ? ' · ' + img.path : '' }}</div>
            <div v-if="img.text" class="sp-ocr-lines">
              <div v-for="(line, li) in String(img.text).split('\n')" :key="li" :class="{ 'sp-line-low': isSuspiciousLine(line) }">{{ line }}</div>
            </div>
            <div v-else class="sp-ocr-empty">（未识别到文本{{ img.error ? '：' + img.error : '' }}）</div>
          </div>
          <label class="sp-field">更正后的文本（以此为准）
            <textarea v-model="img.correctedText" class="sp-textarea" rows="4" placeholder="可手动输入或更正识别结果；保存后随消息发送，作为诊断证据" />
          </label>
          <div class="sp-row">
            <button type="button" class="sp-btn primary" :disabled="img.status === 'uploading'" @click="saveCorrection(img)">保存更正文本</button>
            <button type="button" class="sp-btn" :disabled="img.status === 'uploading' || !img.file" @click="emit('reRecognize', img.id)">{{ img.status === 'uploading' ? '识别中…' : '重新识别' }}</button>
            <span v-if="img.proofreadSaved" class="sp-saved">已保存为发送时的校对文本</span>
          </div>
          <label class="sp-field">备注对应设备 / 现场信息
            <input v-model="img.note" class="sp-input" maxlength="120" placeholder="如：设备编号、拍摄位置、故障现象" />
          </label>
        </div>
        <div class="sp-actions">
          <button type="button" class="sp-link" :disabled="index === 0" @click="emit('move', img.id, -1)">前移</button>
          <button type="button" class="sp-link" :disabled="index === images.length - 1" @click="emit('move', img.id, 1)">后移</button>
          <button type="button" class="sp-link danger" :disabled="img.status === 'uploading'" @click="emit('remove', img.id)">删除此张</button>
        </div>
      </div>
    </article>
  </section>
</template>

<script setup lang="ts">
import { ref } from 'vue'
import { ElMessage } from 'element-plus'
import type { ImageAttachment } from '@/components/chat/types'

const props = defineProps<{ images: ImageAttachment[] }>()
const emit = defineEmits<{
  (e: 'remove', id: string): void
  (e: 'move', id: string, delta: -1 | 1): void
  (e: 'reRecognize', id: string): void
}>()

const expandedIds = ref<string[]>([])

/** 前端启发式低置信：仅依据识别完成状态与文本是否为空/过短，不编造 confidence 数值。 */
function imageLowConfidence(img: Pick<ImageAttachment, 'status' | 'text'>): boolean {
  return img.status !== 'done' || !String(img.text || '').trim() || String(img.text || '').trim().length < 8
}
function isLow(img: ImageAttachment): boolean { return !!img.lowConfidence || imageLowConfidence(img) }
function isSuspiciousLine(line: string): boolean {
  return !line.trim() || /\uFFFD|\[模糊\]|不确定|无法识别|低置信|待确认/.test(line)
}
function statusText(img: ImageAttachment): string {
  if (img.status === 'uploading') return '识别中 / 上传中'
  if (img.status === 'error') return '识别失败'
  return isLow(img) ? '已识别 · 低置信待校对' : '已识别'
}
function statusClass(img: ImageAttachment): string {
  return img.status === 'error' ? 'error' : img.status === 'uploading' ? 'uploading' : isLow(img) ? 'low' : 'done'
}
function toggle(id: string) {
  expandedIds.value = expandedIds.value.includes(id) ? expandedIds.value.filter(i => i !== id) : [...expandedIds.value, id]
}
function saveCorrection(img: ImageAttachment) {
  const val = String(img.correctedText ?? '').trim()
  if (!val) { ElMessage.warning('请先填写更正文本，再保存'); return }
  img.correctedText = val
  img.proofreadSaved = true
  ElMessage.success('已保存，发送时将以更正文本为准（不修改原始识别记录）')
}
// 避免未使用告警；props 在模板中直接使用
void props
</script>

<style scoped>
.sp-root { width: 100%; max-width: var(--chat-content-width); margin: 0 auto 6px; display: flex; flex-direction: column; gap: 6px; }
.sp-head { display: flex; align-items: baseline; gap: 8px; font-size: 12px; color: #4b5563; padding: 0 2px; }
.sp-head-hint { color: #9ca3af; font-size: 11px; }
.sp-card { display: flex; gap: 10px; border: 1px solid #e5e7eb; border-radius: 9px; padding: 8px; background: var(--el-bg-color, #fff); }
.sp-card.low { border-color: #fbbf24; background: #fffdf5; }
.sp-thumb-wrap { position: relative; flex-shrink: 0; }
.sp-thumb { width: 64px; height: 64px; object-fit: cover; border-radius: 6px; border: 1px solid #e5e7eb; background: #f3f4f6; }
.sp-order { position: absolute; left: 3px; top: 3px; background: rgba(17,24,39,.72); color: #fff; font-size: 10px; padding: 0 4px; border-radius: 4px; }
.sp-main { flex: 1; min-width: 0; display: flex; flex-direction: column; gap: 4px; font-size: 12px; }
.sp-top { display: flex; flex-wrap: wrap; gap: 6px; align-items: center; }
.sp-name { font-weight: 600; max-width: 70%; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.sp-status { font-size: 11px; padding: 0 6px; border-radius: 999px; background: #ecfdf5; color: #047857; }
.sp-status.low { background: #fffbeb; color: #b45309; }
.sp-status.error { background: #fef2f2; color: #b91c1c; }
.sp-status.uploading { background: #eff6ff; color: #1d4ed8; }
.sp-low-tip { font-size: 11px; color: #92400e; line-height: 1.5; }
.sp-link { align-self: flex-start; border: 0; background: transparent; padding: 2px 0; color: #2563eb; cursor: pointer; font-size: 12px; }
.sp-link:disabled { color: #9ca3af; cursor: not-allowed; }
.sp-link.danger { color: #b91c1c; }
.sp-editor { display: flex; flex-direction: column; gap: 6px; margin-top: 3px; }
.sp-ocr-preview { border: 1px dashed #d1d5db; border-radius: 6px; padding: 6px 8px; background: #f8fafc; }
.sp-ocr-preview.low { border-color: #f59e0b; background: #fffbeb; }
.sp-label { font-size: 11px; color: #6b7280; margin-bottom: 3px; }
.sp-ocr-lines { max-height: 120px; overflow: auto; white-space: pre-wrap; line-height: 1.6; font-size: 12px; }
.sp-line-low, .sp-ocr-empty { background: #fef3c7; color: #92400e; border-radius: 3px; display: inline; padding: 0 2px; }
.sp-field { display: flex; flex-direction: column; gap: 3px; color: #4b5563; font-size: 12px; }
.sp-textarea, .sp-input { border: 1px solid #d1d5db; border-radius: 6px; background: var(--el-bg-color, #fff); color: inherit; padding: 6px 8px; font: inherit; width: 100%; box-sizing: border-box; }
.sp-textarea { resize: vertical; line-height: 1.6; }
.sp-row, .sp-actions { display: flex; flex-wrap: wrap; gap: 8px; align-items: center; }
.sp-btn { border: 1px solid #d1d5db; border-radius: 6px; background: var(--el-bg-color, #fff); color: inherit; padding: 4px 9px; cursor: pointer; font-size: 12px; }
.sp-btn.primary { background: #2563eb; border-color: #2563eb; color: #fff; }
.sp-btn:disabled { opacity: .55; cursor: not-allowed; }
.sp-saved { color: #047857; font-size: 11px; }
</style>
