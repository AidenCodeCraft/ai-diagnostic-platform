import { createRouter, createWebHistory } from 'vue-router'
import { getLogger } from '@/logger'
import { applyTheme } from '@/composables/useTheme'
import { clearSessionState } from '@/utils/sessionState'

let tokenVerified = false

const router = createRouter({
  history: createWebHistory(),
  routes: [
    {
      path: '/login',
      name: 'Login',
      component: () => import('@/views/LoginView.vue'),
      meta: { title: '登录', guest: true },
    },
    {
      path: '/',
      component: () => import('@/layouts/ChatLayout.vue'),
      redirect: '/chat',
      meta: { requiresAuth: true },
      children: [
        { path: '/chat', name: 'Chat', component: () => import('@/views/ChatView.vue'), meta: { title: 'AI 诊断' } },
        { path: '/knowledge', name: 'Knowledge', component: () => import('@/views/KnowledgeBase.vue'), meta: { title: '知识库' } },
      ],
    },
    {
      path: '/admin',
      component: () => import('@/layouts/AdminLayout.vue'),
      redirect: '/admin/overview',
      meta: { title: '后台管理', requiresAuth: true, requiresAdmin: true },
      children: [
        { path: 'overview', name: 'AdminOverview', component: () => import('@/views/admin/Overview.vue'), meta: { title: '运营概览' } },
        { path: 'users', name: 'AdminUsers', component: () => import('@/views/admin/Users.vue'), meta: { title: '用户管理' } },
        { path: 'logs', name: 'AdminLogs', component: () => import('@/views/admin/AdminLogs.vue'), meta: { title: '对话内容' } },
        { path: 'audit', name: 'AdminAudit', component: () => import('@/views/admin/Audit.vue'), meta: { title: '用户反馈' } },
        { path: 'knowledge-candidates', name: 'AdminKnowledgeCandidates', component: () => import('@/views/admin/KnowledgeCandidates.vue'), meta: { title: '知识候选审核' } },
        { path: 'stats', name: 'AdminStats', component: () => import('@/views/admin/Stats.vue'), meta: { title: '回答质量' } },
        { path: 'quality', name: 'AdminQuality', component: () => import('@/views/admin/Quality.vue'), meta: { title: '黄金集回归' } },
        { path: 'regression-failures', name: 'AdminRegressionFailures', component: () => import('@/views/admin/RegressionFailures.vue'), meta: { title: '失败归因' } },
        { path: 'experiments', name: 'AdminExperiments', component: () => import('@/views/admin/Experiments.vue'), meta: { title: '模型实验' } },
        { path: 'pipeline', name: 'AdminPipeline', component: () => import('@/views/admin/Pipeline.vue'), meta: { title: '运行监控' } },
        { path: 'costs', name: 'AdminCosts', component: () => import('@/views/admin/Costs.vue'), meta: { title: '费用' } },
        { path: 'audit-logs', name: 'AdminOperationLogs', component: () => import('@/views/admin/OperationLogs.vue'), meta: { title: '操作审计' } },
        { path: 'settings', name: 'AdminSettings', component: () => import('@/views/admin/Settings.vue'), meta: { title: '系统配置' } },
        { path: 'about', name: 'AdminAbout', component: () => import('@/views/admin/About.vue'), meta: { title: '关于系统' } },
      ],
    },
    {
      path: '/mobile-field',
      name: 'MobileField',
      component: () => import('@/views/MobileFieldEntry.vue'),
      meta: { title: '现场入口', requiresAuth: true },
    },
    { path: '/:pathMatch(.*)*', redirect: '/chat' },
  ],
})

async function verifyToken(): Promise<boolean> {
  const token = sessionStorage.getItem('token')
  if (!token) return false
  try {
    const resp = await fetch('/api/v1/auth/verify', {
      headers: { Authorization: `Bearer ${token}` },
    })
    return resp.ok
  } catch {
    return false
  }
}

/**
 * 普通账号是否被单独加授了后台权限。
 *
 * 角色只提供默认档位（admin/developer 全通），其余账号的权限来自
 * 「用户管理 → 权限」里的额外配置 —— 落到 sessionStorage 的 `user.permissions`
 * 上（只存与角色默认不同的格子）。只要有一格为 true 就放行后台入口；
 * 具体能看到哪些页面、能调哪些接口，仍由后端逐请求判定。
 */
function hasAnyAdminPermission(user: { permissions?: Record<string, Record<string, boolean>> | null } | null): boolean {
  const perms = user?.permissions
  if (!perms || typeof perms !== 'object') return false
  return Object.values(perms).some(
    (cell) => cell && typeof cell === 'object' && Object.values(cell).some((v) => v === true),
  )
}

function clearAuth() {
  clearSessionState()
  tokenVerified = false
}

router.beforeEach(async (to, from, next) => {
  // 登录页始终浅色（直接访问、退出登录、系统深色偏好下均强制覆盖）
  if (to.meta.guest) applyTheme('light')

  const token = sessionStorage.getItem('token')
  const userStr = sessionStorage.getItem('user')
  let user: { role?: string; permissions?: Record<string, Record<string, boolean>> | null } | null = null
  try { user = userStr ? JSON.parse(userStr) : null } catch { /* ignore */ }

  // 0) Verify token on first navigation (prevents auth bypass on browser restart)
  if (!tokenVerified && token && !to.meta.guest) {
    const valid = await verifyToken()
    if (!valid) {
      clearAuth()
      getLogger().warn('Token verification failed on navigation', 'user', {
        url: to.fullPath,
        action: 'navigate',
      })
      return next('/login')
    }
    tokenVerified = true
  }

  // 1) Logged-in users visiting login page → redirect to chat
  if (to.meta.guest && token) {
    return next('/chat')
  }

  // 2) Protected route without token → login
  if (to.meta.requiresAuth && !token) {
    getLogger().warn('Unauthenticated access attempt', 'user', {
      url: to.fullPath,
      action: 'navigate',
    })
    return next('/login')
  }

  // 3) Admin route without admin/developer role → redirect to chat
  //    例外：普通账号若在「用户管理 → 权限」里被单独加授了任意后台权限，
  //    后端会放行对应模块的接口，前端守卫也要一并放行，否则「保存生效」进不去页面。
  const adminRoles = ['admin', 'developer']
  if (to.meta.requiresAdmin && !adminRoles.includes(user?.role || '') && !hasAnyAdminPermission(user)) {
    getLogger().warn('Unauthorized admin access attempt', 'user', {
      url: to.fullPath,
      action: 'navigate',
      extra: { role: user?.role || 'none' },
    })
    return next('/chat')
  }

  // Log successful navigation (INFO level, dev only)
  if (from.path !== to.path) {
    getLogger().info(`Navigation: ${from.path || '(entry)'} → ${to.path}`, 'user', {
      url: to.fullPath,
      action: 'navigate',
    })
  }

  next()
})

export default router
