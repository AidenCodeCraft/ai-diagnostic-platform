<template>
  <el-dialog :model-value="modelValue" title="导出交付" width="min(700px, 96vw)" top="5vh" append-to-body
    @update:model-value="emit('update:modelValue', $event)" @open="prepare">
    <div class="ex-root">
      <div class="ex-section">
        <div class="ex-title">导出范围</div>
        <div class="ex-radios">
          <label><input v-model="options.scope" type="radio" value="session" /> 整段会话</label>
          <label><input v-model="options.scope" type="radio" value="last" /> 最近一条回答</label>
          <label><input v-model="options.scope" type="radio" value="selected" /> 勾选消息</label>
        </div>
        <div v-if="options.scope === 'selected'" class="ex-picker">
          <div class="ex-picker-actions">
            <span>已选 {{ selectedAnswerCount }} 条回答 / {{ options.selectedIds.length }} 条消息</span>
            <button type="button" class="ex-link" @click="selectAnswers">全选回答</button>
            <button type="button" class="ex-link" @click="options.selectedIds = []">清空</button>
          </div>
          <div v-for="m in messages" :key="messageExportId(m)" class="ex-pick-row">
            <label><input type="checkbox" :value="messageExportId(m)" v-model="options.selectedIds" />
              <span class="ex-role">{{ m.role === 'assistant' ? '回答' : '提问' }}</span>
              {{ String(m.content || '').slice(0, 48) }}{{ String(m.content || '').length > 48 ? '…' : '' }}
            </label>
          </div>
          <div class="ex-hint">无法定位的提问或空回答不会生成正文；回答默认只包含当前激活版本且不含内部推理。</div>
        </div>
      </div>

      <div class="ex-section">
        <div class="ex-title">交付选项</div>
        <div class="ex-options">
          <label>文件格式
            <select v-model="options.format" class="ex-select" aria-label="导出格式">
              <option value="markdown">Markdown (.md)</option>
              <option value="pdf">PDF (.pdf，浏览器内生成)</option>
            </select>
          </label>
          <label>附件处理
            <select v-model="options.attachmentMode" class="ex-select" aria-label="附件处理">
              <option value="summary">仅引用摘要</option>
              <option value="full">附带附件清单（名称/类型/大小）</option>
            </select>
          </label>
          <label>交付模式
            <select v-model="options.deliveryMode" class="ex-select" aria-label="交付模式" data-testid="export-delivery-mode">
              <option value="reference">仅引用摘要（默认，不附证据附录）</option>
              <option value="package">交付包（附可核对证据与日志清单）</option>
            </select>
          </label>
        </div>
        <div class="ex-checks">
          <label><input v-model="options.hideInternal" type="checkbox" /> 隐藏内部路径和工具日志</label>
          <label><input v-model="options.includeDeviceFault" type="checkbox" data-testid="export-include-header" /> 添加诊断抬头（设备型号 / 故障码 / 场景或标题）</label>
        </div>
        <div class="ex-hint">默认不包含 thinking 内部推理；时间、模型与必要引用会保留。</div>
        <div v-if="headerExplicit" class="ex-hint" data-testid="export-header-hint">诊断抬头来自本机当前会话填写的诊断抬头；未填写的字段不会推断或补写，也不会上传云端。</div>
      </div>

      <div v-if="preview" class="ex-preview" data-testid="export-preview">
        <div class="ex-title">导出预览</div>
        <div class="ex-preview-row" data-testid="export-preview-header">
          <span>诊断抬头</span>
          <strong v-if="!hasHeaderValues">未填写（不生成抬头条目）</strong>
          <strong v-else-if="!options.includeDeviceFault">未包含（未勾选“添加诊断抬头”）</strong>
          <strong v-else>{{ headerSummary }}</strong>
        </div>
        <template v-if="preview.characters > 0">
          <div class="ex-preview-row"><span>文件名</span><strong>{{ preview.filename }}</strong></div>
          <div class="ex-preview-grid">
            <div><span>包含回答</span><strong>{{ preview.includedCount }} 条</strong></div>
            <div><span>篇幅</span><strong>{{ preview.characters }} 字 · {{ preview.lines }} 行</strong></div>
            <div><span>预计页数</span><strong>约 {{ preview.estimatedPages }} 页</strong></div>
            <div><span>格式</span><strong>{{ options.format === 'pdf' ? 'PDF' : 'Markdown' }}</strong></div>
          </div>
          <div v-if="options.format === 'pdf'" class="ex-hint">PDF 将按上述篇幅在浏览器内排版生成（每页约 700 字，实际以文件为准）。</div>
          <div class="ex-excerpts">
            <div class="ex-excerpt">
              <div class="ex-subtitle">开头片段</div>
              <pre data-testid="export-preview-start">{{ preview.excerptStart }}</pre>
            </div>
            <div class="ex-excerpt">
              <div class="ex-subtitle">结尾片段</div>
              <pre data-testid="export-preview-end">{{ preview.excerptEnd }}</pre>
            </div>
          </div>
          <div class="ex-checklist">
            <div>
              <div class="ex-subtitle">包含</div>
              <ul data-testid="export-preview-included">
                <li v-for="item in preview.included" :key="'in-' + item">{{ item }}</li>
              </ul>
            </div>
            <div>
              <div class="ex-subtitle">不包含</div>
              <ul data-testid="export-preview-excluded">
                <li v-for="item in preview.notIncluded" :key="'out-' + item">{{ item }}</li>
              </ul>
            </div>
          </div>
        </template>
        <div v-else class="ex-empty">当前范围没有可导出的消息，请选择其他范围或勾选消息。</div>
      </div>
      <div v-if="error" class="ex-error" role="alert">{{ error }}</div>
    </div>
    <template #footer>
      <button type="button" class="ex-btn" :disabled="exporting" @click="emit('update:modelValue', false)">取消</button>
      <button v-if="options.format === 'markdown'" type="button" class="ex-btn" data-testid="export-copy-markdown"
        :disabled="exporting || !preview || !preview.characters" @click="copyMarkdown">复制 Markdown</button>
      <button type="button" class="ex-btn primary" :disabled="exporting || !preview || !preview.characters" @click="generate">
        {{ exporting ? '生成中…' : options.format === 'pdf' ? '生成并下载 PDF' : '生成并下载 Markdown' }}
      </button>
    </template>
  </el-dialog>
</template>

<script setup lang="ts">
import { computed, reactive, ref, watch } from 'vue'
import { ElMessage } from 'element-plus'
import {
  buildTargetMarkdown, defaultExportOptions, exportableMessages, messageExportId, previewExport,
  type ExportOptions, type ExportScope,
} from '@/utils/targetExport'
import {
  diagnosisHeaderFields, isEmptyDiagnosisHeader, normalizeDiagnosisHeader, type DiagnosisHeader,
} from '@/utils/diagnosisHeader'
import { downloadMarkdownFile } from '@/utils/feedbackReceipt'
import { downloadPdfFromText } from '@/utils/pdfExport'

const props = defineProps<{
  modelValue: boolean
  messages: any[]
  sessionId?: number | string
  title?: string | null
  model?: string | null
  deviceModel?: string | null
  faultTitle?: string | null
  faultCode?: string | null
  /**
   * 当前会话的轻量“诊断抬头”（ChatLayout 传入）。传入即进入会话抬头模式：
   * 导出只带入用户真实填写的字段，未填写的字段不推断、不补写。
   */
  sessionHeader?: Partial<DiagnosisHeader> | null
  initialScope?: ExportScope
  initialSelectedIds?: string[]
}>()
const emit = defineEmits<{ (e: 'update:modelValue', value: boolean): void }>()

const options = reactive<ExportOptions>(defaultExportOptions())
const exporting = ref(false)
const error = ref('')
const messages = computed<any[]>(() => {
  const seen = new Set<string>()
  return exportableMessages([...props.messages].sort((a, b) => (a.createdAt || 0) - (b.createdAt || 0))).filter(m => {
    const id = messageExportId(m)
    if (!id || seen.has(id)) return false
    seen.add(id)
    return true
  })
})
const selectedAnswerCount = computed(() => messages.value.filter(m => m.role === 'assistant' && options.selectedIds.includes(messageExportId(m))).length)
/** ChatLayout 显式传入了当前会话抬头（即使为空对象）→ 只使用真实填写值，不走启发式推断。 */
const headerExplicit = computed(() => props.sessionHeader !== undefined && props.sessionHeader !== null)
const effectiveHeader = computed<DiagnosisHeader>(() => headerExplicit.value
  ? normalizeDiagnosisHeader(props.sessionHeader)
  : normalizeDiagnosisHeader({ deviceModel: props.deviceModel ?? '', faultTitle: props.faultTitle ?? '', faultCode: props.faultCode ?? '' }))
const hasHeaderValues = computed(() => !isEmptyDiagnosisHeader(effectiveHeader.value))
const headerSummary = computed(() => diagnosisHeaderFields(effectiveHeader.value).map(f => `${f.label}：${f.value}`).join('；'))

// 会话已填写抬头时默认带入导出（打开弹窗或挂载时均已生效，不依赖 open 事件）；用户可手动取消勾选。
watch(hasHeaderValues, (filled) => {
  if (filled) options.includeDeviceFault = true
}, { immediate: true })

function prepare() {
  Object.assign(options, defaultExportOptions(props.initialScope || 'session', 'markdown'))
  if (hasHeaderValues.value) options.includeDeviceFault = true
  if (props.initialSelectedIds?.length) {
    options.scope = 'selected'
    options.selectedIds = [...props.initialSelectedIds]
  }
  error.value = ''
  exporting.value = false
}
function selectAnswers() {
  options.selectedIds = messages.value.filter(m => m.role === 'assistant' && String(m.content || '').trim()).map(messageExportId)
}
const preview = computed(() => previewExport(props.messages, { ...options, selectedIds: [...options.selectedIds] }, {
  sessionId: props.sessionId, title: props.title, model: props.model,
  deviceModel: effectiveHeader.value.deviceModel || undefined,
  faultTitle: effectiveHeader.value.faultTitle || undefined,
  faultCode: effectiveHeader.value.faultCode || undefined,
  headerExplicit: headerExplicit.value,
}))
function buildCurrentMarkdown(): string {
  const meta = {
    sessionId: props.sessionId, title: props.title, model: props.model,
    deviceModel: effectiveHeader.value.deviceModel || undefined,
    faultTitle: effectiveHeader.value.faultTitle || undefined,
    faultCode: effectiveHeader.value.faultCode || undefined,
    headerExplicit: headerExplicit.value,
    generatedAt: new Date(),
  }
  return buildTargetMarkdown(props.messages, { ...options, selectedIds: [...options.selectedIds] }, meta)
}
async function copyMarkdown() {
  if (!preview.value?.characters) return
  error.value = ''
  try {
    const markdown = buildCurrentMarkdown()
    if (!markdown) throw new Error('没有可导出的内容')
    if (!navigator.clipboard?.writeText) throw new Error('当前浏览器不支持剪贴板')
    await navigator.clipboard.writeText(markdown)
    ElMessage.success('Markdown 已复制')
  } catch (e: any) {
    error.value = '复制失败：' + (e?.message || '未知错误')
  }
}
async function generate() {
  if (exporting.value || !preview.value?.characters) return
  exporting.value = true
  error.value = ''
  try {
    const markdown = buildCurrentMarkdown()
    if (!markdown) throw new Error('没有可导出的内容')
    if (options.format === 'pdf') {
      await downloadPdfFromText(markdown, preview.value.filename)
      ElMessage.success('PDF 已生成并开始下载')
    } else {
      downloadMarkdownFile(markdown, preview.value.filename)
      ElMessage.success('Markdown 已生成并开始下载')
    }
    emit('update:modelValue', false)
  } catch (e: any) {
    error.value = '导出失败：' + (e?.message || '未知错误')
  } finally {
    exporting.value = false
  }
}
</script>

<style scoped>
.ex-root { display: flex; flex-direction: column; gap: 14px; font-size: 13px; }
.ex-section { border: 1px solid #e5e7eb; border-radius: 9px; padding: 10px 12px; }
.ex-title { font-weight: 600; margin-bottom: 7px; font-size: 13px; }
.ex-radios, .ex-checks { display: flex; flex-wrap: wrap; gap: 8px 18px; }
.ex-radios label, .ex-checks label { display: inline-flex; align-items: center; gap: 4px; cursor: pointer; }
.ex-picker { margin-top: 9px; border-top: 1px dashed #e5e7eb; padding-top: 8px; max-height: 190px; overflow: auto; }
.ex-picker-actions { display: flex; gap: 10px; align-items: center; color: #6b7280; font-size: 12px; margin-bottom: 5px; }
.ex-pick-row { padding: 3px 0; font-size: 12px; }
.ex-pick-row label { display: flex; gap: 5px; align-items: baseline; cursor: pointer; }
.ex-role { flex-shrink: 0; font-size: 11px; border-radius: 4px; background: #eef2ff; color: #4338ca; padding: 0 4px; }
.ex-options { display: flex; flex-wrap: wrap; gap: 10px 18px; margin-bottom: 9px; }
.ex-options label { display: flex; align-items: center; gap: 6px; }
.ex-select { border: 1px solid #d1d5db; border-radius: 6px; background: var(--el-bg-color, #fff); color: inherit; padding: 4px 6px; font: inherit; font-size: 12px; }
.ex-hint { font-size: 12px; color: #6b7280; margin-top: 5px; line-height: 1.6; }
.ex-preview { border: 1px solid #bfdbfe; border-radius: 9px; padding: 10px 12px; background: #eff6ff; }
.ex-preview-row { display: flex; gap: 8px; margin-bottom: 7px; word-break: break-all; }
.ex-preview-row span, .ex-preview-grid span { color: #6b7280; font-size: 12px; flex-shrink: 0; }
.ex-preview-grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 6px 16px; }
.ex-preview-grid div { display: flex; flex-direction: column; gap: 2px; }
.ex-excerpts { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 8px; margin-top: 10px; }
.ex-excerpt { min-width: 0; }
.ex-subtitle { font-size: 12px; font-weight: 600; color: #1e3a8a; margin-bottom: 3px; }
.ex-excerpt pre { margin: 0; padding: 7px 8px; max-height: 136px; overflow: auto; white-space: pre-wrap; overflow-wrap: anywhere; font: 12px/1.55 ui-monospace, SFMono-Regular, Consolas, monospace; color: #1f2937; background: var(--el-bg-color, #fff); border: 1px solid #bfdbfe; border-radius: 6px; }
.ex-checklist { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 8px 16px; margin-top: 10px; }
.ex-checklist ul { margin: 0; padding-left: 17px; color: #374151; line-height: 1.6; }
.ex-checklist li { overflow-wrap: anywhere; }
.ex-empty { color: #92400e; }
.ex-error { color: #b91c1c; }
.ex-link { border: 0; background: transparent; color: #2563eb; cursor: pointer; font-size: 12px; padding: 0 2px; }
.ex-btn { border: 1px solid #d1d5db; background: var(--el-bg-color, #fff); color: inherit; border-radius: 6px; padding: 6px 13px; cursor: pointer; }
.ex-btn.primary { background: #2563eb; color: #fff; border-color: #2563eb; margin-left: 8px; }
.ex-btn:disabled { opacity: .55; cursor: not-allowed; }
@media (max-width: 560px) { .ex-preview-grid, .ex-excerpts, .ex-checklist { grid-template-columns: 1fr; } }
</style>
