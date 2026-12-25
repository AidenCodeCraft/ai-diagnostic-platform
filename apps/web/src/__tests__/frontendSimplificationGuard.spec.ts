import { existsSync, readdirSync, readFileSync } from 'node:fs'
import { join, resolve } from 'node:path'

import { beforeEach, describe, expect, it, vi } from 'vitest'

import client from '@/api/client'
import { adminApi } from '@/api/admin'

vi.mock('@/api/client', () => ({ default: { get: vi.fn() } }))

const webRoot = process.cwd()
const srcRoot = resolve(webRoot, 'src')
const getMock = vi.mocked(client.get)

beforeEach(() => {
  getMock.mockClear()
})

/** 读取面向用户/管理端的运行时代码；测试和快照不属于界面产物。 */
function runtimeSourceFiles(dir = srcRoot): string[] {
  return readdirSync(dir, { withFileTypes: true }).flatMap((entry) => {
    const full = join(dir, entry.name)
    if (entry.isDirectory()) return entry.name === '__tests__' ? [] : runtimeSourceFiles(full)
    return /\.(?:ts|vue|js|json)$/.test(entry.name) ? [full] : []
  })
}

describe('精简后的前端边界：模型实验台已移除，内部 Mock 不进入公共目录', () => {
  it('模型实验页面与 API 模块不存在，运行时源码不再引用实验路由、菜单、API 或采纳/流量字段', () => {
    expect(existsSync(resolve(srcRoot, 'views/admin/Experiments.vue'))).toBe(false)
    expect(existsSync(resolve(srcRoot, 'api/experiments.ts'))).toBe(false)

    const files = runtimeSourceFiles()
    expect(files.length).toBeGreaterThan(50)
    const removedFeatureMarkers = /experiment|模型实验|\badoption\b|traffic_state|traffic_enabled/i
    const leftovers = files
      .map(file => ({ file: file.slice(srcRoot.length + 1), source: readFileSync(file, 'utf-8') }))
      .filter(item => removedFeatureMarkers.test(item.source))
      .map(item => item.file)
    expect(leftovers, '运行时源码仍含实验台/采纳/流量开关残留').toEqual([])
  })

  it('getAvailableModels 在 API 读取层过滤 Mock、演示模型与标记为 Mock 的条目，保留真实模型顺序', async () => {
    getMock.mockResolvedValueOnce({
      data: {
        models: [
          { label: 'DeepSeek V4 Flash', value: 'deepseek-v4-flash', isDefault: false },
          { label: 'Mock 演示模型', value: 'mock-llm', isDefault: true, is_mock: true },
          { label: '演示模型', value: 'demo-model', isDefault: false },
          { label: '演示模式', value: 'local-preview', isDefault: false },
          { label: 'Demo 本地体验', value: 'internal-preview', isDefault: false },
          { label: '内部测试', value: 'test-mock', isDefault: false },
          { label: '无法识别的内部模型', value: 'internal', is_mock: true, isDefault: false },
          { label: 'DeepSeek V4 Pro', value: 'deepseek-v4-pro', isDefault: true },
        ],
        source: 'backend',
      },
      status: 200,
    } as any)

    const res = await adminApi.getAvailableModels()

    expect(getMock).toHaveBeenCalledWith('/admin/config/llm/models')
    expect(res.data.models).toEqual([
      { label: 'DeepSeek V4 Flash', value: 'deepseek-v4-flash', isDefault: false },
      { label: 'DeepSeek V4 Pro', value: 'deepseek-v4-pro', isDefault: true },
    ])
    expect(res.data.models.some(model => /mock|演示/i.test(`${model.label} ${model.value}`))).toBe(false)
    expect((res.data as any).source).toBe('backend')
  })

  it('getLLMProviders 在 API 读取层过滤 Mock 供应商及其 Mock 建议模型，真实供应商仍可选', async () => {
    getMock.mockResolvedValueOnce({
      data: {
        providers: [
          {
            value: 'deepseek',
            label: 'DeepSeek',
            base_url: 'https://api.deepseek.com',
            models: [
              { value: 'deepseek-chat', label: 'DeepSeek Chat', recommended: true },
              { value: 'mock-llm', label: '演示模型' },
            ],
          },
          {
            value: 'mock',
            label: 'Mock（本地模拟）',
            base_url: '',
            models: [{ value: 'mock-llm', label: 'Mock 模型', recommended: true }],
          },
          {
            value: 'local-preview',
            label: '演示模式',
            base_url: 'http://localhost:9999',
            models: [],
          },
          {
            value: 'internal-preview',
            label: 'Demo 预览',
            base_url: 'http://localhost:9998',
            models: [],
          },
        ],
      },
      status: 200,
    } as any)

    const res = await adminApi.getLLMProviders()

    expect(getMock).toHaveBeenCalledWith('/admin/config/llm/providers')
    expect(res.data.providers.map(provider => provider.value)).toEqual(['deepseek'])
    expect(res.data.providers[0].models).toEqual([
      { value: 'deepseek-chat', label: 'DeepSeek Chat', recommended: true },
    ])
    expect(res.data.providers.some(provider => /mock|演示/i.test(`${provider.label} ${provider.value}`))).toBe(false)
  })

  it('即使响应目录只有 Mock，API 出口也只返回空列表，不回落到演示模型', async () => {
    // 内部 Mock 适配器仍可供自动化测试使用；这里锁住 UI 数据出口不会把 Mock 当作可选模型展示。
    getMock.mockResolvedValueOnce({
      data: { models: [{ label: 'Mock 演示模型', value: 'mock', isDefault: true, is_mock: true }] },
      status: 200,
    } as any)

    const res = await adminApi.getAvailableModels()

    expect(getMock).toHaveBeenCalledTimes(1)
    expect(getMock).toHaveBeenCalledWith('/admin/config/llm/models')
    expect(res.data.models).toEqual([])
    expect(JSON.stringify(res.data)).not.toMatch(/mock|演示/i)
  })
})
