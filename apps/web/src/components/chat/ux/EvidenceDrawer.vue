<template>
  <el-drawer :model-value="modelValue" title="引用证据" size="520px" append-to-body
    @update:model-value="emit('update:modelValue', $event)" @open="load">
    <div class="ev-root">
      <div class="ev-tip">固定证据仅保存在本机，用于稍后复核或复制到工单；不会改变原始引用。</div>
      <div v-if="loading" class="ev-muted" role="status">正在加载引用证据…</div>
      <div v-else-if="error" class="ev-error" role="alert">{{ error }} <button type="button" class="ev-link" @click="load">重试</button></div>
      <div v-else-if="!items.length" class="ev-muted">这条回答没有可展示的引用证据。</div>
      <article v-for="item in items" :key="evidenceKey(item)" :data-evidence-key="evidenceKey(item)"
        class="ev-card" :class="{ pinned: isPinned(item), invalid: !isAvailable(item) }">
        <div class="ev-card-head">
          <span class="ev-kind">{{ kindLabel(item.kind) }}</span>
          <strong>{{ item.title || '未命名引用' }}</strong>
          <label class="ev-pin"><input type="checkbox" :checked="isPinned(item)" @change="togglePin(item)" /> 固定</label>
        </div>
        <template v-if="isAvailable(item)">
          <div v-if="item.section || item.num" class="ev-meta">章节：{{ item.section || item.num }}</div>
          <div v-if="item.ref_id || item.citation_id || item.evidence_id" class="ev-meta">引用 ID：{{ item.ref_id || item.citation_id || item.evidence_id }}</div>
          <div v-if="item.filename" class="ev-meta">文件：{{ item.filename }}</div>
          <div v-if="item.region" class="ev-meta">区域：{{ item.region }}</div>
          <div v-if="item.description" class="ev-meta">说明：{{ item.description }}</div>
          <div v-if="item.relation" class="ev-relation"><strong>与结论的关系：</strong>{{ item.relation }}</div>
          <p v-if="item.excerpt" class="ev-excerpt">{{ item.excerpt }}</p>
          <p v-if="item.section_content" class="ev-section-content">{{ item.section_content }}</p>
          <div v-if="safeImages(item).length" class="ev-images">
            <img v-for="im in safeImages(item)" :key="im.id" :src="safeImageUrl(im.url)" :alt="item.title || '来源截图'" loading="lazy" />
          </div>
          <p v-if="item.tips" class="ev-meta">提示：{{ item.tips }}</p>
          <div class="ev-actions">
            <button v-if="item.doc_id && item.kind === 'knowledge'" type="button" class="ev-btn" @click="emit('openKnowledge', { id: Number(item.doc_id), title: item.title || '知识库文档' })">在知识库查看原文</button>
          </div>
        </template>
        <template v-else>
          <div class="ev-invalid" role="status">引用已失效：该来源当前不可用，请重新检索</div>
          <p v-if="item.tips" class="ev-invalid-tip">{{ item.tips }}</p>
          <div class="ev-actions">
            <button type="button" class="ev-btn primary" @click="research(item)">重新检索</button>
            <button v-if="item.doc_id" type="button" class="ev-btn" @click="emit('openKnowledge', { id: Number(item.doc_id), title: item.title || '知识库文档' })">打开知识库</button>
          </div>
        </template>
      </article>
      <div v-if="items.length" class="ev-footer">
        <span>已固定 {{ pinnedCount }} 条证据</span>
        <button type="button" class="ev-btn primary" :disabled="!copyCount" @click="copyForTicket">复制证据到工单（Markdown）</button>
      </div>
    </div>
  </el-drawer>
</template>

<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { ElMessage } from 'element-plus'
import { workspaceApi, type EvidenceItem } from '@/api/workspace'

const props = defineProps<{ modelValue: boolean; sessionId?: number; messageId?: number | string | null }>()
const emit = defineEmits<{
  (e: 'update:modelValue', value: boolean): void
  (e: 'openKnowledge', source: { id?: number; title: string }): void
  (e: 'research', text: string): void
}>()
const STORAGE_KEY = 'chat_pinned_evidence_v1'
const loading = ref(false)
const error = ref('')
const items = ref<EvidenceItem[]>([])
const pinned = ref<string[]>([])
let seq = 0

function loadPinned() {
  try {
    const raw = JSON.parse(localStorage.getItem(STORAGE_KEY) || '[]')
    pinned.value = Array.isArray(raw) ? raw.map(String) : []
  } catch { pinned.value = [] }
}
function normalized(value: unknown): string {
  return String(value ?? '').replace(/[\u200b-\u200d\ufeff]/g, '').replace(/\s+/g, ' ').trim()
}
function hashText(text: string): string {
  // FNV-1a 32 位：仅用于稳定键，不作为安全哈希。
  let hash = 0x811c9dc5
  for (let p = 0; p < text.length; p += 1) {
    hash ^= text.charCodeAt(p)
    hash = Math.imul(hash, 0x01000193)
  }
  return (hash >>> 0).toString(36)
}
function evidenceIdentity(item: EvidenceItem): string {
  // 优先后端稳定引用标识；绝不使用列表下标。
  const ref = [item.ref_id, item.citation_id, item.evidence_id, item.image_id, item.doc_id]
    .find(v => v !== null && v !== undefined && String(v).trim() !== '')
  if (ref !== undefined) return `id:${normalized(ref)}`
  const images = Array.isArray(item.images)
    ? item.images.map(im => [normalized(im.id), normalized(im.image_id), normalized(im.filename), normalized(im.name)].join(',')).join(';')
    : ''
  const content = [
    normalized(item.kind), normalized(item.title), normalized(item.filename), normalized(item.section),
    normalized(item.num), normalized(item.excerpt), normalized(item.section_content), normalized(item.relation),
    normalized(item.region), normalized(item.description), normalized(images),
  ].join('|')
  return `hash:${hashText(content)}:${content.length}`
}
function evidenceKey(item: EvidenceItem): string {
  return `${props.sessionId || 0}:${props.messageId ?? ''}:${normalized(item.kind)}:${evidenceIdentity(item)}`
}
function isPinned(item: EvidenceItem) { return pinned.value.includes(evidenceKey(item)) }
function togglePin(item: EvidenceItem) {
  const key = evidenceKey(item)
  pinned.value = pinned.value.includes(key) ? pinned.value.filter(k => k !== key) : [...pinned.value, key]
  try { localStorage.setItem(STORAGE_KEY, JSON.stringify(pinned.value)) } catch { /* storage disabled */ }
}
const pinnedCount = computed(() => items.value.filter(it => isPinned(it) && isAvailable(it)).length)
const copyCount = computed(() => pinnedCount.value || items.value.filter(isAvailable).length)

function isAvailable(item: EvidenceItem): boolean {
  return item.available !== false && !!(String(item.title || '').trim() || String(item.excerpt || '').trim())
}
function kindLabel(kind: string) {
  return kind === 'knowledge' ? '知识库' : kind === 'image' ? '截图' : kind === 'log' ? '日志' : '引用'
}
function safeImageUrl(url: string): string {
  const s = String(url || '').trim()
  const localPath = s.startsWith('/') && !s.startsWith('//')
  const rasterData = /^data:image\/(png|jpe?g|gif|webp);base64,/i.test(s)
  const remote = /^https?:\/\//i.test(s)
  if (localPath || remote || rasterData || s.startsWith('blob:')) return s
  return ''
}
function safeImages(item: EvidenceItem): Array<{ id: number | string; url: string }> {
  return (Array.isArray(item.images) ? item.images : []).filter(im => !!safeImageUrl(im.url))
}
function describeError(e: any): string {
  const d = e?.response?.data?.detail
  return typeof d === 'string' ? d : (e?.message || '未知错误')
}
async function load() {
  if (!props.sessionId || props.messageId === null || props.messageId === undefined) {
    items.value = []
    error.value = '消息尚未保存，暂时无法加载引用证据'
    return
  }
  const token = ++seq
  loading.value = true
  error.value = ''
  loadPinned()
  try {
    const res = await workspaceApi.getEvidence(props.sessionId, props.messageId)
    if (token !== seq) return
    items.value = Array.isArray(res.data?.items) ? res.data.items : []
  } catch (e: any) {
    if (token !== seq) return
    error.value = '证据加载失败：' + describeError(e)
    items.value = []
  } finally {
    if (token === seq) loading.value = false
  }
}
function research(item: EvidenceItem) {
  emit('research', `请重新检索与「${item.title || '失效引用'}」相关的知识证据，并给出带引用的回答。`)
  emit('update:modelValue', false)
}
function copyForTicket() {
  const picked = items.value.filter(it => isAvailable(it) && (pinnedCount.value ? isPinned(it) : true))
  if (!picked.length) return
  const text = ticketMarkdown(picked)
  try {
    if (navigator.clipboard?.writeText) {
      void navigator.clipboard.writeText(text).then(() => ElMessage.success('证据 Markdown 已复制，可粘贴到工单')).catch(() => fallbackCopy(text))
    } else fallbackCopy(text)
  } catch { fallbackCopy(text) }
}
function inline(value: unknown): string {
  return normalized(value)
}
function hasValue(value: unknown): boolean {
  return inline(value) !== ''
}
function addShot(lines: string[], shot: Record<string, any>, number: string) {
  const id = shot.image_id ?? shot.id
  const filename = shot.filename || shot.name
  const region = shot.region
  const description = shot.description || shot.note
  const parts: string[] = []
  if (hasValue(filename)) parts.push(`文件名：${inline(filename)}`)
  if (hasValue(id)) parts.push(`图片 ID：${inline(id)}`)
  if (!hasValue(filename) && !hasValue(id)) parts.push('图片 ID/文件名未提供')
  if (hasValue(region)) parts.push(`区域：${inline(region)}`)
  if (hasValue(description)) parts.push(`说明：${inline(description)}`)
  lines.push(`- 截图 ${number}：${parts.join('；')}`)
}
function ticketMarkdown(picked: EvidenceItem[]): string {
  const lines = ['# 工单引用证据清单', '', '> 仅列出本条回答已提供的引用证据；未识别的截图文字不补写、不推测。', '']
  picked.forEach((it, index) => {
    const n = index + 1
    lines.push(`## [证据 ${n}] ${kindLabel(it.kind)} · ${inline(it.title) || '未命名引用'}`)
    lines.push('')
    lines.push(`- 证据编号：E${String(n).padStart(2, '0')}`)
    if (hasValue(it.ref_id)) lines.push(`- 引用 ID：${inline(it.ref_id)}`)
    if (hasValue(it.citation_id)) lines.push(`- 引用编号：${inline(it.citation_id)}`)
    if (hasValue(it.evidence_id)) lines.push(`- 证据 ID：${inline(it.evidence_id)}`)
    if (hasValue(it.doc_id)) lines.push(`- 文档 ID：${inline(it.doc_id)}`)
    if (hasValue(it.image_id)) lines.push(`- 图片 ID：${inline(it.image_id)}`)
    if (hasValue(it.filename)) lines.push(`- 文件名：${inline(it.filename)}`)
    if (hasValue(it.section || it.num)) lines.push(`- 章节：${inline(it.section || it.num)}`)
    if (hasValue(it.region)) lines.push(`- 区域：${inline(it.region)}`)
    if (hasValue(it.description)) lines.push(`- 说明：${inline(it.description)}`)
    if (hasValue(it.relation)) lines.push(`- 与结论关系：${inline(it.relation)}`)

    const shots: Array<Record<string, any>> = Array.isArray(it.images) ? [...it.images] : []
    if (it.kind === 'image' && !shots.length) {
      shots.push({
        image_id: it.image_id, filename: it.filename, region: it.region,
        description: it.description,
      })
    }
    if (shots.length) {
      lines.push('', '### 截图引用清单')
      shots.forEach((shot, shotIndex) => addShot(lines, shot, `${n}.${shotIndex + 1}`))
    }
    if (hasValue(it.excerpt)) {
      lines.push('', it.kind === 'image' ? '### 来源提供的识别文本' : '### 摘录')
      lines.push(...String(it.excerpt).replace(/\r\n/g, '\n').split('\n').map(line => `> ${line}`))
    }
    if (hasValue(it.section_content)) {
      lines.push('', '### 原文节选')
      lines.push(...String(it.section_content).replace(/\r\n/g, '\n').split('\n').map(line => `> ${line}`))
    }
    lines.push('')
  })
  return lines.join('\n').trim() + '\n'
}
function fallbackCopy(text: string) {
  const ta = document.createElement('textarea')
  ta.value = text
  ta.style.position = 'fixed'; ta.style.opacity = '0'
  document.body.appendChild(ta); ta.select()
  try { document.execCommand('copy'); ElMessage.success('证据 Markdown 已复制，可粘贴到工单') } catch { ElMessage.error('复制失败，请重试') }
  document.body.removeChild(ta)
}
watch(() => [props.sessionId, props.messageId], () => {
  if (props.modelValue) void load()
  else { items.value = []; error.value = '' }
})
</script>

<style scoped>
.ev-root { display: flex; flex-direction: column; gap: 10px; font-size: 13px; }
.ev-tip { font-size: 12px; color: #6b7280; }
.ev-card { border: 1px solid #e5e7eb; border-radius: 9px; padding: 10px; }
.ev-card.pinned { border-color: #2563eb; box-shadow: 0 0 0 1px #2563eb22; }
.ev-card.invalid { border-color: #f59e0b; background: #fffbeb; }
.ev-card-head { display: flex; gap: 7px; align-items: center; flex-wrap: wrap; }
.ev-card-head strong { flex: 1; min-width: 120px; }
.ev-kind { font-size: 11px; background: #eef2ff; color: #4338ca; border-radius: 4px; padding: 1px 5px; }
.ev-pin { font-size: 12px; color: #4b5563; display: inline-flex; align-items: center; gap: 3px; cursor: pointer; }
.ev-meta { font-size: 12px; color: #6b7280; margin-top: 4px; }
.ev-relation { font-size: 12px; margin-top: 6px; color: #374151; }
.ev-excerpt { margin: 7px 0 0; line-height: 1.7; white-space: pre-wrap; word-break: break-word; }
.ev-section-content { margin: 7px 0 0; padding: 8px; border-radius: 6px; background: #f8fafc; white-space: pre-wrap; word-break: break-word; line-height: 1.6; font-size: 12px; max-height: 220px; overflow: auto; }
.ev-images { display: flex; flex-wrap: wrap; gap: 6px; margin-top: 8px; }
.ev-images img { max-width: 180px; max-height: 120px; border-radius: 5px; object-fit: contain; border: 1px solid #e5e7eb; }
.ev-actions { display: flex; flex-wrap: wrap; gap: 6px; margin-top: 8px; }
.ev-btn { border: 1px solid #d1d5db; background: var(--el-bg-color, #fff); color: inherit; border-radius: 6px; padding: 4px 9px; cursor: pointer; font-size: 12px; }
.ev-btn.primary { background: #2563eb; border-color: #2563eb; color: #fff; }
.ev-btn:disabled { opacity: .55; cursor: not-allowed; }
.ev-link { border: 0; background: transparent; color: #2563eb; cursor: pointer; }
.ev-invalid { color: #92400e; margin-top: 8px; font-weight: 600; }
.ev-invalid-tip { color: #92400e; margin: 4px 0 0; font-size: 12px; line-height: 1.5; }
.ev-footer { display: flex; flex-wrap: wrap; gap: 8px; justify-content: space-between; align-items: center; border-top: 1px solid #e5e7eb; padding-top: 10px; color: #6b7280; font-size: 12px; }
.ev-muted, .ev-error { color: #6b7280; padding: 12px 0; }
.ev-error { color: #b91c1c; }
</style>
