import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import ExportDialog from '@/components/chat/ux/ExportDialog.vue'

const mocks = vi.hoisted(() => ({
  downloadMarkdownFile: vi.fn(),
  downloadPdfFromText: vi.fn(),
  success: vi.fn(),
}))
vi.mock('@/utils/feedbackReceipt', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/utils/feedbackReceipt')>()
  return { ...actual, downloadMarkdownFile: mocks.downloadMarkdownFile }
})
vi.mock('@/utils/pdfExport', () => ({ downloadPdfFromText: mocks.downloadPdfFromText }))
vi.mock('element-plus', () => ({ ElMessage: { success: mocks.success, error: vi.fn() } }))

const DialogStub = {
  props: ['modelValue'],
  emits: ['update:modelValue', 'open'],
  template: '<div v-if="modelValue" class="dialog-stub"><slot /><slot name="footer" /></div>',
}

const messages = [
  {
    id: 'u1', _dbId: 1, role: 'user', createdAt: 1,
    content: '电源板不亮\n[截图校对文本：图1：保险丝熔断]',
    files: [{ name: 'power.log', type: 'text/plain', size: 2048 }],
  },
  {
    id: 'a1', _dbId: 2, role: 'assistant', createdAt: 2,
    content: '先检查保险丝。\n工具调用: secret_tool()\n内部路径 /app/secret/run.log\n保留结论。',
    model: 'deepseek-chat',
    sources: [{ doc_id: 'KB-9', title: '维修手册', section: '电源章节', excerpt: '若电压异常检查保险丝。' }],
    screenshots: [
      { id: 'img-1', name: '电源板.png', proofreadSaved: true, correctedText: '读数 12V', region: '电源板', caption: '现场照片' },
    ],
    logExcerpts: [{ name: 'power.log', excerpt: 'ERR 0x12 at line 8' }],
    thinking: { text: '内部推理不可导出' },
  },
]

let wrapper: VueWrapper<any> | null = null
let clipboardWrite: ReturnType<typeof vi.fn>

function mountDialog(msgs: any[] = messages) {
  wrapper = mount(ExportDialog, {
    props: { modelValue: true, messages: msgs, sessionId: 7, title: '电源故障' },
    global: { stubs: { 'el-dialog': DialogStub } },
  })
  return wrapper
}

describe('ExportDialog 交付包 opt-in、预览与 Markdown 输出', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    clipboardWrite = vi.fn().mockResolvedValue(undefined)
    Object.defineProperty(navigator, 'clipboard', { value: { writeText: clipboardWrite }, configurable: true })
  })

  afterEach(() => {
    wrapper?.unmount()
    wrapper = null
    delete (navigator as any).clipboard
  })

  it('默认仅引用摘要；切到交付包后预览更新真实开头/结尾与包含清单，复制完整 Markdown', async () => {
    const w = mountDialog()
    const modeSelect = w.find('[data-testid="export-delivery-mode"]')
    expect((modeSelect.element as HTMLSelectElement).value).toBe('reference')

    const start = w.find('[data-testid="export-preview-start"]').text()
    const end = w.find('[data-testid="export-preview-end"]').text()
    expect(start.startsWith('# 电源故障')).toBe(true)
    expect(end.endsWith('导出自 AI Diagnostic Platform；默认不包含内部推理、工具日志或内部路径。*')).toBe(true)
    const includedDefault = w.find('[data-testid="export-preview-included"]').text()
    const excludedDefault = w.find('[data-testid="export-preview-excluded"]').text()
    expect(includedDefault).toContain('回答正文（仅当前激活版本）')
    expect(includedDefault).not.toContain('交付包证据附录')
    expect(excludedDefault).toContain('交付包证据附录')
    expect(excludedDefault).toContain('思维过程（thinking）')

    await modeSelect.setValue('package')
    const included = w.find('[data-testid="export-preview-included"]').text()
    const excluded = w.find('[data-testid="export-preview-excluded"]').text()
    expect(included).toContain('交付包证据附录：选中版本引用证据清单')
    expect(included).toContain('引用来源（1 条）')
    expect(included).toContain('已校对截图 / 截图引用（2 项）')
    expect(included).toContain('关键日志摘录（1 条）')
    expect(included).toContain('日志附件清单（1 个，仅名称）')
    expect(excluded).not.toContain('交付包证据附录')
    expect(excluded).toContain('思维过程（thinking）')
    expect(excluded).toContain('工具调用日志与内部路径')
    expect(excluded).toContain('原始日志文件与附件原始内容')

    await w.find('[data-testid="export-copy-markdown"]').trigger('click')
    await flushPromises()
    expect(clipboardWrite).toHaveBeenCalledTimes(1)
    const md = clipboardWrite.mock.calls[0][0] as string
    expect(md).toContain('## 交付包证据清单')
    expect(md).toContain('#### 回答 1（v1/1，deepseek-chat）')
    expect(md).toContain('- 引用 1：维修手册（ID：KB-9；位置：电源章节）')
    expect(md).toContain('- 电源板.png：区域：电源板；说明：现场照片')
    expect(md).toContain('校对文本：读数 12V')
    expect(md).toContain('- 图1：已校对文本（随提问发送）')
    expect(md).toContain('校对文本：保险丝熔断')
    expect(md).toContain('> ERR 0x12 at line 8')
    expect(md).not.toContain('内部推理不可导出')
    expect(md).not.toContain('工具调用')
    expect(md).not.toContain('/app/secret')
    expect(mocks.success).toHaveBeenCalledWith('Markdown 已复制')
  })

  it('下载按钮生成当前交付包 Markdown 并关闭弹窗', async () => {
    const w = mountDialog()
    await w.find('[data-testid="export-delivery-mode"]').setValue('package')
    await w.find('.ex-btn.primary').trigger('click')
    await flushPromises()
    expect(mocks.downloadMarkdownFile).toHaveBeenCalledTimes(1)
    const [md, filename] = mocks.downloadMarkdownFile.mock.calls[0]
    expect(md).toContain('## 交付包证据清单')
    expect(filename).toMatch(/^电源故障-\d{8}\.md$/)
    expect(mocks.success).toHaveBeenCalledWith('Markdown 已生成并开始下载')
    expect(w.emitted('update:modelValue')).toEqual([[false]])
  })

  it('交付包缺少截图/日志证据时预览标“未包含/未提供”，导出内容不编造', async () => {
    const w = mountDialog([{ id: 'a-only', _dbId: 3, role: 'assistant', createdAt: 1, content: '先测供电。', model: 'deepseek-chat' }])
    await w.find('[data-testid="export-delivery-mode"]').setValue('package')
    const excluded = w.find('[data-testid="export-preview-excluded"]').text()
    expect(excluded).toContain('已校对截图 / 截图引用（未提供）')
    expect(excluded).toContain('关键日志摘录 / 清单（未包含）')
    const included = w.find('[data-testid="export-preview-included"]').text()
    expect(included).toContain('交付包证据附录：选中版本引用证据清单')
    expect(included).not.toContain('已校对截图 / 截图引用（')
    expect(included).not.toContain('关键日志摘录（')
    await w.find('[data-testid="export-copy-markdown"]').trigger('click')
    await flushPromises()
    const md = clipboardWrite.mock.calls[0][0] as string
    expect(md).toContain('未提供引用来源。')
    expect(md).toContain('未包含：本次范围内未提供已校对截图或截图引用编号/说明。')
    expect(md).toContain('未包含：本次范围内未提供关键日志摘录或日志附件清单。')
  })
})
