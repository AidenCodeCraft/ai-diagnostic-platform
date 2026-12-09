import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { ref } from 'vue'

/**
 * 操作审计页（OperationLogs.vue）：
 * ① 工具栏位于标题下方（不在 page-head 内）、与「用户反馈」页同一套按钮布局；
 * ② 动作 / 对象列全部中文化，不残留英文标识；
 * ③ 左下快照时间 + 右下分页，与「黄金集」页同一套 pager 结构。
 */

const adminApi = vi.hoisted(() => ({ listAuditLogs: vi.fn() }))
vi.mock('@/api/admin', () => ({ adminApi }))

const messages = vi.hoisted(() => ({
  success: vi.fn(),
  error: vi.fn(),
  info: vi.fn(),
  warning: vi.fn(),
}))
vi.mock('element-plus', () => ({ ElMessage: messages }))

import OperationLogs from '@/views/admin/OperationLogs.vue'

const rows = [
  {
    id: 1,
    operator_name: 'admin',
    action: 'user.permissions',
    target_type: 'user',
    target_id: '7',
    detail: '{"username":"tester"}',
    result: 'success',
    ip: '10.0.0.1',
    created_at: '2026-12-01T03:04:05',
  },
  {
    id: 2,
    operator_name: 'admin',
    action: 'config.system.save',
    target_type: 'system_config',
    target_id: null,
    detail: null,
    result: 'failed',
    ip: null,
    created_at: '2026-12-02T03:04:05',
  },
]

/** 当前表格行的替身：让 el-table-column 默认插槽拿到指定行（用 ref 才能触发重渲染） */
const currentRow = ref<any>(rows[0])

const stubs = {
  'el-button': {
    props: ['type', 'size', 'loading', 'link'],
    template: '<button class="el-button" @click="$emit(\'click\')"><slot /></button>',
  },
  'el-select': { props: ['modelValue'], template: '<div class="el-select"><slot /></div>' },
  'el-option': { props: ['label', 'value'], template: '<div class="el-option">{{ label }}</div>' },
  'el-input': {
    props: ['modelValue', 'placeholder'],
    template: '<div class="el-input" :data-placeholder="placeholder"><slot name="prefix" /></div>',
  },
  'el-icon': { template: '<i><slot /></i>' },
  'el-tag': { template: '<span class="el-tag"><slot /></span>' },
  'el-table': { template: '<div class="el-table"><slot /></div>' },
  'el-table-column': {
    props: ['label', 'prop'],
    template: '<div class="el-table-column" :data-label="label" :data-prop="prop"><slot :row="row" /></div>',
    computed: {
      row() {
        return currentRow.value
      },
    },
  },
  'el-pagination': {
    props: ['total', 'pageSize', 'pageSizes', 'currentPage', 'pagerCount', 'layout'],
    template: '<div class="el-pagination" :data-layout="layout"><slot /></div>',
  },
  'el-dialog': { props: ['modelValue', 'title'], template: '<div class="el-dialog"><slot /></div>' },
  Search: { template: '<i class="stub-search" />' },
}

let wrappers: any[] = []

function mountPage() {
  const wrapper = mount(OperationLogs, {
    global: { stubs, directives: { loading: () => {} } },
  })
  wrappers.push(wrapper)
  return wrapper
}

function columnText(wrapper: any, label: string): string {
  return wrapper
    .findAll('.el-table-column')
    .filter((col: any) => col.attributes('data-label') === label)
    .map((col: any) => col.text())
    .join(' ')
}

beforeEach(() => {
  currentRow.value = rows[0]
  adminApi.listAuditLogs.mockReset()
  adminApi.listAuditLogs.mockResolvedValue({
    data: {
      items: rows,
      total: 2,
      page: 1,
      page_size: 10,
      snapshot_at: '2026-12-09T06:30:00+00:00',
    },
  })
})

afterEach(() => {
  wrappers.forEach(w => w.unmount())
  wrappers = []
})

describe('操作审计页', () => {
  it('查询工具条位于标题下方，且按钮与「用户反馈」页同款', async () => {
    const wrapper = mountPage()
    await flushPromises()

    const head = wrapper.find('.page-head')
    expect(head.text()).toContain('操作审计')
    // 查询区不再嵌在页头里
    expect(head.find('.audit-toolbar').exists()).toBe(false)

    const toolbar = wrapper.find('.audit-toolbar')
    expect(toolbar.exists()).toBe(true)
    // 工具条排在页头之后、表格之前
    const html = wrapper.html()
    expect(html.indexOf('page-head')).toBeLessThan(html.indexOf('audit-toolbar'))
    expect(html.indexOf('audit-toolbar')).toBeLessThan(html.indexOf('el-table'))

    // 三个筛选控件 + 一个 primary 刷新按钮
    expect(toolbar.findAll('.el-input').length).toBe(1)
    expect(toolbar.findAll('.el-select').length).toBe(2)
    const buttons = toolbar.findAll('.el-button')
    expect(buttons.length).toBe(1)
    expect(buttons[0].text()).toBe('刷新')
  })

  it('动作列显示中文描述，不出现英文标识', async () => {
    const wrapper = mountPage()
    await flushPromises()

    currentRow.value = rows[0]
    await wrapper.vm.$nextTick()
    const permissions = columnText(wrapper, '动作')
    expect(permissions).toContain('用户权限管理')
    expect(permissions).not.toContain('user.permissions')

    currentRow.value = rows[1]
    await wrapper.vm.$nextTick()
    const configSave = columnText(wrapper, '动作')
    expect(configSave).toContain('保存系统参数')
    expect(configSave).not.toContain('config.system.save')

    // 动作筛选下拉也必须是中文
    const optionLabels = wrapper.findAll('.el-option').map(o => o.text())
    expect(optionLabels).toContain('用户权限管理')
    expect(optionLabels.join('')).not.toMatch(/user\.|config\./)
  })

  it('对象列全部中文，并保留对象编号', async () => {
    const wrapper = mountPage()
    await flushPromises()

    currentRow.value = rows[0]
    await wrapper.vm.$nextTick()
    const userTarget = columnText(wrapper, '对象')
    expect(userTarget).toContain('用户 #7')
    expect(userTarget).not.toContain('user')

    currentRow.value = rows[1]
    await wrapper.vm.$nextTick()
    const configTarget = columnText(wrapper, '对象')
    expect(configTarget).toContain('系统参数')
    expect(configTarget).not.toContain('system_config')
  })

  it('左下角展示快照时间，右下角分页与黄金集一致', async () => {
    const wrapper = mountPage()
    await flushPromises()

    const pager = wrapper.find('.conv-pager')
    expect(pager.exists()).toBe(true)

    const snapshot = pager.find('.snapshot-time')
    expect(snapshot.exists()).toBe(true)
    expect(snapshot.text()).toContain('快照时间：')
    // 快照时间按本地时区渲染成 YYYY-MM-DD HH:mm:ss，不是原始 ISO 串
    const snapshotText = snapshot.text().replace('快照时间：', '').trim()
    expect(snapshotText).toMatch(/^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}$/)

    const pagination = pager.find('.el-pagination')
    expect(pagination.exists()).toBe(true)
    expect(pagination.attributes('data-layout')).toBe('slot, prev, pager, sizes, next')
    expect(pagination.text()).toContain('共 2 条记录')

    // 快照时间在左、分页在右（DOM 顺序）
    const pagerHtml = pager.html()
    expect(pagerHtml.indexOf('snapshot-time')).toBeLessThan(pagerHtml.indexOf('el-pagination'))
  })

  it('默认每页 10 条，请求带上 page_size', async () => {
    const wrapper = mountPage()
    await flushPromises()

    expect(adminApi.listAuditLogs).toHaveBeenCalledTimes(1)
    const params = adminApi.listAuditLogs.mock.calls[0][0]
    expect(params.page).toBe(1)
    expect(params.page_size).toBe(10)
  })

  it('加载失败时提示错误', async () => {
    adminApi.listAuditLogs.mockRejectedValueOnce({ response: { data: { detail: 'boom' } } })
    mountPage()
    await flushPromises()
    expect(messages.error).toHaveBeenCalledWith('加载操作审计失败: boom')
  })
})
