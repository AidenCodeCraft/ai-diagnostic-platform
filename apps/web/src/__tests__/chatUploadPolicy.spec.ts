import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { createMemoryHistory, createRouter } from 'vue-router'
import { createPinia } from 'pinia'
import { ElMessage } from 'element-plus'

import ChatLayout from '@/layouts/ChatLayout.vue'
import {
  FALLBACK_UPLOAD_POLICY,
  fallbackUploadPolicy,
  getUploadPolicy,
  normalizeUploadPolicy,
} from '@/api/uploadPolicy'

const clientMock = vi.hoisted(() => ({ get: vi.fn(), post: vi.fn() }))
vi.mock('@/api/client', () => ({ default: clientMock }))

const stub = vi.hoisted(() => ({
  template: '<div />',
  methods: { scrollToBottom() {} },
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
  emits: ['regenerate', 'editSend', 'retryAnalysis', 'reupload', 'switchVersion', 'annotate', 'selectClarification', 'downloadAnswer', 'previewFile', 'openKnowledge'],
  template: '<div class="list-stub" />',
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

vi.mock('@/components/chat/ChatSidebar.vue', () => ({ default: stub }))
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

const MiB = 1024 * 1024

function serverPolicy(overrides: Record<string, any> = {}) {
  return {
    max_upload_mb: 50,
    max_upload_bytes: 50 * MiB,
    max_image_size_mb: 6,
    max_image_bytes: 6 * MiB,
    max_chat_images: 3,
    max_chunk_size_mb: 4,
    max_chunk_size_bytes: 4 * MiB,
    accepted_chat_extensions: ['.log', '.txt', '.zip', '.md'],
    accepted_screenshot_types: ['image/png', 'image/jpeg', 'image/webp'],
    ...overrides,
  }
}

describe('uploadPolicy API', () => {
  beforeEach(() => {
    clientMock.get.mockReset()
  })

  it('请求公开的 /config/upload-policy 并归一化响应', async () => {
    clientMock.get.mockResolvedValueOnce({ data: serverPolicy() })
    const p = await getUploadPolicy()
    expect(clientMock.get).toHaveBeenCalledWith('/config/upload-policy')
    expect(p).toMatchObject({
      max_upload_mb: 50,
      max_upload_bytes: 50 * MiB,
      max_image_size_mb: 6,
      max_chat_images: 3,
      max_chunk_size_bytes: 4 * MiB,
    })
    expect(p.accepted_chat_extensions).toEqual(['.log', '.txt', '.zip', '.md'])
    expect(p.accepted_screenshot_types).toEqual(['image/png', 'image/jpeg', 'image/webp'])
  })

  it('响应无效 / 字段缺失时使用保守兜底（200MB / 5 张 / 8MiB 分片）', async () => {
    clientMock.get.mockResolvedValueOnce({ data: null })
    await expect(getUploadPolicy()).rejects.toThrow('上传限额响应无效')

    const p = normalizeUploadPolicy({ max_upload_mb: 30, max_chat_images: 2, accepted_chat_extensions: ['log', '.MD'] })
    expect(p.max_upload_mb).toBe(30)
    expect(p.max_upload_bytes).toBe(30 * MiB)
    expect(p.max_image_size_mb).toBe(30)
    expect(p.max_chat_images).toBe(2)
    expect(p.max_chunk_size_bytes).toBe(8 * MiB)
    expect(p.accepted_chat_extensions).toEqual(['log', '.MD'])
    expect(p.accepted_screenshot_types).toEqual(['image/png', 'image/jpeg', 'image/webp'])

    const fb = fallbackUploadPolicy()
    fb.max_chat_images = 99
    fb.accepted_chat_extensions.push('.exe')
    expect(FALLBACK_UPLOAD_POLICY.max_chat_images).toBe(5)
    expect(FALLBACK_UPLOAD_POLICY.accepted_chat_extensions).not.toContain('.exe')
    expect(fb.max_upload_bytes).toBe(200 * MiB)
  })
})

describe('ChatLayout 动态上传限额', () => {
  let currentPolicy: Record<string, any> = serverPolicy()
  let failPolicy = false
  const mounted: Array<{ unmount: () => void }> = []

  beforeEach(() => {
    vi.clearAllMocks()
    failPolicy = false
    currentPolicy = serverPolicy()
    sessionStorage.clear()
    sessionStorage.setItem('user', JSON.stringify({ username: '测试用户' }))
    sessionStorage.setItem('activeChatId:测试用户', '42')

    chatApiMock.listSessions.mockResolvedValue({
      data: { items: [{ id: 42, title: '测试对话', model: 'session-model' }] },
    })
    chatApiMock.getMessages.mockResolvedValue({ data: [] })
    chatApiMock.saveMessage.mockResolvedValue({ data: { id: 100 } })
    chatApiMock.updateMessage.mockResolvedValue({ data: {} })
    chatApiMock.sendMessageStream.mockResolvedValue(undefined)
    chatApiMock.uploadChatImage.mockResolvedValue({ data: { id: 1, status: 'succeeded', text: '识别文本' } })
    chatApiMock.getLogByRequest.mockRejectedValue(new Error('not found'))
    chatApiMock.initChunkedUpload.mockResolvedValue({ data: { upload_id: 'upload-1', received: [] } })
    chatApiMock.uploadChunk.mockResolvedValue({ data: {} })

    clientMock.get.mockReset()
    clientMock.get.mockImplementation((url: string) => {
      if (url === '/config/upload-policy') {
        return failPolicy
          ? Promise.reject(new Error('policy unavailable'))
          : Promise.resolve({ data: { ...currentPolicy } })
      }
      return Promise.resolve({ data: {} })
    })

    Object.defineProperty(URL, 'createObjectURL', { writable: true, configurable: true, value: vi.fn(() => 'blob:mock') })
    Object.defineProperty(URL, 'revokeObjectURL', { writable: true, configurable: true, value: vi.fn() })
  })

  afterEach(() => {
    while (mounted.length) mounted.pop()!.unmount()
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
    const wrapper = mount({ template: '<router-view />' }, { global: { plugins: [router, pinia] } })
    mounted.push(wrapper)
    await flushPromises()
    await flushPromises()
    return wrapper
  }

  function inputOf(wrapper: any) {
    return wrapper.findComponent(inputStub)
  }

  function emitFiles(wrapper: any, files: File[]) {
    const event = { target: { files, value: 'selected' } }
    inputOf(wrapper).vm.$emit('fileInput', event)
  }

  async function emitImages(wrapper: any, files: File[]) {
    inputOf(wrapper).vm.$emit('imageInput', files)
    await flushPromises()
    await flushPromises()
  }

  it('挂载时拉取策略并把限额、扩展名、截图类型注入 ChatInputArea', async () => {
    currentPolicy = serverPolicy({
      max_upload_mb: 50,
      max_upload_bytes: 50 * MiB,
      max_image_size_mb: 6,
      max_image_bytes: 6 * MiB,
      max_chat_images: 3,
      max_chunk_size_bytes: 4 * MiB,
      accepted_chat_extensions: ['.log', '.md'],
      accepted_screenshot_types: ['image/png', 'image/webp'],
    })
    const wrapper = await mountChat()
    expect(clientMock.get).toHaveBeenCalledWith('/config/upload-policy')
    const input = inputOf(wrapper)
    expect(input.props('maxUploadMb')).toBe(50)
    expect(input.props('maxImageMb')).toBe(6)
    expect(input.props('maxImages')).toBe(3)
    expect(input.props('acceptedChatExtensions')).toEqual(['.log', '.md'])
    expect(input.props('acceptedScreenshotTypes')).toEqual(['image/png', 'image/webp'])
    expect(input.props('uploadPolicyFallback')).toBe(false)
  })

  it('策略请求失败：保留保守默认并标记 fallback，不谎称服务端当前值', async () => {
    failPolicy = true
    const warn = vi.spyOn(console, 'warn').mockImplementation(() => {})
    const wrapper = await mountChat()
    const input = inputOf(wrapper)
    expect(input.props('maxUploadMb')).toBe(200)
    expect(input.props('maxImageMb')).toBe(200)
    expect(input.props('maxImages')).toBe(5)
    expect(input.props('uploadPolicyFallback')).toBe(true)
    expect(warn).toHaveBeenCalled()
    warn.mockRestore()
  })

  it('upload-policy-updated 事件重新拉取并更新限额', async () => {
    const wrapper = await mountChat()
    expect(inputOf(wrapper).props('maxUploadMb')).toBe(50)

    currentPolicy = serverPolicy({
      max_upload_mb: 7,
      max_upload_bytes: 7 * MiB,
      max_image_size_mb: 2,
      max_image_bytes: 2 * MiB,
      max_chat_images: 1,
    })
    window.dispatchEvent(new Event('upload-policy-updated'))
    await flushPromises()
    await flushPromises()

    expect(clientMock.get.mock.calls.filter(c => c[0] === '/config/upload-policy').length).toBe(2)
    const input = inputOf(wrapper)
    expect(input.props('maxUploadMb')).toBe(7)
    expect(input.props('maxImageMb')).toBe(2)
    expect(input.props('maxImages')).toBe(1)
    expect(input.props('uploadPolicyFallback')).toBe(false)
  })

  it('附件按动态扩展名（大小写不敏感）和 max_upload_bytes 校验，拒绝项明确提示而非静默跳过', async () => {
    currentPolicy = serverPolicy({
      max_upload_mb: 1,
      max_upload_bytes: 1 * MiB,
      accepted_chat_extensions: ['.log', '.md'],
    })
    const wrapper = await mountChat()
    const okMd = new File(['hello'], 'Guide.MD')
    const badTxt = new File(['hi'], 'notes.txt')
    const bigLog = new File([new Uint8Array(1 * MiB + 1)], 'big.log')
    const okLog = new File(['log'], 'ok.log')
    emitFiles(wrapper, [okMd, badTxt, bigLog, okLog])
    await flushPromises()

    const files = inputOf(wrapper).props('files') as Array<{ name: string }>
    expect(files.map(f => f.name)).toEqual(['Guide.MD', 'ok.log'])

    const warnings = vi.mocked(ElMessage.warning).mock.calls.map(c => String(c[0]))
    expect(warnings).toHaveLength(2)
    expect(warnings.some(w => w.includes('不支持的文件类型 "notes.txt"') && w.includes('.log、.md'))).toBe(true)
    expect(warnings.some(w => w.includes('文件 "big.log" 超过 1MB 限制'))).toBe(true)
  })

  it('截图按 MIME 白名单、单张大小和 max_chat_images 校验：pdf/gif/jpeg/超大/超额都不静默', async () => {
    currentPolicy = serverPolicy({
      max_image_size_mb: 1,
      max_image_bytes: 8,
      max_chat_images: 2,
      accepted_screenshot_types: ['image/png'],
    })
    const wrapper = await mountChat()
    const smallPng = (name: string) => new File([new Uint8Array(4)], name, { type: 'image/png' })
    const pdf = new File([new Uint8Array(4)], 'doc.pdf', { type: 'application/pdf' })
    const gif = new File([new Uint8Array(4)], 'a.gif', { type: 'image/gif' })
    const bigPng = new File([new Uint8Array(9)], 'big.png', { type: 'image/png' })
    const jpeg = new File([new Uint8Array(4)], 'a.jpg', { type: 'image/jpeg' })
    await emitImages(wrapper, [smallPng('a.png'), pdf, gif, bigPng, jpeg, smallPng('b.png'), smallPng('c.png')])

    const images = inputOf(wrapper).props('images') as Array<{ name: string; status: string }>
    expect(images.map(i => i.name)).toEqual(['a.png', 'b.png'])
    expect(images.every(i => i.status === 'done')).toBe(true)
    expect(chatApiMock.uploadChatImage).toHaveBeenCalledTimes(2)

    const warnings = vi.mocked(ElMessage.warning).mock.calls.map(c => String(c[0]))
    expect(warnings.filter(w => w.includes('不支持的截图类型'))).toHaveLength(3)
    expect(warnings.some(w => w.includes('"application/pdf"'))).toBe(true)
    expect(warnings.some(w => w.includes('"image/gif"'))).toBe(true)
    expect(warnings.some(w => w.includes('"image/jpeg"'))).toBe(true)
    expect(warnings.some(w => w === '截图 "big.png" 超过 1MB 限制，已跳过')).toBe(true)
    expect(warnings.some(w => w === '最多 2 张截图，本次仅保留前 2 张，请移除后再添加')).toBe(true)
  })

  it('截图识别中禁止发送（兜底校验）', async () => {
    chatApiMock.uploadChatImage.mockReturnValue(new Promise(() => {}))
    const wrapper = await mountChat()
    const png = new File([new Uint8Array(4)], 'a.png', { type: 'image/png' })
    const imagePromise = emitImages(wrapper, [png])
    // emitImages 内的 flushPromises 不等待永不 resolve 的上传；rest 仍需 await 其返回的 promise
    await imagePromise
    await wrapper.vm.$nextTick()
    const input = inputOf(wrapper)
    expect((input.props('images') as any[])[0].status).toBe('uploading')

    input.vm.$emit('update:modelValue', '请帮我分析')
    await wrapper.vm.$nextTick()
    input.vm.$emit('send')
    await flushPromises()

    expect(chatApiMock.sendMessageStream).not.toHaveBeenCalled()
    expect(vi.mocked(ElMessage.warning).mock.calls.map(c => String(c[0])))
      .toContain('截图识别中，请等待识别完成后再发送')
  })

  it('发送时按最新策略再校验：策略更新后已选附件不合规要阻止发送并保留附件', async () => {
    currentPolicy = serverPolicy({ max_upload_mb: 1, max_upload_bytes: 1 * MiB, accepted_chat_extensions: ['.log', '.md'] })
    const wrapper = await mountChat()
    emitFiles(wrapper, [new File(['hello'], 'guide.md')])
    await flushPromises()
    expect((inputOf(wrapper).props('files') as any[]).length).toBe(1)

    currentPolicy = serverPolicy({ max_upload_mb: 1, max_upload_bytes: 1 * MiB, accepted_chat_extensions: ['.log'] })
    window.dispatchEvent(new Event('upload-policy-updated'))
    await flushPromises()
    await flushPromises()

    const input = inputOf(wrapper)
    input.vm.$emit('update:modelValue', '请分析')
    await wrapper.vm.$nextTick()
    input.vm.$emit('send')
    await flushPromises()

    expect(vi.mocked(ElMessage.error).mock.calls.map(c => String(c[0])).some(w => w.includes('不支持的文件类型 "guide.md"')))
      .toBe(true)
    expect(chatApiMock.sendMessageStream).not.toHaveBeenCalled()
    expect((inputOf(wrapper).props('files') as any[]).length).toBe(1)
  })

  it('分片上传阈值取自策略 max_chunk_size_bytes（不再硬编码 8MiB）', async () => {
    currentPolicy = serverPolicy({
      max_upload_mb: 10,
      max_upload_bytes: 10 * MiB,
      max_chunk_size_mb: 1,
      max_chunk_size_bytes: 1 * MiB,
      accepted_chat_extensions: ['.log'],
    })
    const wrapper = await mountChat()
    // 上传最后一片时故意失败，流程退出；前面已按 1MiB 切出 0/1/2/3 共 4 片
    chatApiMock.uploadChunk.mockImplementation((_uploadId: string, index: number) => {
      if (index === 3) return Promise.reject(new Error('stop after observing chunks'))
      return Promise.resolve({ data: {} })
    })
    emitFiles(wrapper, [new File([new Uint8Array(3 * MiB + 10)], 'big.log')])
    await flushPromises()
    expect((inputOf(wrapper).props('files') as any[]).length).toBe(1)

    const input = inputOf(wrapper)
    input.vm.$emit('update:modelValue', '请分析大日志')
    await wrapper.vm.$nextTick()
    input.vm.$emit('send')
    await flushPromises()
    await flushPromises()
    await flushPromises()

    // 3MiB+10 按 1MiB 分片应为 4 片；若仍硬编码 8MiB 则只会走单请求上传
    expect(chatApiMock.initChunkedUpload).toHaveBeenCalledTimes(1)
    expect(chatApiMock.initChunkedUpload.mock.calls[0][0]).toMatchObject({ filename: 'big.log', size: 3 * MiB + 10 })
    const chunkCalls = chatApiMock.uploadChunk.mock.calls
    expect(chunkCalls.map((c: any[]) => c[1])).toEqual([0, 1, 2, 3])
    expect((chunkCalls[0][2] as Blob).size).toBe(1 * MiB)
    expect((chunkCalls[3][2] as Blob).size).toBe(10)
  })
})
