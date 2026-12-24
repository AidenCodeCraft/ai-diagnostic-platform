import { describe, it, expect } from 'vitest'
import { mount } from '@vue/test-utils'
import { nextTick } from 'vue'
import DiagnosisHeaderBar from '@/components/chat/ux/DiagnosisHeaderBar.vue'
import {
  emptyDiagnosisHeader,
  normalizeDiagnosisHeader,
  isEmptyDiagnosisHeader,
  diagnosisHeaderUserKey,
  diagnosisHeaderStorageKey,
  loadDiagnosisHeader,
  saveDiagnosisHeader,
  clearDiagnosisHeader,
  diagnosisHeaderFields,
  diagnosisHeaderMarkdownLines,
  type DiagnosisHeader,
  type HeaderStorageLike,
} from '@/utils/diagnosisHeader'

function memoryStorage(initial: Record<string, string> = {}): HeaderStorageLike & { dump(): Record<string, string> } {
  const map = new Map<string, string>(Object.entries(initial))
  return {
    getItem: (k: string) => (map.has(k) ? map.get(k)! : null),
    setItem: (k: string, v: string) => { map.set(k, String(v)) },
    removeItem: (k: string) => { map.delete(k) },
    dump: () => Object.fromEntries(map.entries()),
  }
}

const ALICE = { id: 1, username: 'alice' }
const BOB = { id: 2, username: 'bob' }

describe('诊断抬头纯函数', () => {
  it('normalize：去首尾空白、合并控制字符与空白、按字段上限截断', () => {
    const h = normalizeDiagnosisHeader({
      deviceModel: '  DT-100\u0000\n  Pro  ',
      faultCode: ' P0A1F ',
      faultTitle: '上电异常排查',
    })
    expect(h).toEqual({ deviceModel: 'DT-100 Pro', faultCode: 'P0A1F', faultTitle: '上电异常排查' })
    expect(normalizeDiagnosisHeader({ deviceModel: 'X'.repeat(60), faultTitle: 'T'.repeat(200) }))
      .toEqual({ deviceModel: 'X'.repeat(40), faultCode: '', faultTitle: 'T'.repeat(80) })
    expect(normalizeDiagnosisHeader(null)).toEqual({ deviceModel: '', faultCode: '', faultTitle: '' })
    expect(normalizeDiagnosisHeader(undefined)).toEqual(emptyDiagnosisHeader())
  })

  it('isEmpty 与字段列表：只列出已填写字段，不补默认/不杜撰', () => {
    expect(isEmptyDiagnosisHeader({})).toBe(true)
    expect(isEmptyDiagnosisHeader({ deviceModel: '  ', faultCode: '\n' })).toBe(true)
    expect(isEmptyDiagnosisHeader({ faultCode: 'P0A1F' })).toBe(false)
    expect(diagnosisHeaderFields({ faultTitle: '  充电失败 ', deviceModel: '' })).toEqual([
      { key: 'faultTitle', label: '场景或标题', value: '充电失败' },
    ])
    expect(diagnosisHeaderFields(null)).toEqual([])
    expect(diagnosisHeaderMarkdownLines({ deviceModel: 'DT-100', faultCode: 'P0A1F', faultTitle: '' })).toEqual([
      '- 设备型号：DT-100',
      '- 故障码：P0A1F',
    ])
    expect(diagnosisHeaderMarkdownLines({})).toEqual([])
    // 未填写的故障码不会凭空出现“P0A1F”或“未注明”
    expect(diagnosisHeaderMarkdownLines({ deviceModel: 'DT-100' }).join('\n')).not.toContain('故障码')
    expect(diagnosisHeaderMarkdownLines({ deviceModel: 'DT-100' }).join('\n')).not.toContain('未注明')
  })

  it('用户键：有 id 与无 id 都按用户名区分；缺失/未登录返回 null', () => {
    expect(diagnosisHeaderUserKey(ALICE)).not.toBe(diagnosisHeaderUserKey(BOB))
    expect(diagnosisHeaderUserKey({ id: 1, username: 'alice' })).toContain('alice')
    // 同名不同账号 id 不同 → 键不同
    expect(diagnosisHeaderUserKey({ id: 1, username: 'alice' })).not.toBe(diagnosisHeaderUserKey({ id: 9, username: 'alice' }))
    expect(diagnosisHeaderUserKey({ username: 'alice' })).not.toBe(diagnosisHeaderUserKey({ id: 1, username: 'alice' }))
    expect(diagnosisHeaderUserKey(null)).toBeNull()
    expect(diagnosisHeaderUserKey(undefined)).toBeNull()
    expect(diagnosisHeaderUserKey({} as any)).toBeNull()
    expect(diagnosisHeaderUserKey({ id: 1, username: '   ' })).toBeNull()
    expect(diagnosisHeaderUserKey({ id: 1 } as any)).toBeNull()
  })

  it('存储键：非法会话 id / 空用户键返回空串，不同用户、不同会话互不相同', () => {
    const ua = diagnosisHeaderUserKey(ALICE)!
    const ub = diagnosisHeaderUserKey(BOB)!
    expect(diagnosisHeaderStorageKey(ua, 1)).not.toBe(diagnosisHeaderStorageKey(ua, 2))
    expect(diagnosisHeaderStorageKey(ua, 1)).not.toBe(diagnosisHeaderStorageKey(ub, 1))
    expect(diagnosisHeaderStorageKey(null, 1)).toBe('')
    expect(diagnosisHeaderStorageKey('', 1)).toBe('')
    expect(diagnosisHeaderStorageKey(ua, 0)).toBe('')
    expect(diagnosisHeaderStorageKey(ua, '')).toBe('')
    expect(diagnosisHeaderStorageKey(ua, null)).toBe('')
    expect(diagnosisHeaderStorageKey(ua, undefined)).toBe('')
    expect(diagnosisHeaderStorageKey(ua, '1:2')).toBe('')
    expect(diagnosisHeaderStorageKey(ua, '../other')).toBe('')
  })

  it('save/load：按用户+会话隔离，刷新（新读取同一存储）后保留', () => {
    const storage = memoryStorage()
    const ua = diagnosisHeaderUserKey(ALICE)!
    const ub = diagnosisHeaderUserKey(BOB)!
    const header: DiagnosisHeader = { deviceModel: 'DT-100', faultCode: 'P0A1F', faultTitle: '上电异常排查' }
    expect(saveDiagnosisHeader(storage, ua, 7, header)).toBe(true)
    expect(loadDiagnosisHeader(storage, ua, 7)).toEqual(header)
    // 会话隔离：同一用户另一会话读不到
    expect(loadDiagnosisHeader(storage, ua, 8)).toEqual(emptyDiagnosisHeader())
    // 用户隔离：另一个用户同一会话 id 读不到
    expect(loadDiagnosisHeader(storage, ub, 7)).toEqual(emptyDiagnosisHeader())
    // 未登录 / 无 storage 不读不写
    expect(loadDiagnosisHeader(storage, null, 7)).toEqual(emptyDiagnosisHeader())
    expect(saveDiagnosisHeader(storage, null, 7, header)).toBe(false)
    expect(storage.dump()).toEqual({ [diagnosisHeaderStorageKey(ua, 7)]: JSON.stringify(header) })

    // 另一用户同会话单独保存，互不覆盖
    const bobHeader: DiagnosisHeader = { deviceModel: 'DT-200', faultCode: '', faultTitle: '充电失败' }
    expect(saveDiagnosisHeader(storage, ub, 7, bobHeader)).toBe(true)
    expect(loadDiagnosisHeader(storage, ua, 7)).toEqual(header)
    expect(loadDiagnosisHeader(storage, ub, 7)).toEqual(bobHeader)
  })

  it('save：清空即删除键，不留旧值；clear 可删除指定用户会话', () => {
    const storage = memoryStorage()
    const ua = diagnosisHeaderUserKey(ALICE)!
    saveDiagnosisHeader(storage, ua, 3, { deviceModel: 'DT-100' })
    expect(saveDiagnosisHeader(storage, ua, 3, { deviceModel: '   ', faultCode: '', faultTitle: '' })).toBe(true)
    expect(loadDiagnosisHeader(storage, ua, 3)).toEqual(emptyDiagnosisHeader())
    expect(Object.keys(storage.dump())).toEqual([])

    saveDiagnosisHeader(storage, ua, 4, { faultTitle: '问题 A' })
    clearDiagnosisHeader(storage, ua, 4)
    expect(loadDiagnosisHeader(storage, ua, 4)).toEqual(emptyDiagnosisHeader())
    // clear 不影响其他会话
    saveDiagnosisHeader(storage, ua, 5, { faultTitle: '问题 B' })
    expect(loadDiagnosisHeader(storage, ua, 5)).toEqual({ deviceModel: '', faultCode: '', faultTitle: '问题 B' })
  })

  it('load：损坏 JSON / 数组 / 非对象 / 存储抛错时返回空抬头且不抛错；save 存储抛错返回 false', () => {
    const ua = diagnosisHeaderUserKey(ALICE)!
    const key = diagnosisHeaderStorageKey(ua, 7)
    for (const bad of ['{not json', '[]', '"str"', '123', 'null']) {
      const storage = memoryStorage({ [key]: bad })
      expect(loadDiagnosisHeader(storage, ua, 7)).toEqual(emptyDiagnosisHeader())
    }
    const broken: HeaderStorageLike = {
      getItem: () => { throw new Error('SecurityError') },
      setItem: () => { throw new Error('QuotaExceededError') },
      removeItem: () => { throw new Error('SecurityError') },
    }
    expect(loadDiagnosisHeader(broken, ua, 7)).toEqual(emptyDiagnosisHeader())
    expect(saveDiagnosisHeader(broken, ua, 7, { deviceModel: 'DT-100' })).toBe(false)
    expect(saveDiagnosisHeader(broken, ua, 0, { deviceModel: 'DT-100' })).toBe(false)
    expect(() => clearDiagnosisHeader(broken, ua, 7)).not.toThrow()
  })
})

describe('DiagnosisHeaderBar 折叠编辑条', () => {
  function mountBar(modelValue: Partial<DiagnosisHeader> = {}) {
    return mount(DiagnosisHeaderBar, { props: { modelValue } })
  }

  it('未填写时显示“未填写（可选）”，点击“填写”展开三项编辑，可收起', async () => {
    const wrapper = mountBar()
    expect(wrapper.find('[data-testid="diagnosis-header-empty"]').text()).toBe('未填写（可选）')
    expect(wrapper.find('[data-testid="diagnosis-header-editor"]').exists()).toBe(false)
    const toggle = wrapper.find('[data-testid="diagnosis-header-toggle"]')
    expect(toggle.text()).toBe('填写')
    await toggle.trigger('click')
    expect(toggle.text()).toBe('收起')
    expect(toggle.attributes('aria-expanded')).toBe('true')
    expect(wrapper.find('[data-testid="diagnosis-header-editor"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="diagnosis-header-device"]').attributes('placeholder')).toBeTruthy()
    expect(wrapper.find('[data-testid="diagnosis-header-faultcode"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="diagnosis-header-faulttitle"]').exists()).toBe(true)
    // 还没填任何值，“清空”禁用
    expect(wrapper.find('[data-testid="diagnosis-header-clear"]').attributes('disabled')).toBeDefined()
    await toggle.trigger('click')
    expect(wrapper.find('[data-testid="diagnosis-header-editor"]').exists()).toBe(false)
  })

  it('填写后保存：emit update:modelValue（归一化），编辑区收起，已填字段以标签展示且空字段不出现', async () => {
    const wrapper = mountBar()
    await wrapper.find('[data-testid="diagnosis-header-toggle"]').trigger('click')
    await wrapper.find('[data-testid="diagnosis-header-device"]').setValue('  DT-100  ')
    await wrapper.find('[data-testid="diagnosis-header-faultcode"]').setValue(' P0A1F ')
    await wrapper.find('[data-testid="diagnosis-header-save"]').trigger('click')
    const emitted = wrapper.emitted('update:modelValue')
    expect(emitted).toHaveLength(1)
    const value = (emitted as any[])[0][0] as DiagnosisHeader
    expect(value).toEqual({ deviceModel: 'DT-100', faultCode: 'P0A1F', faultTitle: '' })
    expect(wrapper.find('[data-testid="diagnosis-header-editor"]').exists()).toBe(false)

    // 父级把新值传回来（v-model 闭环）
    await wrapper.setProps({ modelValue: value })
    await nextTick()
    expect(wrapper.find('.dh-empty').exists()).toBe(false)
    expect(wrapper.find('[data-testid="diagnosis-header-chip-deviceModel"]').text()).toContain('设备型号：DT-100')
    expect(wrapper.find('[data-testid="diagnosis-header-chip-faultCode"]').text()).toContain('故障码：P0A1F')
    expect(wrapper.find('[data-testid="diagnosis-header-chip-faultTitle"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="diagnosis-header-toggle"]').text()).toBe('编辑')
    expect(wrapper.text()).not.toContain('P0A1F'.repeat(2))
  })

  it('清空：emit 空抬头；有已保存抬头或草稿时按钮可用', async () => {
    const wrapper = mountBar({ deviceModel: 'DT-100', faultCode: 'P0A1F', faultTitle: '上电异常' })
    await wrapper.find('[data-testid="diagnosis-header-toggle"]').trigger('click')
    expect((wrapper.find('[data-testid="diagnosis-header-device"]').element as HTMLInputElement).value).toBe('DT-100')
    expect(wrapper.find('[data-testid="diagnosis-header-clear"]').attributes('disabled')).toBeUndefined()
    await wrapper.find('[data-testid="diagnosis-header-clear"]').trigger('click')
    const emitted = wrapper.emitted('update:modelValue')
    expect(emitted).toHaveLength(1)
    expect((emitted as any[])[0][0]).toEqual(emptyDiagnosisHeader())
    expect(wrapper.find('[data-testid="diagnosis-header-editor"]').exists()).toBe(false)
  })

  it('草稿未保存时（已输入但 props 仍为空）允许清空草稿', async () => {
    const wrapper = mountBar()
    await wrapper.find('[data-testid="diagnosis-header-toggle"]').trigger('click')
    expect(wrapper.find('[data-testid="diagnosis-header-clear"]').attributes('disabled')).toBeDefined()
    await wrapper.find('[data-testid="diagnosis-header-device"]').setValue('DT-100')
    expect(wrapper.find('[data-testid="diagnosis-header-clear"]').attributes('disabled')).toBeUndefined()
    await wrapper.find('[data-testid="diagnosis-header-clear"]').trigger('click')
    expect((wrapper.emitted('update:modelValue') as any[])[0][0]).toEqual(emptyDiagnosisHeader())
    // 输入框值也被清掉，重新展开不会带出旧草稿
    await wrapper.find('[data-testid="diagnosis-header-toggle"]').trigger('click')
    expect((wrapper.find('[data-testid="diagnosis-header-device"]').element as HTMLInputElement).value).toBe('')
  })

  it('取消：不发出保存事件，草稿被丢弃', async () => {
    const wrapper = mountBar({ deviceModel: 'DT-100' })
    await wrapper.find('[data-testid="diagnosis-header-toggle"]').trigger('click')
    await wrapper.find('[data-testid="diagnosis-header-device"]').setValue('DT-999')
    await wrapper.find('[data-testid="diagnosis-header-cancel"]').trigger('click')
    expect(wrapper.emitted('update:modelValue')).toBeUndefined()
    expect(wrapper.find('[data-testid="diagnosis-header-editor"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="diagnosis-header-chip-deviceModel"]').text()).toContain('DT-100')
    await wrapper.find('[data-testid="diagnosis-header-toggle"]').trigger('click')
    expect((wrapper.find('[data-testid="diagnosis-header-device"]').element as HTMLInputElement).value).toBe('DT-100')
  })

  it('父级切换到另一会话（modelValue 变化）时收起编辑并丢弃未保存草稿，不会把草稿带入别的会话', async () => {
    const wrapper = mountBar({ deviceModel: 'DT-100', faultTitle: '会话 A' })
    await wrapper.find('[data-testid="diagnosis-header-toggle"]').trigger('click')
    await wrapper.find('[data-testid="diagnosis-header-device"]').setValue('草稿设备')
    await wrapper.setProps({ modelValue: emptyDiagnosisHeader() })
    await nextTick()
    expect(wrapper.find('[data-testid="diagnosis-header-editor"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="diagnosis-header-empty"]').exists()).toBe(true)
    expect(wrapper.emitted('update:modelValue')).toBeUndefined()
    // 重新展开看到的是新会话的抬头（空），不是上一个会话的草稿/旧值
    await wrapper.find('[data-testid="diagnosis-header-toggle"]').trigger('click')
    expect((wrapper.find('[data-testid="diagnosis-header-device"]').element as HTMLInputElement).value).toBe('')
    expect((wrapper.find('[data-testid="diagnosis-header-faulttitle"]').element as HTMLInputElement).value).toBe('')
  })
})
