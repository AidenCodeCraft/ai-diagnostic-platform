import { afterEach, describe, expect, it, vi } from 'vitest'
import { mount, type VueWrapper } from '@vue/test-utils'
import FavoriteDialog from '@/components/chat/ux/FavoriteDialog.vue'

const api = vi.hoisted(() => ({ createFavorite: vi.fn(), updateFavorite: vi.fn() }))
vi.mock('@/api/workspace', () => ({ workspaceApi: api }))
vi.mock('element-plus', () => ({ ElMessage: { success: vi.fn(), error: vi.fn() } }))

const DialogStub = {
  props: ['modelValue'],
  emits: ['update:modelValue', 'open'],
  template: '<div v-if="modelValue" class="dialog-stub"><slot /><slot name="footer" /></div>',
}
let wrapper: VueWrapper<any> | null = null

function fav(extra: Record<string, any> = {}) {
  return {
    id: 1, title: '排查要点', content: '先检查保险丝。', excerpt: '先检查保险丝。', tags: [],
    device_model: '', fault_code: '', note: '', source_model: 'deepseek-chat', source_version: 0,
    source_created_at: '2026-12-20T00:00:00Z', latest_version: 1, latest_model: 'deepseek-chat',
    has_newer_version: true, original_available: true, ...extra,
  } as any
}

describe('FavoriteDialog 来源版本与新版本提示', () => {
  afterEach(() => {
    wrapper?.unmount()
    wrapper = null
  })

  it('编辑收藏显示来源版本、模型与“有更新版本”提示', () => {
    wrapper = mount(FavoriteDialog, {
      props: { modelValue: true, favorite: fav() },
      global: { stubs: { 'el-dialog': DialogStub, 'el-input': true } },
    })
    const source = wrapper.find('[data-testid="favorite-dialog-source"]').text()
    expect(source).toContain('来源版本：v1')
    expect(source).toContain('模型：deepseek-chat')
    expect(source).toContain('来源时间：')
    expect(source).toContain('有更新版本：v2')
  })

  it('旧收藏缺少版本字段时如实显示“旧收藏未记录”，不推测新版本', () => {
    const legacy = fav({
      source_model: null, source_version: undefined, source_created_at: null,
      latest_version: undefined, latest_model: null, has_newer_version: undefined, original_available: undefined,
    })
    wrapper = mount(FavoriteDialog, {
      props: { modelValue: true, favorite: legacy },
      global: { stubs: { 'el-dialog': DialogStub, 'el-input': true } },
    })
    const source = wrapper.find('[data-testid="favorite-dialog-source"]').text()
    expect(source).toContain('来源版本：旧收藏未记录')
    expect(source).not.toContain('有更新版本')
    expect(source).not.toContain('模型：')
  })
})
