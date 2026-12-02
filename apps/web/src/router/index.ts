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
        { path: 'overview', name: 'AdminOverview', component: () => import('@/views/admin/Overview.vue'), meta: { title: '概览' } },
        { path: 'users', name: 'AdminUsers', component: () => import('@/views/admin/Users.vue'), meta: { title: '用户管理' } },
        { path: 'organizations', name: 'AdminOrganizations', component: () => import('@/views/admin/Organizations.vue'), meta: { title: '组织与成员' } },
        { path: 'projects', name: 'AdminProjects', component: () => import('@/views/admin/Projects.vue'), meta: { title: '项目管理' } },
        { path: 'logs', name: 'AdminLogs', component: () => import('@/views/admin/AdminLogs.vue'), meta: { title: '对话内容' } },
        { path: 'audit', name: 'AdminAudit', component: () => import('@/views/admin/Audit.vue'), meta: { title: '内容审核' } },
        { path: 'stats', name: 'AdminStats', component: () => import('@/views/admin/Stats.vue'), meta: { title: '质量统计' } },
        { path: 'quality', name: 'AdminQuality', component: () => import('@/views/admin/Quality.vue'), meta: { title: '黄金集回归' } },
        { path: 'pipeline', name: 'AdminPipeline', component: () => import('@/views/admin/Pipeline.vue'), meta: { title: '运行监控' } },
        { path: 'costs', name: 'AdminCosts', component: () => import('@/views/admin/Costs.vue'), meta: { title: '费用' } },
        { path: 'audit-logs', name: 'AdminOperationLogs', component: () => import('@/views/admin/OperationLogs.vue'), meta: { title: '操作审计' } },
        { path: 'settings', name: 'AdminSettings', component: () => import('@/views/admin/Settings.vue'), meta: { title: '系统配置' } },
        { path: 'about', name: 'AdminAbout', component: () => import('@/views/admin/About.vue'), meta: { title: '关于系统' } },
      ],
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

function clearAuth() {
  clearSessionState()
  tokenVerified = false
}

router.beforeEach(async (to, from, next) => {
  // 登录页始终浅色（直接访问、退出登录、系统深色偏好下均强制覆盖）
  if (to.meta.guest) applyTheme('light')

  const token = sessionStorage.getItem('token')
  const userStr = sessionStorage.getItem('user')
  let user: { role?: string } | null = null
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
  const adminRoles = ['admin', 'developer']
  if (to.meta.requiresAdmin && !adminRoles.includes(user?.role || '')) {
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
