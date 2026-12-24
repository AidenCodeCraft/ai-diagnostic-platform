/* AI 诊断平台 · 移动现场入口 Service Worker
 *
 * 只缓存同源应用外壳与静态资产；/api/ 与任何带 Authorization 的请求一律直连网络，
 * 不进入 Cache Storage，避免把私有截图 / 日志响应留在线下缓存里。
 */
const CACHE_PREFIX = 'dsh-mobile-'
const SHELL_CACHE = `${CACHE_PREFIX}shell-v1`
const ASSET_CACHE = `${CACHE_PREFIX}assets-v1`
const APP_SHELL = ['/', '/index.html', '/manifest.webmanifest', '/icons/icon.svg',
  '/icons/icon-192.png', '/icons/icon-512.png', '/icons/icon-maskable-512.png',
  '/icons/apple-touch-icon-180.png']

function isPrivateApi(url) {
  return url.pathname === '/api' || url.pathname.startsWith('/api/')
}

function isCacheableAsset(response) {
  if (!response || !response.ok || response.type !== 'basic') return false
  const cacheControl = response.headers.get('Cache-Control') || ''
  return !cacheControl.toLowerCase().includes('no-store')
}

async function cacheAppShell() {
  const shell = await caches.open(SHELL_CACHE)
  const asset = await caches.open(ASSET_CACHE)

  // 先取首页，解析构建产物里的 /assets/* 再一并预热：真正离线时首次打开也能用。
  let indexHtml = ''
  try {
    const indexResp = await fetch('/index.html', { cache: 'reload' })
    if (isCacheableAsset(indexResp)) {
      const copy = indexResp.clone()
      indexHtml = await copy.text()
      await shell.put('/index.html', indexResp)
    }
  } catch (_) { /* 离线安装时尽力而为 */ }

  const assets = new Set()
  for (const match of indexHtml.matchAll(/(?:src|href)="(\/assets\/[^"]+)"/g)) {
    assets.add(match[1])
  }
  await Promise.allSettled(Array.from(assets).map(async (url) => {
    try {
      const resp = await fetch(url)
      if (isCacheableAsset(resp)) await asset.put(url, resp)
    } catch (_) { /* 单个资产失败不阻塞安装 */ }
  }))

  await Promise.allSettled(APP_SHELL.map(async (url) => {
    try {
      const existing = await caches.match(url)
      if (existing) return
      const resp = await fetch(url, { cache: 'reload' })
      if (isCacheableAsset(resp)) await shell.put(url, resp)
    } catch (_) { /* 可选静态资源失败忽略 */ }
  }))
}

self.addEventListener('install', (event) => {
  event.waitUntil(cacheAppShell().then(() => self.skipWaiting()))
})

self.addEventListener('activate', (event) => {
  event.waitUntil((async () => {
    const keep = new Set([SHELL_CACHE, ASSET_CACHE])
    const names = await caches.keys()
    // 只清理本应用旧版本缓存，不碰同源其他应用的 Cache Storage。
    await Promise.all(
      names.filter((name) => name.startsWith(CACHE_PREFIX) && !keep.has(name)).map((name) => caches.delete(name)),
    )
    await self.clients.claim()
  })())
})

/**
 * 页面加载过的懒加载路由块（如 MobileFieldEntry 的 JS/CSS）不在 index.html 里，
 * 由页面在路由就绪后通过消息把已加载的 /assets/ 路径发来预热，保证首次访问后离线也能重开现场入口。
 */
async function warmLoadedAssets(urls) {
  const paths = Array.from(new Set(urls.map((value) => {
    if (typeof value !== 'string') return null
    try {
      const parsed = new URL(value, self.location.origin)
      if (parsed.origin !== self.location.origin || !parsed.pathname.startsWith('/assets/')) return null
      return parsed.pathname
    } catch (_) {
      return null
    }
  }).filter(Boolean))).slice(0, 100)
  if (!paths.length) return
  const asset = await caches.open(ASSET_CACHE)
  await Promise.allSettled(paths.map(async (path) => {
    try {
      if (await asset.match(path)) return
      const resp = await fetch(path)
      if (isCacheableAsset(resp)) await asset.put(path, resp)
    } catch (_) { /* 单个资源失败忽略 */ }
  }))
}

self.addEventListener('message', (event) => {
  const data = event.data
  if (!data || data.type !== 'CACHE_ASSETS' || !Array.isArray(data.urls)) return
  event.waitUntil(warmLoadedAssets(data.urls))
})

self.addEventListener('fetch', (event) => {
  const request = event.request
  if (request.method !== 'GET') return

  let url
  try {
    url = new URL(request.url)
  } catch (_) {
    return
  }
  if (url.origin !== self.location.origin) return
  // 私有 API 与带鉴权头的请求：完全绕过 Service Worker 缓存。
  if (isPrivateApi(url) || request.headers.has('authorization')) return

  // 页面导航：联网优先，失败回落到缓存的应用外壳（/mobile-field 由前端路由接管）。
  if (request.mode === 'navigate') {
    event.respondWith((async () => {
      try {
        const fresh = await fetch(request)
        if (isCacheableAsset(fresh)) {
          const copy = fresh.clone()
          const shell = await caches.open(SHELL_CACHE)
          await shell.put('/index.html', copy)
        }
        return fresh
      } catch (_) {
        const cached = await caches.match('/index.html') || await caches.match('/')
        if (cached) return cached
        return new Response(
          '<!doctype html><meta charset="utf-8"><title>离线</title><p>当前处于离线状态，请联网后重试。</p>',
          { status: 503, headers: { 'Content-Type': 'text/html; charset=utf-8' } },
        )
      }
    })())
    return
  }

  // 静态资产：缓存优先并后台更新（stale-while-revalidate）。
  const isStaticAsset = url.pathname.startsWith('/assets/')
    || url.pathname.startsWith('/icons/')
    || url.pathname === '/manifest.webmanifest'
  if (!isStaticAsset) return

  event.respondWith((async () => {
    const cached = await caches.match(request)
    const network = fetch(request).then(async (resp) => {
      if (isCacheableAsset(resp)) {
        const cache = await caches.open(ASSET_CACHE)
        await cache.put(request, resp.clone())
      }
      return resp
    }).catch(() => null)
    if (cached) {
      event.waitUntil(network.then(() => undefined))
      return cached
    }
    const resp = await network
    return resp || new Response('', { status: 504, statusText: 'Offline' })
  })())
})
