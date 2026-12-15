import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { defineComponent, h } from 'vue'
import AdminDetailDrawer from '@/components/admin/AdminDetailDrawer.vue'
import { CONVERSATION_DRAWER_WIDTH_KEY } from '@/utils/drawerWidth'

/**
 * 三个详情抽屉（对话内容 / 用户反馈 / 样本详情）共用一个宽度记忆键：
 * 首开默认半屏、拖宽后写回同一个 localStorage，三处读到的宽度因此始终一致。
 * 这里直接挂载 AdminDetailDrawer，验证共享键的读取、写回与 chatLayout 版心。
 */
const DrawerStub = defineComponent({
  name: 'ElDrawer',
  props: { modelValue: Boolean, size: [Number, String], withHeader: Boolean },
  emits: ['update:modelValue', 'resize-end', 'closed'],
  setup(props, { slots, attrs }) {
    return () =>
      h('div', { class: ['stub-drawer', attrs.class], 'data-size': String(props.size) }, [
        h('div', { class: 'stub-drawer-body' }, slots.default?.()),
      ])
  },
})

function mountDrawer(props: Record<string, unknown> = {}) {
  return mount(AdminDetailDrawer, {
    props: {
      modelValue: true,
      title: '样本详情',
      storageKey: CONVERSATION_DRAWER_WIDTH_KEY,
      ...props,
    },
    global: { stubs: { 'el-drawer': DrawerStub } },
  })
}

describe('后台详情抽屉共享宽度', () => {
  beforeEach(() => {
    localStorage.clear()
    vi.spyOn(window, 'innerWidth', 'get').mockReturnValue(1440)
  })
  afterEach(() => {
    vi.restoreAllMocks()
    localStorage.clear()
  })

  it('三处使用同一个 localStorage 记忆键', () => {
    expect(CONVERSATION_DRAWER_WIDTH_KEY).toBe('dsh:conversationDrawerWidth')
  })

  it('无历史宽度时默认半屏，与对话内容抽屉一致', async () => {
    const wrapper = mountDrawer()
    await flushPromises()
    expect(wrapper.find('.stub-drawer').attributes('data-size')).toBe('720')
    wrapper.unmount()
  })

  it('读取共享键里已保存的宽度，并且在拖拽结束后写回同一个键', async () => {
    localStorage.setItem(CONVERSATION_DRAWER_WIDTH_KEY, '900')
    const wrapper = mountDrawer()
    await flushPromises()
    expect(wrapper.find('.stub-drawer').attributes('data-size')).toBe('900')
    wrapper.unmount()

    // 另一页的抽屉首开也读到同一个宽度
    localStorage.removeItem(CONVERSATION_DRAWER_WIDTH_KEY)
    const w2 = mount(AdminDetailDrawer, {
      props: { modelValue: false, storageKey: CONVERSATION_DRAWER_WIDTH_KEY },
      global: { stubs: { 'el-drawer': DrawerStub } },
    })
    await w2.setProps({ modelValue: true })
    w2.findComponent({ name: 'ElDrawer' }).vm.$emit('resize-end', {}, 880)
    await flushPromises()
    expect(localStorage.getItem(CONVERSATION_DRAWER_WIDTH_KEY)).toBe('880')
    w2.unmount()
  })

  it('chatLayout 为真时正文走对话版心（非 is-plain），为假时铺满', () => {
    const chat = mountDrawer({ chatLayout: true })
    expect(chat.find('.admin-drawer-body').classes()).not.toContain('is-plain')
    chat.unmount()
    const plain = mountDrawer()
    expect(plain.find('.admin-drawer-body').classes()).toContain('is-plain')
    plain.unmount()
  })
})
