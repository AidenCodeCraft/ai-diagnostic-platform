import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { defineComponent, h, nextTick } from 'vue'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import MobileFieldEntry from '@/views/MobileFieldEntry.vue'
import {
  MOBILE_QUEUE_LS_KEY,
  __resetMobileQueueForTests,
  mobileQueueState,
} from '@/api/mobileQueue'
import { MOBILE_FIELD_SKIP_REDIRECT_KEY, __resetPWAForTests } from '@/pwa'

const routerPush = vi.hoisted(() => vi.fn())

vi.mock('vue-router', () => ({
  useRouter: () => ({ push: routerPush }),
}))

const RouterLinkStub = defineComponent({
  name: 'RouterLink',
  props: { to: { type: [String, Object], required: true } },
  setup(props, { slots }) {
    return () => h('a', {
      'data-to': typeof props.to === 'string' ? props.to : JSON.stringify(props.to),
    }, slots.default ? slots.default() : [])
  },
})

const wrappers: VueWrapper[] = []

function setOnline(value: boolean): void {
  Object.defineProperty(navigator, 'onLine', { configurable: true, value })
}

function setToken(token: string | null): void {
  if (token == null) sessionStorage.removeItem('token')
  else sessionStorage.setItem('token', token)
}

async function mountPage(): Promise<VueWrapper> {
  const wrapper = mount(MobileFieldEntry, {
    global: {
      components: { RouterLink: RouterLinkStub },
    },
  })
  wrappers.push(wrapper)
  await flushPromises()
  await nextTick()
  return wrapper
}

beforeEach(async () => {
  setOnline(true)
  sessionStorage.clear()
  localStorage.clear()
  routerPush.mockReset()
  await __resetMobileQueueForTests()
  __resetPWAForTests()
})

afterEach(async () => {
  for (const wrapper of wrappers.splice(0)) wrapper.unmount()
  await __resetMobileQueueForTests()
  __resetPWAForTests()
  sessionStorage.clear()
  localStorage.clear()
  setOnline(true)
  vi.restoreAllMocks()
})

describe('MobileFieldEntry 移动现场入口', () => {
  it('展示拍设备屏幕、选择日志、粘贴入口与正确的文件 input，并反映在线状态', async () => {
    const wrapper = await mountPage()
    const text = wrapper.text()
    expect(text).toContain('拍设备屏幕')
    expect(text).toContain('选择截图')
    expect(text).toContain('选择日志')
    expect(text).toContain('粘贴截图')

    const camera = wrapper.find('input[type="file"][capture="environment"]')
    expect(camera.exists()).toBe(true)
    expect(camera.attributes('accept')).toBe('image/*')
    expect(camera.attributes('multiple')).toBeDefined()
    expect(camera.attributes('capture')).toBe('environment')

    const inputs = wrapper.findAll('input[type="file"]')
    expect(inputs.length).toBe(3)
    const log = wrapper.find('input[aria-label="选择日志文件"]')
    for (const ext of ['.log', '.txt', '.gz', '.zip', '.bin']) {
      expect(log.attributes('accept')).toContain(ext)
    }
    expect(log.attributes('multiple')).toBeDefined()
    const gallery = wrapper.find('input[aria-label="从相册选择截图"]')
    expect(gallery.attributes('accept')).toBe('image/*')
    expect(gallery.attributes('capture')).toBeUndefined()

    const status = wrapper.find('[data-testid="network-status"]')
    expect(status.attributes('data-status')).toBe('online')
    expect(status.text()).toContain('在线')
    expect(status.text()).toContain('排队文件自动上传')

    // jsdom 没有 IndexedDB：必须明确提示只保留元数据，而不是假装文件可离线恢复
    const warning = wrapper.find('[data-testid="storage-warning"]')
    expect(warning.exists()).toBe(true)
    expect(warning.text()).toContain('仅保存队列元数据')
  })

  it('未登录时显示“先登录”提示并链接回移动入口', async () => {
    const wrapper = await mountPage()
    expect(wrapper.text()).toContain('登录后才能上传与识别')
    const loginLink = wrapper.find('[data-to="/login?redirect=/mobile-field"]')
    expect(loginLink.exists()).toBe(true)
    expect(loginLink.text()).toContain('先登录')
  })

  it('已登录不显示登录提示；在线/离线事件实时切换状态条文案', async () => {
    setToken('ui-token')
    setOnline(false)
    const wrapper = await mountPage()
    expect(wrapper.text()).not.toContain('登录后才能上传与识别')

    let status = wrapper.find('[data-testid="network-status"]')
    expect(status.attributes('data-status')).toBe('offline')
    expect(status.text()).toContain('离线，已保存进度，联网后自动继续')

    setOnline(true)
    window.dispatchEvent(new Event('online'))
    await flushPromises()
    await nextTick()
    status = wrapper.find('[data-testid="network-status"]')
    expect(status.attributes('data-status')).toBe('online')
    expect(status.text()).toContain('在线')

    setOnline(false)
    window.dispatchEvent(new Event('offline'))
    await flushPromises()
    await nextTick()
    status = wrapper.find('[data-testid="network-status"]')
    expect(status.attributes('data-status')).toBe('offline')
    expect(status.text()).toContain('离线，已保存进度，联网后自动继续')
  })

  it('离线选择日志文件会真实入队并展示在队列里；未登录不发请求', async () => {
    setOnline(false)
    const fetchMock = vi.fn()
    vi.stubGlobal('fetch', fetchMock)
    const wrapper = await mountPage()
    const input = wrapper.find('input[aria-label="选择日志文件"]')
    const file = new File(['E42 fan failure\n'], 'device-01.log', { type: 'text/plain' })
    Object.defineProperty(input.element, 'files', { value: [file], configurable: true })
    await input.trigger('change')
    await flushPromises()
    await nextTick()

    const item = mobileQueueState.items.find((entry) => entry.name === 'device-01.log')
    expect(item).toBeTruthy()
    expect(item?.kind).toBe('log')
    expect(item?.status).toBe('queued')
    expect(item?.size).toBe(file.size)
    expect(wrapper.find('.queue-item[data-kind="log"]').text()).toContain('device-01.log')
    expect(wrapper.find('.queue-item[data-kind="log"]').text()).toContain('排队中')
    expect(wrapper.text()).toContain('已在本地保存 1 个日志，登录后自动上传')
    expect(mobileQueueState.authBlocked).toBe(true)
    expect(wrapper.text()).toContain('登录后才能上传与识别')
    expect(fetchMock).not.toHaveBeenCalled()
  })

  it('没有 beforeinstallprompt 时点击“安装到桌面”给出浏览器菜单安装指引', async () => {
    const wrapper = await mountPage()
    const install = wrapper.find('.ghost-btn')
    expect(install.exists()).toBe(true)
    expect(install.text()).toContain('安装到桌面')
    await install.trigger('click')
    await flushPromises()
    expect(wrapper.text()).toContain('请在浏览器菜单选择「添加到主屏幕 / 安装应用」')
  })

  it('识别完成的结果展示 OCR 文本，可带着结果去提问并暂存 mobilePendingEvidence', async () => {
    setToken('ui-token')
    localStorage.setItem(MOBILE_QUEUE_LS_KEY, JSON.stringify([
      {
        id: 'done-1',
        kind: 'image',
        name: 'screen-e42.jpg',
        mime: 'image/jpeg',
        size: 4321,
        createdAt: 1_700_000_000_000,
        updatedAt: 1_700_000_010_000,
        status: 'recognized',
        attempts: 0,
        nextAttemptAt: null,
        requestId: 'req-done-1',
        remoteId: 77,
        recognizePath: '/tmp/recog/77.png',
        text: 'E42: fan failure',
        error: null,
        recognizedAt: 1_700_000_020_000,
      },
    ]))
    const wrapper = await mountPage()

    const item = wrapper.find('.queue-item[data-kind="image"]')
    expect(item.exists()).toBe(true)
    expect(item.text()).toContain('screen-e42.jpg')
    expect(item.text()).toContain('已识别')
    expect(item.find('.ocr-text').text()).toContain('E42: fan failure')
    expect(item.text()).toContain('复制识别结果')

    const ask = item.findAll('.recognized-actions button').find((button) => button.text().includes('带着结果去提问'))
    expect(ask).toBeTruthy()
    await ask!.trigger('click')
    await flushPromises()

    expect(routerPush).toHaveBeenCalledWith('/chat')
    expect(sessionStorage.getItem(MOBILE_FIELD_SKIP_REDIRECT_KEY)).toBe('1')
    const raw = sessionStorage.getItem('mobilePendingEvidence')
    expect(raw).toBeTruthy()
    const payload = JSON.parse(raw!)
    expect(payload.version).toBe(1)
    expect(payload.source).toBe('mobile-field')
    expect(payload.imageIds).toEqual([77])
    expect(payload.logIds).toEqual([])
    expect(payload.items).toHaveLength(1)
    expect(payload.items[0]).toMatchObject({
      id: 'done-1',
      kind: 'image',
      name: 'screen-e42.jpg',
      imageId: 77,
      text: 'E42: fan failure',
      recognizePath: '/tmp/recog/77.png',
    })
    expect(payload.items[0].recognizedAt).toBe(new Date(1_700_000_020_000).toISOString())
  })

  it('超过 5 张截图已识别时：单条入口只携带当前截图，无 focus 的合并入口仍携带全部已完成结果', async () => {
    setToken('ui-token')
    localStorage.setItem(MOBILE_QUEUE_LS_KEY, JSON.stringify(
      Array.from({ length: 6 }, (_, index) => {
        const n = index + 1
        return {
          id: `multi-${n}`,
          kind: 'image',
          name: `screen-${n}.jpg`,
          mime: 'image/jpeg',
          size: 4000 + n,
          createdAt: 1_700_000_000_000 + n,
          updatedAt: 1_700_000_010_000 + n,
          status: 'recognized',
          attempts: 0,
          nextAttemptAt: null,
          requestId: `req-multi-${n}`,
          remoteId: 200 + n,
          recognizePath: `/tmp/recog/${200 + n}.png`,
          text: `OCR-${n}: fan failure`,
          error: null,
          recognizedAt: 1_700_000_020_000 + n,
        }
      }),
    ))
    const wrapper = await mountPage()

    const queueItems = wrapper.findAll('.queue-item[data-kind="image"]')
    expect(queueItems).toHaveLength(6)
    const target = queueItems.find((item) => item.text().includes('screen-3.jpg'))
    expect(target).toBeTruthy()
    const ask = target!.findAll('.recognized-actions button').find((button) => button.text().includes('带着结果去提问'))
    expect(ask).toBeTruthy()
    await ask!.trigger('click')
    await flushPromises()

    expect(routerPush).toHaveBeenCalledWith('/chat')
    let payload = JSON.parse(sessionStorage.getItem('mobilePendingEvidence')!)
    expect(payload.imageIds).toEqual([203])
    expect(payload.items).toHaveLength(1)
    expect(payload.items[0]).toMatchObject({
      id: 'multi-3',
      kind: 'image',
      name: 'screen-3.jpg',
      imageId: 203,
      text: 'OCR-3: fan failure',
    })

    // 队列级入口（不传 focus）：保留原有语义，合并全部 recognized。
    sessionStorage.removeItem('mobilePendingEvidence')
    const merge = wrapper.findAll('.queue-footer button').find((button) => button.text().includes('合并全部已完成去提问'))
    expect(merge).toBeTruthy()
    await merge!.trigger('click')
    await flushPromises()

    payload = JSON.parse(sessionStorage.getItem('mobilePendingEvidence')!)
    expect(payload.items).toHaveLength(6)
    expect(payload.imageIds.slice().sort((a: number, b: number) => a - b)).toEqual([201, 202, 203, 204, 205, 206])
    expect(payload.items.map((item: any) => item.name).sort()).toEqual([
      'screen-1.jpg', 'screen-2.jpg', 'screen-3.jpg', 'screen-4.jpg', 'screen-5.jpg', 'screen-6.jpg',
    ])
    expect(payload.items.every((item: any) => item.kind === 'image')).toBe(true)
  })
})

describe('PWA 静态资源', () => {
  const publicDir = `${resolve(process.cwd(), 'public')}/`
  const webDir = `${resolve(process.cwd())}/`

  it('manifest 为中文 standalone 应用，start_url 指向 /mobile-field 且图标齐全', () => {
    const manifest = JSON.parse(readFileSync(`${publicDir}manifest.webmanifest`, 'utf8'))
    expect(manifest.name).toContain('AI 设备诊断')
    expect(manifest.short_name).toBe('现场诊断')
    expect(manifest.lang).toBe('zh-CN')
    expect(manifest.display).toBe('standalone')
    expect(manifest.start_url).toBe('/mobile-field')
    expect(manifest.scope).toBe('/')
    expect(manifest.theme_color).toMatch(/^#[0-9a-fA-F]{6}$/)
    expect(manifest.background_color).toMatch(/^#[0-9a-fA-F]{6}$/)

    const icons = manifest.icons as Array<{ src: string; sizes: string; purpose?: string }>
    expect(icons.some((icon) => icon.src === '/icons/icon-192.png' && icon.sizes === '192x192')).toBe(true)
    expect(icons.some((icon) => icon.src === '/icons/icon-512.png' && icon.sizes === '512x512')).toBe(true)
    expect(icons.some((icon) => icon.purpose === 'maskable' && icon.sizes === '512x512')).toBe(true)
    expect(icons.some((icon) => icon.src === '/icons/icon.svg')).toBe(true)

    for (const icon of icons) {
      const bytes = readFileSync(`${publicDir}${icon.src.replace(/^\//, '')}`)
      if (icon.src.endsWith('.png')) {
        // PNG magic + IHDR 宽高：避免 manifest 引用空文件/错误尺寸
        expect(bytes.subarray(0, 8).toString('hex')).toBe('89504e470d0a1a0a')
        const [w, h] = icon.sizes.split('x').map(Number)
        expect(bytes.readUInt32BE(16)).toBe(w)
        expect(bytes.readUInt32BE(20)).toBe(h)
      }
    }
  })

  it('service worker 预缓存应用外壳，API 与带 Authorization 的请求完全绕过缓存', () => {
    const sw = readFileSync(`${publicDir}sw.js`, 'utf8')
    const shellMatch = sw.match(/const APP_SHELL = \[([\s\S]*?)\]/)
    expect(shellMatch).toBeTruthy()
    const shell = shellMatch![1]
    for (const asset of ['/index.html', '/manifest.webmanifest', '/icons/icon-192.png', '/icons/icon-512.png']) {
      expect(shell).toContain(asset)
    }
    expect(shell).not.toContain('/api')
    expect(sw).toContain("url.pathname === '/api'")
    expect(sw).toContain("url.pathname.startsWith('/api/')")
    expect(sw).toMatch(/request\.headers\.has\(['"]authorization['"]\)/)
    expect(sw).toContain("request.method !== 'GET'")
    expect(sw).toContain("url.origin !== self.location.origin")
    expect(sw).toContain("caches.match('/index.html')")
    expect(sw).toContain('skipWaiting()')
    expect(sw).toContain('clients.claim()')
    expect(sw).toContain('stale-while-revalidate')
    // 懒加载路由块由页面就绪后通过消息预热，且只清理本应用前缀的旧缓存
    expect(sw).toContain("data.type !== 'CACHE_ASSETS'")
    expect(sw).toContain('warmLoadedAssets(data.urls)')
    expect(sw).toContain('name.startsWith(CACHE_PREFIX)')
  })

  it('index.html 声明 manifest、theme-color 与移动端图标', () => {
    const html = readFileSync(`${webDir}index.html`, 'utf8')
    expect(html).toContain('<meta name="theme-color" content="#4f63e8" />')
    expect(html).toContain('<link rel="manifest" href="/manifest.webmanifest" />')
    expect(html).toContain('viewport-fit=cover')
    expect(html).toContain('rel="icon" type="image/svg+xml" href="/icons/icon.svg"')
    expect(html).toContain('rel="apple-touch-icon" href="/icons/apple-touch-icon-180.png"')
    expect(html).toContain('<script type="module" src="/src/main.ts"></script>')
  })
})
