import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { createMemoryHistory, createRouter } from 'vue-router'
import { createPinia } from 'pinia'
import { nextTick, watch } from 'vue'
import { ElMessage } from 'element-plus'

import ChatLayout from '@/layouts/ChatLayout.vue'
import ExportDialog from '@/components/chat/ux/ExportDialog.vue'

const clientMock = vi.hoisted(() => ({ get: vi.fn(), post: vi.fn() }))
vi.mock('@/api/client', () => ({ default: clientMock }))

const stub = vi.hoisted(() => ({
  template: '<div />',
  methods: { scrollToBottom() {} },
}))

const sidebarStub = vi.hoisted(() => ({
  name: 'ChatSidebar',
  emits: ['chatMenu', 'selectChat', 'newChat', 'renameChat', 'deleteChat', 'toggleSearch'],
  template: '<div class="sidebar-stub" />',
}))

const inputStub = vi.hoisted(() => ({
  name: 'ChatInputArea',
  props: [
    'modelValue', 'files', 'images', 'selectedModel', 'isUploading', 'isStreaming',
    'maxUploadMb', 'maxImageMb', 'maxImages', 'acceptedChatExtensions',
    'acceptedScreenshotTypes', 'uploadPolicyFallback',
  ],
  emits: ['update:modelValue', 'send', 'stop', 'fileInput', 'imageInput', 'removeImage', 'removeFile', 'modelChange'],
  template: '<div class="input-stub" />',
}))

const listStub = vi.hoisted(() => ({
  name: 'ChatMessageList',
  props: ['messages', 'sessionModel', 'loading', 'chatId'],
  emits: ['regenerate', 'editSend', 'retryAnalysis', 'reupload', 'switchVersion', 'annotate', 'selectClarification', 'openExport', 'previewFile', 'openKnowledge'],
  template: '<div class="list-stub" />',
  methods: { scrollToBottom() {} },
}))

const chatApiMock = vi.hoisted(() => ({
  listSessions: vi.fn(),
  getMessages: vi.fn(),
  saveMessage: vi.fn(),
  createSession: vi.fn(),
  deleteSession: vi.fn(),
  updateSession: vi.fn(),
  updateMessage: vi.fn(),
  sendMessageStream: vi.fn(),
  uploadChatImage: vi.fn(),
  initChunkedUpload: vi.fn(),
  uploadChunk: vi.fn(),
  getLogByRequest: vi.fn(),
}))
vi.mock('@/api/chat', () => ({ chatApi: chatApiMock }))

vi.mock('@/api/admin', () => ({
  adminApi: {
    updateUser: vi.fn(),
    getSystemConfig: vi.fn().mockResolvedValue({ data: { parallel_chat_enabled: true, max_parallel_chats: 3 } }),
  },
}))

vi.mock('@/stores/user', () => ({
  useUserStore: () => ({ userName: '测试用户', isAdmin: false, user: null, logout: vi.fn() }),
}))

vi.mock('@/utils/export', () => ({ exportChat: vi.fn() }))

vi.mock('@/composables/useChatBranch', () => ({
  useChatBranch: () => ({
    state: { currentBranchId: 'main' },
    currentBranch: null,
    branchCount: 1,
    createBranch: vi.fn(),
    switchBranch: vi.fn(),
    getBranches: () => [],
    reset: vi.fn(),
    deleteBranch: vi.fn(),
  }),
}))

vi.mock('@/components/chat/ChatSidebar.vue', () => ({ default: sidebarStub }))
vi.mock('@/components/chat/ChatMessageList.vue', () => ({ default: listStub }))
vi.mock('@/components/chat/ChatInputArea.vue', () => ({ default: inputStub }))
vi.mock('@/components/common/UserMenu.vue', () => ({ default: stub }))
vi.mock('@/components/common/SettingsDialog.vue', () => ({ default: stub }))
vi.mock('@/components/common/HelpDialog.vue', () => ({ default: stub }))
vi.mock('@/components/common/DownloadDialog.vue', () => ({ default: stub }))
vi.mock('@/components/common/BranchPanel.vue', () => ({ default: stub }))
vi.mock('@/components/common/GoldenSampleDialog.vue', () => ({ default: stub }))

vi.mock('element-plus', () => ({
  ElMessage: { success: vi.fn(), error: vi.fn(), warning: vi.fn() },
  ElMessageBox: { prompt: vi.fn(), confirm: vi.fn() },
}))

/**
 * el-dialog 替身：仅在 modelValue 为 true 时渲染默认插槽与 footer 插槽；
 * 打开（false → true，或初始即为 true）时像真实 el-dialog 一样发出 open 事件，
 * 让 ExportDialog 的 prepare() 按 initialScope / initialSelectedIds 初始化选项。
 */
const dialogStub = {
  name: 'ElDialog',
  props: { modelValue: { type: Boolean, default: false } },
  emits: ['update:modelValue', 'open'],
  template: '<div v-if="modelValue" class="dialog-stub"><slot /><slot name="footer" /></div>',
  setup(props: any, { emit }: any) {
    watch(() => props.modelValue, (open: boolean) => { if (open) emit('open') }, { immediate: true })
  },
}

const MiB = 1024 * 1024

/** 两个版本的回答：模型、内容、引用各不相同；thinking 是绝不能导出的内部内容 */
const ANSWER = {
  id: 12,
  role: 'assistant',
  content: '当前版回答 B',
  model: 'model-beta',
  active_version: 1,
  versions: [
    {
      content: '旧版回答 A',
      model: 'model-alpha',
      sources: [{ title: '旧版引用 Alpha', doc_id: 'doc-a', section: 'sec-a', url: 'https://example.com/a' }],
    },
    {
      content: '当前版回答 B',
      model: 'model-beta',
      sources: [{ title: '新版引用 Beta', doc_id: 'doc-b', section: 'sec-b', url: 'https://example.com/b' }],
      thinking: { text: '内部推理-thinking-秘密', elapsed: 2 },
    },
  ],
  thinking: { text: '顶层思维链-也不应导出', elapsed: 1 },
  created_at: '2026-12-01T10:00:00Z',
}

const QUESTION = {
  id: 11,
  role: 'user',
  content: '新问题 Beta',
  model: null,
  active_version: 1,
  versions: [{ content: '旧问题 Alpha' }, { content: '新问题 Beta' }],
  created_at: '2026-12-01T09:59:00Z',
}

function readBlob(blob: Blob): Promise<string> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader()
    reader.onload = () => resolve(String(reader.result ?? ''))
    reader.onerror = () => reject(reader.error)
    reader.readAsText(blob)
  })
}

function todayStamp(): string {
  return new Date().toISOString().slice(0, 10).replace(/-/g, '')
}

describe('回答版本证据导出（统一走 ExportDialog）', () => {
  const mounted: Array<{ unmount: () => void }> = []
  let blobs: Blob[] = []
  let anchors: Array<{ download: string; href: string }> = []
  let clickSpy: ReturnType<typeof vi.spyOn> | null = null

  beforeEach(() => {
    vi.clearAllMocks()
    blobs = []
    anchors = []
    sessionStorage.clear()
    localStorage.clear()
    sessionStorage.setItem('user', JSON.stringify({ username: '测试用户' }))
    sessionStorage.setItem('activeChatId:测试用户', '42')

    chatApiMock.listSessions.mockResolvedValue({
      data: { items: [{ id: 42, title: '设备掉线诊断', model: 'session-creation-model' }] },
    })
    chatApiMock.getMessages.mockResolvedValue({ data: [QUESTION, ANSWER] })
    // 与真实数据库一致：每次保存返回新的自增消息 ID（避免提问与回答拿到同一个 _dbId）
    let saveSeq = 100
    chatApiMock.saveMessage.mockImplementation(() => Promise.resolve({ data: { id: ++saveSeq } }))
    chatApiMock.updateMessage.mockResolvedValue({ data: {} })
    chatApiMock.sendMessageStream.mockResolvedValue(undefined)
    chatApiMock.uploadChatImage.mockResolvedValue({ data: { id: 1, status: 'succeeded', text: '识别文本' } })
    chatApiMock.getLogByRequest.mockRejectedValue(new Error('not found'))
    chatApiMock.initChunkedUpload.mockResolvedValue({ data: { upload_id: 'upload-1', received: [] } })
    chatApiMock.uploadChunk.mockResolvedValue({ data: {} })

    clientMock.get.mockReset()
    clientMock.get.mockImplementation((url: string) => {
      if (url === '/config/upload-policy') {
        return Promise.resolve({
          data: {
            max_upload_mb: 50,
            max_upload_bytes: 50 * MiB,
            max_image_size_mb: 6,
            max_image_bytes: 6 * MiB,
            max_chat_images: 3,
            max_chunk_size_mb: 4,
            max_chunk_size_bytes: 4 * MiB,
            accepted_chat_extensions: ['.log', '.txt', '.zip', '.md'],
            accepted_screenshot_types: ['image/png', 'image/jpeg', 'image/webp'],
          },
        })
      }
      return Promise.resolve({ data: {} })
    })

    Object.defineProperty(URL, 'createObjectURL', {
      writable: true,
      configurable: true,
      value: vi.fn((blob: Blob) => {
        blobs.push(blob)
        return `blob:mock-${blobs.length}`
      }),
    })
    Object.defineProperty(URL, 'revokeObjectURL', { writable: true, configurable: true, value: vi.fn() })

    clickSpy = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(function (this: HTMLAnchorElement) {
      anchors.push({ download: this.download, href: this.href })
    })
  })

  afterEach(() => {
    while (mounted.length) mounted.pop()!.unmount()
    clickSpy?.mockRestore()
    clickSpy = null
    vi.useRealTimers()
    document.body.innerHTML = ''
  })

  async function mountChat() {
    const pinia = createPinia()
    const router = createRouter({
      history: createMemoryHistory(),
      routes: [{ path: '/', component: ChatLayout, children: [{ path: 'chat', component: stub }] }],
    })
    router.push('/chat')
    await router.isReady()
    const wrapper = mount({ template: '<router-view />' }, {
      global: { plugins: [router, pinia], stubs: { 'el-dialog': dialogStub } },
    })
    mounted.push(wrapper)
    await flushPromises()
    await flushPromises()
    return wrapper
  }

  function listOf(wrapper: any) {
    return wrapper.findComponent(listStub)
  }

  function messagesOf(wrapper: any): any[] {
    return listOf(wrapper).props('messages') as any[]
  }

  function inputOf(wrapper: any) {
    return wrapper.findComponent(inputStub)
  }

  /** 点击导出对话框主按钮「生成并下载 Markdown」 */
  async function confirmDownload(wrapper: any) {
    const btn = wrapper.find('.dialog-stub .ex-btn.primary')
    expect(btn.exists()).toBe(true)
    expect(btn.text()).toContain('生成并下载 Markdown')
    expect((btn.element as HTMLButtonElement).disabled).toBe(false)
    await btn.trigger('click')
    await flushPromises()
  }

  /** 回答动作「导出…」：只打开统一导出对话框（不直接下载），等预览就绪 */
  async function openAnswerExport(wrapper: any, msg: any) {
    listOf(wrapper).vm.$emit('openExport', msg)
    await nextTick()
    await flushPromises()
    expect(anchors).toHaveLength(0)
    expect(blobs).toHaveLength(0)
    expect(wrapper.find('.dialog-stub').exists()).toBe(true)
    expect(wrapper.findComponent(ExportDialog).props('modelValue')).toBe(true)
    expect(wrapper.find('[data-testid="export-preview"]').exists()).toBe(true)
  }

  /** 打开侧栏会话菜单并点击「导出」 */
  async function clickExport(wrapper: any) {
    const sidebar = wrapper.findComponent(sidebarStub)
    sidebar.vm.$emit('chatMenu', { clientX: 10, clientY: 20 }, { id: 42 })
    await nextTick()
    const buttons = Array.from(document.querySelectorAll('.chat-menu-popup button')) as HTMLElement[]
    const exportBtn = buttons.find(b => b.textContent?.includes('导出')) as HTMLElement
    expect(exportBtn).toBeTruthy()
    exportBtn.click()
    await flushPromises()
    expect(wrapper.find('.dialog-stub').exists()).toBe(true)
  }

  function setUpLegacyMessages(data: any[]) {
    chatApiMock.getMessages.mockResolvedValue({ data })
  }

  it('加载会话后列表收到每条回答自己的 model（active version），不是会话创建模型', async () => {
    const wrapper = await mountChat()
    const list = listOf(wrapper)
    expect(chatApiMock.getMessages).toHaveBeenCalledWith(42)

    const msgs = messagesOf(wrapper)
    expect(msgs).toHaveLength(2)
    expect(list.props('sessionModel')).toBe('session-creation-model')
    expect(msgs[0].model).toBeUndefined()
    expect(msgs[1].model).toBe('model-beta')
    expect(msgs[1].activeVersion).toBe(1)
    expect(msgs[1].sources[0].title).toBe('新版引用 Beta')
    expect(msgs[1].versions[0].model).toBe('model-alpha')
    // thinking 仍在内存里用于展示，但导出路径不能带上它
    expect(msgs[1].thinking.text).toBe('内部推理-thinking-秘密')
  })

  it('回答动作「导出…」走统一导出对话框：一键下载当前版本回答与对应提问，不含 thinking 与旧版本', async () => {
    const wrapper = await mountChat()
    const msgs = messagesOf(wrapper)

    await openAnswerExport(wrapper, msgs[1])

    // 默认勾选范围=已选消息：当前回答 + 它对应的提问（不是整段会话）
    const checkedRadios = wrapper.findAll('.dialog-stub input[type="radio"]')
      .filter(r => (r.element as HTMLInputElement).checked)
      .map(r => (r.element as HTMLInputElement).value)
    expect(checkedRadios).toEqual(['selected'])
    const start = wrapper.find('[data-testid="export-preview-start"]').text()
    expect(start).toContain('新问题 Beta')
    expect(start).toContain('当前版回答 B')
    expect(start).toContain('- 范围：勾选消息')
    expect(start).not.toContain('旧版回答 A')
    // 诊断抬头功能已下线：导出界面和预览都不再显示抬头项
    expect(wrapper.find('[data-testid="export-preview-header"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="export-include-header"]').exists()).toBe(false)

    await confirmDownload(wrapper)

    expect(anchors).toHaveLength(1)
    expect(anchors[0].download).toBe(`设备掉线诊断-已选1条-${todayStamp()}.md`)
    expect(anchors[0].href).toBe('blob:mock-1')
    expect(blobs).toHaveLength(1)
    expect(blobs[0].type).toBe('text/markdown;charset=utf-8')

    const content = await readBlob(blobs[0])
    expect(content).toContain('# 设备掉线诊断')
    expect(content).toContain('- 会话 ID：42')
    expect(content).toContain('- 范围：勾选消息')
    expect(content).toContain('- 包含回答数：1')
    expect(content).toContain('- 模型：model-beta')
    expect(content).toContain('- 版本：v2/2')
    expect(content).toContain('## 问题')
    expect(content).toContain('新问题 Beta')
    expect(content).toContain('## 回答 1')
    expect(content).toContain('当前版回答 B')
    expect(content).toContain('### 引用来源')
    expect(content).toContain('1. 新版引用 Beta')

    // 绝不能把旧版本或另一个模型的内容/引用混进来，也不能泄露 thinking 或内部引用元数据
    expect(content).not.toContain('model-alpha')
    expect(content).not.toContain('旧版回答 A')
    expect(content).not.toContain('旧版引用 Alpha')
    expect(content).not.toContain('doc-a')
    expect(content).not.toContain('doc-b')
    expect(content).not.toContain('https://example.com/b')
    expect(content).not.toContain('session-creation-model')
    expect(content).not.toContain('内部推理-thinking-秘密')
    expect(content).not.toContain('顶层思维链-也不应导出')
    expect(content).not.toContain('思考过程')
    expect(content).not.toContain('## 思考')

    expect(URL.createObjectURL).toHaveBeenCalledTimes(1)
    expect(ElMessage.success).toHaveBeenCalledWith('Markdown 已生成并开始下载')
    // 下载完成后对话框关闭
    expect(wrapper.find('.dialog-stub').exists()).toBe(false)

    // 延迟释放 object URL：刚下载时不能立刻 revoke，约 1s 后才释放
    expect(URL.revokeObjectURL).not.toHaveBeenCalled()
    await new Promise(resolve => setTimeout(resolve, 1100))
    expect(URL.revokeObjectURL).toHaveBeenCalledWith('blob:mock-1')
  })

  it('版本切换后在导出对话框下载的是切换后的版本：模型、内容、引用、版本号都随版本变化', async () => {
    const wrapper = await mountChat()
    let msgs = messagesOf(wrapper)
    expect(msgs[1].model).toBe('model-beta')

    listOf(wrapper).vm.$emit('switchVersion', msgs[0], 0)
    await flushPromises()
    await nextTick()

    msgs = messagesOf(wrapper)
    expect(msgs[0].content).toBe('旧问题 Alpha')
    expect(msgs[0].activeVersion).toBe(0)
    expect(msgs[0].model).toBeUndefined()
    expect(msgs[1].content).toBe('旧版回答 A')
    expect(msgs[1].activeVersion).toBe(0)
    expect(msgs[1].model).toBe('model-alpha')
    expect(msgs[1].sources[0].title).toBe('旧版引用 Alpha')

    // 版本切换要持久化：versions + model + active_version
    const ansCall = chatApiMock.updateMessage.mock.calls.find((c: any[]) => c[1] === 12)
    expect(ansCall).toBeTruthy()
    expect(ansCall![0]).toBe(42)
    expect(ansCall![2]).toMatchObject({
      content: '旧版回答 A',
      active_version: 0,
      model: 'model-alpha',
    })
    expect(ansCall![2].versions).toHaveLength(2)
    expect(ansCall![2].versions[0].model).toBe('model-alpha')
    expect(ansCall![2].versions[1].model).toBe('model-beta')

    await openAnswerExport(wrapper, msgs[1])
    await confirmDownload(wrapper)

    expect(anchors).toHaveLength(1)
    expect(anchors[0].download).toBe(`设备掉线诊断-已选1条-${todayStamp()}.md`)
    const content = await readBlob(blobs[0])

    expect(content).toContain('- 模型：model-alpha')
    expect(content).toContain('- 版本：v1/2')
    expect(content).toContain('旧问题 Alpha')
    expect(content).toContain('旧版回答 A')
    expect(content).toContain('1. 旧版引用 Alpha')
    expect(content).not.toContain('model-beta')
    expect(content).not.toContain('当前版回答 B')
    expect(content).not.toContain('新版引用 Beta')
    expect(content).not.toContain('内部推理-thinking-秘密')
    expect(content).not.toContain('顶层思维链-也不应导出')
  })

  it('会话级导出：从侧栏菜单进入同一导出对话框，每条回答带自己的实际模型、版本证据和引用，不导出 thinking', async () => {
    const wrapper = await mountChat()
    await clickExport(wrapper)

    // 侧栏「导出」不再直接下载，而是打开导出对话框并默认整段会话
    expect(anchors).toHaveLength(0)
    const sessionRadio = wrapper.find('.dialog-stub input[type="radio"][value="session"]')
    expect((sessionRadio.element as HTMLInputElement).checked).toBe(true)
    await confirmDownload(wrapper)

    expect(anchors).toHaveLength(1)
    expect(anchors[0].download).toBe(`设备掉线诊断-${todayStamp()}.md`)
    expect(blobs[0].type).toBe('text/markdown;charset=utf-8')
    const content = await readBlob(blobs[0])

    expect(content).toContain('# 设备掉线诊断')
    expect(content).toContain('- 会话 ID：42')
    expect(content).toContain('- 范围：整段会话')
    expect(content).toContain('- 包含回答数：1')
    expect(content).toContain('- 模型：model-beta')
    expect(content).toContain('- 版本：v2/2')
    expect(content).toContain('## 问题')
    expect(content).toContain('新问题 Beta')
    expect(content).toContain('## 回答 1')
    expect(content).toContain('当前版回答 B')
    expect(content).toContain('1. 新版引用 Beta')

    expect(content).not.toContain('session-creation-model')
    expect(content).not.toContain('model-alpha')
    expect(content).not.toContain('旧版回答 A')
    expect(content).not.toContain('旧版引用 Alpha')
    expect(content).not.toContain('内部推理-thinking-秘密')
    expect(content).not.toContain('顶层思维链-也不应导出')
    expect(content).not.toContain('思考过程')
    expect(ElMessage.success).toHaveBeenCalledWith('Markdown 已生成并开始下载')
  })

  it('会话级导出逐回答取各自模型：不同回答不同 model，历史无 model 才回退会话模型，绝不用当前选中模型', async () => {
    setUpLegacyMessages([
      { id: 21, role: 'user', content: '问题一' },
      { id: 22, role: 'assistant', content: '回答来自 X', model: 'model-x', sources: [{ title: '来源 X', doc_id: 'doc-x' }] },
      { id: 23, role: 'user', content: '问题二' },
      { id: 24, role: 'assistant', content: '回答来自 Y', model: 'model-y', sources: [{ title: '来源 Y', doc_id: 'doc-y' }] },
      { id: 25, role: 'user', content: '历史问题' },
      { id: 26, role: 'assistant', content: '历史回答没有模型', model: null, sources: [{ title: '历史来源', doc_id: 'doc-legacy' }] },
    ])
    const wrapper = await mountChat()
    // 当前选中的模型只影响后续发送，不应参与导出
    inputOf(wrapper).vm.$emit('modelChange', 'model-selected-now')
    await nextTick()

    await clickExport(wrapper)
    await confirmDownload(wrapper)
    expect(anchors).toHaveLength(1)
    const content = await readBlob(blobs[0])

    expect(content).toContain('- 包含回答数：3')
    expect(content).toContain('- 模型：model-x')
    expect(content).toContain('- 模型：model-y')
    // 历史回答没有 model：回退到会话创建模型（与会话列表展示一致），而不是未知模型或选中模型
    expect(content).toContain('- 模型：session-creation-model')
    expect(content).toContain('回答来自 X')
    expect(content).toContain('回答来自 Y')
    expect(content).toContain('历史回答没有模型')
    expect(content).toContain('1. 来源 X')
    expect(content).toContain('1. 来源 Y')
    expect(content).toContain('1. 历史来源')
    expect(content.match(/### 引用来源/g)).toHaveLength(3)
    expect(content).not.toContain('doc-x')
    expect(content).not.toContain('doc-y')
    expect(content).not.toContain('doc-legacy')
    expect(content).toContain('- 版本：v1/1')
    expect(content).not.toContain('model-selected-now')
    expect(content).not.toContain('未知模型')
  })

  it('旧消息（没有 versions / model）导出时回退会话模型，引用仍用消息级 sources', async () => {
    setUpLegacyMessages([
      { id: 31, role: 'user', content: '历史提问：设备风扇异响', created_at: '2026-11-01T08:00:00Z' },
      {
        id: 32,
        role: 'assistant',
        content: '历史回答：请先检查轴承。',
        model: null,
        sources: [{ title: '历史维修手册', doc_id: 'legacy-doc', section: '风扇章节', url: 'https://example.com/manual' }],
        created_at: '2026-11-01T08:01:00Z',
      },
    ])
    const wrapper = await mountChat()
    const msgs = messagesOf(wrapper)
    expect(msgs[1].model).toBeUndefined()
    expect(msgs[1].versions).toBeUndefined()

    await openAnswerExport(wrapper, msgs[1])
    await confirmDownload(wrapper)

    expect(anchors).toHaveLength(1)
    expect(anchors[0].download).toBe(`设备掉线诊断-已选1条-${todayStamp()}.md`)
    const content = await readBlob(blobs[0])
    expect(content).toContain('- 模型：session-creation-model')
    expect(content).toContain('- 版本：v1/1')
    expect(content).toContain('历史提问：设备风扇异响')
    expect(content).toContain('历史回答：请先检查轴承。')
    expect(content).toContain('1. 历史维修手册')
    expect(content).not.toContain('未知模型')
    expect(content).not.toContain('legacy-doc')
    expect(content).not.toContain('doc_id：')
    expect(content).not.toContain('https://example.com/manual')
  })

  it('导出失败时在对话框内明确提示，不静默失败、不直接触发下载；关闭后可重新从侧栏整段导出', async () => {
    const wrapper = await mountChat()
    Object.defineProperty(URL, 'createObjectURL', {
      writable: true,
      configurable: true,
      value: vi.fn(() => { throw new Error('blob unavailable') }),
    })

    await openAnswerExport(wrapper, messagesOf(wrapper)[1])
    await confirmDownload(wrapper)
    const alert = wrapper.find('.dialog-stub [role="alert"]')
    expect(alert.exists()).toBe(true)
    expect(alert.text()).toContain('导出失败：blob unavailable')
    expect(anchors).toHaveLength(0)
    expect(ElMessage.success).not.toHaveBeenCalled()
    // 失败后对话框保持打开，可重试
    expect(wrapper.find('.dialog-stub').exists()).toBe(true)

    wrapper.findComponent(ExportDialog).vm.$emit('update:modelValue', false)
    await nextTick()
    await flushPromises()
    expect(wrapper.find('.dialog-stub').exists()).toBe(false)

    await clickExport(wrapper)
    const sessionRadio = wrapper.find('.dialog-stub input[type="radio"][value="session"]')
    expect((sessionRadio.element as HTMLInputElement).checked).toBe(true)
    await confirmDownload(wrapper)
    expect(wrapper.find('.dialog-stub [role="alert"]').text()).toContain('导出失败：blob unavailable')
    expect(anchors).toHaveLength(0)
  })

  it('刷新恢复：active_version 指向版本的 model 优先于消息顶层 model', async () => {
    setUpLegacyMessages([
      { id: 51, role: 'user', content: '问题' },
      {
        id: 52,
        role: 'assistant',
        content: '当前显示回答',
        model: 'top-level-model',
        active_version: 0,
        versions: [
          { content: '版本一回答', model: 'version-one-model', sources: [] },
          { content: '版本二回答', model: 'version-two-model', sources: [] },
        ],
      },
    ])
    const wrapper = await mountChat()
    const msgs = messagesOf(wrapper)
    expect(msgs[1].content).toBe('版本一回答')
    expect(msgs[1].activeVersion).toBe(0)
    expect(msgs[1].model).toBe('version-one-model')

    await openAnswerExport(wrapper, msgs[1])
    await confirmDownload(wrapper)
    const content = await readBlob(blobs[0])
    expect(content).toContain('- 模型：version-one-model')
    expect(content).toContain('- 版本：v1/2')
    expect(content).toContain('版本一回答')
    expect(content).not.toContain('top-level-model')
    expect(content).not.toContain('version-two-model')
  })

  it('选择模型发送：流式请求使用选中模型，done.model 写入助手消息与 saveMessage，导出用实际 done.model', async () => {
    chatApiMock.getMessages.mockResolvedValue({ data: [] })
    chatApiMock.sendMessageStream.mockImplementation(async (...args: any[]) => {
      args[3]('实际回答内容')
      args[8]([{ title: '实际引用来源', doc_id: 'doc-actual' }])
      args[4]('actual-model-y')
    })
    const wrapper = await mountChat()
    const input = inputOf(wrapper)

    input.vm.$emit('modelChange', 'selected-model-x')
    input.vm.$emit('update:modelValue', '设备掉线怎么排查？')
    await nextTick()
    expect(listOf(wrapper).props('messages')).toHaveLength(0)

    input.vm.$emit('send')
    await flushPromises()
    await flushPromises()
    await flushPromises()

    expect(chatApiMock.sendMessageStream).toHaveBeenCalledTimes(1)
    const call = chatApiMock.sendMessageStream.mock.calls[0]
    expect(call[0]).toBe(42)
    expect(call[1]).toBe('设备掉线怎么排查？')
    expect(call[2]).toBe('selected-model-x')

    const msgs = messagesOf(wrapper)
    expect(msgs.map((m: any) => m.role)).toEqual(['user', 'assistant'])
    const reply = msgs[1]
    expect(reply.content).toBe('实际回答内容')
    expect(reply.model).toBe('actual-model-y')
    expect(reply.sources[0].title).toBe('实际引用来源')

    const assistantSave = chatApiMock.saveMessage.mock.calls.find((c: any[]) => c[1] === 'assistant')
    expect(assistantSave).toBeTruthy()
    expect(assistantSave![2]).toBe('实际回答内容')
    expect(assistantSave![3]).toEqual([{ title: '实际引用来源', doc_id: 'doc-actual' }])
    // 实际 model 随助手消息持久化（extra.model）
    expect(assistantSave![8]).toEqual({ model: 'actual-model-y' })
    // 用户消息不需要记录模型
    const userSave = chatApiMock.saveMessage.mock.calls.find((c: any[]) => c[1] === 'user')
    expect(userSave).toBeTruthy()
    expect(userSave![8]).toBeUndefined()

    await openAnswerExport(wrapper, reply)
    await confirmDownload(wrapper)
    const content = await readBlob(blobs[blobs.length - 1])
    expect(content).toContain('- 模型：actual-model-y')
    expect(content).toContain('- 版本：v1/1')
    expect(content).toContain('设备掉线怎么排查？')
    expect(content).toContain('实际回答内容')
    expect(content).toContain('1. 实际引用来源')
    expect(content).not.toContain('doc-actual')
    expect(content).not.toContain('selected-model-x')
    expect(content).not.toContain('session-creation-model')
  })

  it('done.model 缺失时才回退到发送时选择的模型，并同样持久化到助手消息', async () => {
    chatApiMock.getMessages.mockResolvedValue({ data: [] })
    chatApiMock.sendMessageStream.mockImplementation(async (...args: any[]) => {
      args[3]('回退模型回答')
      args[4]('')
    })
    const wrapper = await mountChat()
    const input = inputOf(wrapper)

    input.vm.$emit('modelChange', 'selected-model-fallback')
    input.vm.$emit('update:modelValue', '回退测试问题')
    await nextTick()
    input.vm.$emit('send')
    await vi.waitFor(() => {
      expect(messagesOf(wrapper)).toHaveLength(2)
      expect(chatApiMock.saveMessage.mock.calls.some((c: any[]) => c[1] === 'assistant')).toBe(true)
    }, { timeout: 2000 })

    const msgs = messagesOf(wrapper)
    expect(msgs).toHaveLength(2)
    expect(msgs[1].content).toBe('回退模型回答')
    expect(msgs[1].model).toBe('selected-model-fallback')
    const assistantSave = chatApiMock.saveMessage.mock.calls.find((c: any[]) => c[1] === 'assistant')
    expect(assistantSave).toBeTruthy()
    expect(assistantSave![8]).toEqual({ model: 'selected-model-fallback' })
  })
})
