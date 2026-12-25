import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'

import ChatInputArea from '@/components/chat/ChatInputArea.vue'

const adminApiMock = vi.hoisted(() => ({
  getAvailableModels: vi.fn(),
}))
vi.mock('@/api/admin', () => ({ adminApi: adminApiMock }))

const SelectStub = {
  name: 'SelectStub',
  props: ['modelValue', 'disabled', 'loading', 'placeholder'],
  emits: ['update:modelValue'],
  template: '<div class="select-stub" :data-disabled="String(disabled)" :data-model="String(modelValue)"><slot /></div>',
}

const mounted: Array<{ unmount: () => void }> = []
afterEach(() => {
  while (mounted.length) mounted.pop()!.unmount()
})

function mountInput(props: Record<string, any> = {}) {
  const wrapper = mount(ChatInputArea, {
    props: {
      modelValue: '你好',
      files: [],
      images: [],
      selectedModel: 'deepseek-v4-flash',
      isUploading: false,
      ...props,
    },
    global: {
      stubs: { 'el-select': SelectStub, 'el-option': true },
    },
  })
  mounted.push(wrapper)
  return wrapper
}

const listA = [
  { label: 'DeepSeek V4 Flash', value: 'deepseek-v4-flash', isDefault: false },
  { label: 'DeepSeek V4 Pro', value: 'deepseek-v4-pro', isDefault: true },
]

describe('ChatInputArea 模型选择（live 列表 + 默认值）', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    localStorage.clear()
  })

  it('当前值不在 live 列表时回退到 isDefault，并写回本地存储且 emit', async () => {
    localStorage.setItem('selectedModel', 'legacy-model')
    adminApiMock.getAvailableModels.mockResolvedValue({ data: { models: listA } })
    const wrapper = mountInput({ selectedModel: 'legacy-model' })
    await flushPromises()

    const emitted = wrapper.emitted('modelChange')
    expect(emitted).toBeTruthy()
    expect(emitted![emitted!.length - 1]).toEqual(['deepseek-v4-pro'])
    expect(localStorage.getItem('selectedModel')).toBe('deepseek-v4-pro')
    expect(wrapper.findComponent(SelectStub).attributes('data-model')).toBe('deepseek-v4-pro')
    expect(wrapper.findComponent(SelectStub).attributes('data-disabled')).toBe('false')
  })

  it('当前值在 live 列表中则保留，不触发 modelChange', async () => {
    adminApiMock.getAvailableModels.mockResolvedValue({ data: { models: listA } })
    const wrapper = mountInput({ selectedModel: 'deepseek-v4-flash' })
    await flushPromises()

    expect(wrapper.emitted('modelChange')).toBeUndefined()
    expect(wrapper.findComponent(SelectStub).attributes('data-model')).toBe('deepseek-v4-flash')
  })

  it('用户选择模型会 emit modelChange 并写入本地存储', async () => {
    adminApiMock.getAvailableModels.mockResolvedValue({ data: { models: listA } })
    const wrapper = mountInput({ selectedModel: 'deepseek-v4-flash' })
    await flushPromises()

    wrapper.findComponent(SelectStub).vm.$emit('update:modelValue', 'deepseek-v4-pro')
    await wrapper.vm.$nextTick()

    expect(wrapper.emitted('modelChange')).toBeTruthy()
    expect(wrapper.emitted('modelChange')![0]).toEqual(['deepseek-v4-pro'])
    expect(localStorage.getItem('selectedModel')).toBe('deepseek-v4-pro')
  })

  it('请求失败：保留当前选择并提示可重试，不悄悄切模型，仍可发送', async () => {
    adminApiMock.getAvailableModels.mockRejectedValueOnce(new Error('network'))
    const wrapper = mountInput({ selectedModel: 'my-custom-model', modelValue: '你好' })
    await flushPromises()

    expect(wrapper.emitted('modelChange')).toBeUndefined()
    expect(wrapper.text()).toContain('模型列表加载失败，沿用当前模型')
    expect(wrapper.find('.model-retry-btn').exists()).toBe(true)
    expect(wrapper.findComponent(SelectStub).attributes('data-disabled')).toBe('true')
    expect(wrapper.find('.send-btn').attributes('disabled')).toBeUndefined()

    // 重试成功后恢复 live 列表；当前值若仍在列表里就继续保留
    adminApiMock.getAvailableModels.mockResolvedValue({
      data: { models: [{ label: 'My Custom', value: 'my-custom-model', isDefault: false }, ...listA] },
    })
    await wrapper.find('.model-retry-btn').trigger('click')
    await flushPromises()
    expect(wrapper.emitted('modelChange')).toBeUndefined()
    expect(wrapper.text()).not.toContain('模型列表加载失败')
    expect(wrapper.findComponent(SelectStub).attributes('data-disabled')).toBe('false')
  })

  it('空列表：禁用选择但保留当前值且发送可用（兼容 mock 返回空）', async () => {
    adminApiMock.getAvailableModels.mockResolvedValue({ data: [] })
    const wrapper = mountInput({ selectedModel: 'deepseek-v4-flash', modelValue: '仍可发送' })
    await flushPromises()

    expect(wrapper.text()).toContain('暂无可用模型，沿用当前模型')
    expect(wrapper.findComponent(SelectStub).attributes('data-disabled')).toBe('true')
    expect(wrapper.find('.send-btn').attributes('disabled')).toBeUndefined()
    expect(wrapper.emitted('modelChange')).toBeUndefined()
  })

  it('llm-config-updated 后重新拉取并校验失效的当前模型', async () => {
    adminApiMock.getAvailableModels.mockResolvedValueOnce({ data: { models: listA } })
    const wrapper = mountInput({ selectedModel: 'deepseek-v4-flash' })
    await flushPromises()
    expect(wrapper.emitted('modelChange')).toBeUndefined()

    adminApiMock.getAvailableModels.mockResolvedValueOnce({
      data: {
        models: [
          { label: 'New Model', value: 'new-model', isDefault: false },
          { label: 'New Default', value: 'new-default', isDefault: true },
        ],
      },
    })
    window.dispatchEvent(new Event('llm-config-updated'))
    await flushPromises()

    expect(adminApiMock.getAvailableModels).toHaveBeenCalledTimes(2)
    expect(wrapper.emitted('modelChange')![0]).toEqual(['new-default'])
    expect(localStorage.getItem('selectedModel')).toBe('new-default')
    wrapper.unmount()
  })

  it('仅返回 Mock 模型时全部过滤：不回显选项/演示提示，禁用选择且不切换当前模型', async () => {
    adminApiMock.getAvailableModels.mockResolvedValue({
      data: { models: [{ label: 'Mock 模型', value: 'mock', isDefault: true, is_mock: true }] },
    })
    const wrapper = mountInput({ selectedModel: 'mock' })
    await flushPromises()

    expect(wrapper.find('[data-testid="demo-mode-banner"]').exists()).toBe(false)
    expect(wrapper.text()).not.toContain('演示模式')
    expect(wrapper.text()).not.toContain('Mock 模型')
    expect(wrapper.text()).not.toContain('mock')
    expect(wrapper.text()).toContain('暂无可用模型，沿用当前模型')
    expect(wrapper.find('el-option-stub').exists()).toBe(false)
    const select = wrapper.findComponent(SelectStub)
    expect(select.attributes('data-model')).toBe('')
    expect(select.attributes('data-disabled')).toBe('true')
    expect(wrapper.emitted('modelChange')).toBeUndefined()
    expect(localStorage.getItem('selectedModel')).toBeNull()
  })

  it('混合列表隐藏 Mock 选项并把失效的 Mock 选择回退到真实模型，不显示演示提示', async () => {
    adminApiMock.getAvailableModels.mockResolvedValue({
      data: {
        models: [
          { label: 'Mock 演示模型', value: 'mock-llm', isDefault: true, is_mock: true },
          ...listA,
        ],
      },
    })
    localStorage.setItem('selectedModel', 'mock-llm')
    const wrapper = mountInput({ selectedModel: 'mock-llm' })
    await flushPromises()

    expect(wrapper.find('[data-testid="demo-mode-banner"]').exists()).toBe(false)
    expect(wrapper.text()).not.toContain('Mock')
    expect(wrapper.text()).not.toContain('演示')
    const options = wrapper.findAll('el-option-stub')
    expect(options.length).toBe(2)
    expect(options.map(option => option.attributes('label'))).toEqual(['DeepSeek V4 Flash', 'DeepSeek V4 Pro'])
    expect(wrapper.findComponent(SelectStub).attributes('data-model')).toBe('deepseek-v4-pro')
    expect(wrapper.emitted('modelChange')![0]).toEqual(['deepseek-v4-pro'])
    expect(localStorage.getItem('selectedModel')).toBe('deepseek-v4-pro')
  })

  it('真实模型不显示演示模式提示', async () => {
    adminApiMock.getAvailableModels.mockResolvedValue({ data: { models: listA } })
    const wrapper = mountInput({ selectedModel: 'deepseek-v4-flash' })
    await flushPromises()
    expect(wrapper.find('[data-testid="demo-mode-banner"]').exists()).toBe(false)
  })
})

describe('ChatInputArea 动态上传限额文案', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    adminApiMock.getAvailableModels.mockResolvedValue({ data: [] })
  })

  it('限额、扩展名、截图类型与兜底提示来自 props', async () => {
    const wrapper = mountInput({
      maxUploadMb: 12,
      maxImageMb: 3,
      maxImages: 4,
      acceptedChatExtensions: ['.log', '.md'],
      acceptedScreenshotTypes: ['image/png', 'image/webp'],
      uploadPolicyFallback: true,
    })
    await flushPromises()

    const inputs = wrapper.findAll('input[type="file"]')
    const [imageInput, fileInput] = inputs
    expect(imageInput.attributes('accept')).toBe('image/png,image/webp')
    expect(fileInput.attributes('accept')).toBe('.log,.md')

    const imageLabel = wrapper.find('label[title*="上传截图"]')
    expect(imageLabel.attributes('title')).toContain('单张最大 3MB')
    expect(imageLabel.attributes('title')).toContain('最多 4 张')
    expect(imageLabel.attributes('title')).toContain('PNG/WEBP')

    const fileLabel = wrapper.find('label[title*="上传文件"]')
    expect(fileLabel.attributes('title')).toContain('最大 12MB')
    expect(fileLabel.attributes('title')).toContain('.log/.md')
    expect(wrapper.text()).toContain('保守默认值')
  })

  it('非兜底状态下不显示保守默认提示', async () => {
    const wrapper = mountInput({ maxUploadMb: 30, uploadPolicyFallback: false })
    await flushPromises()
    expect(wrapper.text()).not.toContain('保守默认值')
  })
})
