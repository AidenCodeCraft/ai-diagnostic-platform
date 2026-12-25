<template>
  <div class="chat-layout">
    <!-- 左侧边栏 -->
    <ChatSidebar ref="sidebarRef" v-model:collapsed="sidebarCollapsed" :chats="filteredChats" :loading="sessionsLoading"
      :activeChatId="isChatRoute ? currentChatId : 0" :sendingIds="[...sendingChatIds]" :userName="userName"
      :userInitial="userInitial" :isAdmin="isAdmin" @toggleSearch="toggleSearch" @newChat="newChat"
      @navigate="navigateTo" @selectChat="selectChat" @chatMenu="openChatMenu" @renameChat="onRenameChat"
      @toggleUserMenu="showUserMenu = !showUserMenu" @searchChats="onSearchChats" />

    <button v-if="sidebarCollapsed" class="float-open-btn" @click="sidebarCollapsed = false" title="展开侧栏">
      <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
        <rect x="3" y="3" width="18" height="18" rx="2" />
        <path d="M9 3v18" />
      </svg>
    </button>

    <!-- 用户菜单 -->
    <UserMenu :visible="showUserMenu" @close="showUserMenu = false" @action="handleUserAction" />

    <!-- 对话菜单 -->
    <teleport to="body">
      <div v-if="chatMenu.visible" class="menu-overlay" @click="closeChatMenu"></div>
      <div v-if="chatMenu.visible" class="chat-menu-popup" :style="{ top: chatMenu.y + 'px', left: chatMenu.x + 'px' }">
        <button @click="renameChat">
          <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
            <path d="M17 3a2.83 2.83 0 1 1 4 4L7.5 20.5 2 22l1.5-5.5Z" />
          </svg> 重命名
        </button>
        <button @click="pinChat">
          <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
            <line x1="12" y1="5" x2="12" y2="19" />
            <polyline points="19 12 12 19 5 12" />
          </svg> {{ chatMenuChat?.pinned ? '取消置顶' : '置顶' }}
        </button>
        <button @click="exportChat">
          <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
            <path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4" />
            <polyline points="7 10 12 15 17 10" />
            <line x1="12" y1="15" x2="12" y2="3" />
          </svg> 导出
        </button>
        <hr />
        <button class="danger" @click="deleteChat">
          <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
            <polyline points="3 6 5 6 21 6" />
            <path d="M19 6v14a2 2 0 0 1-2 2H7a2 2 0 0 1-2-2V6m3 0V4a2 2 0 0 1 2-2h4a2 2 0 0 1 2 2v2" />
          </svg> 删除
        </button>
      </div>
    </teleport>

    <!-- 设置弹窗 -->
    <SettingsDialog :visible="showSettings" :userName="userName" @close="showSettings = false"
      @changePassword="changePwd" @clearData="clearData" />

    <!-- 帮助弹窗 -->
    <HelpDialog :visible="showHelp" @close="showHelp = false" />
    <GoldenSampleDialog v-model="annotateVisible" :question="annotateQuestion" :session-id="currentChatId" />

    <!-- 用户侧工作区入口：始终可见，不依赖侧栏是否折叠 -->
    <div v-if="isChatRoute" class="ux-toolbar" role="toolbar" aria-label="诊断工作区工具">
      <button type="button" class="ux-tool-btn" @click="favoritesVisible = true">我的收藏</button>
      <button type="button" class="ux-tool-btn" data-testid="my-feedback-open" @click="myFeedbackVisible = true">我的反馈</button>
      <!-- 单一任务入口：诊断任务与上传队列统一收进“诊断中心”抽屉（队列页签复用 UploadQueuePanel） -->
      <button type="button" class="ux-tool-btn ux-tool-btn--task" data-testid="task-center-open" @click="taskCenterVisible = true">
        诊断中心
        <span v-if="queueActiveCount > 0" class="ux-badge" data-testid="task-center-queue-badge" :title="`${queueActiveCount} 个本地上传项进行中（不计入诊断任务）`">本地上传 {{ queueActiveCount }}</span>
        <span v-if="taskActiveCount > 0" class="ux-badge ux-badge--active" data-testid="task-center-active-badge" :title="`${taskActiveCount} 个诊断任务进行中`">进行中 {{ taskActiveCount }}</span>
        <span v-if="taskUnreadCount > 0" class="ux-badge ux-badge--unread" data-testid="task-center-unread-badge" :title="`${taskUnreadCount} 个未读诊断任务`">未读 {{ taskUnreadCount }}</span>
      </button>
      <button type="button" class="ux-tool-btn" data-testid="handoff-open-btn" @click="openHandoffDialog()">跨设备交接</button>
      <button type="button" class="ux-tool-btn" @click="openExportDialog('session')">导出交付…</button>
      <button type="button" class="ux-tool-btn" @click="router.push('/mobile-field')">移动现场入口</button>
    </div>

    <!-- ============================================================ -->
    <!-- 对话主区域                                                    -->
    <!-- ============================================================ -->
    <main class="chat-main">
      <template v-if="$route.path === '/chat' || $route.path === '/'">
        <div class="chat-content" :class="{ 'chat-empty': displayMessages.length === 0 }">
          <div v-if="mobileEvidence" class="mobile-evidence-bar" data-testid="mobile-evidence-bar">
            <div class="mobile-evidence-copy">
              <strong>已接收移动现场材料</strong>
              <span v-if="mobileEvidenceImageIds.length">截图 {{ mobileEvidenceImageIds.length }} 张</span>
              <span v-if="mobileEvidenceLogs.length">日志 {{ mobileEvidenceLogs.length }} 份</span>
              <small v-if="mobileEvidenceNotice">{{ mobileEvidenceNotice }}</small>
            </div>
            <button type="button" class="mobile-evidence-dismiss" @click="dismissMobileEvidence">移除材料</button>
          </div>
          <div v-if="currentChatId && currentSuggestedTitle" class="title-suggestion-bar" data-testid="title-suggestion">
            <span>建议标题：<strong>{{ currentSuggestedTitle }}</strong></span>
            <button type="button" @click="acceptSuggestedTitle">采纳</button>
            <button type="button" @click="editSuggestedTitle">继续编辑</button>
            <button type="button" @click="dismissSuggestedTitle">忽略</button>
          </div>
          <!-- 分支面板 -->
          <BranchPanel v-if="branchCount > 1" :branches="branchList" :current-branch-id="currentBranchId"
            @switch="onBranchSwitch" @delete="onBranchDelete" />
          <!-- key 不能包含消息条数：否则每加一条消息组件都会重建，
               容器 scrollTop 归零导致页面先跳到顶部再瞬间拉回底部 -->
          <ChatMessageList ref="msgListRef" :key="'cl-' + currentChatId" :messages="displayMessages"
            :loading="loadingPhase !== 'idle'" :isEmpty="displayMessages.length === 0" :chatId="currentChatId"
            :sessionModel="currentChatModel"
            @previewFile="previewFile" @openKnowledge="openKnowledge" @regenerate="handleRegenerate"
            @editSend="handleEditSend" @retryAnalysis="handleRetryAnalysis" @reupload="handleReupload"
            @switchVersion="handleSwitchVersion" @annotate="handleAnnotate"
            @selectClarification="onSelectClarification"
            @openEvidence="openEvidenceDrawer" @fillInput="fillInputFromAction" @sendAction="sendActionAsNewMessage"
            @openExport="openExportDialog" @favoriteChanged="handleFavoriteChanged" />
          <div class="input-wrapper">
            <ScreenshotProofreadPanel :images="attachedImages" @remove="removeImage" @move="moveImage"
              @reRecognize="reRecognizeImage" />
            <ChatInputArea ref="inputAreaRef" v-model="inputText" :files="attachedFiles" :images="attachedImages"
              :selectedModel="activeModel" :isUploading="isUploading" :isStreaming="loadingPhase === 'streaming'"
              :maxUploadMb="uploadPolicy.max_upload_mb"
              :maxImageMb="uploadPolicy.max_image_size_mb"
              :maxImages="uploadPolicy.max_chat_images"
              :acceptedChatExtensions="uploadPolicy.accepted_chat_extensions"
              :acceptedScreenshotTypes="uploadPolicy.accepted_screenshot_types"
              :uploadPolicyFallback="uploadPolicyFallback"
              @send="sendMessage" @stop="stopChatStream(currentChatId)" @fileInput="onFileInput"
              @imageInput="onImageInput" @removeImage="removeImage" @removeFile="removeFile"
              @modelChange="onModelChange" />
          </div>
        </div>
      </template>
      <template v-else>
        <div class="sub-page">
          <router-view />
        </div>
      </template>
    </main>

    <!-- 文件预览弹窗 -->
    <el-dialog v-model="previewVisible" :title="previewName" width="700px" top="5vh">
      <pre class="file-preview-content">{{ previewContent }}</pre>
    </el-dialog>
    <el-dialog v-model="sendImageConfirm.visible" title="截图识别尚未完成或需要校对" width="440px" append-to-body>
      <p>有 {{ sendImageConfirm.count }} 张截图尚未识别成功、识别文本过短或尚未确认校对。未完成的截图不会随消息发送，低置信结果建议先手动校对。</p>
      <template #footer>
        <el-button @click="sendImageConfirm.visible = false">继续等待</el-button>
        <el-button @click="focusProofreadFromConfirm">手动校对</el-button>
        <el-button type="primary" @click="confirmSendAnyway">仍然发送</el-button>
      </template>
    </el-dialog>
    <FavoritesDrawer v-model="favoritesVisible" @cite="citeFavorite" />
    <MyFeedbackDrawer v-model="myFeedbackVisible" />
    <!-- retry / reselect 由 useUploadQueue 已注册的处理器优先处理（不经事件重复触发）；remove 需要同步附件列表 -->
    <TaskCenterDrawer v-model="taskCenterVisible" :current-chat-id="currentChatId" @select-chat="selectChatFromTask" @state-change="handleTaskCenterState" @remove="removeQueuedItem" />
    <MobileHandoffReceiveDialog v-model="handoffVisible" :initial-handoff-id="handoffInitialId" :initial-code="handoffInitialCode" @received="onHandoffReceived" />
    <EvidenceDrawer v-model="evidenceVisible" :session-id="currentChatId" :message-id="evidenceMessageId"
      @open-knowledge="openKnowledge" @research="researchFromEvidence" />
    <ExportDialog v-model="exportVisible" :messages="displayMessages" :session-id="currentChatId"
      :title="currentChat()?.title || ''" :model="currentChatModel" :initial-scope="exportScope"
      :initial-selected-ids="exportSelectedIds" />
  </div>
</template>

<script setup lang="ts">
import { ref, computed, watch, onMounted, onUnmounted, reactive, nextTick } from 'vue'
import { useRouter, useRoute } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import client from '@/api/client'
import { chatApi, type ChatSource } from '@/api/chat'
import { appendVersion, snapshotVersion, applyVersion } from '@/utils/messageVersions'
import { adminApi } from '@/api/admin'
import {
  getUploadPolicy,
  fallbackUploadPolicy,
  type UploadPolicy,
} from '@/api/uploadPolicy'
import { useUserStore } from '@/stores/user'
import { isAnalysisCancelledError, pollAnalysis } from '@/utils/analysisPoll'
import { watchIngestProgress } from '@/utils/ingestProgress'
import { getActiveChatId, setActiveChatId, removeActiveChatId } from '@/utils/sessionState'
import { messageExportId } from '@/utils/targetExport'

import ChatSidebar from '@/components/chat/ChatSidebar.vue'
import ChatMessageList from '@/components/chat/ChatMessageList.vue'
import ChatInputArea from '@/components/chat/ChatInputArea.vue'
import UserMenu from '@/components/common/UserMenu.vue'
import SettingsDialog from '@/components/common/SettingsDialog.vue'
import HelpDialog from '@/components/common/HelpDialog.vue'
import GoldenSampleDialog from '@/components/common/GoldenSampleDialog.vue'
import BranchPanel from '@/components/common/BranchPanel.vue'
import ScreenshotProofreadPanel from '@/components/chat/ux/ScreenshotProofreadPanel.vue'
import FavoritesDrawer from '@/components/chat/ux/FavoritesDrawer.vue'
import EvidenceDrawer from '@/components/chat/ux/EvidenceDrawer.vue'
import ExportDialog from '@/components/chat/ux/ExportDialog.vue'
import MyFeedbackDrawer from '@/components/chat/ux/MyFeedbackDrawer.vue'
import TaskCenterDrawer from '@/components/chat/ux/TaskCenterDrawer.vue'
import MobileHandoffReceiveDialog from '@/components/chat/ux/MobileHandoffReceiveDialog.vue'
import type { ChatRecord, FileAttachment, ImageAttachment, MsgAttachment } from '@/components/chat/types'
import { useChatBranch } from '@/composables/useChatBranch'
import { boundModelFor, decideModelChange } from '@/composables/useSessionModel'
import { filterChatsByMeta, suggestSessionTitle, buildSessionMeta, type SessionMeta } from '@/utils/sessionDiscovery'
import {
  buildMobileEvidenceDraft, clearStoredMobileEvidence, readStoredMobileEvidence,
  type MobilePendingEvidence,
} from '@/utils/mobileEvidence'
import type { MobileHandoffReceivedPayload } from '@/utils/mobileHandoff'
import {
  syncUploadQueue, detachUploadQueue, finishUploadQueueBatch, getQueuedRaw, dismissQueueItem,
  incrementQueueRetry, registerUploadRetryHandler, waitWhileUploadPaused, markQueueFailure,
  bindUploadQueueNetworkEvents, unbindUploadQueueNetworkEvents, uploadQueueState,
  registerUploadReselectHandler, type UploadReselectRequest,
} from '@/composables/useUploadQueue'

// ── State ──────────────────────────────────────────────────────

const router = useRouter()
const route = useRoute()
const userStore = useUserStore()

const isChatRoute = computed(() => route.path === '/chat' || route.path === '/')

// 诊断：路由变化时打印消息状态（仅开发模式）
watch(
  () => route.path,
  (path) => {
    if (import.meta.env.DEV) {
      console.log(
        `[route→${path}] messages=${messages.value.length} display=${displayMessages.value.length}`,
        messages.value.map((m: any) => `${m.role}:${(m.content || '').slice(0, 20)}`),
      )
    }
  },
)

const sidebarCollapsed = ref(false)
const selectedModel = ref(localStorage.getItem('selectedModel') || 'deepseek-v4-flash')
const inputText = ref('')
type LoadingPhase = 'idle' | 'sending' | 'uploading' | 'streaming' | 'analyzing'

// ── 按对话隔离的状态：支持多对话并行提问（配置见后台管理系统参数）──
const currentChatId = ref(0)
const messagesByChat = reactive(new Map<number, any[]>())
const loadingPhases = reactive(new Map<number, LoadingPhase>())
const sendingChatIds = reactive(new Set<number>())
/** 各对话最近一次日志分析结果（流式提问时注入诊断上下文） */
const lastAnalysisByChat = reactive(new Map<number, any>())
/** 附件分析需要补充信息时，按对话记录日志 ID 与问题，用户补充后自动重跑 */
const pendingClarificationByChat = reactive(new Map<number, { logId: number; questions: any[] }>())

function ensureChatMessages(chatId: number): any[] {
  if (!messagesByChat.has(chatId)) messagesByChat.set(chatId, [])
  return messagesByChat.get(chatId)!
}
function setChatMessages(chatId: number, arr: any[]) { messagesByChat.set(chatId, arr) }
function setLoadingPhase(chatId: number, phase: LoadingPhase) { loadingPhases.set(chatId, phase) }
/** 各对话进行中的流式请求控制器（用于停止生成） */
const activeStreams = reactive(new Map<number, AbortController>())

// ── 第四批：诊断报告的持久化判据与刷新后重跑 ────────────────────
// 诊断报告消息刷新后内存 lastAnalysisByChat 映射为空，必须仅依据后端已持久化的
// analysis_id / log_id（以及正文诊断标记）识别，避免重新生成误走普通聊天流。
interface DiagnosticRunState { token: number; target: any; prev: any | null }
const activeDiagnosticRuns = new Map<number, DiagnosticRunState>()
let diagnosticRunSeq = 0

function isDiagnosticMessage(msg: any): boolean {
  if (!msg || msg.role !== 'assistant') return false
  const analysisId = msg.analysisId ?? msg.analysis_id
  const logId = msg.logId ?? msg.log_id
  if (analysisId !== null && analysisId !== undefined && analysisId !== '' && Number(analysisId) > 0) return true
  if (logId !== null && logId !== undefined && logId !== '' && Number(logId) > 0) return true
  return /^##\s*(?:诊断报告|故障诊断)/m.test(String(msg.content || ''))
}

function diagnosticLogIdOf(msg: any): number | null {
  const raw = msg?.logId ?? msg?.log_id
  const id = Number(raw)
  return raw !== null && raw !== undefined && raw !== '' && Number.isFinite(id) && id > 0 ? id : null
}

function diagnosticSnapshot(target: any) {
  return {
    status: target.status ?? 'ok',
    errorMessage: target.errorMessage ?? '',
    error_message: target.error_message ?? null,
    content: target.content ?? '',
    sources: target.sources,
    model: target.model,
    thinking: target.thinking ? { ...target.thinking } : target.thinking,
    analysisId: target.analysisId ?? target.analysis_id ?? null,
    logId: target.logId ?? target.log_id ?? null,
  }
}

/** 使该会话进行中的诊断重跑/重试响应失效；停止时恢复占位前的报告，避免留下空白 pending 消息。 */
function invalidateDiagnosticRuns(chatId: number, restore = false) {
  const state = activeDiagnosticRuns.get(chatId)
  activeDiagnosticRuns.delete(chatId)
  if (!restore || !state?.prev) return
  const { target, prev } = state
  target.status = prev.status
  target.errorMessage = prev.errorMessage
  target.error_message = prev.error_message
  target.content = prev.content
  target.sources = prev.sources
  target.model = prev.model
  target.thinking = prev.thinking
  if (target._dbId != null) {
    chatApi.updateMessage(chatId, target._dbId, {
      content: prev.content,
      sources: prev.sources || [],
      model: prev.model ?? null,
      thinking: prev.thinking,
      status: prev.status,
      error_message: prev.errorMessage || '',
      analysis_id: prev.analysisId,
      log_id: prev.logId,
    }).catch(() => { })
  }
}

/**
 * 诊断报告重跑（重新生成 / 失败重试共用）：沿用原 log_id 调用 /analyses/async（诊断任务端点），
 * 保持 pending 占位、轮询进度、错误落库，并用会话级 run token 防止旧响应覆盖新结果。
 */
async function rerunDiagnosticMessage(chatId: number, msg: any, opts: { model?: string; userQuery?: string } = {}): Promise<void> {
  const msgs = messagesByChat.get(chatId)
  const idx = msgs && msg ? msgs.findIndex((m: any) => m === msg || (msg.id != null && m.id === msg.id)) : -1
  const target: any = idx >= 0 ? msgs![idx] : msg
  if (!target) return
  const existing = activeDiagnosticRuns.get(chatId)
  const runToken = ++diagnosticRunSeq
  const state: DiagnosticRunState = { token: runToken, target, prev: existing?.prev ?? null }
  activeDiagnosticRuns.set(chatId, state)
  const isCurrent = () => activeDiagnosticRuns.get(chatId)?.token === runToken && activeDiagnosticRuns.get(chatId)?.target === target
  const finishIdle = () => {
    if (!isCurrent()) return
    activeDiagnosticRuns.delete(chatId)
    setSending(chatId, false)
    setLoadingPhase(chatId, 'idle')
  }
  try {
    let logId = diagnosticLogIdOf(target)
    if (logId == null) {
      const analysisId = Number(target.analysisId ?? target.analysis_id)
      if (Number.isFinite(analysisId) && analysisId > 0) {
        // 兼容仅有 analysis_id 的旧数据：向诊断任务端点解析原 log_id 后再重跑。
        try {
          const { data } = await chatApi.getAnalysis(analysisId)
          if (!isCurrent()) return
          const resolved = Number(data?.log_id ?? data?.logId)
          if (Number.isFinite(resolved) && resolved > 0) {
            logId = resolved
            if (target.logId == null) target.logId = resolved
          }
        } catch {
          if (!isCurrent()) return
        }
      }
    }
    if (logId == null) {
      ElMessage.warning('缺少日志记录，无法重新生成诊断报告；请重新上传日志后再试')
      finishIdle()
      return
    }
    if (!isCurrent()) return

    if (!state.prev) state.prev = diagnosticSnapshot(target)
    setSending(chatId, true)
    setLoadingPhase(chatId, 'analyzing')
    target.status = 'pending'
    target.errorMessage = ''
    target.error_message = null
    target.content = ''
    target.sources = []
    target.thinking = { text: '正在重新生成诊断报告…', elapsed: 0, active: true }
    if (target._dbId != null) {
      chatApi.updateMessage(chatId, target._dbId, {
        status: 'pending', content: '', error_message: null, sources: [],
      }).catch(() => { })
    }
    const model = opts.model ?? modelForChat(chatId)
    const previousQuestion = String((msgs && idx > 0 && msgs[idx - 1]?.role === 'user' ? msgs[idx - 1].content : '') || '')
    const userQuery = opts.userQuery ?? (String(target._lastUserQuery || '') || previousQuestion)
    const queued = await chatApi.runAnalysisAsync(logId, model || undefined, userQuery || undefined, { sessionId: chatId, requestId: newRequestId() })
    if (!isCurrent()) return
    const analysisId = Number(queued?.data?.id)
    if (!Number.isFinite(analysisId) || analysisId <= 0) throw new Error('分析任务创建失败')
    target.analysisId = analysisId
    if (target._dbId != null) {
      chatApi.updateMessage(chatId, target._dbId, { analysis_id: analysisId, status: 'pending' }).catch(() => { })
    }
    const detail = await waitForAnalysis(analysisId, (text) => {
      if (!isCurrent()) return
      if (target.thinking) target.thinking.text = text
    })
    if (!isCurrent()) return
    await applyAnalysisResult(chatId, target, detail)
    if (!isCurrent()) return
    finishIdle()
  } catch (e: any) {
    if (!isCurrent()) return
    const msgText = isAnalysisCancelledError(e) ? `分析已取消：${formatApiError(e)}` : `分析失败：${formatApiError(e)}`
    await markAnalysisFailed(chatId, target, msgText)
    if (!isCurrent()) return
    finishIdle()
  }
}

function stopChatStream(chatId: number) {
  invalidateDiagnosticRuns(chatId, true)
  activeStreams.get(chatId)?.abort()
  setSending(chatId, false)
  setLoadingPhase(chatId, 'idle')
}
function setSending(chatId: number, on: boolean) {
  if (on) sendingChatIds.add(chatId)
  else sendingChatIds.delete(chatId)
}

const loadingPhase = computed<LoadingPhase>(() => loadingPhases.get(currentChatId.value) ?? 'idle')
const isSending = computed(() => sendingChatIds.has(currentChatId.value))
const messages = computed<any[]>(() => messagesByChat.get(currentChatId.value) ?? [])

// 多对话并行提问配置（后台管理 → 系统配置 → 系统参数）
const chatConcurrency = reactive({ parallelEnabled: true, maxParallel: 3 })
function effectiveParallelLimit(): number {
  return chatConcurrency.parallelEnabled ? Math.max(1, chatConcurrency.maxParallel) : 1
}
async function loadChatConcurrencyConfig() {
  try {
    const { data } = await adminApi.getSystemConfig()
    if (data) {
      chatConcurrency.parallelEnabled = data.parallel_chat_enabled ?? true
      chatConcurrency.maxParallel = Math.max(1, data.max_parallel_chats ?? 3)
    }
  } catch { /* 加载失败保持默认值 */ }
}

// 按 createdAt 升序排列，使用 ID 去重（而非内容去重）
const displayMessages = computed(() => {
  const seen = new Set<string>()
  const sorted = [...messages.value]
    .filter(m => {
      // 使用消息 ID 去重，而不是内容哈希
      // 这样即使内容相同，只要是不同的消息实例也能正常显示
      if (seen.has(m.id)) return false
      seen.add(m.id)
      return true
    })
    .sort((a, b) => (a.createdAt || 0) - (b.createdAt || 0))

  // 编辑重发 = 从该提问处开新分支：新版本之后的旧对话不再属于当前分支。
  // 版本项上记的 `truncates`（编辑时刻）就是分界：比它更早创建的后续消息属于旧分支，
  // 只有切回旧版本时才显示（与 DeepSeek 网页版一致）。
  const cuts: Array<{ boundary: number; cutAt: number }> = []
  sorted.forEach((m, i) => {
    if (m.role !== 'user') return
    const version = m.versions?.[m.activeVersion ?? 0]
    const cutAt = Number(version?.truncates || 0)
    if (!cutAt) return
    const boundary = sorted[i + 1]?.role === 'assistant' ? i + 1 : i
    cuts.push({ boundary, cutAt })
  })
  if (!cuts.length) return sorted

  return sorted.filter((m, idx) => {
    const at = m.createdAt || 0
    return !cuts.some(c => idx > c.boundary && at <= c.cutAt)
  })
})
const messageIds = new Set<string>()

const attachedFiles = ref<FileAttachment[]>([])
const attachedImages = ref<ImageAttachment[]>([])
// ── 上传限额（服务端公开配置；失败时退回保守默认并提示） ──────
const uploadPolicy = reactive<UploadPolicy>(fallbackUploadPolicy())
const uploadPolicyFallback = ref(false)
let uploadPolicyRequestToken = 0

async function loadUploadPolicy() {
  const token = ++uploadPolicyRequestToken
  try {
    const policy = await getUploadPolicy()
    if (token !== uploadPolicyRequestToken) return
    Object.assign(uploadPolicy, policy)
    uploadPolicyFallback.value = false
  } catch (e) {
    if (token !== uploadPolicyRequestToken) return
    // 拉取失败：退回保守默认，UI 明示“非服务端当前值”，并保留重试（下次事件/刷新）
    Object.assign(uploadPolicy, fallbackUploadPolicy())
    uploadPolicyFallback.value = true
    console.warn('[upload-policy] load failed, using conservative defaults:', e)
  }
}
function handleUploadPolicyUpdated() { void loadUploadPolicy() }

/** 诊断任务中心（抽屉关闭时仍在轮询）emit 的服务端全局计数：活跃真实任务与未读。 */
function handleTaskCenterState(payload: { activeCount: number; unreadCount: number }): void {
  taskActiveCount.value = Math.max(0, Math.trunc(Number(payload?.activeCount) || 0))
  taskUnreadCount.value = Math.max(0, Math.trunc(Number(payload?.unreadCount) || 0))
}

function firstQueryString(value: unknown): string {
  if (Array.isArray(value)) return firstQueryString(value[0])
  return typeof value === 'string' ? value.trim() : ''
}

/** 打开跨设备交接接收弹窗；不传参数（工具栏入口）时清空上一次深链预填的交接码。 */
function openHandoffDialog(handoffId = '', code = ''): void {
  handoffInitialId.value = String(handoffId || '').slice(0, 64)
  handoffInitialCode.value = String(code || '').slice(0, 64)
  handoffVisible.value = true
}

async function resolveMobileEvidenceAnalysis(analysisId: number): Promise<any | null> {
  try {
    return await waitForAnalysis(analysisId, undefined, 180_000)
  } catch (e: any) {
    mobileEvidenceNotice.value = `现场日志诊断上下文未就绪：${e?.message || '加载失败'}。仍可带着截图与识别文本提问`
    return null
  }
}

/**
 * 把移动证据（同浏览器接力或跨设备交接领取）落入“新对话草稿”：
 * 只复用已上传 ID 与最终文本（校对后的 OCR 优先），不重复上传、不伪造识别结果。
 */
function applyMobileEvidence(parsed: MobilePendingEvidence, opts: { replaceDraft?: boolean } = {}): void {
  mobileEvidence.value = parsed
  mobileEvidenceNotice.value = ''
  mobileEvidenceDraft.value = buildMobileEvidenceDraft(parsed)
  if (opts.replaceDraft || !inputText.value.trim()) inputText.value = mobileEvidenceDraft.value
  // 交接后从全新对话开始，避免把现场材料带进上一段无关会话。
  currentChatId.value = 0
  removeActiveChatId()
  resetBranches()
  const analysisLog = [...parsed.items].reverse().find(item => item.kind === 'log' && item.analysisId)
  mobileAnalysisRequest = analysisLog?.analysisId
    ? resolveMobileEvidenceAnalysis(analysisLog.analysisId)
    : Promise.resolve(null)
}

/** 读取移动现场入口交接的数据；只复用已上传 ID，不重复上传或伪造识别结果。 */
function loadMobileEvidenceFromStorage(): boolean {
  const parsed = readStoredMobileEvidence()
  if (!parsed) {
    clearStoredMobileEvidence()
    return false
  }
  applyMobileEvidence(parsed)
  return true
}

/** 桌面端“领取并接收”成功：以交接材料与 OCR 摘要开新对话草稿。 */
function onHandoffReceived(payload: MobileHandoffReceivedPayload): void {
  if (!payload?.evidence) return
  applyMobileEvidence(payload.evidence, { replaceDraft: true })
  // 领取内容只存在当前页面内存草稿中；不写入同浏览器接力键，避免刷新后重复带入旧会话
  clearStoredMobileEvidence()
  ElMessage.success('已领取跨设备交接，材料已填入新对话草稿；确认问题后发送即可开始分析。')
}

function dismissMobileEvidence() {
  clearStoredMobileEvidence()
  mobileEvidence.value = null
  mobileEvidenceNotice.value = ''
  mobileAnalysisRequest = null
  if (inputText.value === mobileEvidenceDraft.value) inputText.value = ''
  mobileEvidenceDraft.value = ''
}

function consumeMobileEvidence() {
  clearStoredMobileEvidence()
  mobileEvidence.value = null
  mobileEvidenceNotice.value = ''
  mobileAnalysisRequest = null
  mobileEvidenceDraft.value = ''
}

function currentChat(): ChatRecord | undefined {
  return recentChats.value.find(c => c.id === currentChatId.value)
}
const currentChatModel = computed(() => currentChat()?.model || '')
/** 指定会话实际绑定的模型（用于后台继续处理已切走的会话）。 */
function modelForChat(chatId: number): string {
  return boundModelFor(recentChats.value.find(c => c.id === chatId) as any, selectedModel.value)
}
/** TU-M1：当前会话绑定的模型优先于“新会话默认选择”。 */
const activeModel = computed(() => boundModelFor(currentChat() as any, selectedModel.value))
const favoritesVisible = ref(false)
const taskCenterVisible = ref(false)
// 诊断任务全局状态：由 TaskCenterDrawer 关闭时仍轮询并 emit state-change（来自后端 active_count/unread_count）
const taskActiveCount = ref(0)
const taskUnreadCount = ref(0)
const handoffVisible = ref(false)
const handoffInitialId = ref('')
const handoffInitialCode = ref('')
const evidenceVisible = ref(false)
const evidenceMessageId = ref<number | string | null>(null)
const exportVisible = ref(false)
const exportScope = ref<'session' | 'last' | 'selected'>('session')
const exportSelectedIds = ref<string[]>([])
const suggestedTitles = reactive(new Map<number, string>())
const dismissedSuggestions = reactive(new Set<number>())
const mobileEvidence = ref<MobilePendingEvidence | null>(null)
const mobileEvidenceDraft = ref('')
const mobileEvidenceNotice = ref('')
let mobileAnalysisRequest: Promise<any | null> | null = null
const mobileEvidenceImageIds = computed(() => mobileEvidence.value?.imageIds || [])
const mobileEvidenceLogs = computed(() => (mobileEvidence.value?.items || []).filter(item => item.kind === 'log'))
const currentSuggestedTitle = computed(() => {
  const id = currentChatId.value
  if (!id || dismissedSuggestions.has(id)) return ''
  return suggestedTitles.get(id) || ''
})
const queueActiveCount = computed(() => uploadQueueState.items.filter(i => ['pending', 'uploading', 'verifying', 'queued_parse', 'analyzing'].includes(i.status)).length)
const sendImageConfirm = reactive({ visible: false, count: 0 })
const showUserMenu = ref(false)
const showSettings = ref(false)
const showHelp = ref(false)

// ── 分支管理 ────────────────────────────────────────────────
const { state: branchState, currentBranch, branchCount, createBranch, switchBranch, getBranches, reset: resetBranches, deleteBranch: removeBranch } = useChatBranch()

const branchList = computed(() => getBranches())
const currentBranchId = computed(() => branchState.currentBranchId)

function onBranchSwitch(branchId: string) {
  const saved = switchBranch(branchId)
  if (saved) {
    setChatMessages(currentChatId.value, saved)
    saved.forEach((m: any) => messageIds.add(m.id))
  }
}

function onBranchDelete(branchId: string) {
  removeBranch(branchId)
}

const recentChats = ref<ChatRecord[]>([])
const searchChatQuery = ref('')
const SESSION_META_KEY = 'dsh_session_meta_v1'
const sessionMetaByChat = reactive<Record<string, SessionMeta>>((() => {
  try { return JSON.parse(localStorage.getItem(SESSION_META_KEY) || '{}') || {} } catch { return {} }
})())
function persistSessionMeta() {
  try { localStorage.setItem(SESSION_META_KEY, JSON.stringify(sessionMetaByChat)) } catch { /* quota */ }
}
function rememberSessionMeta(chatId: number, question?: string, answer?: string, attachments: string[] = []) {
  if (!chatId) return
  const next = buildSessionMeta(question, answer, attachments)
  const prev = sessionMetaByChat[String(chatId)]
  sessionMetaByChat[String(chatId)] = {
    device: next.device || prev?.device,
    fault: next.fault || prev?.fault,
    question: next.question || prev?.question,
    summary: next.summary || prev?.summary,
    attachments: next.attachments?.length ? next.attachments : prev?.attachments,
  }
  persistSessionMeta()
}
/** 首答后刷新检索元数据，并给出可采纳的启发式标题建议（不自动改名）。 */
function refreshSessionDiscovery(chatId: number) {
  const msgs = messagesByChat.get(chatId) || []
  const userMsgs = msgs.filter((m: any) => m.role === 'user')
  const answers = msgs.filter((m: any) => m.role === 'assistant' && m.content && !m.thinking?.active
    && m.status !== 'failed' && !String(m.content).startsWith('❌'))
  const user = [...userMsgs].reverse().find((m: any) => String(m.content || '').trim())
  const answer = [...answers].pop()
  if (!user) return
  const attachments = (user.files || []).map((f: any) => f.name).filter(Boolean)
  rememberSessionMeta(chatId, user.content, answer?.content, attachments)
  if (answers.length === 1 && userMsgs.length <= 1 && !dismissedSuggestions.has(chatId)) {
    suggestedTitles.set(chatId, suggestSessionTitle(user.content, answer?.content, attachments))
  }
}
const filteredChats = computed(() => {
  return filterChatsByMeta(recentChats.value, sessionMetaByChat, searchChatQuery.value)
})
const chatMenu = reactive({ visible: false, x: 0, y: 0, chatId: 0 })
const sidebarRef = ref<InstanceType<typeof ChatSidebar>>()
const chatMenuChat = computed(() => recentChats.value.find(c => c.id === chatMenu.chatId))

const msgListRef = ref<InstanceType<typeof ChatMessageList>>()
const inputAreaRef = ref<InstanceType<typeof ChatInputArea>>()

const isUploading = computed(() => attachedFiles.value.some(f => f.status === 'uploading'))
const analysisMode = computed<'chat' | 'diagnose'>(() => attachedFiles.value.length > 0 ? 'diagnose' : 'chat')
const userName = computed(() => userStore.userName)
const userInitial = computed(() => userName.value.charAt(0).toUpperCase())
const isAdmin = computed(() => userStore.isAdmin)

// ── 我的反馈抽屉（只读，仅本人；数据由后端 /feedbacks/mine 按认证身份过滤）──
const myFeedbackVisible = ref(false)

// ── UI Actions ────────────────────────────────────────────────

function onSearchChats(query: string) { searchChatQuery.value = query }
function toggleSearch() { /* 搜索框切换由 ChatSidebar 内部处理 */ }
function navigateTo(path: string) { router.push(path) }
function openKnowledge(source: { id?: number }) {
  router.push(source.id ? `/knowledge?document=${source.id}` : '/knowledge')
}
async function onModelChange(model: string) {
  const chat = currentChat()
  const hasMessages = !!currentChatId.value && displayMessages.value.length > 0
  const decision = decideModelChange(hasMessages, activeModel.value, model)
  if (decision.sessionOnly && chat) {
    if (!decision.shouldPersist) return
    const previousModel = chat.model
    chat.model = model
    if (decision.notice) {
      // ElMessage.info 在个别测试/旧版 Element Plus mock 中不存在，降级为 warning 提示。
      const info = (ElMessage as any).info
      if (typeof info === 'function') info(decision.notice)
      else ElMessage.warning(decision.notice)
    }
    try {
      await chatApi.updateSession(chat.id, { model })
    } catch (e: any) {
      chat.model = previousModel
      ElMessage.error('更新当前会话模型失败：' + formatApiError(e))
    }
    return
  }
  selectedModel.value = model
  localStorage.setItem('selectedModel', model)
  if (chat && currentChatId.value) {
    chat.model = model
    // 测试 mock 可能返回 undefined（而非 Promise），统一包一层再 catch。
    Promise.resolve(chatApi.updateSession(chat.id, { model }) as any).catch(() => { /* 新会话尚未发送，失败不阻断 */ })
  }
}

function fillInputFromAction(text: string) {
  inputText.value = text
  nextTick(() => {
    const ta = document.querySelector('.msg-textarea') as HTMLTextAreaElement | null
    ta?.focus()
  })
}
function openEvidenceDrawer(msg: any) {
  if (!currentChatId.value || msg?._dbId == null) {
    ElMessage.info('该回答尚未保存到会话，暂时无法打开引用证据')
    return
  }
  evidenceMessageId.value = msg._dbId
  evidenceVisible.value = true
}
function sendActionAsNewMessage(text: string) {
  fillInputFromAction(text)
  // 仅面向 AI 的快捷草稿（例如排查清单/继续追问）会发出 send：用户明确点击“发送给 AI”后，作为下一条用户消息发送。
  // 客户可读回复是外发草稿，不经过此路径。
  nextTick(() => { void sendMessage() })
}
function openExportDialog(scopeOrMsg?: 'session' | 'last' | 'selected' | any) {
  if (scopeOrMsg && typeof scopeOrMsg === 'object') {
    // 回答上的“导出”：只导出这一条回答，但带上它对应的提问（与“最近回答”的配对规则一致），
    // 这样交付物里的问题/回答才自洽；无法定位提问时只导出回答本身，不猜、不补造。
    const list = displayMessages.value
    exportScope.value = 'selected'
    const targetKey = messageExportId(scopeOrMsg)
    // 优先按对象身份定位（列表传入的就是 displayMessages 中的消息）；找不到时再按导出 ID 匹配
    let idx = list.findIndex((m: any) => m === scopeOrMsg)
    if (idx < 0) idx = list.findIndex((m: any) => messageExportId(m) === targetKey)
    const entry: any = idx >= 0 ? list[idx] : scopeOrMsg
    const id = messageExportId(entry)
    const ids: string[] = id ? [id] : []
    if (idx >= 0 && (entry?.role ?? scopeOrMsg?.role) === 'assistant') {
      for (let i = idx - 1; i >= 0; i--) {
        if (list[i]?.role === 'user') {
          const qid = messageExportId(list[i])
          if (qid && qid !== id) ids.unshift(qid)
          break
        }
      }
    }
    exportSelectedIds.value = ids
  } else {
    exportScope.value = scopeOrMsg || 'session'
    exportSelectedIds.value = []
  }
  exportVisible.value = true
}
function handleFavoriteChanged() { /* 收藏抽屉打开时会重新拉取，状态按消息本地集合同步 */ }
function citeFavorite(text: string) {
  inputText.value = `${text}${inputText.value ? '\n' + inputText.value : ''}`
  favoritesVisible.value = false
  fillInputFromAction(inputText.value)
}
function selectChatFromTask(id: number) {
  taskCenterVisible.value = false
  if (!id) return
  selectChat(id)
}
function researchFromEvidence(text: string) {
  inputText.value = `请根据以下引用线索重新检索并核实：${text || '引用已失效，请重新检索相关证据'}`
  evidenceVisible.value = false
  fillInputFromAction(inputText.value)
}
async function acceptSuggestedTitle() {
  const id = currentChatId.value
  const title = currentSuggestedTitle.value
  if (!id || !title) return
  await applySessionTitle(id, title)
  suggestedTitles.delete(id)
}
async function editSuggestedTitle() {
  const id = currentChatId.value
  const suggestion = currentSuggestedTitle.value
  if (!id) return
  try {
    const { value } = await ElMessageBox.prompt('编辑会话标题', '继续编辑标题', {
      inputValue: suggestion, confirmButtonText: '保存', cancelButtonText: '取消',
      inputValidator: (v: string) => (v && v.trim().length > 0 ? true : '标题不能为空'),
    })
    if (value) { await applySessionTitle(id, value.trim()); suggestedTitles.delete(id) }
  } catch { /* cancelled */ }
}
function dismissSuggestedTitle() {
  if (currentChatId.value) dismissedSuggestions.add(currentChatId.value)
}
async function applySessionTitle(chatId: number, title: string) {
  const old = recentChats.value.find(c => c.id === chatId)
  const oldTitle = old?.title
  if (old) old.title = title
  try {
    await chatApi.updateSession(chatId, { title })
    sortChats()
  } catch (e: any) {
    if (old && oldTitle) old.title = oldTitle
    ElMessage.error('保存标题失败：' + formatApiError(e))
  }
}

async function handleUserAction(action: 'settings' | 'help' | 'logout') {
  switch (action) {
    case 'settings': showSettings.value = true; break
    case 'logout': await userStore.logout(); router.push('/login'); break
    case 'help': showHelp.value = true; break
  }
}

async function changePwd() {
  try {
    const { value } = await ElMessageBox.prompt(
      '请输入新密码（至少12位，含大小写字母+数字+特殊字符）',
      '修改密码',
      {
        inputType: 'password',
        inputValidator: (v: string) => {
          if (!v) return '密码不能为空'
          if (v.length < 12) return '密码至少12位'
          return true
        },
      },
    )
    if (!value) return
    // 调用后端更新密码
    const currentUser = userStore.user
    const userId = currentUser?.id
    if (!userId) {
      ElMessage.error('无法获取用户信息，请重新登录')
      return
    }
    try {
      await adminApi.updateUser(userId, { password: value })
      ElMessage.success('密码修改成功')
    } catch (err: any) {
      ElMessage.error('修改失败: ' + (err.response?.data?.detail || err.message))
    }
  } catch { /* cancelled */ }
}

async function clearData() {
  try {
    await ElMessageBox.confirm('确定清除所有对话？对话将从列表中移除。', '确认', { type: 'warning' })
    await Promise.all(recentChats.value.map(c => chatApi.deleteSession(c.id).catch(e => console.warn('[clearData] delete session failed:', c.id, e))))
    recentChats.value = []
    messagesByChat.clear()
    loadingPhases.clear()
    sendingChatIds.clear()
    lastAnalysisByChat.clear()
    pendingClarificationByChat.clear()
    currentChatId.value = 0
    ElMessage.success('已清除')
    showSettings.value = false
  } catch { /* cancelled */ }
}

// ── Session Management ────────────────────────────────────────

const sessionsLoading = ref(false)

/** 加载侧栏会话列表；返回是否成功（失败不代表会话不存在，不可据此清理恢复状态） */
async function loadSessions(): Promise<boolean> {
  sessionsLoading.value = true
  try {
    const { data } = await chatApi.listSessions()
    recentChats.value = (data.items || []).map((s: any) => ({
      id: s.id,
      title: s.title || '新对话',
      model: s.model,
      pinned: !!s.is_pinned,
      updatedAt: s.updated_at || s.created_at,
    }))
    return true
  } catch {
    recentChats.value = []
    return false
  } finally {
    sessionsLoading.value = false
  }
}

/** 会话有新消息后刷新更新时间并重排（最近对话：最新在前） */
/** 置顶优先，其余按最近更新时间倒序 */
function sortChats() {
  recentChats.value = [...recentChats.value].sort((a, b) => {
    const pinDiff = Number(!!b.pinned) - Number(!!a.pinned)
    if (pinDiff) return pinDiff
    return new Date(b.updatedAt || 0).getTime() - new Date(a.updatedAt || 0).getTime()
  })
}

function touchChat(chatId: number) {
  const chat = recentChats.value.find(c => c.id === chatId)
  if (!chat) return
  chat.updatedAt = new Date().toISOString()
  sortChats()
}

async function newChat() {
  currentChatId.value = 0
  removeActiveChatId()
  inputText.value = ''
  attachedFiles.value = []
  resetBranches()
  router.push('/chat')
}

async function selectChat(id: number, options: { navigate?: boolean; silent?: boolean } = {}) {
  // navigate=false：仅恢复消息（刷新页面时），不改变当前路由——
  // 否则在知识库页刷新会被强制跳回 /chat。
  // silent=true：自动恢复场景，失败时不打断用户。
  const { navigate = true, silent = false } = options
  // 已有完整本地消息时跳过；刷新后 messages 为空，必须重新拉取。
  if (id === currentChatId.value && messages.value.length > 0) {
    if (navigate) router.push('/chat')
    return
  }
  // 该对话已有本地消息（含正在后台流式输出的）：直接切换，保留进行中的输出
  if (messagesByChat.has(id)) {
    currentChatId.value = id
    setActiveChatId(id)
    if (navigate) router.push('/chat')
    await nextTick()
    setTimeout(() => msgListRef.value?.scrollToBottom?.(), 150)
    return
  }

  try {
    setLoadingPhase(id, 'sending')
    const { data } = await chatApi.getMessages(id)
    const msgs = Array.isArray(data) ? data : []

    if (import.meta.env.DEV) console.log(`[selectChat] id=${id} loaded ${msgs.length} messages`, msgs)

    currentChatId.value = id
    const loadedSession = recentChats.value.find((c: any) => c.id === id)
    setChatMessages(id, msgs.map((m: any) => {
      // 编辑重发的版本历史：展示 active_version 对应的版本内容
      const hasVersions = !!(m.versions && m.versions.length)
      const activeIdx = hasVersions ? (m.active_version ?? m.versions.length - 1) : 0
      const activeVersion = hasVersions ? m.versions[activeIdx] : null
      const msg: any = {
        id: m.id.toString(),
        role: m.role,
        content: activeVersion?.content ?? (m.content || ''),
        createdAt: m.created_at ? new Date(m.created_at).getTime() : Date.now(),
        files: extractFiles(m),
        sources: activeVersion?.sources ?? m.sources ?? [],
        // 每条回答的实际模型：优先当前版本自带的 model，其次消息行顶层 model
        model: activeVersion?.model ?? m.model ?? undefined,
        // 历史消息/版本未记录模型时，导出固定回退到“加载时会话绑定的模型”。
        // 不能等到切换当前会话模型后再回退，否则历史回答会被误标成新模型。
        _legacyModelFallback: m.role === 'assistant' && !(activeVersion?.model ?? m.model) ? loadedSession?.model : undefined,
        // 历史提问附带的截图 id：由 UserImageStrip 按 id 取原图回显
        imageIds: Array.isArray(m.image_ids) && m.image_ids.length ? m.image_ids : undefined,
        _persisted: true,
        _dbId: m.id,
        versions: hasVersions ? m.versions : undefined,
        activeVersion: hasVersions ? activeIdx : undefined,
        status: m.status || 'ok',
        errorMessage: m.error_message || '',
        // 兼容两种字段形态：优先 camelCase，其次后端 API JSON 实际返回的 snake_case
        analysisId: m.analysisId ?? m.analysis_id ?? undefined,
        logId: m.logId ?? m.log_id ?? undefined,
        requestId: m.request_id ?? undefined,
        _lastUserQuery: '',
      }

      // 恢复持久化的思考过程数据；展开/收起默认态由 ChatMessageList 统一决定（完成后默认收起，可点开复查）
      const thinkingData = activeVersion?.thinking ?? m.thinking
      if (m.role === 'assistant' && thinkingData) {
        msg.thinking = {
          text: thinkingData.text || '',
          elapsed: thinkingData.elapsed || 0,
          active: false
        }
      }

      return msg
    }))
    msgs.forEach((m: any) => messageIds.add(m.id.toString()))
    setActiveChatId(id)
    // 用已加载的消息摘要填充侧栏检索缓存，不为搜索再发 N+1 请求。
    const loadedMsgs = messagesByChat.get(id) || []
    const lastQuestion = [...loadedMsgs].reverse().find((m: any) => m.role === 'user')
    const lastAnswer = [...loadedMsgs].reverse().find((m: any) => m.role === 'assistant' && m.content)
    if (lastQuestion) {
      rememberSessionMeta(id, lastQuestion.content, lastAnswer?.content, (lastQuestion.files || []).map((f: any) => f.name))
    }

    // 刷新/切换回来时恢复上次未完成的分析（pending），避免“问题在、回答没了”
    void resumeSessionAnalysis(id)

    if (navigate) router.push('/chat')
    setLoadingPhase(id, 'idle')

    // 等待DOM更新后滚动到底部。用可选方法调用而非直接调用：消息列表组件在
    // 加载失败/被测试桩替换时不一定会暴露 scrollToBottom，直接调用会在定时器里
    // 抛出一个无人接的 TypeError（不影响界面，但会污染测试输出）。
    await nextTick()
    setTimeout(() => {
      const list = msgListRef.value as { scrollToBottom?: () => void } | null
      if (typeof list?.scrollToBottom === 'function') list.scrollToBottom()
    }, 150)
  } catch (err: any) {
    console.error('[selectChat] error:', err)
    if (err?.response?.status === 404) {
      // 会话已被删除或不属于当前用户：清理失效状态并回退到新对话，不打扰用户
      messagesByChat.delete(id)
      pendingClarificationByChat.delete(id)
      removeActiveChatId()
      if (currentChatId.value === id) {
        currentChatId.value = 0
      }
      setLoadingPhase(id, 'idle')
      loadSessions().catch(() => { })
      if (!silent) ElMessage.warning('上次对话已不存在，已为你开启新对话')
      return
    }
    ElMessage.error('加载对话失败: ' + (err.response?.data?.detail || err.message))
    setLoadingPhase(id, 'idle')
  }
}

function extractFiles(m: any): MsgAttachment[] | undefined {
  if (m.role !== 'user') return undefined
  const match = m.content.match(/\[上传文件:\s*(.+?)\]/)
  if (!match) return undefined
  return match[1].split(/,\s*/).map((entry: string) => {
    const sizeMatch = entry.match(/^(.+?)\s*\((.+?)\)$/)
    const name = sizeMatch ? sizeMatch[1].trim() : entry.trim()
    const sizeStr = sizeMatch ? sizeMatch[2] : '0 B'
    const size = parseFloat(sizeStr) * (sizeStr.includes('KB') ? 1024 : sizeStr.includes('MB') ? 1048576 : 1) || 0
    return { name, size, type: name.split('.').pop() || 'log' }
  })
}

function openChatMenu(e: MouseEvent, chat: ChatRecord) {
  chatMenu.visible = true
  chatMenu.x = e.clientX - 8
  chatMenu.y = e.clientY + 4
  chatMenu.chatId = chat.id
}

function closeChatMenu() { chatMenu.visible = false }

/** 重命名：不弹框，直接让侧栏对应条目进入内联编辑 */
function renameChat() {
  const id = chatMenu.chatId
  closeChatMenu()
  sidebarRef.value?.startRename(id)
}

/** 侧栏内联重命名提交 */
async function onRenameChat(id: number, title: string) {
  const chat = recentChats.value.find(c => c.id === id)
  const prevTitle = chat?.title
  if (chat) chat.title = title
  try {
    await chatApi.updateSession(id, { title })
    sortChats()
    if (suggestedTitles.get(id) === title) suggestedTitles.delete(id)
  } catch (e: any) {
    if (chat && prevTitle !== undefined) chat.title = prevTitle
    ElMessage.error('重命名失败: ' + (e?.response?.data?.detail || e?.message))
  }
}

/** 置顶/取消置顶：置顶会话单独成组，取消后回到原日期分组 */
async function pinChat() {
  const chat = recentChats.value.find(c => c.id === chatMenu.chatId)
  closeChatMenu()
  if (!chat) return
  const next = !chat.pinned
  chat.pinned = next
  sortChats()
  try {
    await chatApi.updateSession(chat.id, { is_pinned: next })
    ElMessage.success(next ? '已置顶' : '已取消置顶')
  } catch (e: any) {
    chat.pinned = !next
    sortChats()
    ElMessage.error('操作失败: ' + (e?.response?.data?.detail || e?.message))
  }
}

/**
 * 会话菜单“导出”：与顶部“导出交付…”/回答“导出…”统一进入 ExportDialog。
 * 不再维护第二套旧版即时下载格式（选择范围、交付包、PDF、剥离思考/工具日志均由 ExportDialog 负责）。
 */
async function exportChat() {
  const chatId = chatMenu.chatId
  closeChatMenu()
  if (!chatId || !recentChats.value.some(c => c.id === chatId)) return
  // 非当前会话：先真正切换（加载该会话消息/抬头），成功后才打开导出，避免导出到别的会话内容
  if (chatId !== currentChatId.value) {
    await selectChat(chatId)
  }
  if (currentChatId.value !== chatId) return
  openExportDialog('session')
}

async function deleteChat() {
  try {
    await ElMessageBox.confirm('删除后该对话将从列表中移除', '确认删除', {
      confirmButtonText: '删除该对话', cancelButtonText: '取消', type: 'warning',
    })
    await chatApi.deleteSession(chatMenu.chatId)
    recentChats.value = recentChats.value.filter(c => c.id !== chatMenu.chatId)
    messagesByChat.delete(chatMenu.chatId)
    loadingPhases.delete(chatMenu.chatId)
    sendingChatIds.delete(chatMenu.chatId)
    lastAnalysisByChat.delete(chatMenu.chatId)
    pendingClarificationByChat.delete(chatMenu.chatId)
    if (currentChatId.value === chatMenu.chatId) {
      currentChatId.value = 0
      removeActiveChatId()
    }
  } catch { /* cancelled */ }
  closeChatMenu()
}

// ── File Handling ─────────────────────────────────────────────

// 上传限制全部来自服务端 policy（见 uploadPolicy / upload-policy-updated）
function normalizeExtensions(list: string[] | undefined): string[] {
  const seen = new Set<string>()
  for (const raw of list || []) {
    let ext = String(raw || '').trim().toLowerCase()
    if (!ext) continue
    if (!ext.startsWith('.')) ext = '.' + ext
    seen.add(ext)
  }
  return [...seen]
}

function fileExtensionOf(name: string): string {
  const base = String(name || '').trim()
  const dot = base.lastIndexOf('.')
  return dot > 0 ? base.slice(dot).toLowerCase() : ''
}

function allowedChatExtensions(): string[] {
  return normalizeExtensions(uploadPolicy.accepted_chat_extensions)
}

function allowedScreenshotTypes(): string[] {
  return (uploadPolicy.accepted_screenshot_types || []).map(t => String(t || '').toLowerCase())
}

/** 校验聊天附件（扩展名大小写不敏感 + 大小上限）；通过返回 null */
function filePolicyError(file: File): string | null {
  const exts = allowedChatExtensions()
  const ext = fileExtensionOf(file.name)
  if (!ext || !exts.includes(ext)) {
    return `不支持的文件类型 "${file.name}"，仅支持 ${exts.join('、') || '（配置暂不可用）'}`
  }
  const maxBytes = Number(uploadPolicy.max_upload_bytes) || 0
  if (maxBytes > 0 && file.size > maxBytes) {
    return `文件 "${file.name}" 超过 ${uploadPolicy.max_upload_mb}MB 限制，无法添加`
  }
  return null
}

/** 校验截图（MIME 白名单 + 单张大小上限）；通过返回 null */
function screenshotPolicyError(file: File): string | null {
  const types = allowedScreenshotTypes()
  const type = String(file.type || '').toLowerCase()
  if (!type || !types.includes(type)) {
    return `不支持的截图类型 "${file.type || file.name || '未知'}"，仅支持 ${types.join('、') || '（配置暂不可用）'}`
  }
  const maxBytes = Number(uploadPolicy.max_image_bytes) || 0
  if (maxBytes > 0 && file.size > maxBytes) {
    return `截图 "${file.name || '截图'}" 超过 ${uploadPolicy.max_image_size_mb}MB 限制，已跳过`
  }
  return null
}

/** 截图上传 + 识别：识别文本落到后端 chat_images，发送时按 id 绑定会话 */
async function onImageInput(files: File[]) {
  const maxImages = Math.max(1, Number(uploadPolicy.max_chat_images) || 5)
  const roomAtStart = maxImages - attachedImages.value.length
  if (roomAtStart <= 0) {
    ElMessage.warning(`最多 ${maxImages} 张截图，请先移除已有截图再添加`)
    return
  }
  let acceptedCount = 0
  let overflow = false
  for (const file of files) {
    if (acceptedCount >= roomAtStart) {
      overflow = true
      break
    }
    const invalid = screenshotPolicyError(file)
    if (invalid) {
      ElMessage.warning(invalid)
      continue
    }
    acceptedCount++
    const id = `${Date.now()}-${Math.random().toString(36).slice(2, 8)}`
    attachedImages.value.push({
      id,
      file,
      name: file.name || '截图',
      previewUrl: URL.createObjectURL(file),
      status: 'uploading',
    })
    const target = () => attachedImages.value.find(i => i.id === id)
    try {
      const { data } = await chatApi.uploadChatImage(file, currentChatId.value || undefined)
      const item = target()
      if (!item) continue
      item.imageId = data.id
      item.path = data.recognize_path || undefined
      item.text = data.text || ''
      item.status = data.status === 'succeeded' ? 'done' : 'error'
      if (data.status !== 'succeeded') item.error = data.error_message || '识别失败'
    } catch (e: any) {
      const item = target()
      if (item) {
        item.status = 'error'
        item.error = formatApiError(e)
      }
    }
  }
  if (overflow) {
    ElMessage.warning(`最多 ${maxImages} 张截图，本次仅保留前 ${roomAtStart} 张，请移除后再添加`)
  }
}

function removeImage(id: string) {
  const idx = attachedImages.value.findIndex(i => i.id === id)
  if (idx < 0) return
  URL.revokeObjectURL(attachedImages.value[idx].previewUrl)
  attachedImages.value.splice(idx, 1)
}

function moveImage(id: string, delta: -1 | 1) {
  const idx = attachedImages.value.findIndex(i => i.id === id)
  const next = idx + delta
  if (idx < 0 || next < 0 || next >= attachedImages.value.length) return
  const list = [...attachedImages.value]
  const [item] = list.splice(idx, 1)
  list.splice(next, 0, item)
  attachedImages.value = list
}

/** 真正重新上传图像并调用 OCR；不伪造后端“重新识别”端点。 */
async function reRecognizeImage(id: string) {
  const item = attachedImages.value.find(i => i.id === id)
  if (!item || item.status === 'uploading') return
  item.status = 'uploading'
  item.error = undefined
  item.lowConfidence = undefined
  try {
    const { data } = await chatApi.uploadChatImage(item.file, currentChatId.value || undefined)
    const target = attachedImages.value.find(i => i.id === id)
    if (!target) return
    target.imageId = data.id
    target.path = data.recognize_path || undefined
    target.text = data.text || ''
    target.correctedText = ''
    target.proofreadSaved = false
    target.status = data.status === 'succeeded' ? 'done' : 'error'
    if (data.status !== 'succeeded') target.error = data.error_message || '识别失败'
  } catch (e: any) {
    const target = attachedImages.value.find(i => i.id === id)
    if (target) { target.status = 'error'; target.error = formatApiError(e) }
  }
}

function unresolvedForSend(img: ImageAttachment): boolean {
  const recognized = String(img.correctedText ?? img.text ?? '').trim()
  const low = img.lowConfidence || img.status !== 'done' || recognized.length < 8
  if (img.status !== 'done' || !img.imageId) return true
  return !!low && !img.proofreadSaved
}
function focusProofreadFromConfirm() {
  sendImageConfirm.visible = false
  nextTick(() => {
    document.querySelector('.proofread-panel')?.scrollIntoView({ block: 'nearest', behavior: 'smooth' })
    ;(document.querySelector('.proofread-panel textarea') as HTMLTextAreaElement | null)?.focus()
  })
}
function confirmSendAnyway() {
  sendImageConfirm.visible = false
  sendMessage({ skipImageConfirm: true })
}

function onFileInput(e: Event) {
  const t = e.target as HTMLInputElement
  if (t.files) {
    for (let i = 0; i < t.files.length; i++) {
      const f = t.files[i]
      const invalid = filePolicyError(f)
      if (invalid) {
        ElMessage.warning(invalid)
        continue
      }
      attachedFiles.value.push({
        id: Date.now().toString() + i,
        file: f,
        name: f.name,
        progress: 0,
        status: 'pending',
      })
    }
  }
  t.value = ''
  syncUploadQueue(attachedFiles.value, attachedImages.value, {
    chatId: currentChatId.value || undefined, queryText: inputText.value, prune: true,
  })
}

function removeFile(id: string) {
  attachedFiles.value = attachedFiles.value.filter(f => f.id !== id)
  syncUploadQueue(attachedFiles.value, attachedImages.value, {
    chatId: currentChatId.value || undefined, queryText: inputText.value, prune: true,
  })
}

async function retryQueuedUpload(queueId: string) {
  const rec = getQueuedRaw(queueId)
  if (!rec) return
  if (rec.kind === 'image') {
    const img = rec.raw as ImageAttachment
    if (img && !img.file) return
    incrementQueueRetry(queueId)
    await reRecognizeImage(img.id)
    return
  }
  const fa = rec.raw as FileAttachment
  if (!fa || !rec.chatId) {
    ElMessage.warning('原会话信息已丢失，请重新选择文件后发送')
    return
  }
  if (fa.status === 'uploading' || fa.status === 'parsing') return
  incrementQueueRetry(queueId)
  fa.status = 'pending'
  fa.error = undefined
  fa.progress = 0
  try {
    await waitWhileUploadPaused()
    if (rec.chatId === currentChatId.value) setLoadingPhase(rec.chatId, 'uploading')
    await processFiles([fa], rec.queryText || fa.name, rec.chatId)
    finishUploadQueueBatch([fa])
  } catch (e: any) {
    markQueueFailure(queueId, formatApiError(e))
  } finally {
    if (rec.chatId === currentChatId.value) setLoadingPhase(rec.chatId, 'idle')
  }
}

function removeQueuedItem(queueId: string) {
  const rec = getQueuedRaw(queueId)
  if (rec) {
    if (rec.kind === 'image') {
      attachedImages.value = attachedImages.value.filter(i => i.id !== (rec.raw as ImageAttachment).id)
    } else if (!(rec as any).activeRun) {
      attachedFiles.value = attachedFiles.value.filter(f => f.id !== (rec.raw as FileAttachment).id)
    }
  }
  dismissQueueItem(queueId)
}

/**
 * 通过一次性的隐藏 file input 让用户重新选择刷新后丢失句柄的原文件；取消（cancel 事件）返回 null。
 * 不覆盖输入区现有文件选择逻辑；只在用户点击上传队列里的“重新选择文件”时临时创建并移除。
 */
function pickReselectFile(accept?: string): Promise<File | null> {
  return new Promise((resolve) => {
    if (typeof document === 'undefined') { resolve(null); return }
    const input = document.createElement('input')
    input.type = 'file'
    if (accept) input.accept = accept
    input.style.position = 'fixed'
    input.style.left = '-9999px'
    input.setAttribute('aria-hidden', 'true')
    input.tabIndex = -1
    let settled = false
    const cleanup = () => {
      input.removeEventListener('change', onChange)
      input.removeEventListener('cancel', onCancel)
      input.remove()
    }
    const finish = (file: File | null) => {
      if (settled) return
      settled = true
      cleanup()
      resolve(file)
    }
    const onChange = () => finish(input.files && input.files[0] ? input.files[0] : null)
    const onCancel = () => finish(null)
    input.addEventListener('change', onChange)
    input.addEventListener('cancel', onCancel)
    document.body.appendChild(input)
    input.click()
  })
}

/**
 * 上传队列“重新选择文件”：刷新/失败后队列条目缺少 File 句柄时，按原文件名与大小让用户重选原文件，
 * 校验通过后用新句柄替换旧失败条目并走既有真实上传/重试链路。
 * 已完整上传的日志仍由既有自动找回逻辑处理（本函数只处理无句柄的失败条目）。
 */
async function handleUploadReselect(request: UploadReselectRequest): Promise<void> {
  const item = uploadQueueState.items.find((i) => i.id === request.id)
  if (!item || item.status === 'completed') return
  if (getQueuedRaw(request.id)) {
    // 句柄已在内存中恢复（例如重复点击）：直接走原重试
    void retryQueuedUpload(request.id)
    return
  }
  const picked = await pickReselectFile(request.kind === 'image' ? 'image/*' : undefined)
  if (!picked) return
  const sizeMismatch = Number(item.size) > 0 && Number(picked.size) !== Number(item.size)
  if (picked.name !== item.name || sizeMismatch) {
    ElMessage.warning(`所选文件「${picked.name}」与原队列条目「${item.name}」（${formatSizeStr(item.size)}）不一致，请重新选择同一个文件。`)
    return
  }
  if (request.kind === 'image') {
    const invalid = screenshotPolicyError(picked)
    if (invalid) { ElMessage.warning(invalid); return }
    const maxImages = Math.max(1, Number(uploadPolicy.max_chat_images) || 5)
    if (attachedImages.value.length >= maxImages) {
      ElMessage.warning(`最多 ${maxImages} 张截图，请先移除已有截图再重新选择`)
      return
    }
    // 旧条目只有元数据、没有句柄：移除后用新句柄真实上传并 OCR，新截图会进入输入区带校对面板
    dismissQueueItem(request.id)
    attachedImages.value = attachedImages.value.filter((img) => img.name !== item.name)
    await onImageInput([picked])
    return
  }
  const invalid = filePolicyError(picked)
  if (invalid) { ElMessage.warning(invalid); return }
  const chatId = item.chatId || currentChatId.value || 0
  if (!chatId) {
    ElMessage.warning('原会话信息已丢失，暂时无法从队列续传；请在输入区重新选择该文件并发送。')
    return
  }
  dismissQueueItem(request.id)
  attachedFiles.value = attachedFiles.value.filter((f) => f.name !== item.name)
  const fa: FileAttachment = {
    id: `${Date.now()}-${Math.random().toString(36).slice(2, 8)}`,
    file: picked,
    name: picked.name,
    progress: 0,
    status: 'pending',
  }
  attachedFiles.value.push(fa)
  syncUploadQueue(attachedFiles.value, attachedImages.value, {
    chatId, queryText: inputText.value, prune: true,
  })
  await retryQueuedUpload(`file:${fa.id}`)
}

watch([attachedFiles, attachedImages], ([files, images]) => {
  for (const img of images) {
    if (img.proofreadSaved && img.correctedText != null) {
      const corrected = img.correctedText.trim()
      if (img.text !== corrected) img.text = corrected
      if (corrected.length >= 8) img.lowConfidence = false
    }
  }
  syncUploadQueue(files, images, {
    chatId: currentChatId.value || undefined, queryText: inputText.value, prune: true,
  })
}, { deep: true })

const previewVisible = ref(false)
const previewContent = ref('')
const previewName = ref('')

async function previewFile(f: MsgAttachment) {
  previewName.value = f.name
  previewContent.value = '加载中...'
  previewVisible.value = true

  const found = attachedFiles.value.find(af => af.name === f.name)
  if (found) {
    const reader = new FileReader()
    reader.onload = (e) => {
      previewContent.value = (e.target?.result as string) || '无法读取文件内容'
    }
    reader.readAsText(found.file.slice(0, 50000))
  } else {
    previewContent.value = '该附件已不在当前会话中，无法预览。'
  }
}

// ── Chat / Send Message ──────────────────────────────────────

async function sendMessage(options: { skipImageConfirm?: boolean } = {}) {
  const text = inputText.value.trim()
  const files = [...attachedFiles.value]
  if (!text) return

  let chatId = currentChatId.value
  // 并发保护：同一对话内防止快速连击重复触发
  if (sendingChatIds.has(chatId)) return
  // 多对话并行限制（后台管理 → 系统配置 → 系统参数）
  const limit = effectiveParallelLimit()
  if (sendingChatIds.size >= limit) {
    ElMessage.warning(
      chatConcurrency.parallelEnabled
        ? `最多支持 ${limit} 个对话同时提问，请等待进行中的对话完成`
        : '已有对话正在提问（系统未开启多对话并行提问）',
    )
    return
  }
  // 上传/识别中禁止发送（按钮已禁用，这里再做一次兜底）
  if (attachedFiles.value.some(f => f.status === 'uploading')) {
    ElMessage.warning('文件上传中，请等待上传完成后再发送')
    return
  }
  if (attachedImages.value.some(i => i.status === 'uploading')) {
    ElMessage.warning('截图识别中，请等待识别完成后再发送')
    return
  }
  const unresolvedImages = attachedImages.value.filter(unresolvedForSend)
  if (unresolvedImages.length > 0 && !options.skipImageConfirm) {
    sendImageConfirm.count = unresolvedImages.length
    sendImageConfirm.visible = true
    return
  }
  // 发送前按最新的服务端策略再校验一次（防止选完文件后策略被更新）
  const maxImagesNow = Math.max(1, Number(uploadPolicy.max_chat_images) || 5)
  const mobileForSend = mobileEvidence.value
  const mobileImageIdsForSend = mobileForSend?.imageIds || []
  if (attachedImages.value.length + mobileImageIdsForSend.length > maxImagesNow) {
    ElMessage.error(`最多 ${maxImagesNow} 张截图，请移除多余截图${mobileImageIdsForSend.length ? '或移动现场材料' : ''}后再发送`)
    return
  }
  for (const fa of attachedFiles.value) {
    const invalid = filePolicyError(fa.file)
    if (invalid) {
      ElMessage.error(invalid)
      return
    }
  }
  for (const img of attachedImages.value) {
    const invalid = screenshotPolicyError(img.file)
    if (invalid) {
      ElMessage.error(invalid)
      return
    }
  }
  const runModel = activeModel.value
  const mobileAnalysisPromiseForSend = mobileForSend ? mobileAnalysisRequest : null
  const mobileHasAnalysis = !!mobileForSend?.items.some(item => item.kind === 'log' && item.analysisId)
  setSending(chatId, true)

  const isNewChat = !chatId
  const imageIds = [...attachedImages.value
    .filter(i => i.status === 'done' && i.imageId)
    .map(i => i.imageId as number), ...mobileImageIdsForSend]
  const proofreadTexts = attachedImages.value
    .map((i, idx) => ({ idx: idx + 1, text: String(i.correctedText ?? i.text ?? '').trim() }))
    .filter(i => i.text)
    .map(i => `图${i.idx}：${i.text}`)
  const queuedImages = [...attachedImages.value]
  detachUploadQueue(files, queuedImages, chatId || 0, text)
  inputText.value = ''
  attachedFiles.value = []
  queuedImages.forEach(i => URL.revokeObjectURL(i.previewUrl))
  attachedImages.value = []
  try {
    if (isNewChat) {
      try {
        const { data: s } = await chatApi.createSession(text.slice(0, 30) || '新对话', runModel)
        setSending(chatId, false)
        chatId = s.id
        setSending(chatId, true)
        ensureChatMessages(s.id)
        currentChatId.value = s.id
        setActiveChatId(s.id)
        recentChats.value.unshift({ id: s.id, title: s.title || text.slice(0, 30), model: s.model || runModel, pinned: false, updatedAt: s.updated_at || s.created_at })
        // 新会话创建后把活跃上传队列关联到真实会话，供失败任务重试
        detachUploadQueue(files, queuedImages, chatId, text)
      } catch (e: any) {
        console.error('[sendMessage] create session failed:', e?.response?.data?.detail || e?.message || e)
        ElMessage.warning('创建会话失败，请重试')
        if (mobileForSend && !inputText.value.trim()) inputText.value = mobileEvidenceDraft.value
        if (files.length) finishUploadQueueBatch(files)
        return
      }
    }

    if (mobileForSend) consumeMobileEvidence()
    if (mobileForSend && mobileAnalysisPromiseForSend) {
      const mobileAnalysis = await mobileAnalysisPromiseForSend
      if (mobileAnalysis?.log_id) {
        lastAnalysisByChat.set(chatId, mobileAnalysis)
      } else if (mobileHasAnalysis) {
        ElMessage.info('现场日志的诊断上下文暂未就绪，已先携带截图与识别信息提问')
      }
    }

    const attachments: MsgAttachment[] = files.map(f => ({
      name: f.name,
      size: f.file.size,
      type: f.file.type || f.name.split('.').pop() || '',
    }))

    const fileTag = files.length
      ? `[上传文件: ${files.map(f => `${f.name} (${formatSizeStr(f.file.size)})`).join(', ')}]`
      : ''
    const proofreadBlock = proofreadTexts.length ? `\n[截图校对文本：${proofreadTexts.join('；')}]` : ''
    const userMsg = fileTag ? `${text}${proofreadBlock}\n${fileTag}` : `${text}${proofreadBlock}`
    const userMsgObj = addMessage('user', userMsg, attachments, chatId, imageIds)

    // 用户消息先持久化，确保刷新后 selectChat 能恢复完整历史（含截图）
    if (chatId) {
      try {
        const { data: saved } = await chatApi.saveMessage(
          chatId, 'user', userMsg, undefined, undefined, undefined, undefined,
          imageIds.length ? imageIds : undefined,
        )
        if (saved?.id != null && userMsgObj) userMsgObj._dbId = saved.id
      } catch {
        ElMessage.warning('用户消息保存失败，刷新后可能无法恢复')
      }
      touchChat(chatId)
    }

    if (files.length > 0) {
      setLoadingPhase(chatId, 'uploading')
      await processFiles(files, userMsg, chatId)
      refreshSessionDiscovery(chatId)
    } else if (pendingClarificationByChat.get(chatId)) {
      setLoadingPhase(chatId, 'analyzing')
      await reanalyzeWithClarification(userMsg, chatId)
      refreshSessionDiscovery(chatId)
    } else if (userMsg) {
      setLoadingPhase(chatId, 'streaming')
      await streamChat(userMsg, chatId, undefined, imageIds)
      refreshSessionDiscovery(chatId)
    }
  } catch (e: any) {
    addMessage('assistant', `❌ 失败：${formatApiError(e)}`, undefined, chatId)
  } finally {
    if (files.length) finishUploadQueueBatch(files)
    setLoadingPhase(chatId, 'idle')
    setSending(chatId, false)
  }
}

/** 附件澄清后：用户补充信息，自动用上次日志重新分析 */
async function reanalyzeWithClarification(text: string, chatId: number) {
  const pending = pendingClarificationByChat.get(chatId)
  if (!pending) return
  const runModel = modelForChat(chatId)
  const started = Date.now()
  const id = started.toString()
  messageIds.add(id)
  const msgs = ensureChatMessages(chatId)
  msgs.push({
    id,
    role: 'assistant',
    content: '',
    createdAt: started,
    model: runModel,
    thinking: { elapsed: 0, active: true, text: '正在结合补充信息重新分析…' },
    sources: [] as ChatSource[],
  })
  const msg = msgs[msgs.length - 1]
  try {
    const res = await chatApi.runAnalysis(pending.logId, runModel, text)
    const analysisId = res.data.id
    // 与内存消息同步持久化关联，刷新后仍能凭 analysisId/logId 识别为诊断报告
    msg.analysisId = analysisId
    msg.logId = pending.logId
    const detail = (await chatApi.getAnalysisResult(analysisId)).data
    lastAnalysisByChat.set(chatId, detail)
    const response = detail.diagnosis_markdown || detail.summary || '分析完成'
    msg.content = response
    msg.sources = detail.sources || detail.knowledge_sources || detail.references || []
    msg.model = detail.model || msg.model || runModel
    msg.thinking.active = false
    msg.thinking.elapsed = Math.max(1, Math.round((Date.now() - started) / 1000))
    if (detail.needs_clarification && (detail.questions || []).length) {
      msg.clarification = detail.questions
      pendingClarificationByChat.set(chatId, { logId: pending.logId, questions: detail.questions })
    } else {
      pendingClarificationByChat.delete(chatId)
    }
    await chatApi.saveMessage(chatId, 'assistant', response, msg.sources, {
      text: msg.thinking.text,
      elapsed: msg.thinking.elapsed,
    }, undefined, undefined, undefined, {
      model: msg.model,
      analysis_id: analysisId,
      log_id: pending.logId,
    }).then(({ data: saved }) => { if (saved?.id != null) msg._dbId = saved.id }).catch(() => { })
  } catch (e: any) {
    msg.content = `❌ 分析失败：${formatApiError(e)}`
    msg.thinking.active = false
  } finally {
    if (currentChatId.value === chatId) msgListRef.value?.scrollToBottom?.()
  }
}

/** 轮询异步分析任务状态，直到 completed / failed / 超时。
 *  阶段进度由后端 "[进度] …" summary 实时上报，驱动思维链展示 Agent 真实进度。 */
function waitForAnalysis(
  analysisId: number,
  onProgress?: (text: string) => void,
  timeoutMs = 540_000,
): Promise<any> {
  return pollAnalysis(chatApi, analysisId, { onProgress, timeoutMs })
}

/** 预处理进度轮询的停止函数，按 logId 存放（分析结束即停） */
const ingestStops = new Map<number, () => void>()

/** 大文件走分片上传的阈值与分片大小：以服务端上传策略为准（默认 8MiB） */
function uploadChunkThresholdBytes(): number {
  return Number(uploadPolicy.max_chunk_size_bytes)
    || Number(uploadPolicy.max_chunk_size_mb) * 1024 * 1024
    || 8 * 1024 * 1024
}
/** 单请求上传的超时与“无进度”上限 */
const UPLOAD_TIMEOUT_MS = 120000
const UPLOAD_STALL_MS = 60000

function newRequestId(): string {
  try {
    const c = globalThis.crypto as any
    if (c?.randomUUID) return c.randomUUID()
  } catch { /* ignore */ }
  return `${Date.now()}-${Math.random().toString(36).slice(2, 10)}`
}

/** 上传单个日志：小文件直传，大文件分片（断点续传），返回后端 log id。
 *  requestId 是幂等键：服务端同一 request_id 只会产生一条日志。 */
async function uploadLogFile(fa: FileAttachment, text: string, requestId: string, chatId: number): Promise<number> {
  const file = fa.file
  if (file.size > uploadChunkThresholdBytes()) {
    const fingerprint = `${fa.name}:${file.size}:${file.lastModified}`
    const init = await chatApi.initChunkedUpload({
      filename: fa.name,
      size: file.size,
      description: text,
      fingerprint,
      request_id: requestId,
    })
    const uploadId: string = init.data.upload_id
    savePendingUpload(chatId, {
      requestId, fileName: fa.name, size: file.size, fingerprint, uploadId,
    })
    const chunkSize = Number(init.data.chunk_size) || uploadChunkThresholdBytes()
    const total = Number(init.data.total_chunks) || Math.ceil(file.size / chunkSize)
    const received = new Set<number>((init.data.received || []).map((n: any) => Number(n)))
    for (let index = 0; index < total; index++) {
      if (received.has(index)) continue
      const start = index * chunkSize
      const blob = file.slice(start, Math.min(file.size, start + chunkSize))
      await chatApi.uploadChunk(uploadId, index, blob, (percent) => {
        fa.progress = Math.min(99, Math.round(((index + percent / 100) / total) * 100))
      })
    }
    const done = await chatApi.completeChunkedUpload(uploadId)
    fa.progress = 100
    return Number(done.data?.id)
  }
  const fd = new FormData()
  fd.append('file', file)
  fd.append('description', text)
  fd.append('request_id', requestId)

  // 单请求上传：120s 总超时 + 60s 无进度中止，避免页面无限等待
  const controller = new AbortController()
  let lastProgressAt = Date.now()
  const watchdog = window.setInterval(() => {
    if (Date.now() - lastProgressAt > UPLOAD_STALL_MS) {
      controller.abort()
    }
  }, 5000)
  const startedAt = Date.now()
  try {
    const resp = await client.post('/logs/upload', fd, {
      timeout: UPLOAD_TIMEOUT_MS,
      signal: controller.signal,
      onUploadProgress: (e) => {
        lastProgressAt = Date.now()
        fa.progress = e.total ? Math.round((e.loaded / e.total) * 100) : Math.min(99, fa.progress + 1)
      },
    })
    console.info(`[upload] ${fa.name} ok in ${Date.now() - startedAt}ms request_id=${requestId}`)
    return Number(resp.data?.id)
  } catch (e: any) {
    if (controller.signal.aborted) {
      console.warn(`[upload] ${fa.name} stalled for ${UPLOAD_STALL_MS}ms, aborted request_id=${requestId}`)
      throw new Error(`上传 ${Math.round(UPLOAD_STALL_MS / 1000)} 秒没有进度，已自动中止，请重试`)
    }
    console.warn(`[upload] ${fa.name} failed after ${Date.now() - startedAt}ms request_id=${requestId}`, e)
    throw e
  } finally {
    window.clearInterval(watchdog)
  }
}

/** 上传失败/恢复失败时提示用户重新选择文件（由 ChatInputArea 打开文件选择器） */
function handleReupload(msg: any) {
  const name = msg?.files?.[0]?.name
  ElMessage.info(name ? `请重新选择日志文件：${name}` : '请选择要重新上传的日志文件')
  inputAreaRef.value?.openFilePicker?.()
}

function pendingUploadKey(chatId: number) {
  return `dsh:pendingUpload:${chatId}`
}

/** 记录“上传进行中”的本地锚点：刷新后可据此续传或找回日志 */
function savePendingUpload(chatId: number, rec: {
  requestId: string
  fileName: string
  size: number
  fingerprint: string
  uploadId?: string
}) {
  try {
    localStorage.setItem(pendingUploadKey(chatId), JSON.stringify({ ...rec, startedAt: Date.now() }))
  } catch { /* ignore quota/private mode */ }
}

function loadPendingUpload(chatId: number): any {
  try {
    const raw = localStorage.getItem(pendingUploadKey(chatId))
    return raw ? JSON.parse(raw) : null
  } catch { return null }
}

function clearPendingUpload(chatId: number) {
  try { localStorage.removeItem(pendingUploadKey(chatId)) } catch { /* ignore */ }
}

/** 刷新恢复：没有 log_id 时按 upload_id / request_id 找回服务端已存在的日志 */
async function recoverUploadedLog(chatId: number, pending: any): Promise<number | null> {
  const rec = loadPendingUpload(chatId)
  const requestId = pending?.requestId || rec?.requestId
  if (rec?.uploadId) {
    try {
      const { data } = await chatApi.getChunkedUploadStatus(rec.uploadId)
      const total = Number(data.total_chunks || 0)
      const received = Number(data.received_count || 0)
      if (total > 0 && received >= total) {
        const done = await chatApi.completeChunkedUpload(rec.uploadId)
        const id = Number(done.data?.id)
        if (id) return id
      }
    } catch (e) {
      console.warn('[resume] chunked upload status failed:', e)
    }
  }
  if (requestId) {
    try {
      const { data } = await chatApi.getLogByRequest(requestId)
      if (data?.id) return Number(data.id)
    } catch { /* not found */ }
  }
  return null
}

/** 把分析结果渲染成回答文本（与 processFiles 原逻辑一致） */
function analysisResponseText(detail: any, name?: string): string {
  return detail.diagnosis_markdown || [
    `## ${name || '日志'} 的诊断结果`,
    '',
    '### 诊断摘要',
    detail.summary || '分析完成',
    '',
    '### 根因分析',
    detail.root_cause || '根因待确认',
    '',
    `诊断置信度：**${((detail.confidence || 0) * 100).toFixed(0)}%**`,
    '',
    '### 建议措施',
    ...(detail.next_steps || []).map((s: string, i: number) => `${i + 1}. ${s}`),
  ].join('\n')
}

/** 轮询分析完成后把结果写回本地消息 + 数据库 */
async function applyAnalysisResult(
  chatId: number,
  msg: any,
  detail: any,
  faName?: string,
): Promise<void> {
  const sources = detail.sources || detail.knowledge_sources || detail.references || []
  const response = analysisResponseText(detail, faName)
  // 真实模型：优先分析结果里的 model，其次该消息已有值，最后用发起时选择的模型
  msg.model = detail.model || msg.model || activeModel.value
  msg.content = response
  msg.sources = sources
  msg.status = 'ok'
  msg.errorMessage = ''
  if (detail.needs_clarification && (detail.questions || []).length) {
    msg.clarification = detail.questions
    pendingClarificationByChat.set(chatId, { logId: msg.logId, questions: detail.questions })
  } else {
    pendingClarificationByChat.delete(chatId)
  }
  msg.thinking.active = false
  const thinkingData = {
    text: msg.thinking.text,
    elapsed: msg.thinking.elapsed,
  }
  if (msg._dbId != null) {
    await chatApi.updateMessage(chatId, msg._dbId, {
      content: response,
      sources,
      model: msg.model,
      thinking: thinkingData,
      status: 'ok',
      error_message: '',
    }).catch((e: any) => console.warn('[applyAnalysisResult] update failed:', e))
  } else {
    await chatApi.saveMessage(chatId, 'assistant', response, sources, thinkingData, undefined, undefined, undefined, {
      status: 'ok',
      analysis_id: msg.analysisId ?? null,
      log_id: msg.logId ?? null,
      model: msg.model,
    }).then(({ data: saved }) => { if (saved?.id != null) msg._dbId = saved.id }).catch(() => { })
  }
}

/** 标记分析失败并落库（刷新后仍能看到失败态与重试按钮） */
async function markAnalysisFailed(chatId: number, msg: any, errorText: string): Promise<void> {
  msg.status = 'failed'
  msg.errorMessage = errorText
  msg.content = ''
  msg.thinking.active = false
  if (msg._dbId != null) {
    await chatApi.updateMessage(chatId, msg._dbId, {
      content: '',
      status: 'failed',
      error_message: errorText,
      thinking: { text: msg.thinking.text, elapsed: msg.thinking.elapsed },
    }).catch(() => { })
  } else {
    await chatApi.saveMessage(chatId, 'assistant', '', undefined, {
      text: msg.thinking.text,
      elapsed: msg.thinking.elapsed,
    }, undefined, undefined, undefined, {
      status: 'failed',
      error_message: errorText,
      analysis_id: msg.analysisId ?? null,
      log_id: msg.logId ?? null,
    }).then(({ data: saved }) => { if (saved?.id != null) msg._dbId = saved.id }).catch(() => { })
  }
}

const resumingSessions = new Set<number>()

/**
 * 进入会话时恢复未完成的分析：
 * - 末条 assistant 为 pending：查会话最近分析任务，继续轮询/拉结果；
 * - 分析任务已丢失：标记 failed，用户可点「重试」重跑（log_id 还在消息行上）。
 */
async function resumeSessionAnalysis(chatId: number) {
  if (resumingSessions.has(chatId)) return
  const list = messagesByChat.get(chatId)
  if (!list || !list.length) return
  let pending: any = null
  for (let i = list.length - 1; i >= 0; i--) {
    const m = list[i]
    if (m.role === 'assistant' && m.status === 'pending') { pending = m; break }
    // 跳过失败/成功的历史消息
    if (m.role === 'assistant') break
    if (m.role === 'user') break
  }
  if (!pending) {
    // 兼容旧数据：末条是带附件的提问、后面没有任何回答（旧版本不落失败态）
    const last = list[list.length - 1]
    if (!last || last.role !== 'user' || !(last.files && last.files.length)) return
    pending = {
      id: `recover-${Date.now()}`,
      role: 'assistant',
      content: '',
      createdAt: Date.now(),
      status: 'pending',
      thinking: { text: '', elapsed: 0, active: true },
      sources: [],
    }
    list.push(pending)
  }
  resumingSessions.add(chatId)
  try {
    setLoadingPhase(chatId, 'analyzing')
    pending.thinking = pending.thinking || { text: '', elapsed: 0, active: true }
    pending.thinking.active = true
    if (!pending.thinking.text) pending.thinking.text = '正在恢复上次分析…'

    // 1) 没有 log_id：说明上次卡在上传阶段。先按 upload_id / request_id 找回日志；
    //    找不回则明确提示重新上传，而不是“服务端没有任务记录”。
    if (!pending.logId) {
      const recovered = await recoverUploadedLog(chatId, pending)
      if (!recovered) {
        await markAnalysisFailed(chatId, pending, '上次上传未完成，请重新上传日志')
        return
      }
      pending.logId = recovered
      if (pending._dbId != null) {
        chatApi.updateMessage(chatId, pending._dbId, {
          log_id: recovered, status: 'pending',
        }).catch(() => { /* ignore */ })
      }
      clearPendingUpload(chatId)
      console.info(`[resume] recovered upload for chat ${chatId} -> log ${recovered}`)
    }

    let analysis: any = null
    try {
      const { data } = await chatApi.getSessionAnalysis(chatId)
      analysis = data?.analysis || null
    } catch (e) {
      console.warn('[resumeSessionAnalysis] query failed:', e)
    }

    // 2) 页面可能死在「上传成功 → 建分析任务」之间：有 log_id 但没有任务就补建
    if (!analysis && pending.logId) {
      const prevUser = [...list].reverse().find((m: any) => m.role === 'user')
      const query = String(prevUser?.content || '').replace(/\n?\[上传文件:.*?\]/g, '').trim()
      const queued = await chatApi.runAnalysisAsync(pending.logId, modelForChat(chatId), query, {
        requestId: newRequestId(),
        sessionId: chatId,
      })
      analysis = { id: queued.data?.id, status: queued.data?.status || 'pending' }
      pending.analysisId = analysis.id
      if (pending._dbId != null) {
        chatApi.updateMessage(chatId, pending._dbId, {
          analysis_id: analysis.id, status: 'pending',
        }).catch(() => { /* ignore */ })
      }
      console.info(`[resume] recreated analysis ${analysis.id} for log ${pending.logId}`)
    }

    if (!analysis) {
      await markAnalysisFailed(chatId, pending, '上次分析未完成（服务端没有任务记录），可点击重试')
      return
    }

    pending.analysisId = analysis.id
    if (analysis.status === 'completed') {
      const detail = (await chatApi.getAnalysisResult(analysis.id)).data
      await applyAnalysisResult(chatId, pending, detail)
    } else if (analysis.status === 'failed') {
      await markAnalysisFailed(chatId, pending, analysis.error_message || '分析失败')
    } else if (analysis.status === 'cancelled' || analysis.status === 'canceled') {
      await markAnalysisFailed(chatId, pending, analysis.error_message || '分析已取消，可点击重试')
    } else {
      const detail = await waitForAnalysis(analysis.id, (text) => {
        if (!pending.thinking.text.includes(text)) {
          pending.thinking.text = pending.thinking.text
            ? `${pending.thinking.text}\n${text}` : text
        }
        pending.thinking.elapsed = Math.max(1, Math.round((Date.now() - Date.parse(pending.created_at || '')) / 1000)) || pending.thinking.elapsed
      })
      if (detail) await applyAnalysisResult(chatId, pending, detail)
    }
  } catch (e: any) {
    await markAnalysisFailed(
      chatId,
      pending,
      isAnalysisCancelledError(e) ? `分析已取消：${formatApiError(e)}` : `恢复分析失败：${formatApiError(e)}`,
    )
  } finally {
    resumingSessions.delete(chatId)
    setLoadingPhase(chatId, 'idle')
    if (currentChatId.value === chatId) msgListRef.value?.scrollToBottom?.()
  }
}

/** 失败消息上的「重试分析」：沿用原 log_id 重新建任务并轮询（与诊断报告重新生成共用同一处理器） */
async function handleRetryAnalysis(msg: any) {
  const chatId = currentChatId.value
  if (!chatId) return
  if (!isDiagnosticMessage(msg) && diagnosticLogIdOf(msg) == null && Number(msg?.analysisId ?? msg?.analysis_id) <= 0) {
    ElMessage.warning('缺少日志记录，无法重试；请重新上传日志')
    return
  }
  const list = messagesByChat.get(chatId) || []
  const idx = list.findIndex((m: any) => m.id === msg.id)
  const prevUser = idx > 0
    ? [...list.slice(0, idx)].reverse().find((m: any) => m.role === 'user')
    : null
  const query = String(prevUser?.content || '').replace(/\n?\[上传文件:.*?\]/g, '').trim()
  await rerunDiagnosticMessage(chatId, msg, { userQuery: query })
}

async function processFiles(files: FileAttachment[], text: string, chatId: number) {
  setLoadingPhase(chatId, 'uploading')
  const runModel = modelForChat(chatId)
  const queryText = text.replace(/\n?\[上传文件:.*?\]/g, '').trim()
  const prepared: any[] = []

  // 串行处理每个文件：先落「上传意图」，再上传；任一步失败都写失败态
  for (const fa of files) {
    fa.status = 'uploading'
    const requestId = newRequestId()
    const startedAt = Date.now()
    const pId = `pending-${startedAt}-${Math.random().toString(36).slice(2, 6)}`
    messageIds.add(pId)
    const chatMsgs = ensureChatMessages(chatId)
    chatMsgs.push({
      id: pId,
      role: 'assistant',
      content: '',
      createdAt: startedAt,
      model: runModel,
      status: 'pending',
      requestId,
      thinking: { elapsed: 0, active: true, text: '正在读取日志文件并提取关键事件…' },
      sources: [] as ChatSource[],
    })
    const processingMsg = chatMsgs[chatMsgs.length - 1]

    // 关键：上传前先把 pending 意图落库（带 request_id）。即使上传响应丢失、
    // 页面被刷新，刷新后也能凭 request_id 找回日志，或明确提示“上传未完成”。
    try {
      const { data: saved } = await chatApi.saveMessage(
        chatId, 'assistant', '', undefined, undefined, undefined, undefined, undefined,
        { status: 'pending', request_id: requestId },
      )
      if (saved?.id != null) processingMsg._dbId = saved.id
    } catch (e) {
      console.warn('[processFiles] save upload intent failed:', e)
    }

    savePendingUpload(chatId, {
      requestId,
      fileName: fa.name,
      size: fa.file.size,
      fingerprint: `${fa.name}:${fa.file.size}:${fa.file.lastModified}`,
    })

    try {
      const logId = await uploadLogFile(fa, text, requestId, chatId)
      if (!logId || logId <= 0) throw new Error(`服务器返回了无效的日志ID: ${logId}`)
      fa.status = 'parsing'
      processingMsg.logId = logId
      if (processingMsg._dbId != null) {
        chatApi.updateMessage(chatId, processingMsg._dbId, {
          log_id: logId, request_id: requestId, status: 'pending',
        }).catch(() => { /* 失败态已在下方兜底 */ })
      }
      clearPendingUpload(chatId)
      ingestStops.set(
        logId,
        watchIngestProgress(
          logId,
          (id) => client.get(`/logs/${id}/ingest-status`).then((r) => r.data),
          (progress) => {
            fa.ingest = progress
            if (progress.failed) {
              fa.status = 'error'
              fa.error = `预处理失败（${progress.stage || '未知阶段'}）`
            }
          },
        ),
      )
      prepared.push({ fa, logId, msg: processingMsg, queryText })
    } catch (e: any) {
      // 上传失败但服务端可能已建日志（响应在客户端丢失）：按 request_id 兜底找回
      let recoveredLogId: number | null = null
      try {
        const { data: found } = await chatApi.getLogByRequest(requestId)
        if (found?.id) recoveredLogId = Number(found.id)
      } catch { /* not found */ }

      if (recoveredLogId) {
        console.info(`[processFiles] recovered lost upload ${fa.name} -> log ${recoveredLogId}`)
        fa.status = 'parsing'
        processingMsg.logId = recoveredLogId
        if (processingMsg._dbId != null) {
          chatApi.updateMessage(chatId, processingMsg._dbId, {
            log_id: recoveredLogId, status: 'pending',
          }).catch(() => { /* ignore */ })
        }
        clearPendingUpload(chatId)
        prepared.push({ fa, logId: recoveredLogId, msg: processingMsg, queryText })
        continue
      }

      clearPendingUpload(chatId)
      const errText = `上传 \`${fa.name}\` 失败：${formatApiError(e)}`
      await markAnalysisFailed(chatId, processingMsg, errText)
      fa.status = 'error'
      fa.error = formatApiError(e)
    }
  }

  if (prepared.length === 0) {
    setLoadingPhase(chatId, 'idle')
    return
  }

  setLoadingPhase(chatId, 'analyzing')

  // 并发执行所有分析（沿用上传阶段已建好的消息对象）
  await Promise.allSettled(
    prepared.map(async (item: any) => {
      const { fa, logId, msg: processingMsg, queryText: itemQuery } = item
      const analysisStartedAt = Number(processingMsg.createdAt) || Date.now()
      const seenPhases = new Set<string>()
      const updateThinking = (thinkingText: string) => {
        if (!seenPhases.has(thinkingText)) {
          seenPhases.add(thinkingText)
          const prev = processingMsg.thinking?.text || ''
          processingMsg.thinking.text = prev ? `${prev}\n${thinkingText}` : thinkingText
        }
        processingMsg.thinking.elapsed = Math.max(
          1, Math.round((Date.now() - analysisStartedAt) / 1000),
        )
        if (currentChatId.value === chatId) msgListRef.value?.scrollToBottom?.()
      }

      try {
        updateThinking('正在解析日志并提取关键错误片段…')
        const requestId = newRequestId()
        const queued = await chatApi.runAnalysisAsync(logId, runModel, itemQuery, {
          requestId,
          sessionId: chatId,
        })
        const analysisId = queued.data?.id
        if (!analysisId) throw new Error('分析任务创建失败')
        processingMsg.analysisId = analysisId
        if (processingMsg._dbId != null) {
          chatApi.updateMessage(chatId, processingMsg._dbId, {
            analysis_id: analysisId, log_id: logId, status: 'pending',
          }).catch(() => { /* ignore */ })
        }
        updateThinking('知识库检索中…')

        const detail = await waitForAnalysis(analysisId, updateThinking)
        if (detail) {
          lastAnalysisByChat.set(chatId, detail)
          processingMsg.thinking.elapsed = Math.max(
            1, Math.round((Date.now() - analysisStartedAt) / 1000),
          )
          await applyAnalysisResult(chatId, processingMsg, detail, fa.name)
          fa.status = 'done'
          ingestStops.get(logId)?.()
          ingestStops.delete(logId)
        }
      } catch (e: any) {
        const errText = isAnalysisCancelledError(e)
          ? `分析 \`${fa.name}\` 已取消：${formatApiError(e)}`
          : `分析 \`${fa.name}\` 失败：${formatApiError(e)}`
        processingMsg.thinking.elapsed = Math.max(
          1, Math.round((Date.now() - analysisStartedAt) / 1000),
        )
        await markAnalysisFailed(chatId, processingMsg, errText)
        fa.status = 'error'
        fa.error = e.response?.data?.detail || e.message
        ingestStops.get(logId)?.()
        ingestStops.delete(logId)
      }

      if (currentChatId.value === chatId) msgListRef.value?.scrollToBottom?.()
    }),
  )
}
async function streamChat(text: string, chatId: number, reuseMsg?: any, imageIds?: number[]) {
  const thinkStart = Date.now()
  const aId = thinkStart.toString()
  messageIds.add(aId)
  const msgs = ensureChatMessages(chatId)
  let replyMsg: any
  const requestedModel = activeModel.value
  if (reuseMsg) {
    // 编辑重发：复用旧回答消息对象继续接收新回答（旧版本已归档进 versions）
    replyMsg = reuseMsg
    replyMsg.model = requestedModel
  } else {
    msgs.push({
      id: aId, role: 'assistant', content: '', createdAt: thinkStart,
      model: requestedModel,
      thinking: { elapsed: 0, text: '', active: false }, sources: [] as ChatSource[],
    })
    // 必须经响应式代理取消息对象：直接持有原始对象，后续 token 追加不会触发渲染
    replyMsg = msgs[msgs.length - 1]
  }
  const scrollToBottomIfActive = () => {
    if (currentChatId.value === chatId) msgListRef.value?.scrollToBottom?.()
  }

  let firstToken = true
  let receivedToken = false
  let stopped = false
  let failed = false
  const controller = new AbortController()
  activeStreams.set(chatId, controller)

  await chatApi.sendMessageStream(
    chatId,
    text,
    requestedModel,
    (token: string) => {
      receivedToken = true
      if (firstToken) {
        firstToken = false
        const elapsed = Math.max(1, Math.round((Date.now() - thinkStart) / 1000))
        replyMsg.thinking.elapsed = elapsed
        replyMsg.thinking.active = false
      }
      replyMsg.content += token
      scrollToBottomIfActive()
    },
    async (doneModel: string) => {
      // 实际模型以流式回调 done.model 为准；缺失时回退发起时选择的模型
      replyMsg.model = doneModel || requestedModel
      const chat = recentChats.value.find(c => c.id === chatId)
      if (chat && chat.title === '新对话') chat.title = text.slice(0, 30)
      replyMsg.thinking.elapsed = Math.max(1, Math.round((Date.now() - thinkStart) / 1000))
      replyMsg.thinking.active = false
      scrollToBottomIfActive()

      // 流式对话完成后保存消息（归属发起提问的对话），包含思维链数据（如果有）
      if (chatId && replyMsg.content) {
        await persistReplyMessage(chatId, replyMsg, !!reuseMsg)
      }
    },
    (err: string) => {
      failed = true
      // 保留已生成的内容，仅追加中断提示（不覆盖已有 token）
      replyMsg.content = replyMsg.content
        ? `${replyMsg.content}\n\n⚠️ 流式回复中断：${err}`
        : '❌ 流式回复失败：' + err
      replyMsg.thinking.active = false
    },
    lastAnalysisByChat.get(chatId),
    (reasoning: string) => {
      replyMsg.thinking.text += reasoning
      replyMsg.thinking.elapsed = Math.max(1, Math.round((Date.now() - thinkStart) / 1000))
      replyMsg.thinking.active = true
      // 进行中默认展开由 ChatMessageList 负责；不在这里写 _thinkOpen，避免覆盖用户手动选择
    },
    (sources: ChatSource[]) => { replyMsg.sources = sources },
    (questions: any[]) => { replyMsg.clarification = questions },
    () => { stopped = true },
    controller.signal,
    () => {
      if (replyMsg.content.includes('回答已达到模型输出长度上限')) return
      replyMsg.content += '\n\n> ⚠️ 回答已达到模型输出长度上限，内容可能不完整。'
    },
    imageIds,
  )

  activeStreams.delete(chatId)

  // 停止/出错中断时：保存已生成的部分内容，避免刷新后丢失
  if ((stopped || failed) && receivedToken) {
    await persistReplyMessage(chatId, replyMsg, !!reuseMsg)
  }
}

/**
 * 持久化回答消息。
 * 编辑重发（versioned）：新回答快照为新版本后整体更新原消息行（保留旧版本）；
 * 普通回答：插入新消息行并记住行 ID（供后续编辑/反馈更新用）。
 */
async function persistReplyMessage(chatId: number, replyMsg: any, versioned: boolean) {
  const thinkingData = (replyMsg.thinking?.text || replyMsg.thinking?.elapsed > 0) ? {
    text: replyMsg.thinking.text || '',
    elapsed: replyMsg.thinking.elapsed,
  } : undefined
  if (versioned && replyMsg._dbId != null) {
    const idx = snapshotVersion(replyMsg, replyMsg.activeVersion)
    // snapshotVersion 只快照 content/sources/thinking，这里补上该版本的实际模型
    if (replyMsg.model && replyMsg.versions?.[idx]) replyMsg.versions[idx].model = replyMsg.model
    try {
      await chatApi.updateMessage(chatId, replyMsg._dbId, {
        content: replyMsg.content,
        sources: replyMsg.sources,
        model: replyMsg.model ?? null,
        thinking: thinkingData,
        versions: replyMsg.versions,
        active_version: idx,
      })
    } catch (e) {
      console.warn('[persistReplyMessage] versioned update failed:', e)
    }
    touchChat(chatId)
    return
  }
  try {
    const { data: saved } = await chatApi.saveMessage(
      chatId, 'assistant', replyMsg.content, replyMsg.sources, thinkingData,
      replyMsg.versions, replyMsg.activeVersion,
      undefined, { model: replyMsg.model ?? null },
    )
    if (saved?.id != null) replyMsg._dbId = saved.id
  } catch (e) {
    console.warn('[persistReplyMessage] save message failed:', e)
  }
  touchChat(chatId)
}

/** 供澄清选项芯片点击：把选项填入输入框，由用户确认后发送 */
function onSelectClarification(value: string) {
  const current = inputText.value.trim()
  inputText.value = current ? `${current} ${value}` : value
}

function addMessage(role: string, content: string, files?: MsgAttachment[], chatId: number = currentChatId.value, imageIds?: number[]) {
  // 生成唯一ID，避免时间戳冲突
  let id = Date.now().toString()
  let attempts = 0
  while (messageIds.has(id) && attempts < 100) {
    id = (Date.now() + attempts).toString()
    attempts++
  }

  if (messageIds.has(id)) {
    console.error('[addMessage] Failed to generate unique ID after 100 attempts')
    return
  }

  messageIds.add(id)

  const newMsg = {
    id,
    role: role as any,
    content,
    createdAt: Date.now(),
    files,
    imageIds: imageIds && imageIds.length ? imageIds : undefined,
  } as any

  ensureChatMessages(chatId).push(newMsg)
  if (import.meta.env.DEV) console.log(`[addMessage] Added ${role} message to chat ${chatId}`, newMsg)

  setTimeout(() => {
    if (currentChatId.value === chatId) msgListRef.value?.scrollToBottom?.()
  }, 50)
  // 返回响应式代理对象（后续持久化后把行 ID 记到 _dbId）
  return ensureChatMessages(chatId)[ensureChatMessages(chatId).length - 1]
}

// ── Regenerate / Edit ────────────────────────────────────────

// ── 标注为回归样本 ───────────────────────────────────────────
const annotateVisible = ref(false)
const annotateQuestion = ref('')

/** 找到该回答对应的提问，打开标注弹窗（预填该提问当时的检索轨迹） */
function handleAnnotate(assistantMsg: any) {
  const idx = messages.value.findIndex((m: any) => m.id === assistantMsg.id)
  const userMsg = idx >= 0
    ? [...messages.value].slice(0, idx).reverse().find((m: any) => m.role === 'user')
    : null
  if (!userMsg) {
    ElMessage.warning('未找到对应的提问，无法标注')
    return
  }
  annotateQuestion.value = String(userMsg.content || '')
  annotateVisible.value = true
}

async function handleRegenerate(assistantMsg: any) {
  const chatId = currentChatId.value
  if (sendingChatIds.has(chatId) || !chatId) return
  const limit = effectiveParallelLimit()
  if (sendingChatIds.size >= limit) {
    ElMessage.warning(`最多支持 ${limit} 个对话同时提问，请等待进行中的对话完成`)
    return
  }
  const msgs = messagesByChat.get(chatId)
  if (!msgs) return
  const idx = msgs.findIndex((m: any) => m.id === assistantMsg.id)
  if (idx < 0) return
  const userMsg = [...msgs].slice(0, idx).reverse().find((m: any) => m.role === 'user')
  if (!userMsg) return
  // 诊断报告（含刷新后仅剩持久化 analysis_id / log_id 的消息）重新生成必须回到诊断任务链路，
  // 不能归档成普通聊天版本、更不能把诊断正文当普通问答流式重答。
  if (isDiagnosticMessage(msgs[idx])) {
    await rerunDiagnosticMessage(chatId, msgs[idx], {
      model: activeModel.value,
      userQuery: String(userMsg.content || '').replace(/\n?\[上传文件:.*?\]/g, '').trim(),
    })
    return
  }

  // 旧回答归档成上一版本，然后在**同一条消息**上重新生成。
  // 早期实现是把这条消息从本地列表截掉再新插一条：服务端旧行还在，
  // 切走会话再回来重新拉取时旧回答就“复活”，还会与新回答并存。
  const oldVersionIdx = assistantMsg.activeVersion ?? 0
  // 旧版本归档前记住它自己的实际模型（旧版本记录缺 model 时回退消息级模型）
  const oldModel = assistantMsg.versions?.[oldVersionIdx]?.model ?? assistantMsg.model
  const oldIdx = snapshotVersion(assistantMsg, oldVersionIdx)
  if (oldModel && assistantMsg.versions?.[oldIdx]) assistantMsg.versions[oldIdx].model = oldModel
  const newIdx = oldIdx + 1
  assistantMsg.versions = [...(assistantMsg.versions || [])]
  const nextModel = activeModel.value
  const versionNow = Date.now()
  assistantMsg.versions[newIdx] = { content: '', model: nextModel, createdAt: versionNow, updatedAt: versionNow }
  assistantMsg.activeVersion = newIdx
  assistantMsg.model = nextModel
  assistantMsg.content = ''
  assistantMsg.sources = []
  assistantMsg.thinking = { elapsed: 0, text: '', active: true }
  assistantMsg._versionedFrom = oldIdx

  setSending(chatId, true)
  setLoadingPhase(chatId, 'streaming')
  // 先把「已清空 + 新版本下标」落库：生成中途切走再回来也不会看到旧回答
  if (assistantMsg._dbId != null) {
    chatApi.updateMessage(chatId, assistantMsg._dbId, {
      content: '',
      versions: assistantMsg.versions,
      active_version: newIdx,
      model: assistantMsg.model ?? null,
    }).catch((e: any) => console.warn('[handleRegenerate] reset message failed:', e))
  }
  try {
    await streamChat(userMsg.content, chatId, assistantMsg)
  } finally {
    // 一个 token 都没回来（失败/被立即取消）：回退旧版本，别留空回答在库里
    if (!String(assistantMsg.content || '').trim()) {
      applyVersion(assistantMsg, oldIdx)
      assistantMsg.model = assistantMsg.versions?.[oldIdx]?.model ?? assistantMsg.model
      if (assistantMsg._dbId != null) {
        await chatApi.updateMessage(chatId, assistantMsg._dbId, {
          content: assistantMsg.content,
          sources: assistantMsg.sources,
          model: assistantMsg.model ?? null,
          versions: assistantMsg.versions,
          active_version: oldIdx,
        }).catch((e: any) => console.warn('[handleRegenerate] restore failed:', e))
      }
    }
    setLoadingPhase(chatId, 'idle')
    setSending(chatId, false)
  }
}

/**
 * 内联编辑重发（编辑提问 → 保留历史版本 → 重新生成回答）。
 * 不删除原始提问：旧提问/旧回答归档为上一版本，消息下方出现 ‹ 1/2 › 切换。
 */
async function handleEditSend(userMsg: any, newText: string) {
  const chatId = currentChatId.value
  if (!chatId || sendingChatIds.has(chatId)) return
  const limit = effectiveParallelLimit()
  if (sendingChatIds.size >= limit) {
    ElMessage.warning(
      chatConcurrency.parallelEnabled
        ? `最多支持 ${limit} 个对话同时提问，请等待进行中的对话完成`
        : '已有对话正在提问（系统未开启多对话并行提问）',
    )
    return
  }
  const msgs = messagesByChat.get(chatId)
  if (!msgs) return
  const idx = msgs.findIndex((m: any) => m.id === userMsg.id)
  if (idx === -1) return
  // 诊断报告的提问/回答属于诊断任务证据，不能走编辑重发（否则会静默变成普通聊天版本）。
  const paired = idx + 1 < msgs.length && msgs[idx + 1].role === 'assistant' ? msgs[idx + 1] : null
  if (paired && (isDiagnosticMessage(paired) || diagnosticLogIdOf(paired) != null || Number(paired.analysisId ?? paired.analysis_id) > 0)) {
    ElMessage.warning('诊断报告不支持编辑；如需重新分析，请点击报告下方的「重新生成」')
    return
  }

  setSending(chatId, true)
  try {
    // 1. 提问消息版本化：保留修改前内容，追加修改后版本
    const newIdx = appendVersion(userMsg, newText)
    // 该版本标记为「分支起点」：此刻之后仍属于旧分支的后续对话不再显示，
    // 切回旧版本时恢复（DeepSeek 网页版语义）。
    userMsg.versions[newIdx] = { ...(userMsg.versions[newIdx] || {}), content: newText, truncates: Date.now() }
    if (userMsg._dbId != null) {
      chatApi.updateMessage(chatId, userMsg._dbId, {
        content: newText,
        versions: userMsg.versions,
        active_version: newIdx,
      }).catch(e => console.warn('[handleEditSend] persist question versions failed:', e))
    }

    // 2. 配对回答（该提问后的第一条 assistant 消息）：旧回答归档为旧版本，重新生成新版本
    const ans: any = idx + 1 < msgs.length && msgs[idx + 1].role === 'assistant' && !msgs[idx + 1].thinking?.active
      ? msgs[idx + 1]
      : null

    setLoadingPhase(chatId, 'streaming')
    if (ans) {
      // 归档旧回答（快照到其当前版本下标，与提问版本下标对齐）
      const oldVersionIdx = ans.activeVersion ?? Math.max(0, newIdx - 1)
      // 归档旧版本前记住该版本自己的实际模型（旧版本记录缺 model 时回退消息级模型）
      const oldModel = ans.versions?.[oldVersionIdx]?.model ?? ans.model
      const oldIdx = snapshotVersion(ans, oldVersionIdx)
      if (oldModel && ans.versions?.[oldIdx]) ans.versions[oldIdx].model = oldModel
      ans.activeVersion = newIdx
      ans.versions = [...(ans.versions || [])]
      const answerNow = Date.now()
      ans.versions[newIdx] = { content: '', model: activeModel.value, createdAt: answerNow, updatedAt: answerNow }
      ans.model = activeModel.value
      ans.content = ''
      ans.sources = []
      ans.thinking = { elapsed: 0, text: '', active: true }
      ans._versionedFrom = oldIdx
      await streamChat(newText, chatId, ans)
    } else {
      await streamChat(newText, chatId)
    }
  } finally {
    setLoadingPhase(chatId, 'idle')
    setSending(chatId, false)
  }
}

/** 切换消息版本：提问与其配对回答一起切换（DeepSeek 式版本浏览） */
function handleSwitchVersion(msg: any, idx: number) {
  const chatId = currentChatId.value
  if (!chatId || sendingChatIds.has(chatId)) return
  const msgs = messagesByChat.get(chatId)
  if (!msgs) return
  if (!applyVersion(msg, idx)) return

  // 配对回答（该提问后的第一条 assistant 消息）同步切换
  const i = msgs.findIndex((m: any) => m.id === msg.id)
  const ans: any = i !== -1 && i + 1 < msgs.length && msgs[i + 1].role === 'assistant' ? msgs[i + 1] : null
  if (ans && ans.versions?.[idx]) applyVersion(ans, idx)

  // 当前模型跟随「当前激活版本」：每个版本保留各自的实际模型；
  // 旧版本没有记录 model 时置空，让展示层回退 sessionModel/未知，而不是沿用另一版本的模型。
  const syncModelFromVersion = (m: any) => {
    if (!Array.isArray(m?.versions) || !m.versions.length) return
    const active = m.versions[m.activeVersion ?? idx]
    m.model = active?.model ?? undefined
  }
  syncModelFromVersion(msg)
  if (ans && ans.versions?.[idx]) syncModelFromVersion(ans)

  // 持久化当前浏览的版本（fire-and-forget）
  if (msg._dbId != null) {
    chatApi.updateMessage(chatId, msg._dbId, {
      content: msg.content,
      active_version: idx,
      versions: msg.versions,
      ...(typeof msg.model === 'string' ? { model: msg.model } : {}),
    })
      .catch(e => console.warn('[handleSwitchVersion] persist failed:', e))
  }
  if (ans && ans._dbId != null && ans.versions?.[idx]) {
    chatApi.updateMessage(chatId, ans._dbId, {
      content: ans.content, sources: ans.sources, thinking: ans.thinking, active_version: idx,
      versions: ans.versions,
      ...(typeof ans.model === 'string' ? { model: ans.model } : {}),
    }).catch(e => console.warn('[handleSwitchVersion] persist answer failed:', e))
  }
}
function formatSizeStr(bytes: number): string {
  if (bytes < 1024) return bytes + ' B'
  if (bytes < 1048576) return (bytes / 1024).toFixed(1) + ' KB'
  return (bytes / 1048576).toFixed(1) + ' MB'
}

/** 格式化 API 错误信息（处理 FastAPI 422 返回的 detail 数组） */
function formatApiError(e: any): string {
  const detail = e.response?.data?.detail
  if (Array.isArray(detail)) {
    return detail.map((d: any) => d.msg || JSON.stringify(d)).join('; ')
  }
  if (typeof detail === 'string') return detail
  return e.message || '未知错误'
}

onMounted(async () => {
  selectedModel.value = localStorage.getItem('selectedModel') || 'deepseek-v4-flash'
  bindUploadQueueNetworkEvents()
  registerUploadRetryHandler((id) => { void retryQueuedUpload(id) })
  registerUploadReselectHandler((request) => handleUploadReselect(request))
  // 跨设备交接深链：/chat?handoff=<id>&code=<一次性码> → 打开接收弹窗并预填，一次性码不留在地址栏
  const handoffQueryId = firstQueryString(route.query.handoff)
  const handoffQueryCode = firstQueryString(route.query.code)
  if (handoffQueryId || handoffQueryCode) {
    openHandoffDialog(handoffQueryId, handoffQueryCode)
    try {
      const restQuery: Record<string, any> = { ...route.query }
      delete restQuery.handoff
      delete restQuery.code
      const nav = router.replace({ path: route.path, query: restQuery })
      if (nav && typeof (nav as any).catch === 'function') (nav as any).catch(() => { /* 已填入弹窗，忽略导航失败 */ })
    } catch { /* 保留弹窗内已填入的交接码 */ }
  }
  loadChatConcurrencyConfig()  // 多对话并行提问配置（后台管理系统参数）
  // 上传限额以服务端公开配置为准；失败时保守兜底并允许再次拉取
  loadUploadPolicy()
  window.addEventListener('upload-policy-updated', handleUploadPolicyUpdated)

  const savedChatId = getActiveChatId()
  // 先加载列表再恢复：避免用已删除/不属于当前用户的 id 发起注定 404 的请求
  const loaded = await loadSessions()
  // 移动现场入口交接优先：直接开新会话并把材料带入输入框，不恢复旧会话。
  if (loadMobileEvidenceFromStorage()) return
  if (!savedChatId || !loaded) return
  if (recentChats.value.some(c => c.id === savedChatId)) {
    // 只恢复消息，不跳转路由：刷新时停留在当前页面（知识库等）
    await selectChat(savedChatId, { navigate: false, silent: true })
  } else {
    // 列表里已没有该会话：静默清理恢复状态
    removeActiveChatId()
  }
})
onUnmounted(() => {
  activeDiagnosticRuns.clear()
  window.removeEventListener('upload-policy-updated', handleUploadPolicyUpdated)
  registerUploadRetryHandler(null)
  registerUploadReselectHandler(null)
  unbindUploadQueueNetworkEvents()
})
</script>

<style scoped>
.chat-layout {
  display: flex;
  height: 100vh;
  background: var(--chat-layout-bg);
  color: var(--chat-layout-text);
  font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif;
}

.float-open-btn {
  position: fixed;
  left: 12px;
  top: 12px;
  z-index: 50;
  width: 36px;
  height: 36px;
  border-radius: 50%;
  border: 1px solid var(--chat-float-btn-border);
  background: var(--chat-float-btn-bg);
  color: var(--chat-float-btn-text);
  cursor: pointer;
  display: flex;
  align-items: center;
  justify-content: center;
  box-shadow: 0 2px 8px rgba(0, 0, 0, 0.08);
  transition: all 0.15s;
}

.float-open-btn:hover {
  background: var(--chat-float-btn-hover-bg);
  color: var(--chat-float-btn-hover-text);
}

.menu-overlay {
  position: fixed;
  inset: 0;
  z-index: 99;
}

.chat-menu-popup {
  position: fixed;
  z-index: 100;
  background: var(--chat-popup-bg);
  border: 1px solid var(--chat-popup-border);
  border-radius: 10px;
  box-shadow: 0 8px 24px rgba(0, 0, 0, 0.12);
  padding: 4px;
  min-width: 160px;
  animation: menuIn 0.12s ease;
}

@keyframes menuIn {
  from {
    opacity: 0;
    transform: translateY(-4px);
  }

  to {
    opacity: 1;
    transform: translateY(0);
  }
}

.chat-menu-popup button {
  display: flex;
  align-items: center;
  gap: 8px;
  width: 100%;
  padding: 8px 12px;
  border: none;
  background: transparent;
  font-size: 13px;
  color: var(--chat-popup-text);
  cursor: pointer;
  border-radius: 6px;
  transition: background 0.1s;
}

.chat-menu-popup button:hover {
  background: var(--chat-popup-hover);
}

.chat-menu-popup button.danger:hover {
  background: var(--chat-popup-danger-hover-bg);
  color: var(--chat-popup-danger-hover-text);
}

.chat-menu-popup hr {
  margin: 4px 0;
  border: none;
  border-top: 1px solid var(--chat-popup-border);
}

.chat-main {
  flex: 1;
  display: flex;
  flex-direction: column;
  min-width: 0;
  position: relative;
  overflow: hidden;
  background: var(--chat-main-bg);
}

.sub-page {
  flex: 1;
  overflow-y: auto;
  display: flex;
  justify-content: center;
}

.chat-content {
  flex: 1;
  display: flex;
  flex-direction: column;
  min-height: 0;
}

/* 无对话时，提示语 + 输入框居中 */
.chat-content.chat-empty {
  justify-content: center;
  align-items: center;
}

.input-wrapper {
  display: flex;
  justify-content: center;
  padding: 12px 24px 20px;
  width: 100%;
  box-sizing: border-box;
}

.file-preview-content {
  max-height: 60vh;
  overflow: auto;
  padding: 16px;
  background: var(--chat-msg-pre-bg);
  color: var(--chat-msg-pre-text);
  border: 1px solid var(--chat-msg-pre-border);
  border-radius: 8px;
  font-size: 13px;
  line-height: 1.6;
  white-space: pre-wrap;
  word-break: break-all;
}

.ux-toolbar {
  position: fixed;
  top: 10px;
  right: 16px;
  z-index: 45;
  display: flex;
  flex-wrap: wrap;
  justify-content: flex-end;
  gap: 6px;
  max-width: min(560px, calc(100vw - 32px));
  pointer-events: none;
}
.ux-tool-btn {
  pointer-events: auto;
  border: 1px solid var(--chat-border, #dbe3ef);
  background: var(--chat-bg, #fff);
  color: var(--chat-text, #1f2937);
  border-radius: 999px;
  padding: 5px 11px;
  font-size: 12px;
  line-height: 1.4;
  cursor: pointer;
  box-shadow: 0 2px 8px rgba(15, 23, 42, .06);
}
.ux-tool-btn:hover { border-color: #2563eb; color: #2563eb; }
.ux-badge {
  display: inline-block;
  margin-left: 4px;
  min-width: 15px;
  padding: 0 4px;
  border-radius: 999px;
  background: #2563eb;
  color: #fff;
  font-size: 10px;
  text-align: center;
}
.title-suggestion-bar {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
  align-self: center;
  margin: 8px auto 0;
  padding: 6px 12px;
  max-width: min(760px, 92%);
  border: 1px solid #bfdbfe;
  background: #eff6ff;
  border-radius: 10px;
  color: #1e3a8a;
  font-size: 13px;
}
.title-suggestion-bar button {
  border: 1px solid #93c5fd;
  background: #fff;
  color: #1d4ed8;
  border-radius: 6px;
  padding: 2px 8px;
  cursor: pointer;
  font-size: 12px;
}
@media (max-width: 760px) {
  .ux-toolbar { top: 6px; right: 8px; gap: 4px; max-width: calc(100vw - 70px); }
  .ux-tool-btn { padding: 4px 8px; font-size: 11px; }
  .input-wrapper { flex-direction: column; align-items: center; }
}
.mobile-evidence-bar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  margin: 8px auto 0;
  padding: 8px 12px;
  max-width: 980px;
  border: 1px solid #bfdbfe;
  border-radius: 10px;
  background: #eff6ff;
  color: #1e3a8a;
  font-size: 13px;
}
.mobile-evidence-copy { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; }
.mobile-evidence-copy small { color: #92400e; }
.mobile-evidence-dismiss {
  border: 1px solid #93c5fd;
  border-radius: 6px;
  padding: 3px 9px;
  background: #fff;
  color: #1d4ed8;
  cursor: pointer;
  white-space: nowrap;
}
</style>
