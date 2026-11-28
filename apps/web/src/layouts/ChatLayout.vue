<template>
  <div class="chat-layout">
    <!-- 左侧边栏 -->
    <ChatSidebar ref="sidebarRef" v-model:collapsed="sidebarCollapsed" :chats="filteredChats" :loading="sessionsLoading"
      :activeChatId="isChatRoute ? currentChatId : 0" :sendingIds="[...sendingChatIds]"
      :userName="userName" :userInitial="userInitial" :isAdmin="isAdmin" @toggleSearch="toggleSearch"
      @newChat="newChat" @navigate="navigateTo" @selectChat="selectChat" @chatMenu="openChatMenu"
      @renameChat="onRenameChat" @toggleUserMenu="showUserMenu = !showUserMenu" @searchChats="onSearchChats" />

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
            <path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/>
            <polyline points="7 10 12 15 17 10"/>
            <line x1="12" y1="15" x2="12" y2="3"/>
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

    <!-- 帮助与反馈弹窗 -->
    <HelpDialog :visible="showHelp" @close="showHelp = false" />
    <GoldenSampleDialog
      v-model="annotateVisible"
      :question="annotateQuestion"
      :session-id="currentChatId"
    />

    <!-- 下载客户端弹窗 -->
    <DownloadDialog :visible="showDownload" @close="showDownload = false" />

    <!-- 生成诊断报告弹窗 -->
    <ReportDialog
      :visible="showReportDialog"
      :messages="selectableMessages"
      :chatTitle="currentChatTitle"
      :model="selectedModel"
      @close="showReportDialog = false"
      @generate="onReportGenerate"
    />

    <!-- ============================================================ -->
    <!-- 对话主区域                                                    -->
    <!-- ============================================================ -->
    <main class="chat-main">
      <template v-if="$route.path === '/chat' || $route.path === '/'">
        <div class="chat-content" :class="{ 'chat-empty': displayMessages.length === 0 }">
          <!-- 分支面板 -->
          <BranchPanel
            v-if="branchCount > 1"
            :branches="branchList"
            :current-branch-id="currentBranchId"
            @switch="onBranchSwitch"
            @delete="onBranchDelete"
          />
          <!-- key 不能包含消息条数：否则每加一条消息组件都会重建，
               容器 scrollTop 归零导致页面先跳到顶部再瞬间拉回底部 -->
          <ChatMessageList ref="msgListRef" :key="'cl-' + currentChatId"
            :messages="displayMessages" :loading="loadingPhase !== 'idle'" :isEmpty="displayMessages.length === 0"
            :chatId="currentChatId"
            @previewFile="previewFile" @openKnowledge="openKnowledge" @regenerate="handleRegenerate" @editSend="handleEditSend" @retryAnalysis="handleRetryAnalysis"
            @reupload="handleReupload"
            @switchVersion="handleSwitchVersion"
            @annotate="handleAnnotate"
            @selectClarification="onSelectClarification" />
          <div class="input-wrapper">
            <ChatInputArea ref="inputAreaRef" v-model="inputText" :files="attachedFiles" :images="attachedImages"
              :selectedModel="selectedModel"
              :isUploading="isUploading" :canReport="canGenerateReport" :hasMessages="messages.length > 0"
              :isStreaming="loadingPhase === 'streaming'"
              @send="sendMessage" @stop="stopChatStream(currentChatId)" @fileInput="onFileInput"
              @imageInput="onImageInput" @removeImage="removeImage"
              @removeFile="removeFile" @modelChange="onModelChange"
              @generateReport="generateDiagnosticReport" />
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
  </div>
</template>

<script setup lang="ts">
import { ref, computed, watch, onMounted, reactive, nextTick } from 'vue'
import { useRouter, useRoute } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import client from '@/api/client'
import { chatApi, type ChatSource } from '@/api/chat'
import { appendVersion, snapshotVersion, applyVersion } from '@/utils/messageVersions'
import { adminApi } from '@/api/admin'
import { useUserStore } from '@/stores/user'
import { exportChat as exportChatUtil } from '@/utils/export'
import { pollAnalysis } from '@/utils/analysisPoll'
import { watchIngestProgress } from '@/utils/ingestProgress'
import type { ExportMessage } from '@/utils/export'
import { getActiveChatId, setActiveChatId, removeActiveChatId } from '@/utils/sessionState'

import ChatSidebar from '@/components/chat/ChatSidebar.vue'
import ChatMessageList from '@/components/chat/ChatMessageList.vue'
import ChatInputArea from '@/components/chat/ChatInputArea.vue'
import UserMenu from '@/components/common/UserMenu.vue'
import SettingsDialog from '@/components/common/SettingsDialog.vue'
import HelpDialog from '@/components/common/HelpDialog.vue'
import GoldenSampleDialog from '@/components/common/GoldenSampleDialog.vue'
import DownloadDialog from '@/components/common/DownloadDialog.vue'
import ReportDialog from '@/components/common/ReportDialog.vue'
import BranchPanel from '@/components/common/BranchPanel.vue'
import type { ChatRecord, FileAttachment, ImageAttachment, MsgAttachment } from '@/components/chat/types'
import { useChatBranch } from '@/composables/useChatBranch'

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

// ── 按对话隔离的状态：支持多对话并行提问（配置见管理后台系统参数）──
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
function stopChatStream(chatId: number) {
  activeStreams.get(chatId)?.abort()
}
function setSending(chatId: number, on: boolean) {
  if (on) sendingChatIds.add(chatId)
  else sendingChatIds.delete(chatId)
}

const loadingPhase = computed<LoadingPhase>(() => loadingPhases.get(currentChatId.value) ?? 'idle')
const isSending = computed(() => sendingChatIds.has(currentChatId.value))
const messages = computed<any[]>(() => messagesByChat.get(currentChatId.value) ?? [])
const canGenerateReport = ref(false)

// 多对话并行提问配置（管理后台 → 系统配置 → 系统参数）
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
const showUserMenu = ref(false)
const showSettings = ref(false)
const showHelp = ref(false)
const showDownload = ref(false)
const showReportDialog = ref(false)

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

/** 供报告生成选择的消息列表（仅 user + assistant，去除系统消息） */
const selectableMessages = computed(() =>
  messages.value.filter(m => m.role === 'user' || m.role === 'assistant')
)
const currentChatTitle = computed(() => {
  const chat = recentChats.value.find(c => c.id === currentChatId.value)
  return chat?.title || '诊断报告'
})

const recentChats = ref<ChatRecord[]>([])
const searchChatQuery = ref('')
const filteredChats = computed(() => {
  if (!searchChatQuery.value.trim()) return recentChats.value
  const q = searchChatQuery.value.toLowerCase()
  return recentChats.value.filter(c => (c.title || '').toLowerCase().includes(q))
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

// ── UI Actions ────────────────────────────────────────────────

function onSearchChats(query: string) { searchChatQuery.value = query }
function toggleSearch() { /* 搜索框切换由 ChatSidebar 内部处理 */ }
function navigateTo(path: string) { router.push(path) }
function openKnowledge(source: { id?: number }) {
  router.push(source.id ? `/knowledge?document=${source.id}` : '/knowledge')
}
function onModelChange(model: string) { selectedModel.value = model; localStorage.setItem('selectedModel', model) }

async function handleUserAction(action: 'download' | 'settings' | 'help' | 'logout') {
  switch (action) {
    case 'settings': showSettings.value = true; break
    case 'logout': await userStore.logout(); router.push('/login'); break
    case 'download': showDownload.value = true; break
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
    await ElMessageBox.confirm('确定清除所有对话数据？不可恢复。', '确认', { type: 'warning' })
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
  canGenerateReport.value = false
  inputText.value = ''
  attachedFiles.value = []
  resetBranches()
  router.push('/chat')
}

async function selectChat(id: number, options: { navigate?: boolean; silent?: boolean } = {}) {
  // navigate=false：仅恢复消息（刷新页面时），不改变当前路由——
  // 否则在知识库/诊断报告页刷新会被强制跳回 /chat。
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
    setTimeout(() => msgListRef.value?.scrollToBottom(), 150)
    return
  }

  try {
    setLoadingPhase(id, 'sending')
    const { data } = await chatApi.getMessages(id)
    const msgs = Array.isArray(data) ? data : []
    
    if (import.meta.env.DEV) console.log(`[selectChat] id=${id} loaded ${msgs.length} messages`, msgs)
    
    currentChatId.value = id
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
        // 历史提问附带的截图 id：由 UserImageStrip 按 id 取原图回显
        imageIds: Array.isArray(m.image_ids) && m.image_ids.length ? m.image_ids : undefined,
        _persisted: true,
        _dbId: m.id,
        versions: hasVersions ? m.versions : undefined,
        activeVersion: hasVersions ? activeIdx : undefined,
        status: m.status || 'ok',
        errorMessage: m.error_message || '',
        analysisId: m.analysis_id ?? undefined,
        logId: m.log_id ?? undefined,
        requestId: m.request_id ?? undefined,
      }
      
      // 恢复持久化的思维链数据（短内容默认展开，长内容折叠）
      const thinkingData = activeVersion?.thinking ?? m.thinking
      if (m.role === 'assistant' && thinkingData) {
        msg.thinking = {
          text: thinkingData.text || '',
          elapsed: thinkingData.elapsed || 0,
          active: false
        }
        // 短思维链（<500字符）默认展开，长思维链折叠
        msg._thinkOpen = !!(msg.thinking.text) && (msg.thinking.text || '').length < 500
      }
      
      return msg
    }))
    msgs.forEach((m: any) => messageIds.add(m.id.toString()))
    setActiveChatId(id)

    // 刷新/切换回来时恢复上次未完成的分析（pending），避免“问题在、回答没了”
    void resumeSessionAnalysis(id)
    
    // 检查是否有日志分析结果，如果有则可以生成报告
    const hasAnalysis = msgs.some((m: any) => 
      m.role === 'assistant' && m.content && m.content.includes('诊断结果')
    )
    canGenerateReport.value = hasAnalysis
    
    if (navigate) router.push('/chat')
    setLoadingPhase(id, 'idle')
    
    // 等待DOM更新后滚动到底部
    await nextTick()
    setTimeout(() => msgListRef.value?.scrollToBottom(), 150)
  } catch (err: any) {
    console.error('[selectChat] error:', err)
    if (err?.response?.status === 404) {
      // 会话已被删除或不属于当前用户：清理失效状态并回退到新对话，不打扰用户
      messagesByChat.delete(id)
      pendingClarificationByChat.delete(id)
      removeActiveChatId()
      if (currentChatId.value === id) {
        currentChatId.value = 0
        canGenerateReport.value = false
      }
      setLoadingPhase(id, 'idle')
      loadSessions().catch(() => {})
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

async function exportChat() {
  const chatId = chatMenu.chatId
  const chat = recentChats.value.find(c => c.id === chatId)
  if (!chat) return

  try {
    // 如果是当前对话，使用内存中的消息；否则从服务端加载
    let msgs = chatId === currentChatId.value 
      ? messages.value 
      : (await chatApi.getMessages(chatId)).data

    if (!Array.isArray(msgs)) msgs = []
    if (msgs.length === 0) {
      ElMessage.warning('该对话暂无消息')
      closeChatMenu()
      return
    }

    // 转换为导出格式
    const exportMessages: ExportMessage[] = msgs.map((m: any) => ({
      role: m.role,
      content: m.content || '',
      createdAt: m.createdAt || (m.created_at ? new Date(m.created_at).getTime() : Date.now()),
      sources: m.sources,
      thinking: m.thinking,
    }))

    await exportChatUtil(exportMessages, {
      title: chat.title || '对话记录',
      model: chat.model || selectedModel.value,
      includeMetadata: true,
      includeSources: true,
      includeThinking: false, // 默认不导出思维过程
    })

    ElMessage.success('对话已导出')
  } catch (err: any) {
    ElMessage.error('导出失败: ' + (err.message || '未知错误'))
  }
  closeChatMenu()
}

async function deleteChat() {
  try {
    await ElMessageBox.confirm('删除后，该对话将不可恢复', '确认删除', {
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

const MAX_FILE_SIZE = 200 * 1024 * 1024  // 200MB

/** 截图上传 + 识别：识别文本落到后端 chat_images，发送时按 id 绑定会话 */
async function onImageInput(files: File[]) {
  const MAX_IMAGES = 5
  const room = MAX_IMAGES - attachedImages.value.length
  if (room <= 0) {
    ElMessage.warning(`一次最多附带 ${MAX_IMAGES} 张截图`)
    return
  }
  for (const file of files.slice(0, room)) {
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
}

function removeImage(id: string) {
  const idx = attachedImages.value.findIndex(i => i.id === id)
  if (idx < 0) return
  URL.revokeObjectURL(attachedImages.value[idx].previewUrl)
  attachedImages.value.splice(idx, 1)
}

function onFileInput(e: Event) {
  const t = e.target as HTMLInputElement
  if (t.files) {
    for (let i = 0; i < t.files.length; i++) {
      const f = t.files[i]
      if (f.size > MAX_FILE_SIZE) {
        ElMessage.warning(`文件 "${f.name}" 超过 200MB 限制，已跳过`)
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
}

function removeFile(id: string) {
  attachedFiles.value = attachedFiles.value.filter(f => f.id !== id)
}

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

async function sendMessage() {
  const text = inputText.value.trim()
  const files = [...attachedFiles.value]
  if (!text) return

  let chatId = currentChatId.value
  // 并发保护：同一对话内防止快速连击重复触发
  if (sendingChatIds.has(chatId)) return
  // 多对话并行限制（管理后台 → 系统配置 → 系统参数）
  const limit = effectiveParallelLimit()
  if (sendingChatIds.size >= limit) {
    ElMessage.warning(
      chatConcurrency.parallelEnabled
        ? `最多支持 ${limit} 个对话同时提问，请等待进行中的对话完成`
        : '已有对话正在提问（系统未开启多对话并行提问）',
    )
    return
  }
  setSending(chatId, true)

  const isNewChat = !chatId
  const imageIds = attachedImages.value
    .filter(i => i.status === 'done' && i.imageId)
    .map(i => i.imageId as number)
  inputText.value = ''
  attachedFiles.value = []
  attachedImages.value.forEach(i => URL.revokeObjectURL(i.previewUrl))
  attachedImages.value = []

  try {
    if (isNewChat) {
      try {
        const { data: s } = await chatApi.createSession(text.slice(0, 30) || '新对话', selectedModel.value)
        setSending(chatId, false)
        chatId = s.id
        setSending(chatId, true)
        ensureChatMessages(s.id)
        currentChatId.value = s.id
        setActiveChatId(s.id)
        recentChats.value.unshift({ id: s.id, title: s.title || text.slice(0, 30), model: s.model || undefined, pinned: false, updatedAt: s.updated_at || s.created_at })
      } catch (e: any) {
        console.error('[sendMessage] create session failed:', e?.response?.data?.detail || e?.message || e)
        ElMessage.warning('创建会话失败，请重试')
        return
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
    const userMsg = fileTag ? `${text}\n${fileTag}` : text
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
    } else if (pendingClarificationByChat.get(chatId)) {
      setLoadingPhase(chatId, 'analyzing')
      await reanalyzeWithClarification(userMsg, chatId)
    } else if (userMsg) {
      setLoadingPhase(chatId, 'streaming')
      await streamChat(userMsg, chatId, undefined, imageIds)
    }
  } catch (e: any) {
    addMessage('assistant', `❌ 失败：${formatApiError(e)}`, undefined, chatId)
  } finally {
    setLoadingPhase(chatId, 'idle')
    setSending(chatId, false)
  }
}

/** 附件澄清后：用户补充信息，自动用上次日志重新分析 */
async function reanalyzeWithClarification(text: string, chatId: number) {
  const pending = pendingClarificationByChat.get(chatId)
  if (!pending) return
  const started = Date.now()
  const id = started.toString()
  messageIds.add(id)
  const msgs = ensureChatMessages(chatId)
  msgs.push({
    id,
    role: 'assistant',
    content: '',
    createdAt: started,
    thinking: { elapsed: 0, active: true, text: '正在结合补充信息重新分析…' },
    sources: [] as ChatSource[],
  })
  const msg = msgs[msgs.length - 1]
  try {
    const res = await chatApi.runAnalysis(pending.logId, selectedModel.value, text)
    const detail = (await chatApi.getAnalysisResult(res.data.id)).data
    lastAnalysisByChat.set(chatId, detail)
    const response = detail.diagnosis_markdown || detail.summary || '分析完成'
    msg.content = response
    msg.sources = detail.sources || detail.knowledge_sources || detail.references || []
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
    }).then(({ data: saved }) => { if (saved?.id != null) msg._dbId = saved.id }).catch(() => {})
  } catch (e: any) {
    msg.content = `❌ 分析失败：${formatApiError(e)}`
    msg.thinking.active = false
  } finally {
    if (currentChatId.value === chatId) msgListRef.value?.scrollToBottom()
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

/** 大文件走分片上传的阈值与分片大小（与后端 CHUNK_SIZE 一致）
 * 12MB 级别的日志单请求直传在网关/后台标签页下容易卡住，阈值降到 8MB 走分片。 */
const CHUNK_THRESHOLD = 8 * 1024 * 1024
const CHUNK_SIZE = 8 * 1024 * 1024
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
  if (file.size > CHUNK_THRESHOLD) {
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
    const chunkSize = Number(init.data.chunk_size) || CHUNK_SIZE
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
      thinking: thinkingData,
      status: 'ok',
      error_message: '',
    }).catch((e: any) => console.warn('[applyAnalysisResult] update failed:', e))
  } else {
    await chatApi.saveMessage(chatId, 'assistant', response, sources, thinkingData, undefined, undefined, undefined, {
      status: 'ok',
      analysis_id: msg.analysisId ?? null,
      log_id: msg.logId ?? null,
    }).then(({ data: saved }) => { if (saved?.id != null) msg._dbId = saved.id }).catch(() => {})
  }
  canGenerateReport.value = true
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
    }).catch(() => {})
  } else {
    await chatApi.saveMessage(chatId, 'assistant', '', undefined, {
      text: msg.thinking.text,
      elapsed: msg.thinking.elapsed,
    }, undefined, undefined, undefined, {
      status: 'failed',
      error_message: errorText,
      analysis_id: msg.analysisId ?? null,
      log_id: msg.logId ?? null,
    }).then(({ data: saved }) => { if (saved?.id != null) msg._dbId = saved.id }).catch(() => {})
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
      const queued = await chatApi.runAnalysisAsync(pending.logId, selectedModel.value, query, {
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
    await markAnalysisFailed(chatId, pending, `恢复分析失败：${formatApiError(e)}`)
  } finally {
    resumingSessions.delete(chatId)
    setLoadingPhase(chatId, 'idle')
    if (currentChatId.value === chatId) msgListRef.value?.scrollToBottom()
  }
}

/** 失败消息上的「重试分析」：沿用原 log_id 重新建任务并轮询 */
async function handleRetryAnalysis(msg: any) {
  const chatId = currentChatId.value
  if (!chatId) return
  const logId = Number(msg.logId)
  if (!logId) {
    ElMessage.warning('缺少日志记录，无法重试；请重新上传日志')
    return
  }
  const list = messagesByChat.get(chatId) || []
  const idx = list.findIndex((m: any) => m.id === msg.id)
  const prevUser = idx > 0
    ? [...list.slice(0, idx)].reverse().find((m: any) => m.role === 'user')
    : null
  const query = String(prevUser?.content || '').replace(/\n?\[上传文件:.*?\]/g, '').trim()

  msg.status = 'pending'
  msg.errorMessage = ''
  msg.content = ''
  msg.sources = []
  msg.thinking = { text: '正在重新提交分析…', elapsed: 0, active: true }
  if (msg._dbId != null) {
    chatApi.updateMessage(chatId, msg._dbId, {
      status: 'pending', error_message: '', content: '',
    }).catch(() => {})
  }
  setLoadingPhase(chatId, 'analyzing')
  try {
    const queued = await chatApi.runAnalysisAsync(logId, selectedModel.value, query, {
      requestId: newRequestId(),
      sessionId: chatId,
    })
    const analysisId = queued.data?.id
    if (!analysisId) throw new Error('分析任务创建失败')
    msg.analysisId = analysisId
    if (msg._dbId != null) {
      chatApi.updateMessage(chatId, msg._dbId, { analysis_id: analysisId, status: 'pending' }).catch(() => {})
    }
    const detail = await waitForAnalysis(analysisId, (text) => {
      msg.thinking.text = msg.thinking.text === '正在重新提交分析…' ? text : `${msg.thinking.text}\n${text}`
    })
    if (detail) await applyAnalysisResult(chatId, msg, detail)
  } catch (e: any) {
    await markAnalysisFailed(chatId, msg, `分析失败：${formatApiError(e)}`)
  } finally {
    setLoadingPhase(chatId, 'idle')
  }
}

async function processFiles(files: FileAttachment[], text: string, chatId: number) {
  setLoadingPhase(chatId, 'uploading')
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
        if (currentChatId.value === chatId) msgListRef.value?.scrollToBottom()
      }

      try {
        updateThinking('正在解析日志并提取关键错误片段…')
        const requestId = newRequestId()
        const queued = await chatApi.runAnalysisAsync(logId, selectedModel.value, itemQuery, {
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
        updateThinking('规则引擎匹配 + 知识库检索中…')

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
        const errText = `分析 \`${fa.name}\` 失败：${formatApiError(e)}`
        processingMsg.thinking.elapsed = Math.max(
          1, Math.round((Date.now() - analysisStartedAt) / 1000),
        )
        await markAnalysisFailed(chatId, processingMsg, errText)
        fa.status = 'error'
        fa.error = e.response?.data?.detail || e.message
        ingestStops.get(logId)?.()
        ingestStops.delete(logId)
      }

      if (currentChatId.value === chatId) msgListRef.value?.scrollToBottom()
    }),
  )
}
async function streamChat(text: string, chatId: number, reuseMsg?: any, imageIds?: number[]) {
  const thinkStart = Date.now()
  const aId = thinkStart.toString()
  messageIds.add(aId)
  const msgs = ensureChatMessages(chatId)
  let replyMsg: any
  if (reuseMsg) {
    // 编辑重发：复用旧回答消息对象继续接收新回答（旧版本已归档进 versions）
    replyMsg = reuseMsg
  } else {
    msgs.push({
      id: aId, role: 'assistant', content: '', createdAt: thinkStart,
      thinking: { elapsed: 0, text: '', active: false }, sources: [] as ChatSource[],
    })
    // 必须经响应式代理取消息对象：直接持有原始对象，后续 token 追加不会触发渲染
    replyMsg = msgs[msgs.length - 1]
  }
  const scrollToBottomIfActive = () => {
    if (currentChatId.value === chatId) msgListRef.value?.scrollToBottom()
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
    selectedModel.value,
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
    async (_model: string) => {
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
      // 思维链短时默认展开，超过 500 字符自动折叠（太啰嗦）
      if (replyMsg._thinkOpen === undefined) {
        replyMsg._thinkOpen = replyMsg.thinking.text.length < 500
      }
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
    try {
      await chatApi.updateMessage(chatId, replyMsg._dbId, {
        content: replyMsg.content,
        sources: replyMsg.sources,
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
    if (currentChatId.value === chatId) msgListRef.value?.scrollToBottom()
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

  // 旧回答归档成上一版本，然后在**同一条消息**上重新生成。
  // 早期实现是把这条消息从本地列表截掉再新插一条：服务端旧行还在，
  // 切走会话再回来重新拉取时旧回答就“复活”，还会与新回答并存。
  const oldIdx = snapshotVersion(assistantMsg, assistantMsg.activeVersion ?? 0)
  const newIdx = oldIdx + 1
  assistantMsg.versions = [...(assistantMsg.versions || [])]
  assistantMsg.versions[newIdx] = { content: '' }
  assistantMsg.activeVersion = newIdx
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
    }).catch((e: any) => console.warn('[handleRegenerate] reset message failed:', e))
  }
  try {
    await streamChat(userMsg.content, chatId, assistantMsg)
  } finally {
    // 一个 token 都没回来（失败/被立即取消）：回退旧版本，别留空回答在库里
    if (!String(assistantMsg.content || '').trim()) {
      applyVersion(assistantMsg, oldIdx)
      if (assistantMsg._dbId != null) {
        await chatApi.updateMessage(chatId, assistantMsg._dbId, {
          content: assistantMsg.content,
          sources: assistantMsg.sources,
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
      const oldIdx = snapshotVersion(ans, ans.activeVersion ?? Math.max(0, newIdx - 1))
      ans.activeVersion = newIdx
      if (ans.versions && ans.versions.length <= newIdx) {
        ans.versions = [...ans.versions]
        ans.versions[newIdx] = { content: '' }
      }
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

  // 持久化当前浏览的版本（fire-and-forget）
  if (msg._dbId != null) {
    chatApi.updateMessage(chatId, msg._dbId, { content: msg.content, active_version: idx })
      .catch(e => console.warn('[handleSwitchVersion] persist failed:', e))
  }
  if (ans && ans._dbId != null && ans.versions?.[idx]) {
    chatApi.updateMessage(chatId, ans._dbId, {
      content: ans.content, sources: ans.sources, thinking: ans.thinking, active_version: idx,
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

async function generateDiagnosticReport() {
  if (messages.value.length === 0) {
    ElMessage.warning('当前对话暂无内容，请先进行对话或上传日志分析')
    return
  }
  showReportDialog.value = true
}

function onReportGenerate(selectedIds: Set<string>, format: 'markdown' | 'pdf' = 'markdown') {
  const selected = messages.value.filter(m => selectedIds.has(m.id))
  if (selected.length === 0) {
    ElMessage.warning('请至少选择一条消息')
    return
  }

  if (format === 'pdf') {
    // PDF 导出
    import('@/utils/pdfExport').then(({ exportToPdf }) => {
      const pdfMessages = selected.map((m: any) => ({
        role: m.role,
        content: m.content || '',
        createdAt: m.createdAt || Date.now(),
      }))
      exportToPdf(pdfMessages, {
        title: currentChatTitle.value,
        model: selectedModel.value,
        includeMetadata: true,
      }).then(() => {
        ElMessage.success(`PDF 报告已生成，包含 ${selected.length} 条消息`)
        showReportDialog.value = false
      }).catch((err: any) => {
        ElMessage.error('PDF 导出失败: ' + (err.message || '未知错误'))
      })
    }).catch((err: any) => {
      ElMessage.error('PDF 模块加载失败: ' + (err.message || '未知错误'))
    })
    return
  }

  // Markdown 导出
  const exportMessages: ExportMessage[] = selected.map((m: any) => ({
    role: m.role,
    content: m.content || '',
    createdAt: m.createdAt || Date.now(),
    sources: m.sources,
    thinking: m.thinking,
  }))

  exportChatUtil(exportMessages, {
    title: currentChatTitle.value,
    model: selectedModel.value,
    includeMetadata: true,
    includeSources: true,
    includeThinking: false,
  })

  ElMessage.success(`诊断报告已生成，包含 ${selected.length} 条消息`)
  showReportDialog.value = false
}

onMounted(async () => {
  selectedModel.value = localStorage.getItem('selectedModel') || 'deepseek-v4-flash'
  loadChatConcurrencyConfig()  // 多对话并行提问配置（管理后台系统参数）

  const savedChatId = getActiveChatId()
  // 先加载列表再恢复：避免用已删除/不属于当前用户的 id 发起注定 404 的请求
  const loaded = await loadSessions()
  if (!savedChatId || !loaded) return
  if (recentChats.value.some(c => c.id === savedChatId)) {
    // 只恢复消息，不跳转路由：刷新时停留在当前页面（知识库/诊断报告等）
    await selectChat(savedChatId, { navigate: false, silent: true })
  } else {
    // 列表里已没有该会话：静默清理恢复状态
    removeActiveChatId()
  }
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
</style>
