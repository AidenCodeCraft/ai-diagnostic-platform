import { reactive } from 'vue'
import { mobileQueueState } from '@/api/mobileQueue'

/**
 * 移动现场入口的 PWA 运行时：
 * - 生产构建注册 /sw.js（dev / 测试环境不注册）；
 * - 捕获 beforeinstallprompt，提供“安装到桌面”；
 * - 上传中阻止误关页面（beforeunload）；
 * - 手机 UA 登录后默认进入 /mobile-field；用户点“去提问 / 完整版”后本次会话不再自动跳转。
 */

interface BeforeInstallPromptEvent extends Event {
  prompt: () => Promise<void>
  userChoice: Promise<{ outcome: 'accepted' | 'dismissed' }>
}

export interface PwaState {
  canInstall: boolean
  installed: boolean
  updateReady: boolean
}

export const pwaState = reactive<PwaState>({
  canInstall: false,
  installed: false,
  updateReady: false,
})

/** 写入后，本标签页会话内不再把 /chat 自动重定向到 /mobile-field */
export const MOBILE_FIELD_SKIP_REDIRECT_KEY = 'dsh.mobileField.skipAutoRedirect'

export function allowFullSite(): void {
  try {
    sessionStorage.setItem(MOBILE_FIELD_SKIP_REDIRECT_KEY, '1')
  } catch { /* ignore storage disabled */ }
}

export function hasOptedOutOfMobileRedirect(): boolean {
  try {
    return sessionStorage.getItem(MOBILE_FIELD_SKIP_REDIRECT_KEY) === '1'
  } catch {
    return false
  }
}

export function isMobileDevice(): boolean {
  if (typeof navigator === 'undefined') return false
  const nav = navigator as Navigator & { userAgentData?: { mobile?: boolean } }
  if (nav.userAgentData?.mobile) return true
  const ua = nav.userAgent || ''
  if (/Android|iPhone|iPad|iPod|Mobile|HarmonyOS|Windows Phone/i.test(ua)) return true
  // iPadOS 13+ 可能伪装成 Macintosh，用触控点辅助判断
  return /Macintosh/i.test(ua) && typeof document !== 'undefined' && (navigator.maxTouchPoints || 0) > 1
}

let deferredPrompt: BeforeInstallPromptEvent | null = null
let listenersAttached = false
let serviceWorkerRegistered = false
let routerAttached = false
let assetWarmTimer: ReturnType<typeof setTimeout> | null = null

function onBeforeInstallPrompt(event: Event): void {
  event.preventDefault()
  deferredPrompt = event as BeforeInstallPromptEvent
  pwaState.canInstall = true
  pwaState.installed = false
}

function onAppInstalled(): void {
  deferredPrompt = null
  pwaState.canInstall = false
  pwaState.installed = true
}

function onBeforeUnload(event: BeforeUnloadEvent): void {
  const uploading = mobileQueueState.items.some((item) => item.status === 'uploading')
  if (!uploading) return
  event.preventDefault()
  event.returnValue = ''
}

export async function promptInstall(): Promise<boolean> {
  if (!deferredPrompt) return false
  const promptEvent = deferredPrompt
  try {
    await promptEvent.prompt()
    const choice = await promptEvent.userChoice
    if (choice.outcome === 'accepted') {
      pwaState.installed = true
      pwaState.canInstall = false
      deferredPrompt = null
      return true
    }
    return false
  } catch {
    return false
  }
}

/**
 * 把当前页面已经加载过的构建产物（含懒加载路由的 JS/CSS）交给 Service Worker 预热。
 * index.html 只引用入口包，不包含 MobileFieldEntry 等路由块；不预热的话首次安装后离线重开会缺块。
 */
async function warmLoadedAssets(): Promise<void> {
  try {
    const registration = await navigator.serviceWorker.ready
    const worker = registration.active
    if (!worker || typeof performance === 'undefined') return
    const urls = new Set<string>()
    for (const entry of performance.getEntriesByType('resource')) {
      try {
        const url = new URL(entry.name, window.location.href)
        if (url.origin === window.location.origin && url.pathname.startsWith('/assets/')) urls.add(url.pathname)
      } catch { /* 忽略无法解析的资源地址 */ }
    }
    if (urls.size > 0) worker.postMessage({ type: 'CACHE_ASSETS', urls: Array.from(urls).slice(0, 100) })
  } catch { /* 预热失败不影响主流程 */ }
}

function scheduleAssetWarmup(): void {
  if (!import.meta.env.PROD || typeof navigator === 'undefined' || !('serviceWorker' in navigator)) return
  if (assetWarmTimer !== null) clearTimeout(assetWarmTimer)
  assetWarmTimer = setTimeout(() => {
    assetWarmTimer = null
    void warmLoadedAssets()
  }, 300)
}

interface RouterLike {
  afterEach: (guard: (to: { path: string }) => void) => void
  replace: (path: string) => unknown
  currentRoute?: { value?: { path?: string } }
  isReady?: () => Promise<unknown>
}

function maybeRedirectFromChat(path: string, router: RouterLike): void {
  if (path !== '/chat') return
  if (!isMobileDevice() || hasOptedOutOfMobileRedirect()) return
  try {
    if (!sessionStorage.getItem('token')) return
  } catch {
    return
  }
  void router.replace('/mobile-field')
}

export function initPWA(router?: RouterLike): void {
  if (typeof window === 'undefined') return

  if (!listenersAttached) {
    listenersAttached = true
    window.addEventListener('beforeinstallprompt', onBeforeInstallPrompt)
    window.addEventListener('appinstalled', onAppInstalled)
    window.addEventListener('beforeunload', onBeforeUnload)
  }

  if (router && !routerAttached) {
    routerAttached = true
    router.afterEach((to) => {
      maybeRedirectFromChat(to.path, router)
      scheduleAssetWarmup()
    })
    // 初始已在 /chat（如刷新）也检查一次
    const initialPath = router.currentRoute?.value?.path
    if (initialPath) maybeRedirectFromChat(initialPath, router)
    scheduleAssetWarmup()
    const ready = router.isReady?.()
    if (ready && typeof ready.then === 'function') {
      ready.then(() => {
        const path = router.currentRoute?.value?.path
        if (path) maybeRedirectFromChat(path, router)
        scheduleAssetWarmup()
      }).catch(() => { /* ignore router init errors */ })
    }
  }

  if (import.meta.env.PROD && !serviceWorkerRegistered && 'serviceWorker' in navigator) {
    serviceWorkerRegistered = true
    navigator.serviceWorker.register('/sw.js', { scope: '/' }).then((reg) => {
      if (reg.waiting) pwaState.updateReady = true
      scheduleAssetWarmup()
      reg.addEventListener('updatefound', () => {
        const worker = reg.installing
        if (!worker) return
        worker.addEventListener('statechange', () => {
          if (worker.state === 'installed' && navigator.serviceWorker.controller) {
            pwaState.updateReady = true
          }
        })
      })
    }).catch(() => { /* 注册失败不影响主流程 */ })
  }
}

/** 仅测试使用：清理已注册的全局监听，便于不同用例独立验证。 */
export function __resetPWAForTests(): void {
  if (typeof window !== 'undefined' && listenersAttached) {
    window.removeEventListener('beforeinstallprompt', onBeforeInstallPrompt as EventListener)
    window.removeEventListener('appinstalled', onAppInstalled)
    window.removeEventListener('beforeunload', onBeforeUnload as EventListener)
  }
  listenersAttached = false
  routerAttached = false
  serviceWorkerRegistered = false
  if (assetWarmTimer !== null) clearTimeout(assetWarmTimer)
  assetWarmTimer = null
  deferredPrompt = null
  pwaState.canInstall = false
  pwaState.installed = false
  pwaState.updateReady = false
}
