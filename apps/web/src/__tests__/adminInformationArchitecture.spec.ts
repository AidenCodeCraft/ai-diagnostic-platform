import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'

import ts from 'typescript'
import { describe, expect, it } from 'vitest'

const srcRoot = resolve(process.cwd(), 'src')
const layoutPath = resolve(srcRoot, 'layouts/AdminLayout.vue')
const routerPath = resolve(srcRoot, 'router/index.ts')

interface MenuEntry {
  title: string
  to: string
  icon: string
}

interface StaticRoute {
  path: string
  name?: string
  redirect?: string
  component?: string | null
  meta?: Record<string, string | boolean>
  children?: StaticRoute[]
}

function unwrapExpression(expr: ts.Expression): ts.Expression {
  let current = expr
  while (
    ts.isAsExpression(current)
    || ts.isSatisfiesExpression(current)
    || ts.isTypeAssertionExpression(current)
    || ts.isParenthesizedExpression(current)
  ) {
    current = current.expression
  }
  return current
}

function propertyName(name: ts.PropertyName): string | undefined {
  if (
    ts.isIdentifier(name)
    || ts.isStringLiteral(name)
    || ts.isNumericLiteral(name)
    || ts.isNoSubstitutionTemplateLiteral(name)
  ) {
    return name.text
  }
  return undefined
}

function objectProperty(obj: ts.ObjectLiteralExpression, name: string): ts.Expression | undefined {
  for (const prop of obj.properties) {
    if (ts.isPropertyAssignment(prop) && propertyName(prop.name) === name) {
      return unwrapExpression(prop.initializer)
    }
  }
  return undefined
}

function literalString(expr: ts.Expression | undefined): string | undefined {
  if (!expr) return undefined
  const value = unwrapExpression(expr)
  return ts.isStringLiteral(value) || ts.isNoSubstitutionTemplateLiteral(value) ? value.text : undefined
}

function findVariable(source: ts.SourceFile, name: string): ts.VariableDeclaration | undefined {
  let found: ts.VariableDeclaration | undefined
  const visit = (node: ts.Node): void => {
    if (found) return
    if (
      ts.isVariableDeclaration(node)
      && ts.isIdentifier(node.name)
      && node.name.text === name
      && node.initializer
    ) {
      found = node
      return
    }
    ts.forEachChild(node, visit)
  }
  ts.forEachChild(source, visit)
  return found
}

function objectVariable(source: ts.SourceFile, name: string): ts.ObjectLiteralExpression {
  const declaration = findVariable(source, name)
  if (!declaration?.initializer) throw new Error(`找不到 ${name} 的初始化表达式`)
  const value = unwrapExpression(declaration.initializer)
  if (!ts.isObjectLiteralExpression(value)) throw new Error(`${name} 不是对象字面量`)
  return value
}

function arrayVariable(source: ts.SourceFile, name: string): ts.ArrayLiteralExpression {
  const declaration = findVariable(source, name)
  if (!declaration?.initializer) throw new Error(`找不到 ${name} 的初始化表达式`)
  const value = unwrapExpression(declaration.initializer)
  if (!ts.isArrayLiteralExpression(value)) throw new Error(`${name} 不是数组字面量`)
  return value
}

function parseLayoutScript(layoutSource: string): ts.SourceFile {
  const script = layoutSource.match(/<script\b[^>]*\bsetup\b[^>]*>([\s\S]*?)<\/script>/)
  if (!script) throw new Error('AdminLayout.vue 缺少 script setup')
  return ts.createSourceFile('AdminLayout.script.ts', script[1], ts.ScriptTarget.Latest, true, ts.ScriptKind.TS)
}

function readGroupedMenuEntries(source: ts.SourceFile): MenuEntry[] {
  const entries: MenuEntry[] = []
  for (const group of arrayVariable(source, 'groups').elements) {
    const groupObj = unwrapExpression(group)
    if (!ts.isObjectLiteralExpression(groupObj)) throw new Error('菜单分组不是对象字面量')
    const items = objectProperty(groupObj, 'items')
    if (!items || !ts.isArrayLiteralExpression(items)) throw new Error('菜单分组缺少 items 数组')
    for (const item of items.elements) {
      const itemObj = unwrapExpression(item)
      if (!ts.isObjectLiteralExpression(itemObj)) throw new Error('菜单项不是对象字面量')
      const title = literalString(objectProperty(itemObj, 'title'))
      const to = literalString(objectProperty(itemObj, 'to'))
      const icon = literalString(objectProperty(itemObj, 'icon'))
      if (!title || !to || !icon) throw new Error('菜单项缺少字符串 title/to/icon')
      entries.push({ title, to, icon })
    }
  }
  return entries
}

function readOverviewEntry(layoutSource: string): MenuEntry {
  const link = layoutSource.match(/<router-link\s+to="\/admin\/overview"[^>]*>([\s\S]*?)<\/router-link>/)
  const label = link?.[1].match(/<span\b[^>]*class="menu-text"[^>]*>([^<]+)<\/span>/)
  if (!link || !label) throw new Error('找不到运营概览一级菜单入口')
  return { title: label[1].trim(), to: '/admin/overview', icon: 'overview' }
}

function readIconKeys(source: ts.SourceFile): string[] {
  return objectVariable(source, 'icons').properties.map((prop) => {
    if (!ts.isPropertyAssignment(prop)) throw new Error('icons 中存在非属性赋值写法')
    const key = propertyName(prop.name)
    if (!key) throw new Error('无法解析图标名称')
    return key
  })
}

function readComponent(expr: ts.Expression): string | null {
  const value = unwrapExpression(expr)
  if (!ts.isArrowFunction(value) && !ts.isFunctionExpression(value)) return null
  if (ts.isBlock(value.body)) return null
  const body = unwrapExpression(value.body)
  if (
    !ts.isCallExpression(body)
    || body.expression.kind !== ts.SyntaxKind.ImportKeyword
    || body.arguments.length !== 1
  ) {
    return null
  }
  return literalString(body.arguments[0]) ?? null
}

function readMeta(expr: ts.Expression): Record<string, string | boolean> {
  const value = unwrapExpression(expr)
  if (!ts.isObjectLiteralExpression(value)) throw new Error('路由 meta 不是对象字面量')
  const meta: Record<string, string | boolean> = {}
  for (const prop of value.properties) {
    if (!ts.isPropertyAssignment(prop)) throw new Error('路由 meta 中存在非属性赋值写法')
    const key = propertyName(prop.name)
    const raw = unwrapExpression(prop.initializer)
    let parsed: string | boolean | undefined
    if (ts.isStringLiteral(raw) || ts.isNoSubstitutionTemplateLiteral(raw)) parsed = raw.text
    else if (raw.kind === ts.SyntaxKind.TrueKeyword) parsed = true
    else if (raw.kind === ts.SyntaxKind.FalseKeyword) parsed = false
    if (!key || parsed === undefined) throw new Error('路由 meta 仅允许字符串或布尔字面量')
    meta[key] = parsed
  }
  return meta
}

function readRoute(expr: ts.Expression): StaticRoute {
  const node = unwrapExpression(expr)
  if (!ts.isObjectLiteralExpression(node)) throw new Error('路由定义不是对象字面量')
  const path = literalString(objectProperty(node, 'path'))
  if (path === undefined) throw new Error('路由定义缺少字符串 path')

  const route: StaticRoute = { path }
  const name = literalString(objectProperty(node, 'name'))
  if (name !== undefined) route.name = name
  const redirect = literalString(objectProperty(node, 'redirect'))
  if (redirect !== undefined) route.redirect = redirect
  const component = objectProperty(node, 'component')
  if (component) route.component = readComponent(component)
  const meta = objectProperty(node, 'meta')
  if (meta) route.meta = readMeta(meta)
  const children = objectProperty(node, 'children')
  if (children) {
    if (!ts.isArrayLiteralExpression(children)) throw new Error('路由 children 不是数组字面量')
    route.children = children.elements.map(readRoute)
  }
  return route
}

function readRouterRoutes(routerSource: string): StaticRoute[] {
  const source = ts.createSourceFile('router-index.ts', routerSource, ts.ScriptTarget.Latest, true, ts.ScriptKind.TS)
  let routes: StaticRoute[] | undefined
  const visit = (node: ts.Node): void => {
    if (routes) return
    if (ts.isCallExpression(node) && ts.isIdentifier(node.expression) && node.expression.text === 'createRouter') {
      const options = unwrapExpression(node.arguments[0])
      if (ts.isObjectLiteralExpression(options)) {
        const routesExpr = objectProperty(options, 'routes')
        if (routesExpr && ts.isArrayLiteralExpression(routesExpr)) {
          routes = routesExpr.elements.map(readRoute)
          return
        }
      }
    }
    ts.forEachChild(node, visit)
  }
  ts.forEachChild(source, visit)
  if (!routes) throw new Error('router/index.ts 中找不到 createRouter({ routes: [...] })')
  return routes
}

const layoutSource = readFileSync(layoutPath, 'utf-8')
const routerSource = readFileSync(routerPath, 'utf-8')

describe('后台信息架构第二批精简：导航与路由兼容', () => {
  it('AdminLayout 导航保留核心入口，三个旧菜单已移除且黄金集回归更名为黄金集', () => {
    const removedTitles = ['知识候选审核', '回答质量', '失败归因', '黄金集回归']
    for (const title of removedTitles) {
      expect(layoutSource).not.toContain(title)
    }
    for (const path of ['/admin/knowledge-candidates', '/admin/stats', '/admin/regression-failures']) {
      expect(layoutSource).not.toContain(path)
    }

    const script = parseLayoutScript(layoutSource)
    const overview = readOverviewEntry(layoutSource)
    const groupedEntries = readGroupedMenuEntries(script)

    expect([overview, ...groupedEntries].map(({ title, to }) => ({ title, to }))).toEqual([
      { title: '运营概览', to: '/admin/overview' },
      { title: '对话内容', to: '/admin/logs' },
      { title: '运行监控', to: '/admin/pipeline' },
      { title: '知识收件箱', to: '/admin/knowledge-inbox' },
      { title: '用户反馈', to: '/admin/audit' },
      { title: '黄金集', to: '/admin/quality' },
      { title: '用户管理', to: '/admin/users' },
      { title: '费用', to: '/admin/costs' },
      { title: '操作审计', to: '/admin/audit-logs' },
      { title: '系统配置', to: '/admin/settings' },
      { title: '关于系统', to: '/admin/about' },
    ])

    const iconKeys = readIconKeys(script)
    const usedIcons = [overview.icon, ...groupedEntries.map(entry => entry.icon)]
    expect([...iconKeys].sort()).toEqual([...new Set(usedIcons)].sort())
    expect(usedIcons).toContain('quality')
  })

  it('旧页面地址仍是 admin 子路由，只做兼容重定向且不绑定独立页面组件', () => {
    const routes = readRouterRoutes(routerSource)
    const admin = routes.find(route => route.path === '/admin')
    expect(admin).toBeDefined()
    expect(admin?.meta).toMatchObject({ requiresAuth: true, requiresAdmin: true })
    expect(admin?.component).toBe('@/layouts/AdminLayout.vue')

    const children = admin?.children ?? []
    const legacyRoutes = [
      {
        path: 'knowledge-candidates',
        name: 'AdminKnowledgeCandidates',
        redirect: '/admin/knowledge-inbox',
      },
      {
        path: 'stats',
        name: 'AdminStats',
        redirect: '/admin/audit?tab=satisfaction',
      },
      {
        path: 'regression-failures',
        name: 'AdminRegressionFailures',
        redirect: '/admin/quality?tab=attribution',
      },
    ]

    for (const expected of legacyRoutes) {
      const route = children.find(child => child.path === expected.path)
      expect(route, `缺少旧地址 ${expected.path} 的兼容重定向`).toBeDefined()
      expect(route?.name).toBe(expected.name)
      expect(route?.redirect).toBe(expected.redirect)
      expect(route?.component, `旧地址 ${expected.path} 不应再挂载独立组件`).toBeUndefined()
      expect(route?.children).toBeUndefined()

      const [targetPath] = expected.redirect.split('?')
      const target = children.find(child => `/admin/${child.path}` === targetPath)
      expect(target, `重定向目标 ${targetPath} 应是真实管理页面`).toBeDefined()
      expect(target?.component).toBeTruthy()
      expect(target?.redirect).toBeUndefined()
    }

    for (const removedComponent of ['Stats.vue', 'RegressionFailures.vue', 'KnowledgeCandidates.vue']) {
      expect(routerSource).not.toContain(`@/views/admin/${removedComponent}`)
    }
  })

  it('真实管理页面保留，AdminAudit/AdminQuality 名称与标题正确', () => {
    const routes = readRouterRoutes(routerSource)
    const children = routes.find(route => route.path === '/admin')?.children ?? []
    const realRoutes = children.filter(route => route.redirect === undefined)

    const audit = children.find(route => route.path === 'audit')
    expect(audit?.name).toBe('AdminAudit')
    expect(audit?.meta?.title).toBe('用户反馈')

    const quality = children.find(route => route.path === 'quality')
    expect(quality?.name).toBe('AdminQuality')
    expect(quality?.meta?.title).toBe('黄金集')

    expect(realRoutes.map(({ path, name, component, meta }) => ({
      path,
      name,
      component,
      title: meta?.title,
    }))).toEqual([
      { path: 'overview', name: 'AdminOverview', component: '@/views/admin/Overview.vue', title: '运营概览' },
      { path: 'users', name: 'AdminUsers', component: '@/views/admin/Users.vue', title: '用户管理' },
      { path: 'logs', name: 'AdminLogs', component: '@/views/admin/AdminLogs.vue', title: '对话内容' },
      { path: 'audit', name: 'AdminAudit', component: '@/views/admin/Audit.vue', title: '用户反馈' },
      { path: 'knowledge-inbox', name: 'AdminKnowledgeInbox', component: '@/views/admin/KnowledgeInbox.vue', title: '知识收件箱' },
      { path: 'quality', name: 'AdminQuality', component: '@/views/admin/Quality.vue', title: '黄金集' },
      { path: 'pipeline', name: 'AdminPipeline', component: '@/views/admin/Pipeline.vue', title: '运行监控' },
      { path: 'costs', name: 'AdminCosts', component: '@/views/admin/Costs.vue', title: '费用' },
      { path: 'audit-logs', name: 'AdminOperationLogs', component: '@/views/admin/OperationLogs.vue', title: '操作审计' },
      { path: 'settings', name: 'AdminSettings', component: '@/views/admin/Settings.vue', title: '系统配置' },
      { path: 'about', name: 'AdminAbout', component: '@/views/admin/About.vue', title: '关于系统' },
    ])
  })

  it('其它顶层路由与 catch-all 保持不变', () => {
    const routes = readRouterRoutes(routerSource)
    expect(routes.map(route => route.path)).toEqual([
      '/login',
      '/',
      '/admin',
      '/mobile-field',
      '/:pathMatch(.*)*',
    ])

    const login = routes.find(route => route.path === '/login')
    expect(login?.name).toBe('Login')
    expect(login?.component).toBe('@/views/LoginView.vue')
    expect(login?.meta).toEqual({ title: '登录', guest: true })

    const root = routes.find(route => route.path === '/')
    expect(root?.component).toBe('@/layouts/ChatLayout.vue')
    expect(root?.redirect).toBe('/chat')
    expect(root?.meta).toEqual({ requiresAuth: true })
    expect(root?.children?.map(({ path, name, component, meta }) => ({
      path,
      name,
      component,
      title: meta?.title,
    }))).toEqual([
      { path: '/chat', name: 'Chat', component: '@/views/ChatView.vue', title: 'AI 诊断' },
      { path: '/knowledge', name: 'Knowledge', component: '@/views/KnowledgeBase.vue', title: '知识库' },
    ])

    const admin = routes.find(route => route.path === '/admin')
    expect(admin?.redirect).toBe('/admin/overview')
    expect(admin?.meta).toEqual({ title: '后台管理', requiresAuth: true, requiresAdmin: true })

    const mobile = routes.find(route => route.path === '/mobile-field')
    expect(mobile?.name).toBe('MobileField')
    expect(mobile?.component).toBe('@/views/MobileFieldEntry.vue')
    expect(mobile?.meta).toEqual({ title: '现场入口', requiresAuth: true })

    const catchAll = routes[routes.length - 1]
    expect(catchAll).toMatchObject({ path: '/:pathMatch(.*)*', redirect: '/chat' })
    expect(catchAll.name).toBeUndefined()
    expect(catchAll.component).toBeUndefined()
  })
})
