import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import FavoritesDrawer from '@/components/chat/ux/FavoritesDrawer.vue'

const api = vi.hoisted(() => ({
  listFavorites: vi.fn(), getFavoriteCitation: vi.fn(), updateFavorite: vi.fn(), deleteFavorite: vi.fn(),
}))
const messages = vi.hoisted(() => ({ success: vi.fn(), error: vi.fn(), info: vi.fn() }))
const messageBox = vi.hoisted(() => ({ confirm: vi.fn() }))
vi.mock('@/api/workspace', () => ({ workspaceApi: api }))
vi.mock('element-plus', () => ({ ElMessage: messages, ElMessageBox: messageBox }))

const DrawerStub = {
  props: ['modelValue', 'title'],
  emits: ['update:modelValue', 'open'],
  template: '<div v-if="modelValue" class="drawer-stub"><slot /></div>',
}
const DialogStub = {
  props: ['modelValue', 'title'],
  emits: ['update:modelValue'],
  template: '<div v-if="modelValue" class="dialog-stub"><slot /><slot name="footer" /></div>',
}
const mounted: VueWrapper<any>[] = []

function deferred<T = any>() {
  let resolve!: (value: T) => void
  let reject!: (reason?: any) => void
  const promise = new Promise<T>((res, rej) => { resolve = res; reject = rej })
  return { promise, resolve, reject }
}

function favorite(id: number, overrides: Record<string, any> = {}) {
  return {
    id, title: `收藏${id}`, question: `问题${id}`, content: `内容${id}`, excerpt: `内容${id}`,
    device_model: 'D-1', fault_code: 'E01', tags: ['电源'],
    source_model: 'deepseek-v3', source_version: 0, source_created_at: '2026-12-01T08:00:00Z',
    ...overrides,
  }
}

function mountOpen() {
  const wrapper = mount(FavoritesDrawer, {
    props: { modelValue: true },
    global: { stubs: { 'el-drawer': DrawerStub, 'el-dialog': DialogStub, 'el-input': true } },
  })
  mounted.push(wrapper)
  return wrapper
}

async function clickSearch(wrapper: VueWrapper<any>) {
  await wrapper.find('.fd-btn.primary').trigger('click')
  await flushPromises()
}

function titles(wrapper: VueWrapper<any>): string[] {
  return wrapper.findAll('.fd-card-head strong').map(el => el.text())
}

describe('FavoritesDrawer 收藏真实分页', () => {
  beforeEach(() => {
    Object.values(api).forEach(fn => fn.mockReset())
    Object.values(messages).forEach(fn => fn.mockReset())
    messageBox.confirm.mockReset()
  })

  afterEach(() => {
    while (mounted.length) mounted.pop()!.unmount()
  })

  it('首页显示总数/已加载数，加载更多按后端 offset 追加并按 id 去重，has_more=false 后隐藏按钮', async () => {
    api.listFavorites
      .mockResolvedValueOnce({ data: { items: [favorite(1), favorite(2)], total: 45, has_more: true, page: 1, page_size: 20 } })
      .mockResolvedValueOnce({ data: { items: [favorite(2, { title: '重复项必须忽略' }), favorite(3)], total: 45, has_more: false, page: 2, page_size: 20 } })
    const wrapper = mountOpen()
    await clickSearch(wrapper)

    const firstArgs = api.listFavorites.mock.calls[0][0]
    expect(firstArgs).toMatchObject({ page: 1, page_size: 20 })
    expect(firstArgs.q).toBeUndefined()
    expect(firstArgs.device_model).toBeUndefined()
    expect(firstArgs.fault_code).toBeUndefined()
    expect(wrapper.find('[data-testid="favorites-summary"]').text()).toBe('共 45 条 · 已加载 2 条')
    expect(titles(wrapper)).toEqual(['收藏1', '收藏2'])
    const more = wrapper.find('[data-testid="favorites-load-more"]')
    expect(more.exists()).toBe(true)
    expect(more.text()).toBe('加载更多')

    await more.trigger('click')
    await flushPromises()
    expect(api.listFavorites.mock.calls[1][0]).toMatchObject({ page: 2, page_size: 20 })
    expect(titles(wrapper)).toEqual(['收藏1', '收藏2', '收藏3'])
    expect(wrapper.find('[data-testid="favorites-summary"]').text()).toBe('共 45 条 · 已加载 3 条')
    expect(wrapper.find('[data-testid="favorites-load-more"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="favorites-end"]').exists()).toBe(true)
  })

  it('has_more=false 时不显示加载更多；旧后端缺 has_more 时按 total 兼容推断', async () => {
    api.listFavorites.mockResolvedValueOnce({ data: { items: [favorite(1), favorite(2)], total: 2, has_more: false } })
    const wrapper = mountOpen()
    await clickSearch(wrapper)
    expect(wrapper.find('[data-testid="favorites-load-more"]').exists()).toBe(false)
    expect(titles(wrapper)).toHaveLength(2)

    // 旧形状（无 has_more/page 字段）：total 大于已收到数时仍可继续加载
    api.listFavorites.mockResolvedValueOnce({ data: { items: [favorite(4), favorite(5)], total: 6 } })
    await clickSearch(wrapper)
    expect(wrapper.find('[data-testid="favorites-load-more"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="favorites-summary"]').text()).toBe('共 6 条 · 已加载 2 条')
  })

  it('加载更多失败时保留已有列表并可重试，重试成功后清除错误并追加', async () => {
    api.listFavorites
      .mockResolvedValueOnce({ data: { items: [favorite(1), favorite(2)], total: 30, has_more: true } })
      .mockRejectedValueOnce({ message: '网络断开' })
      .mockResolvedValueOnce({ data: { items: [favorite(3)], total: 30, has_more: false } })
    const wrapper = mountOpen()
    await clickSearch(wrapper)

    await wrapper.find('[data-testid="favorites-load-more"]').trigger('click')
    await flushPromises()
    expect(titles(wrapper)).toEqual(['收藏1', '收藏2'])
    expect(wrapper.find('.fd-load-more-error').text()).toContain('加载更多失败：网络断开')
    expect(wrapper.find('.fd-load-more-error').text()).toContain('已保留已加载的收藏')
    const retry = wrapper.find('[data-testid="favorites-load-more"]')
    expect(retry.exists()).toBe(true)
    expect(retry.text()).toBe('重试加载更多')
    expect(retry.attributes('disabled')).toBeUndefined()
    expect(wrapper.find('.fd-btn.primary').text()).toBe('搜索')

    await retry.trigger('click')
    await flushPromises()
    expect(api.listFavorites.mock.calls[2][0]).toMatchObject({ page: 2, page_size: 20 })
    expect(titles(wrapper)).toEqual(['收藏1', '收藏2', '收藏3'])
    expect(wrapper.find('.fd-load-more-error').exists()).toBe(false)
    expect(wrapper.find('[data-testid="favorites-load-more"]').exists()).toBe(false)
  })

  it('筛选变化重置第一页并防止旧请求覆盖新结果', async () => {
    const stale = deferred()
    const fresh = deferred()
    api.listFavorites
      .mockImplementationOnce(() => stale.promise)
      .mockImplementationOnce(() => fresh.promise)
    const wrapper = mountOpen()

    await wrapper.find('.fd-btn.primary').trigger('click')
    expect(api.listFavorites.mock.calls[0][0]).toMatchObject({ page: 1, page_size: 20 })

    await wrapper.find('input[aria-label="搜索收藏"]').setValue('保险丝')
    await wrapper.find('.fd-btn.primary').trigger('click')
    expect(api.listFavorites.mock.calls[1][0]).toMatchObject({ q: '保险丝', page: 1, page_size: 20 })

    fresh.resolve({ data: { items: [favorite(10)], total: 1, has_more: false } })
    await flushPromises()
    expect(titles(wrapper)).toEqual(['收藏10'])
    expect(wrapper.find('[data-testid="favorites-summary"]').text()).toBe('共 1 条 · 已加载 1 条')
    expect(wrapper.find('[data-testid="favorites-load-more"]').exists()).toBe(false)
    expect(wrapper.find('.fd-btn.primary').text()).toBe('搜索')

    // 第一次请求（旧筛选）晚到：必须被丢弃，不覆盖新筛选的结果与分页状态
    stale.resolve({ data: { items: [favorite(1), favorite(2)], total: 45, has_more: true } })
    await flushPromises()
    expect(titles(wrapper)).toEqual(['收藏10'])
    expect(wrapper.find('[data-testid="favorites-summary"]').text()).toBe('共 1 条 · 已加载 1 条')
    expect(wrapper.find('[data-testid="favorites-load-more"]').exists()).toBe(false)
  })

  it('刷新后旧 loadMore 晚到不覆盖新列表，筛选变化后 offset 从新第一页重新开始', async () => {
    const staleMore = deferred()
    api.listFavorites
      .mockResolvedValueOnce({ data: { items: [favorite(1), favorite(2)], total: 30, has_more: true } })
      .mockImplementationOnce(() => staleMore.promise)
      .mockResolvedValueOnce({ data: { items: [favorite(50)], total: 3, has_more: true } })
      .mockResolvedValueOnce({ data: { items: [favorite(51)], total: 3, has_more: false } })
    const wrapper = mountOpen()
    await clickSearch(wrapper)

    await wrapper.find('[data-testid="favorites-load-more"]').trigger('click')
    expect(api.listFavorites.mock.calls[1][0]).toMatchObject({ page: 2, page_size: 20 })
    // 加载更多挂起时刷新（搜索新筛选）：loadingMore 应解除，旧响应被丢弃
    await wrapper.find('input[aria-label="搜索收藏"]').setValue('新条件')
    await wrapper.find('.fd-btn.primary').trigger('click')
    await flushPromises()
    expect(api.listFavorites.mock.calls[2][0]).toMatchObject({ q: '新条件', page: 1, page_size: 20 })
    expect(titles(wrapper)).toEqual(['收藏50'])

    staleMore.resolve({ data: { items: [favorite(3), favorite(4)], total: 30, has_more: true } })
    await flushPromises()
    expect(titles(wrapper)).toEqual(['收藏50'])
    expect(wrapper.find('[data-testid="favorites-summary"]').text()).toBe('共 3 条 · 已加载 1 条')
    const more = wrapper.find('[data-testid="favorites-load-more"]')
    expect(more.exists()).toBe(true)
    expect(more.attributes('disabled')).toBeUndefined()

    // 新筛选的下一页 offset 从新第一页已收到的 1 开始，而不是旧列表的 4
    await more.trigger('click')
    await flushPromises()
    expect(api.listFavorites.mock.calls[3][0]).toMatchObject({ q: '新条件', page: 2, page_size: 20 })
    expect(titles(wrapper)).toEqual(['收藏50', '收藏51'])
    expect(wrapper.find('[data-testid="favorites-load-more"]').exists()).toBe(false)
  })

  it('筛选输入已改动但未搜索时点击加载更多，按新筛选回到第一页而不是追加到旧列表', async () => {
    api.listFavorites
      .mockResolvedValueOnce({ data: { items: [favorite(1), favorite(2)], total: 30, has_more: true } })
      .mockResolvedValueOnce({ data: { items: [favorite(9)], total: 1, has_more: false } })
    const wrapper = mountOpen()
    await clickSearch(wrapper)

    await wrapper.find('input[aria-label="按设备型号筛选"]').setValue('D-9')
    await wrapper.find('[data-testid="favorites-load-more"]').trigger('click')
    await flushPromises()
    expect(api.listFavorites.mock.calls[1][0]).toMatchObject({ device_model: 'D-9', page: 1, page_size: 20 })
    expect(titles(wrapper)).toEqual(['收藏9'])
    expect(wrapper.find('[data-testid="favorites-summary"]').text()).toBe('共 1 条 · 已加载 1 条')
    expect(wrapper.find('[data-testid="favorites-load-more"]').exists()).toBe(false)
  })
})
