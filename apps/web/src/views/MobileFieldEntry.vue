<template>
  <div class="field-page">
    <header class="field-topbar">
      <div class="field-topbar-inner">
        <div class="brand">
          <span class="brand-mark" aria-hidden="true">+</span>
          <div class="brand-copy">
            <h1>现场诊断</h1>
            <p>移动现场入口 · 拍下来就能问</p>
          </div>
        </div>
        <div class="topbar-actions">
          <span v-if="pwaState.installed" class="installed-tag">已安装</span>
          <button v-else type="button" class="ghost-btn" @click="handleInstall">安装到桌面</button>
          <router-link class="ghost-link" to="/chat" @click="allowFullSite">完整版</router-link>
        </div>
      </div>
    </header>

    <div class="status-bar" :class="mobileQueueState.online ? 'status-bar--online' : 'status-bar--offline'" data-testid="network-status" :data-status="mobileQueueState.online ? 'online' : 'offline'" role="status" aria-live="polite">
      <span class="status-dot" aria-hidden="true"></span>
      <span class="status-text">
        {{ mobileQueueState.online ? '在线 · 排队文件自动上传，断网也会保存进度' : '离线，已保存进度，联网后自动继续' }}
      </span>
      <span class="status-count">{{ pendingCount }} 项待处理</span>
    </div>

    <div class="field-shell">
      <div v-if="needsLogin" class="banner banner--login" role="alert">
        <span>{{ loggedIn ? '登录已失效，已保存的队列会在重新登录后自动继续。' : '登录后才能上传与识别，离线拍摄/选择的文件会先安全保存在本机。' }}</span>
        <router-link class="banner-link" :to="loginTarget">先登录</router-link>
      </div>

      <div v-if="storageWarning" class="banner banner--warn" role="alert" data-testid="storage-warning">
        {{ storageWarningText }}
      </div>

      <div v-if="pageError" class="notice notice--error" role="alert">
        <span>{{ pageError }}</span>
        <button type="button" class="notice-close" aria-label="关闭错误提示" @click="pageError = ''">×</button>
      </div>
      <div v-if="pageMessage" class="notice notice--ok" role="status" aria-live="polite">
        <span>{{ pageMessage }}</span>
        <button type="button" class="notice-close" aria-label="关闭提示" @click="pageMessage = ''">×</button>
      </div>

      <main>
        <section class="card capture-card" aria-labelledby="capture-title">
          <div class="section-kicker">现场快采</div>
          <h2 id="capture-title">设备故障？拍下来就能问</h2>
          <p class="section-desc">拍摄设备屏幕、选择日志或粘贴截图。图片在手机本地压缩，可圈出错误区域；断网时自动排队，联网后继续上传。</p>

          <button type="button" class="capture-primary" :disabled="processing" @click="triggerCamera">
            <span class="capture-icon" aria-hidden="true">▣</span>
            <span class="capture-copy">
              <strong>拍设备屏幕</strong>
              <small>{{ processing ? '正在本地压缩，请稍候…' : '相机拍摄 · 支持一次多张' }}</small>
            </span>
            <span class="capture-arrow" aria-hidden="true">›</span>
          </button>
          <input
            ref="cameraInput"
            class="file-input"
            type="file"
            accept="image/*"
            capture="environment"
            multiple
            aria-label="拍设备屏幕"
            @change="onPickImages"
          />

          <div class="quick-grid">
            <button type="button" class="quick-btn" :disabled="processing" @click="triggerGallery">
              <span aria-hidden="true">▤</span>选择截图
            </button>
            <button type="button" class="quick-btn" :disabled="enqueueingLogs" @click="triggerLogs">
              <span aria-hidden="true">▥</span>{{ enqueueingLogs ? '保存中…' : '选择日志' }}
            </button>
            <button type="button" class="quick-btn" @click="pasteFromClipboard">
              <span aria-hidden="true">⧉</span>粘贴截图
            </button>
          </div>
          <input
            ref="galleryInput"
            class="file-input"
            type="file"
            accept="image/*"
            multiple
            aria-label="从相册选择截图"
            @change="onPickImages"
          />
          <input
            ref="logInput"
            class="file-input"
            type="file"
            accept=".log,.txt,.gz,.zip,.bin,.trace,.dmp,.out,.json,text/plain,application/gzip,application/zip,application/octet-stream"
            multiple
            aria-label="选择日志文件"
            @change="onPickLogs"
          />

          <div class="paste-zone" :class="{ 'paste-zone--active': pasteHintVisible }" tabindex="0" role="region" aria-label="粘贴截图区域">
            <span class="paste-zone-icon" aria-hidden="true">⧉</span>
            <span>截图后点这里按 <kbd>Ctrl</kbd>+<kbd>V</kbd> 粘贴；手机可长按粘贴。支持一次粘贴多张。</span>
          </div>
        </section>

        <section v-if="editor" class="card editor-card" aria-labelledby="editor-title">
          <div class="section-head">
            <div>
              <h2 id="editor-title">圈选错误区域</h2>
              <p class="section-desc">在图片上拖动框选（手指或鼠标均可）。不框选也可以直接上传压缩图。</p>
            </div>
            <span v-if="pendingImages.length" class="pill">还有 {{ pendingImages.length }} 张待处理</span>
          </div>

          <div class="editor-meta">
            <span class="file-chip">{{ editor.name }}</span>
            <span>压缩后 {{ editor.width }}×{{ editor.height }} · {{ formatBytes(editor.blob.size) }}（原图 {{ formatBytes(editor.originalSize) }}）</span>
          </div>

          <div class="canvas-wrap">
            <canvas
              ref="editorCanvas"
              class="editor-canvas"
              :class="{ 'editor-canvas--ready': editor.ready }"
              @pointerdown="onCanvasPointerDown"
              @pointermove="onCanvasPointerMove"
              @pointerup="onCanvasPointerUp"
              @pointercancel="onCanvasPointerCancel"
            ></canvas>
          </div>

          <div class="editor-modes" role="group" aria-label="标注方式">
            <button type="button" class="mode-btn" :class="{ 'mode-btn--active': editor.mode === 'highlight' }" :aria-pressed="editor.mode === 'highlight'" @click="setEditorMode('highlight')">高亮标注</button>
            <button type="button" class="mode-btn" :class="{ 'mode-btn--active': editor.mode === 'crop' }" :aria-pressed="editor.mode === 'crop'" @click="setEditorMode('crop')">裁切错误区域</button>
            <button type="button" class="text-btn" @click="clearRects">清空框选</button>
          </div>

          <p v-if="editorError" class="inline-error" role="alert">{{ editorError }}</p>

          <div class="editor-actions">
            <button type="button" class="secondary-btn" :disabled="editor.saving" @click="saveAnnotation">{{ editor.saving ? '正在生成…' : '保存标注' }}</button>
            <button type="button" class="primary-btn" :disabled="editor.saving" @click="uploadEditorImage">{{ editor.annotated ? '上传标注图' : '上传这张' }}</button>
          </div>
          <div class="editor-links">
            <button type="button" class="text-btn" :disabled="editor.saving" @click="discardEditor">移除这张</button>
            <span v-if="editor.annotated" class="ok-hint">已生成标注预览（{{ editor.annotated.width }}×{{ editor.annotated.height }}）</span>
          </div>

          <div v-if="editor.annotatedUrl" class="annotated-preview">
            <div class="annotated-label">标注预览 · 将上传这张压缩后的图片</div>
            <img :src="editor.annotatedUrl" alt="圈选后的标注预览" />
          </div>
        </section>

        <section v-if="sortedItems.length" class="card queue-card" aria-labelledby="queue-title">
          <div class="section-head">
            <div>
              <h2 id="queue-title">发送队列 <span class="pill">{{ pendingCount }} 项待处理</span></h2>
              <p class="section-desc">{{ queueSummary }}</p>
            </div>
            <button type="button" class="text-btn" @click="exportQueue">导出记录</button>
          </div>

          <ul class="queue-list" aria-live="polite">
            <li v-for="item in sortedItems" :key="item.id" class="queue-item" :data-status="item.status" :data-kind="item.kind">
              <div class="queue-thumb">
                <img v-if="item.kind === 'image' && previews[item.id]" :src="previews[item.id]" alt="待上传截图预览" />
                <span v-else class="queue-thumb-label">{{ item.kind === 'image' ? '图' : 'LOG' }}</span>
              </div>
              <div class="queue-body">
                <div class="queue-line">
                  <span class="queue-name">{{ item.name }}</span>
                  <span class="queue-status" :class="'queue-status--' + item.status">{{ statusLabel(item) }}</span>
                </div>
                <div class="queue-meta">
                  <span>{{ item.kind === 'image' ? '截图' : '日志' }}</span>
                  <span>{{ formatBytes(item.size) }}</span>
                  <span>{{ formatClock(item.updatedAt) }}</span>
                  <span v-if="item.status === 'recognized' && item.remoteId != null" class="mono">#{{ item.remoteId }}</span>
                </div>

                <div v-if="item.kind === 'log' && item.status === 'uploading'" class="progress" role="progressbar" :aria-valuenow="item.progress ?? 0" aria-valuemin="0" aria-valuemax="100" aria-label="日志上传进度">
                  <div class="progress-fill" :style="{ width: (item.progress ?? 0) + '%' }"></div>
                </div>
                <div v-if="item.kind === 'image' && item.status === 'uploading'" class="indeterminate" aria-label="正在上传并识别"></div>

                <p v-if="item.error && item.status !== 'recognized'" class="queue-error" role="status">{{ item.error }}</p>

                <div v-if="item.status === 'recognized'" class="recognized-block">
                  <template v-if="item.kind === 'image'">
                    <template v-if="proofreadEditor && proofreadEditor.id === item.id">
                      <label class="proofread-label" :for="`proofread-input-${item.id}`">对照截图校对识别文本</label>
                      <textarea
                        :id="`proofread-input-${item.id}`"
                        v-model="proofreadEditor.text"
                        class="proofread-input"
                        data-testid="proofread-input"
                        rows="4"
                        placeholder="请对照截图修改识别文本；保存后，提问与交接将使用校对后的文本，原始 OCR 仍保留可追溯"
                      ></textarea>
                      <p v-if="proofreadEditor.error" class="queue-error" role="alert" data-testid="proofread-error">{{ proofreadEditor.error }}</p>
                      <div class="recognized-actions">
                        <button type="button" class="small-btn small-btn--primary" data-testid="proofread-save" :disabled="proofreadEditor.saving" @click="saveProofread">{{ proofreadEditor.saving ? '保存中…' : '保存校对' }}</button>
                        <button type="button" class="small-btn" data-testid="proofread-cancel" :disabled="proofreadEditor.saving" @click="cancelProofread">取消</button>
                      </div>
                    </template>
                    <template v-else>
                      <div v-if="isProofread(item)" class="proofread-badge" data-testid="proofread-badge">已人工校对</div>
                      <pre v-if="finalText(item)" class="ocr-text" aria-label="识别文本">{{ finalText(item) }}</pre>
                      <p v-else class="queue-note">识别完成，但没有提取到文字，可携带截图编号去提问。</p>
                      <details v-if="isProofread(item)" class="original-ocr" data-testid="original-ocr">
                        <summary>查看原始 OCR（校对前文本，仅供追溯）</summary>
                        <pre class="ocr-text ocr-text--original" aria-label="原始 OCR 文本">{{ item.text || '（原始 OCR 为空）' }}</pre>
                      </details>
                      <div class="recognized-actions">
                        <button v-if="finalText(item)" type="button" class="small-btn" @click="copyResult(item)">复制识别结果</button>
                        <button type="button" class="small-btn" data-testid="proofread-start" @click="startProofread(item)">{{ isProofread(item) ? '修改校对' : '校对文本' }}</button>
                        <button type="button" class="small-btn small-btn--primary" @click="goAsk(item)">带着结果去提问</button>
                      </div>
                    </template>
                  </template>
                  <template v-else>
                    <p class="queue-note">日志已上传成功（log #{{ item.logId ?? item.remoteId }}），可携带日志去提问。</p>
                    <div class="recognized-actions">
                      <button type="button" class="small-btn small-btn--primary" @click="goAsk(item)">带着结果去提问</button>
                    </div>
                  </template>
                </div>

                <div class="queue-actions">
                  <button v-if="item.status === 'failed' || (item.status === 'queued' && item.attempts > 0)" type="button" class="small-btn" @click="retryItem(item.id)">立即重试</button>
                  <button type="button" class="small-btn small-btn--danger" @click="removeItem(item.id)">删除</button>
                </div>
              </div>
            </li>
          </ul>

          <div class="queue-footer">
            <button v-if="failedCount > 0" type="button" class="text-btn" @click="retryAllFailed">重试失败项（{{ failedCount }}）</button>
            <button v-if="recognizedCount > 1" type="button" class="text-btn" @click="goAsk()">合并全部已完成去提问（{{ recognizedCount }}）</button>
            <span class="queue-footer-spacer"></span>
            <button v-if="recognizedCount > 0" type="button" class="text-btn" @click="clearFinished">清空已完成</button>
            <button type="button" class="text-btn text-btn--danger" @click="clearAll">{{ confirmingClear ? '再次点击确认清空' : '清空队列' }}</button>
          </div>
        </section>

        <section v-else class="card empty-card">
          <div class="empty-icon" aria-hidden="true">⌁</div>
          <h3>队列还是空的</h3>
          <p>拍下的截图或选中的日志会出现在这里：上传中、已识别、失败重试一目了然；刷新或断网都不会丢失已保存的进度。</p>
          <p class="empty-tip">可安装到桌面：在浏览器菜单选择「添加到主屏幕 / 安装应用」。离线时也能打开应用外壳，联网后自动继续上传。</p>
        </section>

        <section v-if="recognizedCount > 0 || handoffState.handoff" class="card handoff-card" aria-labelledby="handoff-title" data-testid="mobile-handoff-card">
          <div class="section-head">
            <div>
              <h2 id="handoff-title">跨设备交接 <span class="pill">一次性</span></h2>
              <p class="section-desc">生成一次性交接码，在电脑端登录同一账号后输入领取。只引用已上传的材料与校对后的文本，不复制原始文件。</p>
            </div>
          </div>

          <template v-if="handoffState.handoff && !handoffRevoked && !handoffExpired">
            <p class="handoff-label">一次性交接码</p>
            <div class="handoff-code" data-testid="handoff-code">{{ handoffState.code || '—' }}</div>
            <p class="handoff-meta" data-testid="handoff-validity">
              有效期至 {{ formatHandoffClock(handoffState.handoff.expires_at) }}，剩余 <strong>{{ formatHandoffRemaining(handoffRemainingSeconds) }}</strong>；只能领取一次。
            </p>
            <p class="handoff-meta">电脑端打开 <span class="handoff-link">{{ handoffLink }}</span>，或在对话页「跨设备交接」中输入上面的交接码。也可在电脑端待接收列表中直接选择本次交接后输入交接码领取。</p>
            <div class="recognized-actions">
              <button type="button" class="small-btn small-btn--primary" data-testid="handoff-copy-code" @click="copyHandoffCode">复制交接码</button>
              <button type="button" class="small-btn" data-testid="handoff-copy-link" @click="copyHandoffLink">复制领取链接</button>
              <button type="button" class="small-btn" data-testid="handoff-regenerate" :disabled="handoffState.creating" @click="createHandoff">{{ handoffState.creating ? '正在生成…' : '重新生成' }}</button>
              <button type="button" class="small-btn small-btn--danger" data-testid="handoff-revoke" :disabled="handoffState.revoking" @click="revokeHandoff">{{ handoffState.revoking ? '正在撤销…' : '撤销交接码' }}</button>
            </div>
          </template>
          <template v-else>
            <p v-if="handoffRevoked" class="handoff-meta" data-testid="handoff-revoked-note">交接码已撤销，电脑端无法再领取。如需继续，请重新生成。</p>
            <p v-else-if="handoffExpired" class="handoff-meta" data-testid="handoff-expired-note">交接码已过期，电脑端无法再领取。请重新生成。</p>
            <p v-else class="handoff-meta">将携带：{{ handoffCandidateSummary }}。</p>
            <div class="recognized-actions">
              <button type="button" class="small-btn small-btn--primary" data-testid="handoff-create" :disabled="handoffState.creating" @click="createHandoff">{{ handoffState.creating ? '正在生成…' : (handoffState.handoff ? '重新生成交接码' : '生成跨设备交接码') }}</button>
            </div>
          </template>
          <p v-if="handoffState.error" class="queue-error" role="alert" data-testid="handoff-error">{{ handoffState.error }}</p>
          <p v-if="handoffState.notice" class="queue-note" role="status" data-testid="handoff-notice">{{ handoffState.notice }}</p>
        </section>
      </main>

      <footer class="field-footer">
        <p>上传需要登录状态；截图与日志仅发送到当前平台。离线时文件保存在本机浏览器中，不会上传到其他地方。</p>
        <p>本页面为移动浏览器 PWA，不需要安装原生 App。</p>
      </footer>
    </div>

    <nav class="field-tabbar" aria-label="现场入口底部导航">
      <div class="field-tabbar-inner">
        <router-link class="tab tab--active" to="/mobile-field" aria-current="page">
          <span class="tab-icon" aria-hidden="true">▣</span>
          <span>现场采集</span>
        </router-link>
        <button type="button" class="tab" @click="goChatFull">
          <span class="tab-icon" aria-hidden="true">✦</span>
          <span>去提问</span>
        </button>
        <button type="button" class="tab" @click="handleInstall">
          <span class="tab-icon" aria-hidden="true">⤓</span>
          <span>安装</span>
        </button>
      </div>
    </nav>
  </div>
</template>

<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import {
  clearAllMobileItems,
  clearFinishedMobileItems,
  enqueueMobileItem,
  exportMobileQueueJson,
  getMobileItemBlob,
  hasMobileAuthToken,
  initMobileQueue,
  isMobileItemProofread,
  kickMobileQueue,
  mobileItemFinalText,
  mobileQueueState,
  removeMobileItem,
  retryFailedMobileItems,
  retryMobileItem,
  saveMobileItemProofread,
  type MobileQueueItem,
} from '@/api/mobileQueue'
import {
  createMobileHandoff,
  describeMobileHandoffError,
  revokeMobileHandoff,
  type MobileHandoffView,
} from '@/api/mobileHandoff'
import {
  buildHandoffClaimLink,
  buildMobileHandoffRequest,
  formatHandoffClock,
  formatHandoffRemaining,
  summarizeHandoffCandidates,
} from '@/utils/mobileHandoff'
import {
  compressImage,
  isSupportedImageFile,
  loadImageElement,
  normalizeDragRect,
  renderAnnotatedImage,
  type AnnotationMode,
  type NormalizedRect,
  type ProcessedImage,
} from '@/mobile/image'
import { allowFullSite, pwaState, promptInstall } from '@/pwa'

interface PendingImage {
  name: string
  blob: Blob
  originalSize: number
  width: number
  height: number
}

interface EditorState {
  name: string
  blob: Blob
  originalSize: number
  previewUrl: string
  width: number
  height: number
  mode: AnnotationMode
  rects: NormalizedRect[]
  annotated: ProcessedImage | null
  annotatedUrl: string
  ready: boolean
  saving: boolean
}

interface DragBox {
  x0: number
  y0: number
  x1: number
  y1: number
}

const router = useRouter()
const cameraInput = ref<HTMLInputElement | null>(null)
const galleryInput = ref<HTMLInputElement | null>(null)
const logInput = ref<HTMLInputElement | null>(null)
const editorCanvas = ref<HTMLCanvasElement | null>(null)

const editor = ref<EditorState | null>(null)
const editorError = ref('')
const pendingImages = ref<PendingImage[]>([])
const previews = reactive<Record<string, string>>({})
const processing = ref(false)
const enqueueingLogs = ref(false)
const pageError = ref('')
const pageMessage = ref('')
const pasteHintVisible = ref(false)
const loggedIn = ref(hasMobileAuthToken())
const confirmingClear = ref(false)

// 完成项 OCR 人工校对：就地编辑单个条目；原始 OCR 留在 item.text 仅用于追溯
const proofreadEditor = ref<{ id: string; text: string; saving: boolean; error: string } | null>(null)

// 跨设备交接：交接码明文只保存在当前页面内存，不写入 localStorage/sessionStorage
const handoffState = reactive<{
  creating: boolean
  revoking: boolean
  handoff: MobileHandoffView | null
  code: string
  error: string
  notice: string
}>({ creating: false, revoking: false, handoff: null, code: '', error: '', notice: '' })
const handoffNow = ref(Date.now())
let handoffTimer: ReturnType<typeof setInterval> | null = null

const loginTarget = '/login?redirect=/mobile-field'
const drag = ref<DragBox | null>(null)
let editorImage: HTMLImageElement | null = null

const sortedItems = computed(() =>
  mobileQueueState.items.slice().sort((a, b) => b.createdAt - a.createdAt),
)
const pendingCount = computed(() =>
  mobileQueueState.items.filter((item) => item.status === 'queued' || item.status === 'uploading').length,
)
const failedCount = computed(() => mobileQueueState.items.filter((item) => item.status === 'failed').length)
const recognizedCount = computed(() => mobileQueueState.items.filter((item) => item.status === 'recognized').length)
const needsLogin = computed(() => !loggedIn.value || mobileQueueState.authBlocked)
const storageWarning = computed(() =>
  mobileQueueState.hydrated && (mobileQueueState.storageMode === 'fallback' || mobileQueueState.storageMode === 'memory'),
)
const storageWarningText = computed(() => (
  mobileQueueState.storageMode === 'memory'
    ? '当前浏览器禁用了本地存储：刷新后队列不会保留，请保持页面打开并联网。'
    : '当前浏览器不支持离线文件存储（IndexedDB 不可用）：仅保存队列元数据，刷新后文件需重新选择上传。'
))
const queueSummary = computed(() => {
  const parts = [`${pendingCount.value} 项待处理`]
  if (recognizedCount.value) parts.push(`${recognizedCount.value} 项已完成`)
  if (failedCount.value) parts.push(`${failedCount.value} 项失败`)
  if (mobileQueueState.running) parts.push('正在自动上传')
  return parts.join(' · ')
})

const handoffCandidateSummary = computed(() => {
  const s = summarizeHandoffCandidates(mobileQueueState.items)
  const parts = [`截图 ${s.images} 张`, `日志 ${s.logs} 份`]
  if (s.proofread > 0) parts.push(`其中 ${s.proofread} 张使用已人工校对的文本`)
  return parts.join('、')
})
const handoffRemainingSeconds = computed(() => {
  if (!handoffState.handoff) return 0
  const at = Date.parse(String(handoffState.handoff.expires_at || ''))
  if (!Number.isFinite(at)) return 0
  return Math.max(0, Math.floor((at - handoffNow.value) / 1000))
})
const handoffRevoked = computed(() => handoffState.handoff?.status === 'revoked')
const handoffExpired = computed(() => {
  if (!handoffState.handoff) return false
  const at = Date.parse(String(handoffState.handoff.expires_at || ''))
  return handoffState.handoff.status === 'expired' || !Number.isFinite(at) || at <= handoffNow.value
})
const handoffLink = computed(() => (
  handoffState.handoff && handoffState.code
    ? buildHandoffClaimLink(handoffState.handoff.id, handoffState.code)
    : ''
))

// 条目被移除/清空后，关闭指向已不存在条目的校对编辑器
watch(
  () => mobileQueueState.items.map((item) => item.id).join('|'),
  () => {
    if (proofreadEditor.value && !mobileQueueState.items.some((item) => item.id === proofreadEditor.value!.id)) {
      proofreadEditor.value = null
    }
  },
)

// ---------------------------------------------------------------------------
// 预览 URL 管理（object URL 统一回收）
// ---------------------------------------------------------------------------

function createPreviewUrl(blob: Blob): string {
  try {
    if (typeof URL === 'undefined' || typeof URL.createObjectURL !== 'function') return ''
    return URL.createObjectURL(blob)
  } catch {
    return ''
  }
}

function revokePreviewUrl(url: string): void {
  try {
    if (url && typeof URL !== 'undefined' && typeof URL.revokeObjectURL === 'function') URL.revokeObjectURL(url)
  } catch { /* ignore */ }
}

function syncQueuePreviews(): void {
  const wanted = new Set<string>()
  for (const item of mobileQueueState.items) {
    if (item.kind !== 'image' || item.status === 'recognized') continue
    const blob = getMobileItemBlob(item.id)
    if (!blob) continue
    wanted.add(item.id)
    if (!previews[item.id]) {
      const url = createPreviewUrl(blob)
      if (url) previews[item.id] = url
    }
  }
  for (const key of Object.keys(previews)) {
    if (!wanted.has(key)) {
      revokePreviewUrl(previews[key])
      delete previews[key]
    }
  }
}

watch(
  () => mobileQueueState.items.map((item) => `${item.id}:${item.kind}:${item.status}`).join('|'),
  syncQueuePreviews,
  { immediate: true },
)

watch(() => mobileQueueState.items.length, (length) => {
  if (!length) confirmingClear.value = false
})

// ---------------------------------------------------------------------------
// 选择 / 粘贴图片
// ---------------------------------------------------------------------------

function triggerCamera(): void {
  cameraInput.value?.click()
}

function triggerGallery(): void {
  galleryInput.value?.click()
}

function triggerLogs(): void {
  logInput.value?.click()
}

function toJpegName(name: string): string {
  const base = (name || '现场截图').replace(/\.[a-z0-9]{1,8}$/i, '').trim() || '现场截图'
  return `${base}.jpg`
}

function readFileName(file: Blob, index: number): string {
  const named = (file as File).name
  if (typeof named === 'string' && named.trim()) return named
  return `粘贴截图-${Date.now()}-${index + 1}`
}

async function processImageFiles(files: Blob[]): Promise<void> {
  if (!files.length) return
  if (processing.value) { pageMessage.value = '正在处理上一批图片，请稍候再试。'; return }
  processing.value = true
  pageError.value = ''
  let added = 0
  const errors: string[] = []
  try {
    for (let index = 0; index < files.length; index++) {
      const file = files[index]
      const rawName = readFileName(file, index)
      if (!isSupportedImageFile({ type: file.type, name: rawName })) {
        errors.push(`「${rawName}」不是支持的图片格式`)
        continue
      }
      try {
        const result = await compressImage(file)
        pendingImages.value.push({
          name: toJpegName(rawName),
          blob: result.blob,
          originalSize: result.originalSize,
          width: result.width,
          height: result.height,
        })
        added++
      } catch (error: any) {
        errors.push(`「${rawName}」：${error?.message || '图片压缩失败'}`)
      }
    }
  } finally {
    processing.value = false
  }
  if (added) {
    pageMessage.value = added > 1
      ? `已本地压缩 ${added} 张图片，请逐张确认是否圈选错误区域后上传。`
      : '图片已本地压缩，请确认是否圈选错误区域后上传。'
  }
  if (errors.length) pageError.value = errors.join('；')
  if (!editor.value) await openNextEditor()
}

function onPickImages(event: Event): void {
  const input = event.target as HTMLInputElement
  const files = Array.from(input.files || [])
  input.value = ''
  if (files.length) void processImageFiles(files)
}

async function pasteFromClipboard(): Promise<void> {
  const clipboard = (typeof navigator !== 'undefined' ? navigator.clipboard : undefined) as Clipboard | undefined
  if (!clipboard || typeof clipboard.read !== 'function') {
    pasteHintVisible.value = true
    pageError.value = '当前浏览器不支持一键读取剪贴板。请点击下方粘贴区后按 Ctrl+V（手机长按粘贴）。'
    return
  }
  try {
    const items = await clipboard.read()
    const blobs: Blob[] = []
    for (const item of items || []) {
      for (const type of item.types || []) {
        if (type.startsWith('image/')) blobs.push(await item.getType(type))
      }
    }
    if (!blobs.length) {
      pasteHintVisible.value = true
      pageError.value = '剪贴板里没有图片，请先截图再粘贴。'
      return
    }
    pasteHintVisible.value = false
    await processImageFiles(blobs)
  } catch {
    pasteHintVisible.value = true
    pageError.value = '无法读取剪贴板（可能未授权）。请点击下方粘贴区后按 Ctrl+V（手机长按粘贴）。'
  }
}

function extractClipboardImages(event: ClipboardEvent): Blob[] {
  const files: Blob[] = []
  const items = event.clipboardData?.items
  if (items) {
    for (let i = 0; i < items.length; i++) {
      const item = items[i]
      if (item.kind === 'file' && item.type.startsWith('image/')) {
        const file = item.getAsFile()
        if (file) files.push(file)
      }
    }
  }
  if (!files.length && event.clipboardData?.files) {
    for (const file of Array.from(event.clipboardData.files)) {
      if (file.type.startsWith('image/')) files.push(file)
    }
  }
  return files
}

function onWindowPaste(event: ClipboardEvent): void {
  const files = extractClipboardImages(event)
  if (files.length) {
    event.preventDefault()
    pasteHintVisible.value = false
    void processImageFiles(files)
    return
  }
  const target = event.target as HTMLElement | null
  if (target && typeof target.closest === 'function' && target.closest('.paste-zone')) {
    event.preventDefault()
    pasteHintVisible.value = true
    pageError.value = '剪贴板里没有图片。请先截图，再点击这里粘贴（手机可长按选择“粘贴”）。'
  }
}

// ---------------------------------------------------------------------------
// 日志文件入队
// ---------------------------------------------------------------------------

async function onPickLogs(event: Event): Promise<void> {
  const input = event.target as HTMLInputElement
  const files = Array.from(input.files || [])
  input.value = ''
  if (!files.length) return
  enqueueingLogs.value = true
  pageError.value = ''
  const errors: string[] = []
  let added = 0
  try {
    for (const file of files) {
      if (!file.size) {
        errors.push(`「${file.name}」是空文件`)
        continue
      }
      try {
        await enqueueMobileItem({
          kind: 'log',
          blob: file,
          name: file.name,
          mime: file.type || 'application/octet-stream',
          lastModified: file.lastModified,
        })
        added++
      } catch (error: any) {
        errors.push(`「${file.name}」：${error?.message || '加入队列失败'}`)
      }
    }
  } finally {
    enqueueingLogs.value = false
  }
  loggedIn.value = hasMobileAuthToken()
  if (added) {
    pageMessage.value = loggedIn.value
      ? `已加入队列 ${added} 个日志，联网后自动分片上传并保留进度。`
      : `已在本地保存 ${added} 个日志，登录后自动上传。`
  }
  if (errors.length) pageError.value = errors.join('；')
  if (!loggedIn.value) mobileQueueState.authBlocked = true
}

// ---------------------------------------------------------------------------
// 画布：圈选错误区域
// ---------------------------------------------------------------------------

async function openNextEditor(): Promise<void> {
  if (editor.value) return
  const next = pendingImages.value.shift()
  if (!next) return
  editorError.value = ''
  drag.value = null
  editorImage = null
  editor.value = {
    name: next.name,
    blob: next.blob,
    originalSize: next.originalSize,
    previewUrl: createPreviewUrl(next.blob),
    width: next.width,
    height: next.height,
    mode: 'highlight',
    rects: [],
    annotated: null,
    annotatedUrl: '',
    ready: false,
    saving: false,
  }
  await nextTick()
  await setupEditorCanvas()
}

async function setupEditorCanvas(): Promise<void> {
  const state = editor.value
  const canvas = editorCanvas.value
  if (!state || !canvas) return
  canvas.width = state.width
  canvas.height = state.height
  let ctx: CanvasRenderingContext2D | null = null
  try {
    ctx = canvas.getContext('2d')
  } catch {
    ctx = null
  }
  if (!ctx) {
    editorError.value = '当前浏览器不支持画布圈选，可直接点击“上传这张”上传压缩图。'
    return
  }
  try {
    const image = await loadImageElement(state.blob)
    if (editor.value !== state) return
    editorImage = image
    state.ready = true
    redrawEditor()
  } catch (error: any) {
    if (editor.value !== state) return
    editorError.value = `${error?.message || '图片预览失败'}，仍可直接上传压缩图。`
  }
}

function getEditorContext(): CanvasRenderingContext2D | null {
  const canvas = editorCanvas.value
  if (!canvas) return null
  try {
    return canvas.getContext('2d')
  } catch {
    return null
  }
}

function redrawEditor(): void {
  const state = editor.value
  const canvas = editorCanvas.value
  const ctx = getEditorContext()
  if (!state || !canvas || !ctx) return
  ctx.clearRect(0, 0, canvas.width, canvas.height)
  if (editorImage) ctx.drawImage(editorImage, 0, 0, canvas.width, canvas.height)
  const lineWidth = Math.max(2, Math.round(Math.min(canvas.width, canvas.height) / 160))
  const paint = (x: number, y: number, w: number, h: number, dashed: boolean) => {
    ctx.fillStyle = 'rgba(250, 204, 21, 0.28)'
    ctx.fillRect(x, y, w, h)
    ctx.strokeStyle = '#ef4444'
    ctx.lineWidth = lineWidth
    try { ctx.setLineDash(dashed ? [lineWidth * 3, lineWidth * 2] : []) } catch { /* ignore */ }
    ctx.strokeRect(x, y, w, h)
  }
  for (const rect of state.rects) {
    paint(rect.x * canvas.width, rect.y * canvas.height, rect.w * canvas.width, rect.h * canvas.height, false)
  }
  const box = drag.value
  if (box) {
    const x = Math.min(box.x0, box.x1)
    const y = Math.min(box.y0, box.y1)
    paint(x, y, Math.abs(box.x1 - box.x0), Math.abs(box.y1 - box.y0), true)
  }
  try { ctx.setLineDash([]) } catch { /* ignore */ }
}

function eventToCanvasPoint(event: PointerEvent): { x: number; y: number } | null {
  const canvas = editorCanvas.value
  if (!canvas) return null
  const rect = canvas.getBoundingClientRect()
  if (!rect.width || !rect.height) return null
  return {
    x: Math.max(0, Math.min(canvas.width, (event.clientX - rect.left) * (canvas.width / rect.width))),
    y: Math.max(0, Math.min(canvas.height, (event.clientY - rect.top) * (canvas.height / rect.height))),
  }
}

function invalidateAnnotation(): void {
  const state = editor.value
  if (!state) return
  if (state.annotatedUrl) revokePreviewUrl(state.annotatedUrl)
  state.annotatedUrl = ''
  state.annotated = null
}

function onCanvasPointerDown(event: PointerEvent): void {
  const state = editor.value
  if (!state || state.saving) return
  const point = eventToCanvasPoint(event)
  if (!point) return
  drag.value = { x0: point.x, y0: point.y, x1: point.x, y1: point.y }
  try { (event.currentTarget as HTMLCanvasElement | null)?.setPointerCapture?.(event.pointerId) } catch { /* ignore */ }
  if (event.cancelable) event.preventDefault()
  redrawEditor()
}

function onCanvasPointerMove(event: PointerEvent): void {
  const box = drag.value
  if (!box) return
  const point = eventToCanvasPoint(event)
  if (!point) return
  box.x1 = point.x
  box.y1 = point.y
  drag.value = { ...box }
  redrawEditor()
}

function onCanvasPointerUp(event: PointerEvent): void {
  const box = drag.value
  if (!box) return
  const state = editor.value
  const canvas = editorCanvas.value
  if (!state || !canvas) { drag.value = null; return }
  const point = eventToCanvasPoint(event) || { x: box.x1, y: box.y1 }
  const rect = normalizeDragRect(box.x0, box.y0, point.x, point.y, canvas.width, canvas.height)
  drag.value = null
  if (rect) {
    if (state.mode === 'crop') state.rects = [rect]
    else state.rects = [...state.rects, rect]
    invalidateAnnotation()
    editorError.value = ''
  }
  redrawEditor()
}

function onCanvasPointerCancel(): void {
  drag.value = null
  redrawEditor()
}

function setEditorMode(mode: AnnotationMode): void {
  const state = editor.value
  if (!state || state.mode === mode) return
  state.mode = mode
  drag.value = null
  invalidateAnnotation()
  redrawEditor()
}

function clearRects(): void {
  const state = editor.value
  if (!state) return
  state.rects = []
  drag.value = null
  editorError.value = ''
  invalidateAnnotation()
  redrawEditor()
}

async function saveAnnotation(): Promise<void> {
  const state = editor.value
  if (!state || state.saving) return
  if (!state.rects.length) {
    editorError.value = '请先在图片上拖动框选错误区域，再保存标注。'
    return
  }
  state.saving = true
  editorError.value = ''
  try {
    const processed = await renderAnnotatedImage(state.blob, state.rects, state.mode)
    if (editor.value !== state) return
    if (state.annotatedUrl) revokePreviewUrl(state.annotatedUrl)
    state.annotated = processed
    state.annotatedUrl = createPreviewUrl(processed.blob)
    pageMessage.value = state.mode === 'crop'
      ? `已裁切错误区域（${processed.width}×${processed.height}），确认预览后上传。`
      : '已保存高亮标注，确认标注预览后上传。'
  } catch (error: any) {
    editorError.value = error?.message || '标注保存失败，请重试'
  } finally {
    state.saving = false
  }
}

async function uploadEditorImage(): Promise<void> {
  const state = editor.value
  if (!state || state.saving) return
  const chosen = state.annotated?.blob || state.blob
  try {
    await enqueueMobileItem({ kind: 'image', blob: chosen, name: state.name, mime: 'image/jpeg' })
    loggedIn.value = hasMobileAuthToken()
    pageMessage.value = loggedIn.value
      ? '已加入队列，正在上传并识别；识别结果会显示在下方队列里。'
      : '已在本地保存，登录后会自动上传并识别。'
    closeEditor()
    void openNextEditor()
  } catch (error: any) {
    editorError.value = error?.message || '加入队列失败'
  }
}

function closeEditor(): void {
  const state = editor.value
  if (state) {
    revokePreviewUrl(state.previewUrl)
    revokePreviewUrl(state.annotatedUrl)
  }
  editor.value = null
  editorImage = null
  drag.value = null
  editorError.value = ''
}

function discardEditor(): void {
  closeEditor()
  pageMessage.value = '已移除当前待处理图片。'
  void openNextEditor()
}

// ---------------------------------------------------------------------------
// 队列展示 / 操作
// ---------------------------------------------------------------------------

function formatBytes(bytes: number): string {
  const n = Number(bytes) || 0
  if (n < 1024) return `${n} B`
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KB`
  return `${(n / 1024 / 1024).toFixed(1)} MB`
}

function formatClock(timestamp: number): string {
  try {
    const d = new Date(timestamp)
    const pad = (n: number) => String(n).padStart(2, '0')
    return `${pad(d.getHours())}:${pad(d.getMinutes())}:${pad(d.getSeconds())}`
  } catch {
    return ''
  }
}

function statusLabel(item: MobileQueueItem): string {
  if (item.status === 'queued') return item.attempts > 0 ? `等待自动重试（已失败 ${item.attempts} 次）` : '排队中'
  if (item.status === 'uploading') {
    return item.kind === 'image' ? '上传并识别中…' : `上传中 ${item.progress ?? 0}%`
  }
  if (item.status === 'recognized') {
    return item.kind === 'image' ? (item.text ? '已识别' : '识别完成') : '日志已上传'
  }
  return '失败'
}

async function retryItem(id: string): Promise<void> {
  await retryMobileItem(id)
  loggedIn.value = hasMobileAuthToken()
  pageError.value = ''
  pageMessage.value = loggedIn.value ? '已重新加入队列，正在重试。' : '请先登录；登录后会自动重试队列中的文件。'
}

async function retryAllFailed(): Promise<void> {
  await retryFailedMobileItems()
  loggedIn.value = hasMobileAuthToken()
  pageMessage.value = loggedIn.value ? '已重新排队失败项，正在重试。' : '请先登录；登录后会自动重试队列中的文件。'
}

async function removeItem(id: string): Promise<void> {
  await removeMobileItem(id)
  pageMessage.value = '已从队列删除该项目。'
}

async function clearFinished(): Promise<void> {
  await clearFinishedMobileItems()
  pageMessage.value = '已清空完成的记录。'
}

async function clearAll(): Promise<void> {
  if (!confirmingClear.value) {
    confirmingClear.value = true
    pageMessage.value = '再次点击“清空队列”确认删除全部本地进度。'
    return
  }
  confirmingClear.value = false
  await clearAllMobileItems()
  pageMessage.value = '本地队列已清空。'
}

function exportQueue(): void {
  const json = exportMobileQueueJson()
  let url = ''
  try {
    const blob = new Blob([json], { type: 'application/json;charset=utf-8' })
    url = createPreviewUrl(blob)
    if (!url) throw new Error('unsupported')
    const link = document.createElement('a')
    link.href = url
    link.download = `mobile-field-queue-${new Date().toISOString().slice(0, 10)}.json`
    document.body.appendChild(link)
    link.click()
    link.remove()
    pageMessage.value = '已导出队列记录（含状态与识别结果，不含原始文件）。'
  } catch {
    pageError.value = '当前浏览器不支持导出下载，请更换浏览器后重试。'
  } finally {
    if (url) setTimeout(() => revokePreviewUrl(url), 1000)
  }
}

async function copyResult(item: MobileQueueItem): Promise<void> {
  const text = finalText(item)
  if (!text) return
  const ok = await copyPlainText(text)
  if (ok) {
    pageMessage.value = isProofread(item) ? '校对后的识别结果已复制到剪贴板。' : '识别结果已复制到剪贴板。'
  } else {
    pageMessage.value = '复制失败，请长按识别文本手动复制。'
  }
}

/** 通用纯文本复制：优先 Clipboard API，回退 execCommand；返回是否成功。 */
async function copyPlainText(text: string): Promise<boolean> {
  try {
    if (typeof navigator !== 'undefined' && navigator.clipboard && typeof navigator.clipboard.writeText === 'function') {
      await navigator.clipboard.writeText(text)
      return true
    }
  } catch { /* fall through to execCommand fallback */ }
  try {
    const area = document.createElement('textarea')
    area.value = text
    area.style.position = 'fixed'
    area.style.left = '-9999px'
    document.body.appendChild(area)
    area.select()
    const ok = typeof document.execCommand === 'function' && document.execCommand('copy')
    area.remove()
    return ok
  } catch {
    return false
  }
}

// ---------------------------------------------------------------------------
// 完成项 OCR 人工校对（就地编辑；原始 OCR 保留用于追溯）
// ---------------------------------------------------------------------------

function isProofread(item: MobileQueueItem): boolean {
  return isMobileItemProofread(item)
}

/** 对外使用的最终识别文本：已人工校对用校对文本，否则原始 OCR。 */
function finalText(item: MobileQueueItem): string {
  return item.kind === 'image' ? mobileItemFinalText(item) : (item.text || '')
}

function startProofread(item: MobileQueueItem): void {
  if (item.kind !== 'image' || item.status !== 'recognized') return
  pageError.value = ''
  proofreadEditor.value = {
    id: item.id,
    // 已校对过则从校对文本开始改；否则从原始 OCR 开始改。原始 item.text 永不被就地覆盖。
    text: isProofread(item) ? (item.correctedText || '') : (item.text || ''),
    saving: false,
    error: '',
  }
}

function cancelProofread(): void {
  if (proofreadEditor.value?.saving) return
  proofreadEditor.value = null
}

async function saveProofread(): Promise<void> {
  const editor = proofreadEditor.value
  if (!editor || editor.saving) return
  if (!editor.text.trim()) {
    editor.error = '校对文本不能为空，请对照截图填写或取消编辑。'
    return
  }
  editor.error = ''
  editor.saving = true
  try {
    await saveMobileItemProofread(editor.id, editor.text)
    proofreadEditor.value = null
    pageMessage.value = '已保存人工校对；后续“带着结果提问”与跨设备交接将使用校对后的文本，原始 OCR 仍可展开追溯。'
  } catch (e: any) {
    editor.error = e?.message || '保存校对失败，请重试。'
    editor.saving = false
  }
}

// ---------------------------------------------------------------------------
// 跨设备交接（创建一次性交接码 / 撤销；原同浏览器接力不改变）
// ---------------------------------------------------------------------------

async function createHandoff(): Promise<void> {
  if (handoffState.creating) return
  handoffState.error = ''
  handoffState.notice = ''
  const built = buildMobileHandoffRequest(mobileQueueState.items, new Date())
  if (!built.input) {
    handoffState.error = built.error || '还没有可交接的已完成材料。'
    return
  }
  handoffState.creating = true
  try {
    // 已有未领取的旧交接：先尽力撤销，避免留下多个可领取码；撤销失败不阻塞重新生成
    const existing = handoffState.handoff
    if (existing && existing.status === 'pending' && !handoffExpired.value) {
      try { await revokeMobileHandoff(existing.id) } catch { /* 旧码可能已领取/过期，继续生成新码 */ }
    }
    const created = await createMobileHandoff(built.input)
    handoffNow.value = Date.now()
    handoffState.handoff = created.handoff
    handoffState.code = String(created.code || '')
    handoffState.notice = '已生成一次性交接码，请在电脑端登录同一账号后领取；关闭本页后交接码不会再次显示。'
    pageMessage.value = '已生成一次性交接码。'
  } catch (e: any) {
    handoffState.error = describeMobileHandoffError(e)
  } finally {
    handoffState.creating = false
  }
}

async function revokeHandoff(): Promise<void> {
  const h = handoffState.handoff
  if (!h || handoffState.revoking) return
  handoffState.error = ''
  handoffState.notice = ''
  handoffState.revoking = true
  try {
    const res = await revokeMobileHandoff(h.id)
    handoffState.handoff = res.handoff
    handoffState.code = ''
    handoffState.notice = '交接码已撤销，电脑端无法再领取。'
  } catch (e: any) {
    handoffState.error = describeMobileHandoffError(e)
  } finally {
    handoffState.revoking = false
  }
}

async function copyHandoffCode(): Promise<void> {
  if (!handoffState.code || handoffRevoked.value || handoffExpired.value) return
  const ok = await copyPlainText(handoffState.code)
  pageMessage.value = ok ? '交接码已复制到剪贴板。' : '复制失败，请手动长按选择交接码。'
}

async function copyHandoffLink(): Promise<void> {
  if (!handoffLink.value || handoffRevoked.value || handoffExpired.value) return
  const ok = await copyPlainText(handoffLink.value)
  pageMessage.value = ok ? '领取链接已复制到剪贴板。' : '复制失败，请手动长按选择领取链接。'
}

function evidencePayload(focus?: MobileQueueItem) {
  const recognized = mobileQueueState.items.filter((item) => item.status === 'recognized' && (
    item.kind === 'log' ? (item.logId ?? item.remoteId) != null : item.remoteId != null
  ))
  // 单条“带着结果去提问”只交接该条结果，避免把历史/无关截图带入新对话；
  // 队列级入口（不传 focus）仍合并全部已完成结果。
  const focused = focus ? recognized.find((item) => item.id === focus.id) : undefined
  const ordered = focus ? (focused ? [focused] : []) : recognized
  const iso = (value: number | null | undefined) => (value ? new Date(value).toISOString() : null)
  return {
    version: 1,
    source: 'mobile-field',
    createdAt: new Date().toISOString(),
    imageIds: ordered.filter((item) => item.kind === 'image' && item.remoteId != null).map((item) => Number(item.remoteId)),
    logIds: ordered.filter((item) => item.kind === 'log' && (item.logId ?? item.remoteId) != null).map((item) => Number(item.logId ?? item.remoteId)),
    items: ordered.map((item) => ({
      id: item.id,
      kind: item.kind,
      name: item.name,
      size: item.size,
      imageId: item.kind === 'image' && item.remoteId != null ? Number(item.remoteId) : null,
      logId: item.kind === 'log' && (item.logId ?? item.remoteId) != null ? Number(item.logId ?? item.remoteId) : null,
      analysisId: item.analysisId ?? null,
      // 已人工校对时用校对文本；原始 OCR 仅留在队列里追溯，不再把错误 OCR 交给下游
      text: finalText(item),
      proofread: item.kind === 'image' ? isProofread(item) : false,
      recognizePath: item.recognizePath || null,
      recognizedAt: iso(item.recognizedAt),
    })),
  }
}

function goAsk(focus?: MobileQueueItem): void {
  const payload = evidencePayload(focus)
  if (!payload.items.length) {
    pageError.value = '还没有已完成的识别结果，请等待队列上传完成后再试。'
    return
  }
  try {
    sessionStorage.setItem('mobilePendingEvidence', JSON.stringify(payload))
  } catch {
    pageError.value = '浏览器存储空间不足，无法暂存识别结果。'
    return
  }
  allowFullSite()
  void router.push('/chat')
}

function goChatFull(): void {
  allowFullSite()
  void router.push('/chat')
}

async function handleInstall(): Promise<void> {
  const accepted = await promptInstall()
  if (accepted) {
    pageMessage.value = '已安装到桌面。'
  } else {
    pageMessage.value = '请在浏览器菜单选择「添加到主屏幕 / 安装应用」；iPhone 可在分享菜单中选择「添加到主屏幕」。'
  }
}

// ---------------------------------------------------------------------------
// 生命周期
// ---------------------------------------------------------------------------

onMounted(() => {
  window.addEventListener('paste', onWindowPaste)
  handoffNow.value = Date.now()
  handoffTimer = setInterval(() => { handoffNow.value = Date.now() }, 1000)
  loggedIn.value = hasMobileAuthToken()
  void initMobileQueue().then(() => {
    loggedIn.value = hasMobileAuthToken()
    if (loggedIn.value) void kickMobileQueue()
  })
})

onBeforeUnmount(() => {
  window.removeEventListener('paste', onWindowPaste)
  if (handoffTimer) { clearInterval(handoffTimer); handoffTimer = null }
  closeEditor()
  for (const key of Object.keys(previews)) {
    revokePreviewUrl(previews[key])
    delete previews[key]
  }
})
</script>

<style scoped>
.field-page {
  --fbg: #f3f6fc;
  --fcard: #ffffff;
  --ftop: rgba(255, 255, 255, 0.94);
  --ftext: #172033;
  --fmuted: #667085;
  --fsoft: #f7f9fd;
  --fline: #e4e9f4;
  --fprimary: #4f63e8;
  --fprimary-deep: #3b4fd8;
  --fprimary-soft: #eef2ff;
  --fok: #067647;
  --fok-soft: #e8f7ef;
  --fwarn: #b54708;
  --fwarn-soft: #fff6e5;
  --fdanger: #b42318;
  --fdanger-soft: #feeceb;
  --fshadow: 0 8px 22px rgba(38, 56, 120, 0.07);
  min-height: 100vh;
  min-height: 100dvh;
  background:
    radial-gradient(900px 380px at 50% -120px, #e3eaff 0%, rgba(227, 234, 255, 0) 70%),
    var(--fbg);
  color: var(--ftext);
  font-family: 'Segoe UI', 'PingFang SC', 'Microsoft YaHei', 'Helvetica Neue', Arial, sans-serif;
  font-size: 15px;
  line-height: 1.55;
  padding-bottom: calc(86px + env(safe-area-inset-bottom, 0px));
  -webkit-font-smoothing: antialiased;
}

:global(html[data-theme='dark']) .field-page {
  --fbg: #111420;
  --fcard: #1a1f30;
  --ftop: rgba(22, 27, 43, 0.94);
  --ftext: #e9edf7;
  --fmuted: #9ca8c2;
  --fsoft: #141a2a;
  --fline: #2b3550;
  --fprimary: #7c92ff;
  --fprimary-deep: #5b73f0;
  --fprimary-soft: #232d55;
  --fok: #75e0a7;
  --fok-soft: #12321f;
  --fwarn: #fbcf87;
  --fwarn-soft: #3a2a10;
  --fdanger: #ff9b90;
  --fdanger-soft: #3c1b1b;
  --fshadow: 0 10px 26px rgba(0, 0, 0, 0.28);
  background: var(--fbg);
}

.field-page *,
.field-page *::before,
.field-page *::after {
  box-sizing: border-box;
}

.field-topbar {
  position: sticky;
  top: 0;
  z-index: 20;
  padding-top: env(safe-area-inset-top, 0px);
  background: var(--ftop);
  border-bottom: 1px solid var(--fline);
  -webkit-backdrop-filter: blur(12px);
  backdrop-filter: blur(12px);
}

.field-topbar-inner {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  max-width: 720px;
  margin: 0 auto;
  padding: 9px 14px;
  min-height: 58px;
}

.brand {
  display: flex;
  align-items: center;
  gap: 10px;
  min-width: 0;
}

.brand-mark {
  display: grid;
  place-items: center;
  flex: 0 0 38px;
  width: 38px;
  height: 38px;
  border-radius: 12px;
  background: linear-gradient(135deg, #5b7cfa, #3b4fd8);
  color: #fff;
  font-size: 25px;
  font-weight: 800;
  line-height: 1;
  box-shadow: 0 5px 12px rgba(79, 99, 232, 0.3);
}

.brand-copy {
  min-width: 0;
}

.brand-copy h1 {
  margin: 0;
  font-size: 17px;
  font-weight: 750;
  letter-spacing: 0.02em;
  line-height: 1.25;
}

.brand-copy p {
  margin: 2px 0 0;
  color: var(--fmuted);
  font-size: 11px;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.topbar-actions {
  display: flex;
  align-items: center;
  gap: 8px;
  flex: 0 0 auto;
}

.ghost-btn,
.ghost-link {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  min-height: 36px;
  padding: 0 10px;
  border: 1px solid var(--fline);
  border-radius: 10px;
  background: var(--fcard);
  color: var(--fprimary-deep);
  font-size: 12px;
  font-weight: 650;
  text-decoration: none;
  white-space: nowrap;
  cursor: pointer;
}

.ghost-link {
  padding: 0 8px;
  border-color: transparent;
  background: transparent;
  color: var(--fmuted);
}

.installed-tag {
  display: inline-flex;
  align-items: center;
  min-height: 32px;
  padding: 0 10px;
  border-radius: 10px;
  background: var(--fok-soft);
  color: var(--fok);
  font-size: 12px;
  font-weight: 650;
}

.status-bar {
  display: flex;
  align-items: center;
  gap: 8px;
  max-width: 720px;
  margin: 10px auto 0;
  padding: 9px 14px;
  width: calc(100% - 28px);
  border-radius: 12px;
  border: 1px solid var(--fline);
  background: var(--fcard);
  color: var(--fmuted);
  font-size: 12px;
  line-height: 1.35;
}

.status-bar--offline {
  border-color: #f3d08b;
  background: var(--fwarn-soft);
  color: var(--fwarn);
}

.status-dot {
  flex: 0 0 8px;
  width: 8px;
  height: 8px;
  border-radius: 50%;
  background: #12b76a;
  box-shadow: 0 0 0 3px rgba(18, 183, 106, 0.14);
}

.status-bar--offline .status-dot {
  background: #f79009;
  box-shadow: 0 0 0 3px rgba(247, 144, 9, 0.16);
}

.status-text {
  flex: 1 1 auto;
  min-width: 0;
}

.status-count {
  flex: 0 0 auto;
  font-weight: 650;
  color: var(--ftext);
}

.field-shell {
  max-width: 720px;
  margin: 0 auto;
  padding: 12px 14px 0;
}

.banner {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  margin: 0 0 10px;
  padding: 10px 12px;
  border-radius: 12px;
  font-size: 12.5px;
  line-height: 1.45;
}

.banner--login {
  background: var(--fprimary-soft);
  border: 1px solid rgba(79, 99, 232, 0.22);
  color: var(--ftext);
}

.banner--warn {
  background: var(--fwarn-soft);
  border: 1px solid rgba(247, 144, 9, 0.3);
  color: var(--fwarn);
}

.banner-link {
  flex: 0 0 auto;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  min-height: 34px;
  padding: 0 12px;
  border-radius: 9px;
  background: var(--fprimary);
  color: #fff;
  font-weight: 650;
  text-decoration: none;
}

.notice {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 10px;
  margin: 0 0 10px;
  padding: 10px 12px;
  border-radius: 12px;
  font-size: 12.5px;
  line-height: 1.45;
  overflow-wrap: anywhere;
}

.notice--error {
  background: var(--fdanger-soft);
  border: 1px solid rgba(240, 68, 56, 0.25);
  color: var(--fdanger);
}

.notice--ok {
  background: var(--fok-soft);
  border: 1px solid rgba(18, 183, 106, 0.22);
  color: var(--fok);
}

.notice-close {
  flex: 0 0 auto;
  min-width: 28px;
  min-height: 28px;
  border: 0;
  border-radius: 8px;
  background: transparent;
  color: inherit;
  font-size: 18px;
  line-height: 1;
  cursor: pointer;
}

.card {
  margin-bottom: 12px;
  padding: 16px;
  border-radius: 18px;
  border: 1px solid var(--fline);
  background: var(--fcard);
  box-shadow: var(--fshadow);
}

.section-kicker {
  margin-bottom: 5px;
  color: var(--fprimary-deep);
  font-size: 11px;
  font-weight: 750;
  letter-spacing: 0.14em;
}

.capture-card h2,
.section-head h2,
.editor-card h2 {
  margin: 0;
  color: var(--ftext);
  font-size: 21px;
  font-weight: 760;
  letter-spacing: 0.01em;
  line-height: 1.3;
}

.section-desc {
  margin: 6px 0 0;
  color: var(--fmuted);
  font-size: 12.5px;
  line-height: 1.6;
}

.capture-primary {
  display: flex;
  align-items: center;
  gap: 12px;
  width: 100%;
  min-height: 64px;
  margin-top: 14px;
  padding: 10px 16px;
  border: 0;
  border-radius: 16px;
  background: linear-gradient(135deg, #5876fa 0%, #4457df 55%, #3b4fd8 100%);
  color: #fff;
  text-align: left;
  box-shadow: 0 10px 22px rgba(79, 99, 232, 0.3);
  cursor: pointer;
  transition: transform 0.12s ease, box-shadow 0.12s ease, opacity 0.12s ease;
  -webkit-tap-highlight-color: transparent;
}

.capture-primary:active {
  transform: translateY(1px) scale(0.995);
}

.capture-primary:disabled {
  opacity: 0.7;
  cursor: progress;
}

.capture-icon {
  display: grid;
  place-items: center;
  flex: 0 0 42px;
  width: 42px;
  height: 42px;
  border-radius: 12px;
  background: rgba(255, 255, 255, 0.18);
  font-size: 24px;
  line-height: 1;
}

.capture-copy {
  display: flex;
  flex-direction: column;
  gap: 1px;
  flex: 1 1 auto;
  min-width: 0;
}

.capture-copy strong {
  font-size: 18px;
  font-weight: 750;
  letter-spacing: 0.02em;
}

.capture-copy small {
  color: rgba(255, 255, 255, 0.8);
  font-size: 11.5px;
}

.capture-arrow {
  flex: 0 0 auto;
  font-size: 26px;
  font-weight: 400;
  line-height: 1;
  opacity: 0.8;
}

.file-input {
  position: absolute;
  width: 1px;
  height: 1px;
  margin: -1px;
  padding: 0;
  overflow: hidden;
  clip: rect(0, 0, 0, 0);
  white-space: nowrap;
  border: 0;
  opacity: 0;
}

.quick-grid {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 8px;
  margin-top: 12px;
}

.quick-btn {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 5px;
  min-height: 48px;
  padding: 0 6px;
  border: 1px solid var(--fline);
  border-radius: 12px;
  background: var(--fsoft);
  color: var(--ftext);
  font-size: 13px;
  font-weight: 650;
  white-space: nowrap;
  cursor: pointer;
  -webkit-tap-highlight-color: transparent;
}

.quick-btn span {
  color: var(--fprimary-deep);
  font-size: 15px;
  line-height: 1;
}

.quick-btn:disabled {
  opacity: 0.6;
  cursor: progress;
}

.paste-zone {
  display: flex;
  align-items: center;
  gap: 8px;
  min-height: 44px;
  margin-top: 10px;
  padding: 8px 11px;
  border: 1px dashed var(--fline);
  border-radius: 11px;
  background: transparent;
  color: var(--fmuted);
  font-size: 11.5px;
  line-height: 1.5;
  outline: none;
  cursor: text;
}

.paste-zone:focus,
.paste-zone:focus-visible,
.paste-zone--active {
  border-color: var(--fprimary);
  background: var(--fprimary-soft);
  color: var(--ftext);
}

.paste-zone-icon {
  flex: 0 0 auto;
  color: var(--fprimary-deep);
  font-size: 16px;
}

.paste-zone kbd {
  display: inline-block;
  padding: 0 4px;
  border: 1px solid var(--fline);
  border-radius: 4px;
  background: var(--fcard);
  font-family: inherit;
  font-size: 10px;
  line-height: 1.5;
}

.editor-card {
  border-color: rgba(79, 99, 232, 0.24);
}

.section-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 10px;
}

.section-head h2 {
  font-size: 18px;
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
}

.pill {
  display: inline-flex;
  align-items: center;
  min-height: 22px;
  padding: 0 8px;
  border-radius: 999px;
  background: var(--fprimary-soft);
  color: var(--fprimary-deep);
  font-size: 11px;
  font-weight: 650;
  white-space: nowrap;
}

.editor-meta {
  display: flex;
  flex-direction: column;
  gap: 4px;
  margin-top: 10px;
  color: var(--fmuted);
  font-size: 12px;
}

.file-chip {
  display: inline-block;
  max-width: 100%;
  align-self: flex-start;
  padding: 2px 8px;
  border-radius: 7px;
  background: var(--fsoft);
  color: var(--ftext);
  font-weight: 600;
  overflow-wrap: anywhere;
}

.canvas-wrap {
  margin-top: 10px;
  border-radius: 12px;
  overflow: hidden;
  border: 1px solid var(--fline);
  background:
    linear-gradient(45deg, rgba(148, 163, 184, 0.12) 25%, transparent 25%, transparent 75%, rgba(148, 163, 184, 0.12) 75%),
    linear-gradient(45deg, rgba(148, 163, 184, 0.12) 25%, transparent 25%, transparent 75%, rgba(148, 163, 184, 0.12) 75%),
    var(--fsoft);
  background-size: 16px 16px;
  background-position: 0 0, 8px 8px;
}

.editor-canvas {
  display: block;
  width: 100%;
  height: auto;
  max-height: 62vh;
  touch-action: none;
  cursor: crosshair;
  user-select: none;
  -webkit-user-select: none;
}

.editor-canvas:not(.editor-canvas--ready) {
  min-height: 120px;
  opacity: 0.55;
}

.editor-modes {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
  margin-top: 12px;
}

.mode-btn {
  flex: 1 1 120px;
  min-height: 40px;
  padding: 0 10px;
  border: 1px solid var(--fline);
  border-radius: 10px;
  background: var(--fsoft);
  color: var(--ftext);
  font-size: 12.5px;
  font-weight: 650;
  cursor: pointer;
}

.mode-btn--active {
  border-color: var(--fprimary);
  background: var(--fprimary-soft);
  color: var(--fprimary-deep);
}

.text-btn {
  min-height: 38px;
  padding: 0 8px;
  border: 0;
  border-radius: 9px;
  background: transparent;
  color: var(--fprimary-deep);
  font-size: 12.5px;
  font-weight: 650;
  cursor: pointer;
  white-space: nowrap;
}

.text-btn:disabled {
  opacity: 0.5;
  cursor: default;
}

.text-btn--danger {
  color: var(--fdanger);
}

.inline-error {
  margin: 8px 0 0;
  padding: 7px 10px;
  border-radius: 9px;
  background: var(--fdanger-soft);
  color: var(--fdanger);
  font-size: 12px;
  line-height: 1.5;
}

.editor-actions {
  display: grid;
  grid-template-columns: 1fr 1.25fr;
  gap: 8px;
  margin-top: 10px;
}

.primary-btn,
.secondary-btn {
  min-height: 48px;
  padding: 0 12px;
  border-radius: 12px;
  font-size: 14px;
  font-weight: 700;
  cursor: pointer;
  -webkit-tap-highlight-color: transparent;
}

.primary-btn {
  border: 0;
  background: var(--fprimary);
  color: #fff;
  box-shadow: 0 6px 14px rgba(79, 99, 232, 0.22);
}

.secondary-btn {
  border: 1px solid var(--fline);
  background: var(--fsoft);
  color: var(--ftext);
}

.primary-btn:disabled,
.secondary-btn:disabled {
  opacity: 0.6;
  cursor: progress;
}

.editor-links {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  margin-top: 4px;
}

.ok-hint {
  color: var(--fok);
  font-size: 11.5px;
  font-weight: 600;
}

.annotated-preview {
  margin-top: 8px;
  padding: 10px;
  border-radius: 12px;
  border: 1px solid rgba(18, 183, 106, 0.3);
  background: var(--fsoft);
}

.annotated-label {
  margin-bottom: 7px;
  color: var(--fok);
  font-size: 12px;
  font-weight: 650;
}

.annotated-preview img {
  display: block;
  max-width: 100%;
  max-height: 44vh;
  margin: 0 auto;
  border-radius: 8px;
  border: 1px solid var(--fline);
}

.queue-card .section-head {
  align-items: flex-start;
}

.queue-list {
  list-style: none;
  margin: 10px 0 0;
  padding: 0;
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.queue-item {
  display: flex;
  align-items: flex-start;
  gap: 10px;
  padding: 11px;
  border-radius: 13px;
  border: 1px solid var(--fline);
  background: var(--fsoft);
}

.queue-item[data-status='failed'] {
  border-color: rgba(240, 68, 56, 0.28);
}

.queue-item[data-status='recognized'] {
  border-color: rgba(18, 183, 106, 0.24);
}

.queue-thumb {
  flex: 0 0 52px;
  width: 52px;
  height: 52px;
  border-radius: 10px;
  overflow: hidden;
  background: var(--fprimary-soft);
  display: grid;
  place-items: center;
}

.queue-thumb img {
  width: 100%;
  height: 100%;
  object-fit: cover;
}

.queue-thumb-label {
  color: var(--fprimary-deep);
  font-size: 12px;
  font-weight: 750;
  letter-spacing: 0.03em;
}

.queue-body {
  flex: 1 1 auto;
  min-width: 0;
}

.queue-line {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 8px;
}

.queue-name {
  min-width: 0;
  color: var(--ftext);
  font-size: 13.5px;
  font-weight: 700;
  overflow-wrap: anywhere;
}

.queue-status {
  flex: 0 0 auto;
  display: inline-flex;
  align-items: center;
  min-height: 22px;
  padding: 0 7px;
  border-radius: 999px;
  background: var(--fprimary-soft);
  color: var(--fprimary-deep);
  font-size: 11px;
  font-weight: 650;
  white-space: nowrap;
}

.queue-status--recognized {
  background: var(--fok-soft);
  color: var(--fok);
}

.queue-status--failed {
  background: var(--fdanger-soft);
  color: var(--fdanger);
}

.queue-status--uploading {
  background: var(--fwarn-soft);
  color: var(--fwarn);
}

.queue-meta {
  display: flex;
  flex-wrap: wrap;
  gap: 2px 8px;
  margin-top: 2px;
  color: var(--fmuted);
  font-size: 11.5px;
}

.mono {
  font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
}

.progress {
  height: 7px;
  margin-top: 7px;
  border-radius: 999px;
  background: var(--fline);
  overflow: hidden;
}

.progress-fill {
  height: 100%;
  border-radius: inherit;
  background: linear-gradient(90deg, #5b7cfa, #36b37e);
  transition: width 0.2s ease;
}

.indeterminate {
  position: relative;
  height: 5px;
  margin-top: 7px;
  border-radius: 999px;
  background: var(--fline);
  overflow: hidden;
}

.indeterminate::after {
  content: '';
  position: absolute;
  top: 0;
  bottom: 0;
  width: 36%;
  border-radius: inherit;
  background: linear-gradient(90deg, rgba(91, 124, 250, 0), #5b7cfa, rgba(91, 124, 250, 0));
  animation: field-indeterminate 1.25s ease-in-out infinite;
}

@keyframes field-indeterminate {
  0% { left: -36%; }
  100% { left: 100%; }
}

@media (prefers-reduced-motion: reduce) {
  .indeterminate::after { animation: none; left: 32%; }
  .capture-primary, .progress-fill { transition: none; }
}

.queue-error {
  margin: 6px 0 0;
  color: var(--fdanger);
  font-size: 12px;
  line-height: 1.5;
  overflow-wrap: anywhere;
}

.queue-note {
  margin: 6px 0 0;
  color: var(--fmuted);
  font-size: 12px;
}

.recognized-block {
  margin-top: 7px;
}

.ocr-text {
  max-height: 168px;
  margin: 0;
  padding: 9px 10px;
  border-radius: 9px;
  border: 1px solid var(--fline);
  background: var(--fcard);
  color: var(--ftext);
  font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, 'Microsoft YaHei', monospace;
  font-size: 12px;
  line-height: 1.55;
  white-space: pre-wrap;
  overflow-wrap: anywhere;
  overflow: auto;
  user-select: text;
  -webkit-user-select: text;
}

.proofread-label {
  display: block;
  margin: 0 0 5px;
  font-size: 12px;
  font-weight: 650;
  color: var(--ftext);
}

.proofread-input {
  display: block;
  width: 100%;
  min-height: 92px;
  box-sizing: border-box;
  padding: 9px 10px;
  border-radius: 9px;
  border: 1px solid var(--fprimary);
  background: var(--fcard);
  color: var(--ftext);
  font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, 'Microsoft YaHei', monospace;
  font-size: 13px;
  line-height: 1.55;
  resize: vertical;
}

.proofread-input:focus {
  outline: 2px solid var(--fprimary-soft);
  outline-offset: 1px;
}

.proofread-badge {
  display: inline-block;
  margin: 0 0 6px;
  padding: 2px 8px;
  border-radius: 999px;
  background: var(--fok-soft);
  color: var(--fok);
  font-size: 11px;
  font-weight: 700;
}

.original-ocr {
  margin-top: 6px;
  font-size: 12px;
  color: var(--fmuted);
}

.original-ocr summary {
  cursor: pointer;
  min-height: 30px;
  display: flex;
  align-items: center;
}

.ocr-text--original {
  margin-top: 4px;
  border-style: dashed;
  color: var(--fmuted);
}

.handoff-card {
  margin-top: 14px;
}

.handoff-label {
  margin: 8px 0 4px;
  font-size: 12px;
  font-weight: 650;
  color: var(--fmuted);
}

.handoff-code {
  margin: 0;
  padding: 10px 12px;
  border-radius: 11px;
  border: 1px dashed var(--fprimary);
  background: var(--fprimary-soft);
  color: var(--fprimary-deep);
  font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, 'Microsoft YaHei', monospace;
  font-size: 30px;
  font-weight: 800;
  letter-spacing: 0.22em;
  text-align: center;
  user-select: all;
  -webkit-user-select: all;
  overflow-wrap: anywhere;
}

.handoff-meta {
  margin: 7px 0 0;
  color: var(--fmuted);
  font-size: 12px;
  line-height: 1.6;
  overflow-wrap: anywhere;
}

.handoff-link {
  color: var(--fprimary-deep);
  word-break: break-all;
  user-select: all;
  -webkit-user-select: all;
}

.recognized-actions,
.queue-actions {
  display: flex;
  flex-wrap: wrap;
  gap: 7px;
  margin-top: 8px;
}

.queue-actions:empty {
  display: none;
}

.small-btn {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  min-height: 36px;
  padding: 0 11px;
  border: 1px solid var(--fline);
  border-radius: 9px;
  background: var(--fcard);
  color: var(--ftext);
  font-size: 12px;
  font-weight: 650;
  cursor: pointer;
  -webkit-tap-highlight-color: transparent;
}

.small-btn--primary {
  border-color: var(--fprimary);
  background: var(--fprimary);
  color: #fff;
}

.small-btn--danger {
  color: var(--fdanger);
}

.queue-footer {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 4px;
  margin-top: 10px;
  padding-top: 8px;
  border-top: 1px solid var(--fline);
}

.queue-footer-spacer {
  flex: 1 1 auto;
}

.empty-card {
  text-align: center;
  padding: 26px 18px;
}

.empty-icon {
  width: 48px;
  height: 48px;
  margin: 0 auto 8px;
  display: grid;
  place-items: center;
  border-radius: 15px;
  background: var(--fprimary-soft);
  color: var(--fprimary-deep);
  font-size: 26px;
  line-height: 1;
}

.empty-card h3 {
  margin: 0 0 4px;
  font-size: 15px;
  font-weight: 750;
}

.empty-card p {
  max-width: 440px;
  margin: 0 auto;
  color: var(--fmuted);
  font-size: 12.5px;
  line-height: 1.65;
}

.empty-card .empty-tip {
  margin-top: 9px;
  font-size: 11.5px;
  opacity: 0.9;
}

.field-footer {
  padding: 4px 4px 18px;
  color: var(--fmuted);
  font-size: 11px;
  line-height: 1.65;
  text-align: center;
}

.field-footer p + p {
  margin-top: 2px;
}

.field-tabbar {
  position: fixed;
  left: 0;
  right: 0;
  bottom: 0;
  z-index: 30;
  padding-bottom: env(safe-area-inset-bottom, 0px);
  border-top: 1px solid var(--fline);
  background: var(--ftop);
  -webkit-backdrop-filter: blur(14px);
  backdrop-filter: blur(14px);
}

.field-tabbar-inner {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  max-width: 720px;
  margin: 0 auto;
  padding: 5px 8px 6px;
}

.tab {
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 1px;
  min-height: 50px;
  padding: 3px 4px;
  border: 0;
  border-radius: 11px;
  background: transparent;
  color: var(--fmuted);
  font-family: inherit;
  font-size: 11px;
  font-weight: 650;
  text-decoration: none;
  cursor: pointer;
  -webkit-tap-highlight-color: transparent;
}

.tab--active {
  background: var(--fprimary-soft);
  color: var(--fprimary-deep);
}

.tab-icon {
  font-size: 19px;
  line-height: 1.1;
}

/* 桌面端：保持移动优先的居中单列，加大留白与 hover 反馈 */
@media (min-width: 721px) {
  .field-shell {
    padding-top: 18px;
  }

  .card {
    padding: 20px;
  }

  .ghost-btn:hover,
  .quick-btn:hover,
  .secondary-btn:hover,
  .small-btn:hover {
    border-color: var(--fprimary);
  }

  .text-btn:hover {
    background: var(--fprimary-soft);
  }

  .capture-primary:hover {
    box-shadow: 0 13px 26px rgba(79, 99, 232, 0.36);
  }
}

@media (max-width: 380px) {
  .quick-btn {
    font-size: 12px;
    gap: 3px;
  }

  .brand-copy p {
    display: none;
  }

  .topbar-actions {
    gap: 4px;
  }

  .ghost-btn {
    padding: 0 8px;
  }
}
</style>
