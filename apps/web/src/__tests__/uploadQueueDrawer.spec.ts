import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { mount, type VueWrapper } from '@vue/test-utils'
import UploadQueueDrawer from '@/components/chat/ux/UploadQueueDrawer.vue'
import {
  registerUploadReselectHandler, resetUploadQueueForTests, uploadQueueState, type UploadQueueItem,
} from '@/composables/useUploadQueue'

const DrawerStub = {
  props: ['modelValue', 'title'],
  emits: ['update:modelValue', 'open', 'close'],
  template: '<div v-if="modelValue" class="drawer-stub"><slot /></div>',
}
const mounted: VueWrapper<any>[] = []

function queueItem(overrides: Partial<UploadQueueItem>): UploadQueueItem {
  return {
    id: 'x', kind: 'file', name: 'x.log', size: 1024, status: 'failed', progress: 0, speedBps: 0,
    retryCount: 0, nextRetryAt: 0, updatedAt: 1, ...overrides,
  }
}

describe('UploadQueueDrawer 诚实提示与重新选择入口', () => {
  beforeEach(() => {
    resetUploadQueueForTests()
    localStorage.clear()
  })

  afterEach(() => {
    while (mounted.length) mounted.pop()!.unmount()
    registerUploadReselectHandler(null)
    resetUploadQueueForTests()
    localStorage.clear()
  })

  it('刷新后缺少 File 句柄显示“重新选择文件”，点击同时调用 reselect 处理器并广播 reselect 事件', async () => {
    uploadQueueState.savedAt = Date.now()
    uploadQueueState.items = [
      queueItem({
        id: 'after-refresh', name: 'boot.log', progress: 42,
        error: '页面刷新中断，进度元数据已保存，请重新选择文件继续',
      }),
      queueItem({ id: 'done', kind: 'image', name: 'shot.png', status: 'completed', progress: 100 }),
    ]
    const handler = vi.fn()
    registerUploadReselectHandler(handler)
    const wrapper = mount(UploadQueueDrawer, {
      props: { modelValue: true },
      global: { stubs: { 'el-drawer': DrawerStub } },
    })
    mounted.push(wrapper)

    const saved = wrapper.find('.uq-saved').text()
    expect(saved).toContain('上传进度已保存')
    expect(saved).toContain('刷新后需重新选择文件继续')
    expect(saved).toContain('已完整上传的日志会自动找回')
    expect(saved).not.toContain('断点续传')

    const failedCard = wrapper.find('.uq-card.status-failed')
    const action = failedCard.find('.uq-actions button')
    expect(action.text()).toBe('重新选择文件')
    expect(action.attributes('title')).toContain('原文件句柄已丢失')
    expect(action.attributes('title')).toContain('重新选择文件')
    expect(failedCard.find('.uq-error').text()).toContain('请重新选择文件继续')
    // 已完整上传的日志仍在队列里，可自动找回；不再显示“重新选择”。
    const doneCard = wrapper.find('.uq-card.status-completed')
    expect(doneCard.text()).toContain('shot.png')
    expect(doneCard.find('.uq-actions button').text()).toBe('移除')

    await action.trigger('click')
    const payload = { id: 'after-refresh', kind: 'file', name: 'boot.log' }
    expect(handler).toHaveBeenCalledTimes(1)
    expect(handler).toHaveBeenCalledWith(payload)
    expect(wrapper.emitted('reselect')).toEqual([[payload]])
    expect(wrapper.emitted('retry')).toBeUndefined()
    expect(wrapper.emitted('remove')).toBeUndefined()
  })

  it('处理器尚未接线时仍发出 reselect 事件供父级兜底', async () => {
    uploadQueueState.savedAt = Date.now()
    uploadQueueState.items = [queueItem({ id: 'no-handler', name: 'missing.log' })]
    const wrapper = mount(UploadQueueDrawer, {
      props: { modelValue: true },
      global: { stubs: { 'el-drawer': DrawerStub } },
    })
    mounted.push(wrapper)
    await wrapper.find('.uq-card.status-failed .uq-actions button').trigger('click')
    expect(wrapper.emitted('reselect')).toEqual([[{ id: 'no-handler', kind: 'file', name: 'missing.log' }]])
  })
})
