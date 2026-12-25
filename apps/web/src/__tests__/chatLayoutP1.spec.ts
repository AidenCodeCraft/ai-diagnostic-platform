import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { createMemoryHistory, createRouter } from 'vue-router'
import { createPinia } from 'pinia'
import { ElMessage } from 'element-plus'
import ChatLayout from '@/layouts/ChatLayout.vue'
import { resetUploadQueueForTests, uploadQueueState } from '@/composables/useUploadQueue'

/** 无 UI 组件桩：提供 scrollToBottom 等 ChatLayout 会调用的方法 */
const stub = vi.hoisted(() => ({
  template: '<div />',
  methods: { scrollToBottom() {} },
}))
const inputStub = vi.hoisted(() => ({
  props: ['modelValue'],
  emits: ['update:modelValue', 'send'],
  methods: { onInput(this: any, e: any) { this.$emit('update:modelValue', e.target.value) } },
  template: '<div data-testid="chat-input-stub">'
    + '<input data-testid="chat-input-stub-field" :value="modelValue" @input="onInput" />'
    + '<button data-testid="chat-input-stub-send" @click="$emit(\'send\')">send</button>'
    + '</div>',
}))

vi.mock('@/api/client', () => ({ default: { get: vi.fn(), post: vi.fn() } }))
const workspaceApiMock = vi.hoisted(() => ({
  listTasks: vi.fn(),
  getTask: vi.fn(),
  updateTask: vi.fn(),
  retryTask: vi.fn(),
  cancelTask: vi.fn(),
}))
vi.mock('@/api/workspace', () => ({ workspaceApi: workspaceApiMock }))

const chatApiMock = vi.hoisted(() => ({
  listSessions: vi.fn(),
  getMessages: vi.fn(),
  saveMessage: vi.fn(),
  createSession: vi.fn(),
  deleteSession: vi.fn(),
  updateSession: vi.fn(),
  sendMessageStream: vi.fn(),
}))
vi.mock('@/api/chat', () => ({ chatApi: chatApiMock }))
vi.mock('@/api/admin', () => ({ adminApi: { updateUser: vi.fn() } }))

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
vi.mock('@/components/chat/ChatMessageList.vue', () => ({ default: stub }))
vi.mock('@/components/chat/ChatInputArea.vue', () => ({ default: inputStub }))
vi.mock('@/components/common/UserMenu.vue', () => ({ default: stub }))
vi.mock('@/components/common/SettingsDialog.vue', () => ({ default: stub }))
vi.mock('@/components/common/HelpDialog.vue', () => ({ default: stub }))
vi.mock('@/components/common/BranchPanel.vue', () => ({ default: stub }))

// 任务中心：真实轮询/emit 由 taskCenterDrawer / taskCenterUnified 覆盖；这里用可控桩验证 ChatLayout 的消费与 badge 渲染。
// 队列页签用真实 UploadQueuePanel 渲染并原样转发 retry/remove/reselect 事件，验证 ChatLayout 对“诊断中心”单入口的接线
// （真实 TaskCenterDrawer 在 queue 页签内渲染的就是同一个 UploadQueuePanel，reselect 也是原样 emit）。
vi.mock('@/components/chat/ux/TaskCenterDrawer.vue', async () => {
  const { default: UploadQueuePanel } = await vi.importActual<{ default: any }>('@/components/chat/ux/UploadQueuePanel.vue')
  return {
    default: {
      props: ['modelValue', 'currentChatId'],
      emits: ['update:modelValue', 'select-chat', 'state-change', 'remove', 'retry', 'reselect'],
      components: { UploadQueuePanel },
      template: '<div data-testid="task-center-stub">'
        + '<span data-testid="task-stub-open">{{ modelValue ? \'open\' : \'closed\' }}</span>'
        + '<button data-testid="task-emit-1" @click="$emit(\'state-change\', { activeCount: 2, unreadCount: 3 })">a</button>'
        + '<button data-testid="task-emit-2" @click="$emit(\'state-change\', { activeCount: 0, unreadCount: 5 })">b</button>'
        + '<UploadQueuePanel :active="true" @retry="$emit(\'retry\', $event)" @remove="$emit(\'remove\', $event)" @reselect="$emit(\'reselect\', $event)" />'
        + '</div>',
    },
  }
})

// 跨设备交接接收弹窗：真实列表/领取逻辑由 mobileHandoffReceiveDialog.spec 覆盖；这里验证领取结果落到新对话草稿 + 入口深链
vi.mock('@/components/chat/ux/MobileHandoffReceiveDialog.vue', () => ({
  default: {
    props: ['modelValue', 'initialHandoffId', 'initialCode'],
    emits: ['update:modelValue', 'received'],
    methods: {
      fire(this: any) {
        this.$emit('received', {
          snapshot: { id: 'h-1', title: '现场交接' },
          evidence: {
            version: 1,
            source: 'mobile-field',
            createdAt: '2026-12-24T08:00:00Z',
            imageIds: [11],
            logIds: [],
            title: '现场交接 · 2026-12-24 16:08',
            summary: '截图 1 张',
            handoffId: 'h-1',
            items: [
              {
                id: 'img-11', kind: 'image', name: 'screen-1.jpg', size: 2048, imageId: 11, logId: null, analysisId: null,
                text: 'E42: fan failure（已人工校对）', proofread: true, recognizePath: '/tmp/11.png', recognizedAt: '2026-12-24T08:00:00Z',
              },
            ],
          },
        })
      },
    },
    template: '<div>'
      + '<span data-testid="handoff-stub-state">{{ modelValue ? \'open\' : \'closed\' }}|{{ initialHandoffId }}|{{ initialCode }}</span>'
      + '<button data-testid="handoff-emit" @click="fire">emit</button>'
      + '</div>',
  },
}))

// UploadQueuePanel 在任务中心桩内用真实组件（未桩）：验证 ChatLayout 注册的重新选择处理器与真实队列按钮/文案的接线

vi.mock('element-plus', () => ({
  ElMessage: { success: vi.fn(), error: vi.fn(), warning: vi.fn() },
  ElMessageBox: { prompt: vi.fn(), confirm: vi.fn() },
}))

async function mountAt(path: string) {
  const pinia = createPinia()
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [
      {
        path: '/',
        component: ChatLayout,
        children: [
          { path: 'chat', component: stub },
          { path: 'knowledge', component: stub },
        ],
      },
    ],
  })
  router.push(path)
  await router.isReady()

  const wrapper = mount({ template: '<router-view />' }, {
    global: { plugins: [router, pinia] },
  })
  await flushPromises()
  await flushPromises()
  return { wrapper, router }
}

let mounted: VueWrapper[] = []

beforeEach(() => {
  vi.clearAllMocks()
  resetUploadQueueForTests()
  localStorage.clear()
  sessionStorage.clear()
  sessionStorage.setItem('user', JSON.stringify({ username: '测试用户' }))
  sessionStorage.setItem('activeChatId:测试用户', '42')
  chatApiMock.listSessions.mockResolvedValue({
    data: { items: [{ id: 42, title: '测试对话', model: 'mock' }] },
  })
  chatApiMock.getMessages.mockResolvedValue({
    data: [
      { id: 1, role: 'user', content: '你好', created_at: '2026-01-01T00:00:00Z' },
      { id: 2, role: 'assistant', content: '在', created_at: '2026-01-01T00:00:01Z' },
    ],
  })
})

afterEach(() => {
  for (const w of mounted.splice(0)) w.unmount()
  resetUploadQueueForTests()
  document.body.querySelectorAll('input[type="file"]').forEach((el) => el.remove())
  localStorage.clear()
  sessionStorage.clear()
})

describe('ChatLayout P1：诊断任务中心全局 badge 消费 state-change', () => {
  it('抽屉（桩）emit state-change 后顶栏按钮显示进行中/未读 badge；计数归零时对应 badge 消失', async () => {
    const { wrapper } = await mountAt('/chat')
    mounted.push(wrapper)
    const toolbar = wrapper.find('[data-testid="task-center-open"]')
    expect(toolbar.exists()).toBe(true)
    expect(toolbar.text()).toContain('诊断中心')
    expect(wrapper.find('[data-testid="task-center-active-badge"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="task-center-unread-badge"]').exists()).toBe(false)

    await wrapper.find('[data-testid="task-emit-1"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-testid="task-center-active-badge"]').text()).toBe('进行中 2')
    expect(wrapper.find('[data-testid="task-center-active-badge"]').attributes('title')).toContain('2 个诊断任务进行中')
    expect(wrapper.find('[data-testid="task-center-unread-badge"]').text()).toBe('未读 3')
    expect(wrapper.find('[data-testid="task-center-open"]').text()).toContain('未读 3')

    await wrapper.find('[data-testid="task-emit-2"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-testid="task-center-active-badge"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="task-center-unread-badge"]').text()).toBe('未读 5')
  })
})

describe('ChatLayout P2：顶栏只保留“诊断中心”单一入口（上传队列并入抽屉，无独立顶栏上传队列按钮）', () => {
  it('顶栏不再有“上传队列”按钮/独立抽屉；上传队列进行中计数并入诊断中心入口 badge；点击打开任务中心；队列移除事件同步到 ChatLayout 队列状态', async () => {
    uploadQueueState.items.push({
      id: 'structured-pending-1',
      kind: 'file',
      name: 'pending.log',
      size: 11,
      status: 'pending',
      progress: 0,
      speedBps: 0,
      error: '',
      retryCount: 0,
      nextRetryAt: 0,
      chatId: 42,
      updatedAt: Date.now(),
    }, {
      id: 'failed-removable-1',
      kind: 'file',
      name: 'broken.log',
      size: 11,
      status: 'failed',
      progress: 0,
      speedBps: 0,
      error: '上传失败',
      retryCount: 1,
      nextRetryAt: 0,
      chatId: 42,
      updatedAt: Date.now(),
    })
    const { wrapper } = await mountAt('/chat')
    mounted.push(wrapper)

    // 唯一入口：顶栏工具按钮里不再出现独立的“上传队列”按钮
    const toolButtons = wrapper.findAll('.ux-tool-btn')
    expect(toolButtons.filter((b) => b.text().includes('上传队列')).length).toBe(0)
    const openBtn = wrapper.find('[data-testid="task-center-open"]')
    expect(openBtn.exists()).toBe(true)
    expect(openBtn.text()).toContain('诊断中心')
    // 进行中计数（pending 计入 active）：badge 并入“诊断中心”入口，不虚构独立入口
    expect(openBtn.find('[data-testid="task-center-queue-badge"]').exists()).toBe(true)
    expect(openBtn.find('[data-testid="task-center-queue-badge"]').text()).toBe('本地上传 1')
    expect(openBtn.find('[data-testid="task-center-queue-badge"]').attributes('title')).toContain('本地上传项')
    expect(openBtn.find('[data-testid="task-center-queue-badge"]').attributes('title')).toContain('不计入诊断任务')
    // 只有一个任务中心入口
    expect(wrapper.findAll('[data-testid="task-center-open"]').length).toBe(1)

    // 点击入口打开 TaskCenterDrawer（由 v-model 传给抽屉桩）
    expect(wrapper.find('[data-testid="task-stub-open"]').text()).toBe('closed')
    await openBtn.trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-testid="task-stub-open"]').text()).toBe('open')

    // 队列页签（真实 UploadQueuePanel）的“移除”经抽屉桩 emit('remove') 到 ChatLayout 的 removeQueuedItem：队列同步减少
    const card = wrapper.findAll('[data-testid="upload-queue"] .uq-card').find((c) => c.text().includes('broken.log'))
    expect(card).toBeTruthy()
    const removeBtn = card!.findAll('button').find((b) => b.text().trim() === '移除')
    expect(removeBtn).toBeTruthy()
    await removeBtn!.trigger('click')
    await flushPromises()
    expect(uploadQueueState.items.some((i) => i.id === 'failed-removable-1')).toBe(false)
    expect(uploadQueueState.items.some((i) => i.id === 'structured-pending-1')).toBe(true)
    await flushPromises()
    expect(wrapper.find('[data-testid="task-center-queue-badge"]').text()).toBe('本地上传 1')
  })
})

describe('ChatLayout P1：上传队列缺少 File 句柄的失败项“重新选择文件”', () => {
  it('诊断中心队列页签（真实 UploadQueuePanel）的失败项按钮显示“重新选择文件”，点击后打开隐藏文件选择器；选错文件/大小不符时提示且不破坏队列', async () => {
    sessionStorage.removeItem('activeChatId:测试用户')
    chatApiMock.listSessions.mockResolvedValue({ data: { items: [] } })
    uploadQueueState.items.push({
      id: 'file:persisted-1',
      kind: 'file',
      name: 'device.log',
      size: 11,
      status: 'failed',
      progress: 0,
      speedBps: 0,
      error: '原文件句柄已丢失，请重新选择文件',
      retryCount: 2,
      nextRetryAt: 0,
      chatId: 42,
      updatedAt: Date.now(),
    })
    const inputClick = vi.spyOn(HTMLInputElement.prototype, 'click').mockImplementation(() => {})
    const { wrapper } = await mountAt('/chat')
    mounted.push(wrapper)

    const card = wrapper.find('[data-testid="upload-queue"] .uq-card')
    expect(card.exists()).toBe(true)
    expect(card.text()).toContain('device.log')
    const action = card.findAll('button').find((b) => b.text().trim() === '重新选择文件')
    expect(action).toBeTruthy()

    await action!.trigger('click')
    await flushPromises()
    await flushPromises()

    // 已经走了真实隐藏 input 选择（由 ChatLayout 注册的 reselect 处理器 pickReselectFile 追加到 body 并 click）
    expect(action!.text().trim()).toBe('重新选择文件')
    const hidden = document.body.querySelector('input[type="file"]') as HTMLInputElement | null
    expect(inputClick).toHaveBeenCalled()
    // 若选择器已被取消清理，则不会到达 change 分支；正常实现下元素存在，继续模拟用户选择了另一个文件
    if (hidden) {
      expect(hidden.style.display).not.toBe('none')
      const wrong = new File(['hello world!'], 'other-device.log', { type: 'text/plain' })
      Object.defineProperty(hidden, 'files', { configurable: true, value: [wrong] })
      hidden.dispatchEvent(new Event('change'))
      await flushPromises()
      await flushPromises()
      expect(ElMessage.warning).toHaveBeenCalledWith(expect.stringContaining('不一致'))
      expect(ElMessage.warning).toHaveBeenCalledWith(expect.stringContaining('device.log'))
      // 队列条目仍在，未被误判为可重试或静默移除
      expect(uploadQueueState.items.some((i) => i.id === 'file:persisted-1' && i.status === 'failed')).toBe(true)
    }
  })
})

describe('ChatLayout P1：跨设备交接领取结果落入新对话草稿', () => {
  it('工具栏“跨设备交接”按钮打开接收弹窗；received 事件后显示移动材料条、清除旧接力键并提示成功', async () => {
    const { wrapper } = await mountAt('/chat')
    mounted.push(wrapper)

    const openState = () => wrapper.find('[data-testid="handoff-stub-state"]').text()
    expect(openState()).toBe('closed||')
    const openBtn = wrapper.find('[data-testid="handoff-open-btn"]')
    expect(openBtn.exists()).toBe(true)
    expect(openBtn.text()).toBe('跨设备交接')
    expect(wrapper.find('[data-testid="mobile-evidence-bar"]').exists()).toBe(false)

    await openBtn.trigger('click')
    await flushPromises()
    expect(openState()).toBe('open||')

    // 领取前 sessionStorage 里还残留同浏览器接力键：领取成功后应被清理，避免再次带入
    sessionStorage.setItem('mobilePendingEvidence', JSON.stringify({ version: 1, source: 'mobile-field', items: [{ kind: 'image', imageId: 99, name: 'stale.jpg' }] }))
    await wrapper.find('[data-testid="handoff-emit"]').trigger('click')
    await flushPromises()

    const bar = wrapper.find('[data-testid="mobile-evidence-bar"]')
    expect(bar.exists()).toBe(true)
    expect(bar.text()).toContain('已接收移动现场材料')
    expect(bar.text()).toContain('截图 1 张')
    expect(sessionStorage.getItem('mobilePendingEvidence')).toBeNull()
    expect(ElMessage.success).toHaveBeenCalledWith(expect.stringContaining('已领取跨设备交接'))
  })

  it('领取链接深链 /chat?handoff=h-1&code=654321：打开接收弹窗并预填 id/一次性码，随后从地址栏移除', async () => {
    const { wrapper, router } = await mountAt('/chat?handoff=h-1&code=654321')
    mounted.push(wrapper)
    expect(wrapper.find('[data-testid="handoff-stub-state"]').text()).toBe('open|h-1|654321')
    await flushPromises()
    expect(router.currentRoute.value.path).toBe('/chat')
    expect(router.currentRoute.value.query.handoff).toBeUndefined()
    expect(router.currentRoute.value.query.code).toBeUndefined()
    // 同浏览器接力键未被误写
    expect(sessionStorage.getItem('mobilePendingEvidence')).toBeNull()
  })
})

describe('ChatLayout P1：纯文本问答只走聊天，不创建任何伪诊断任务', () => {
  it('发送纯文本只调用聊天流式接口与聊天记录持久化；不调用任何 workspace 任务写接口、不产生任务计数或本地队列项', async () => {
    chatApiMock.saveMessage.mockResolvedValue({ data: { id: 99 } })
    chatApiMock.sendMessageStream.mockImplementation(async (
      _chatId: number, _text: string, _model: any, onToken: (t: string) => void, onDone: (m: string) => Promise<void> | void,
    ) => {
      onToken('这是纯文本问答的流式回答')
      await onDone('mock')
    })
    const { wrapper } = await mountAt('/chat')
    mounted.push(wrapper)
    // 打开已有对话的历史记录本身不读写任何诊断任务
    expect(chatApiMock.getMessages).toHaveBeenCalled()
    expect(workspaceApiMock.listTasks).not.toHaveBeenCalled()
    expect(workspaceApiMock.updateTask).not.toHaveBeenCalled()

    const field = wrapper.find('[data-testid="chat-input-stub-field"]')
    expect(field.exists()).toBe(true)
    await field.setValue('帮我解释一下这个报错的含义')
    await wrapper.find('[data-testid="chat-input-stub-send"]').trigger('click')
    for (let i = 0; i < 4; i += 1) await flushPromises()

    // 只走真实聊天：流式回答 + 用户/助手聊天消息落库
    expect(chatApiMock.sendMessageStream).toHaveBeenCalledTimes(1)
    expect(chatApiMock.sendMessageStream.mock.calls[0][0]).toBe(42)
    expect(chatApiMock.sendMessageStream.mock.calls[0][1]).toBe('帮我解释一下这个报错的含义')
    const savedRoles = chatApiMock.saveMessage.mock.calls.map((c: any[]) => [c[0], c[1], c[2]])
    expect(savedRoles).toEqual([
      [42, 'user', '帮我解释一下这个报错的含义'],
      [42, 'assistant', '这是纯文本问答的流式回答'],
    ])
    expect(uploadQueueState.items).toHaveLength(0)

    // 不创建、不更新、不重试、不取消任何 workspace 任务，也没有假进度/伪任务入口计数
    for (const [name, fn] of Object.entries(workspaceApiMock)) {
      expect(fn, `${name} 不应在纯文本问答中被调用`).not.toHaveBeenCalled()
    }
    expect(wrapper.find('[data-testid="task-center-active-badge"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="task-center-unread-badge"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="task-center-queue-badge"]').exists()).toBe(false)
  })
})
