<template>
  <div class="admin-page overview-page">
    <div class="page-head">
      <div>
        <h2 class="page-title">运营概览</h2>
      </div>
    </div>

    <!-- 时间范围 + 刷新 -->
    <div class="ops-toolbar">
      <div class="range-group" role="group" aria-label="时间范围">
        <button v-for="opt in RANGE_OPTIONS" :key="opt.value" type="button" class="range-btn"
          :class="{ active: days === opt.value }" :aria-pressed="days === opt.value" @click="selectDays(opt.value)">
          {{ opt.label }}
        </button>
      </div>
      <button type="button" class="refresh-btn" :disabled="loading" @click="refresh">
        {{ loading ? '加载中…' : '刷新' }}
      </button>
      <span v-if="!loading && !loadError && overview" class="ops-window">
        统计窗口：近 {{ overview.window_days }} 天
      </span>
    </div>

    <!-- 加载 -->
    <div v-if="loading" class="panel-empty" role="status">加载中...</div>

    <!-- 错误 -->
    <div v-else-if="loadError" class="panel-empty error-state" role="alert">
      <span>数据加载失败，请刷新重试</span>
      <button type="button" class="retry-btn" @click="refresh">重试</button>
    </div>

    <!-- 空态：接口没有返回任何数据字段；返回了字段但数值为 0 时照常展示 0 -->
    <div v-else-if="!overview" class="panel-empty">当前时间范围内暂无运营数据</div>

    <template v-else>
      <p v-if="overview.generated_at" class="ops-meta">
        快照时间：{{ formatUtcDateTime(overview.generated_at) }}
      </p>

      <!-- 核心经营指标：四张只读展示卡 -->
      <section class="metric-grid core-metrics" aria-label="核心经营指标">
        <div v-for="m in coreMetrics" :key="m.key" class="metric-item" :data-metric="m.key">
          <div class="metric-label">{{ m.label }}</div>
          <div class="metric-value" :class="m.tone">{{ m.value }}</div>
          <div class="metric-def">{{ m.def }}</div>
        </div>
      </section>

      <!-- 异动提醒：只展示后端 alerts，不自行造数据 -->
      <section class="ops-panel alerts-panel" aria-label="异动提醒">
        <div class="panel-head">
          <h3 class="panel-title">异动提醒</h3>
          <span v-if="alerts.length" class="panel-hint">{{ alerts.length }} 条待关注</span>
        </div>
        <div v-if="!alerts.length" class="panel-empty small">暂无异常提醒</div>
        <ul v-else class="alert-list">
          <li v-for="(alert, idx) in alerts" :key="alert.key || idx">
            <button type="button" class="alert-item" :disabled="!alert.route"
              :title="alert.route ? '查看相关页面' : undefined" @click="go(alert.route)">
              <span class="alert-sev" :class="severityClass(alert.severity)">{{ severityLabel(alert.severity) }}</span>
              <span class="alert-main">
                <span class="alert-title">{{ alert.title || alert.key || '异动提醒' }}</span>
                <span v-if="alert.hint" class="alert-hint">{{ alert.hint }}</span>
              </span>
              <span v-if="alert.count != null" class="alert-count">{{ formatNumber(alert.count) }}</span>
              <span v-if="alert.route" class="alert-go" aria-hidden="true">查看 →</span>
            </button>
          </li>
        </ul>
      </section>
    </template>
  </div>
</template>

<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import * as operationsModule from '@/api/operations'
import type { OperationsAlert, OperationsOverview } from '@/api/operations'
import { formatNumber, formatUtcDateTime } from '@/utils/format'
import { isHiddenMockModel } from '@/utils/publicModel'

const RANGE_OPTIONS = [
  { value: 1, label: '近 1 天' },
  { value: 7, label: '近 7 天' },
  { value: 30, label: '近 30 天' },
  { value: 90, label: '近 90 天' },
] as const

interface CoreMetric {
  key: 'sessions' | 'answers' | 'helpful_rate' | 'golden_pass_rate'
  label: string
  value: string
  def: string
  tone?: string
}

interface UsageRow {
  sessions: number
  answers: number
}

interface FunnelItem {
  key: string
  count: number | null
}

interface NormalizedOverview {
  generated_at: string | null
  window_days: number
  sessions: number | null
  answers: number | null
  rates: {
    helpful_rate: number | null
    golden_pass_rate: number | null
  }
  alerts: OperationsAlert[]
}

const days = ref<number>(30)
const overview = ref<NormalizedOverview | null>(null)
const loading = ref(true)
const loadError = ref(false)
const router = useRouter()

// ── 格式化：0 是真实数值，null / undefined 才显示 — ──
function formatPercent(value: number | null | undefined): string {
  if (value == null) return '—'
  const n = Number(value)
  if (!Number.isFinite(n)) return '—'
  return `${(n * 100).toFixed(1)}%`
}

// ── 响应归一化：字段缺失时给安全默认值；整体缺字段时返回 null 走空态 ──
function isRecord(value: unknown): value is Record<string, any> {
  return !!value && typeof value === 'object' && !Array.isArray(value)
}

function asNumber(value: unknown, fallback = 0): number {
  if (typeof value === 'number' && Number.isFinite(value)) return value
  if (typeof value === 'string' && value.trim() !== '') {
    const n = Number(value)
    if (Number.isFinite(n)) return n
  }
  return fallback
}

function asNullableNumber(value: unknown): number | null {
  if (value == null || value === '') return null
  const n = typeof value === 'number' ? value : Number(value)
  return Number.isFinite(n) ? n : null
}

/**
 * 后端告警 route 的别名 → 前端真实路由。
 * 知识库页面在前端的实际路径是 /knowledge，后端历史/接口里可能仍给 /admin/knowledge；
 * 第二批精简后旧独立页面已合并：回答质量 → 反馈页的满意度 tab，失败归因 → 黄金集页的归因 tab；
 * 第三批起知识候选队列与负向反馈人工审核统一为「知识收件箱」，旧知识候选地址指向新页面。
 * 若不改写，这些旧路径会被 router 的 catch-all 吞到 /chat。
 */
const ROUTE_ALIASES: Record<string, string> = {
  '/admin/knowledge': '/knowledge',
  '/admin': '/admin/overview',
  '/admin/stats': '/admin/audit?tab=satisfaction',
  '/admin/regression-failures': '/admin/quality?tab=attribution',
  '/admin/knowledge-candidates': '/admin/knowledge-inbox',
}

/**
 * 允许跳转的站内路由白名单，必须与 apps/web/src/router/index.ts 中真实注册的路由保持一致。
 * 不用 startsWith('/admin') 之类的宽松判断：不存在的路径会被 catch-all 重定向到 /chat，
 * 未知/外链/协议路由一律返回 ''（对应按钮禁用，不发起跳转）。
 * 已移除的旧独立页面（stats / regression-failures）不再放行，仅能通过上面的别名映射到合并后的新地址；
 * knowledge-inbox 是知识收件箱的真实路由，旧 knowledge-candidates 仅作为其别名。
 */
const INTERNAL_ROUTE_PATHS = new Set([
  '/chat',
  '/knowledge',
  '/admin/overview',
  '/admin/users',
  '/admin/logs',
  '/admin/audit',
  '/admin/knowledge-inbox',
  '/admin/quality',
  '/admin/pipeline',
  '/admin/costs',
  '/admin/audit-logs',
  '/admin/settings',
  '/admin/about',
])

/** 将后端 route 归一化为 router 中真实存在的站内路径；无法识别返回 '' */
function safeAdminRoute(route: unknown): string {
  if (typeof route !== 'string') return ''
  const value = route.trim()
  if (!value || !value.startsWith('/') || value.startsWith('//') || value.includes('\\')) return ''
  // 解析 pathname 与查询串/hash；只对 pathname 做白名单校验，后缀保留或按别名合并
  const suffixIndex = value.search(/[?#]/)
  const rawPath = suffixIndex === -1 ? value : value.slice(0, suffixIndex)
  const suffix = suffixIndex === -1 ? '' : value.slice(suffixIndex)
  // 去掉末尾多余斜杠后匹配；逐段字面量匹配，不做前缀放行
  const pathname = rawPath.replace(/\/+$/, '') || '/'
  const mapped = ROUTE_ALIASES[pathname] ?? pathname
  const mappedQueryIndex = mapped.indexOf('?')
  const mappedPath = mappedQueryIndex === -1 ? mapped : mapped.slice(0, mappedQueryIndex)
  if (!INTERNAL_ROUTE_PATHS.has(mappedPath)) return ''

  // 别名自身不带 query：保留调用方原有 query/hash（如 /admin/quality?tab=golden）
  if (mappedQueryIndex === -1) return `${mapped}${suffix}`

  // 别名带固定 query（旧页面 → 新 tab）：固定 tab 优先，其余 query/hash 谨慎合并保留
  const incomingQueryIndex = suffix.indexOf('?')
  const hashIndex = suffix.indexOf('#')
  const hash = hashIndex === -1 ? '' : suffix.slice(hashIndex)
  const incomingQuery = incomingQueryIndex !== -1 && (hashIndex === -1 || incomingQueryIndex < hashIndex)
    ? suffix.slice(incomingQueryIndex + 1, hashIndex === -1 ? undefined : hashIndex)
    : ''
  const params = new URLSearchParams(mapped.slice(mappedQueryIndex + 1))
  for (const [key, val] of new URLSearchParams(incomingQuery)) {
    if (!params.has(key)) params.set(key, val)
  }
  const query = params.toString()
  return `${mappedPath}${query ? `?${query}` : ''}${hash}`
}

function normalizeOverview(raw: unknown, fallbackDays: number): NormalizedOverview | null {
  if (!isRecord(raw)) return null
  const dataKeys = ['funnel', 'rates', 'feedback', 'knowledge', 'golden', 'models', 'daily', 'alerts']
  if (!dataKeys.some(key => key in raw && raw[key] != null)) return null

  const ratesRaw = isRecord(raw.rates) ? raw.rates : {}
  const feedbackRaw = isRecord(raw.feedback) ? raw.feedback : {}

  const funnel: FunnelItem[] = Array.isArray(raw.funnel)
    ? raw.funnel.filter(isRecord).map((item: Record<string, any>) => ({
      key: String(item.key ?? ''),
      count: asNullableNumber(item.count),
    }))
    : []

  // 内部 Mock 模型不属于真实经营数据：归一化时即剔除，fallback 汇总不会混入演示流量
  const models: UsageRow[] = Array.isArray(raw.models)
    ? raw.models.filter(isRecord).filter((item: Record<string, any>) => !isHiddenMockModel(item)).map((item: Record<string, any>) => ({
      sessions: asNumber(item.sessions),
      answers: asNumber(item.answers),
    }))
    : []

  const daily: UsageRow[] = Array.isArray(raw.daily)
    ? raw.daily.filter(isRecord).map((item: Record<string, any>) => ({
      sessions: asNumber(item.sessions),
      answers: asNumber(item.answers),
    }))
    : []

  // 对话会话/回答消息：优先取 funnel（旧闭环同源口径）；整段 funnel 缺失时沿用旧降级：
  // 先汇总过滤 Mock 后的 models，models 为空再汇总 daily。均为空时返回 null（展示 —）。
  let sessions: number | null
  let answers: number | null
  if (funnel.length) {
    sessions = funnel.find(item => item.key === 'sessions')?.count ?? null
    answers = funnel.find(item => item.key === 'answers')?.count ?? null
  } else {
    const sumField = (rows: UsageRow[], field: 'sessions' | 'answers'): number | null => {
      if (!rows.length) return null
      return rows.reduce((sum, row) => sum + (Number.isFinite(row[field]) ? row[field] : 0), 0)
    }
    sessions = sumField(models, 'sessions') ?? sumField(daily, 'sessions')
    answers = sumField(models, 'answers') ?? sumField(daily, 'answers')
  }

  // 有帮助率：仅有效回答反馈，优先 rates.helpful_rate，缺失/空值时才回退 feedback.helpful_rate；0 不回退
  const helpfulRate = asNullableNumber(ratesRaw.helpful_rate) ?? asNullableNumber(feedbackRaw.helpful_rate)
  // 最近回归通过率：只取 rates.golden_pass_rate，不拿黄金集审核通过率（golden.pass_rate）顶替
  const goldenPassRate = asNullableNumber(ratesRaw.golden_pass_rate)

  const alerts: OperationsAlert[] = Array.isArray(raw.alerts)
    ? raw.alerts.filter(isRecord).map((item: Record<string, any>) => ({
      key: String(item.key ?? ''),
      severity: typeof item.severity === 'string' ? item.severity : 'low',
      title: typeof item.title === 'string' ? item.title : '',
      hint: typeof item.hint === 'string' ? item.hint : '',
      count: asNullableNumber(item.count) ?? undefined,
      route: safeAdminRoute(item.route),
    }))
    : []

  return {
    generated_at: typeof raw.generated_at === 'string' ? raw.generated_at : null,
    window_days: asNumber(raw.window_days, fallbackDays),
    sessions,
    answers,
    rates: {
      helpful_rate: helpfulRate,
      golden_pass_rate: goldenPassRate,
    },
    alerts,
  }
}

// ── 请求 ──
async function requestOverview(targetDays: number): Promise<OperationsOverview> {
  // 兼容两种 mock 风格：mock operationsApi.overview，或 mock 具名 getOperationsOverview
  // 注意：Vitest 的模块 mock 在访问「工厂未返回的具名导出」时会抛错，因此需逐个安全读取。
  type OverviewFn = (d: number) => Promise<OperationsOverview>
  const mod = operationsModule as unknown as Record<string, unknown>
  let direct: OverviewFn | undefined
  try {
    const candidate = mod.operationsApi as { overview?: OverviewFn } | undefined
    if (candidate && typeof candidate.overview === 'function') direct = candidate.overview.bind(candidate)
  } catch {
    /* 旧测试只 mock 了具名导出，访问 operationsApi 会抛错，继续尝试具名函数 */
  }
  if (direct) return direct(targetDays)
  try {
    const named = mod.getOperationsOverview
    if (typeof named === 'function') return (named as OverviewFn)(targetDays)
  } catch {
    /* 两种导出都不存在，走统一错误态 */
  }
  throw new Error('operations overview API is not available')
}

let requestSeq = 0

async function fetchOverview() {
  const seq = ++requestSeq
  loading.value = true
  loadError.value = false
  try {
    const data = await requestOverview(days.value)
    if (seq !== requestSeq) return
    overview.value = normalizeOverview(data, days.value)
  } catch (e: any) {
    if (seq !== requestSeq) return
    overview.value = null
    loadError.value = true
    console.error('[Overview] getOperationsOverview failed:', e?.response?.data?.detail || e?.message || e)
  } finally {
    if (seq === requestSeq) loading.value = false
  }
}

function selectDays(value: number) {
  if (days.value === value) return
  days.value = value
  void fetchOverview()
}

function refresh() {
  if (loading.value) return
  void fetchOverview()
}

function go(route: string | undefined) {
  if (!route) return
  void router.push(route)
}

// ── 核心经营指标：四张只读卡，口径定义落在卡片说明上 ──
const coreMetrics = computed<CoreMetric[]>(() => {
  const ov = overview.value
  if (!ov) return []
  return [
    {
      key: 'sessions',
      label: '对话会话',
      value: formatNumber(ov.sessions),
      def: '窗口内真实模型对话会话',
    },
    {
      key: 'answers',
      label: '回答消息',
      value: formatNumber(ov.answers),
      def: '窗口内真实模型回答消息数',
    },
    {
      key: 'helpful_rate',
      label: '有帮助率',
      value: formatPercent(ov.rates.helpful_rate),
      def: '有帮助 ÷（有帮助 + 无帮助），仅有效回答反馈',
      tone: 'ok',
    },
    {
      key: 'golden_pass_rate',
      label: '最近回归通过率',
      value: formatPercent(ov.rates.golden_pass_rate),
      def: '最近一次回归的通过率，独立于用户评价',
      tone: 'accent',
    },
  ]
})

// ── 异动提醒 ──
const alerts = computed<OperationsAlert[]>(() => overview.value?.alerts ?? [])

function severityLabel(severity: string): string {
  if (severity === 'high') return '高'
  if (severity === 'medium') return '中'
  if (severity === 'low') return '低'
  return severity || '提醒'
}

function severityClass(severity: string): string {
  return ['high', 'medium', 'low'].includes(severity) ? severity : 'low'
}

onMounted(() => {
  void fetchOverview()
})
</script>

<style scoped>
/* 主题令牌：浅色为默认，深色在 [data-theme='dark'] 下覆盖；其余颜色复用全局 chat-theme 变量 */
.overview-page {
  --adm-ok: #16a34a;
  --adm-danger: #dc2626;
  --adm-warn: #d97706;
  --adm-accent: #2563eb;
  --adm-soft: #f8fafc;
  --adm-soft-border: #e5e7eb;
}

[data-theme='dark'] .overview-page {
  --adm-ok: #4ade80;
  --adm-danger: #f87171;
  --adm-warn: #fbbf24;
  --adm-accent: #6688fa;
  --adm-soft: #23252b;
  --adm-soft-border: #34363d;
}

/* ── 工具栏 ── */
.ops-toolbar {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 10px;
  margin-bottom: 12px;
}

.range-group {
  display: inline-flex;
  border: 1px solid var(--chat-popup-border);
  border-radius: 8px;
  overflow: hidden;
  background: var(--chat-popup-bg);
}

.range-btn {
  border: none;
  background: transparent;
  color: var(--chat-popup-text);
  padding: 8px 14px;
  font-size: 13px;
  line-height: 1.4;
  cursor: pointer;
  white-space: nowrap;
  transition: background-color 0.15s ease, color 0.15s ease;
}

.range-btn+.range-btn {
  border-left: 1px solid var(--chat-popup-border);
}

.range-btn:hover:not(.active) {
  background: var(--chat-source-bg);
}

.range-btn.active {
  background: var(--adm-accent);
  color: #fff;
}

.refresh-btn {
  padding: 8px 16px;
  border-radius: 8px;
  border: 1px solid var(--adm-accent);
  background: var(--adm-accent);
  color: #fff;
  font-size: 13px;
  line-height: 1.4;
  cursor: pointer;
  white-space: nowrap;
}

.refresh-btn:disabled {
  opacity: 0.6;
  cursor: default;
}

.ops-window {
  font-size: 12px;
  color: var(--chat-source-muted);
}

.range-btn:focus-visible,
.refresh-btn:focus-visible,
.alert-item:focus-visible,
.retry-btn:focus-visible {
  outline: 2px solid var(--adm-accent);
  outline-offset: 2px;
}

.ops-meta {
  margin: 0 0 12px;
  font-size: 12px;
  color: var(--chat-source-muted);
}

/* ── 核心经营指标卡 ── */
.metric-grid {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 10px;
  margin-bottom: 14px;
}

.metric-item {
  min-width: 0;
  padding: 16px 18px;
  border-radius: 10px;
  border: 1px solid var(--chat-popup-border);
  background: var(--chat-popup-bg);
}

.metric-label {
  font-size: 12px;
  color: var(--chat-source-muted);
  line-height: 1.4;
}

.metric-value {
  margin: 4px 0;
  font-size: 24px;
  font-weight: 700;
  line-height: 1.3;
  color: var(--chat-layout-text);
  overflow-wrap: anywhere;
}

.metric-value.ok {
  color: var(--adm-ok);
}

.metric-value.accent {
  color: var(--adm-accent);
}

.metric-def {
  font-size: 12px;
  line-height: 1.45;
  color: var(--chat-source-muted);
  overflow-wrap: anywhere;
}

/* ── 通用面板 ── */
.ops-panel {
  background: var(--chat-popup-bg);
  border: 1px solid var(--chat-popup-border);
  border-radius: 10px;
  padding: 16px 18px;
  margin-bottom: 14px;
  min-width: 0;
}

.panel-head {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 4px 12px;
  margin-bottom: 12px;
}

.panel-title {
  font-size: 14px;
  font-weight: 600;
  color: var(--chat-popup-text);
  margin: 0;
}

.panel-hint {
  font-size: 12px;
  color: var(--chat-source-muted);
  line-height: 1.5;
}

.panel-empty {
  font-size: 13px;
  color: var(--chat-copy-text);
  text-align: center;
  padding: 20px 0;
}

.panel-empty.small {
  padding: 12px 0;
}

.error-state {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 10px;
  color: var(--adm-danger);
}

.retry-btn {
  padding: 6px 16px;
  border-radius: 8px;
  border: 1px solid var(--adm-accent);
  background: transparent;
  color: var(--adm-accent);
  font-size: 13px;
  cursor: pointer;
}

/* ── 异动提醒 ── */
.alert-list {
  list-style: none;
  margin: 0;
  padding: 0;
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.alert-item {
  width: 100%;
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 10px 12px;
  border-radius: 8px;
  border: 1px solid var(--adm-soft-border);
  background: var(--adm-soft);
  color: var(--chat-popup-text);
  font: inherit;
  text-align: left;
  cursor: pointer;
  transition: border-color 0.15s ease;
}

.alert-item:hover:not(:disabled) {
  border-color: var(--adm-accent);
}

.alert-item:disabled {
  cursor: default;
}

.alert-sev {
  flex-shrink: 0;
  padding: 1px 8px;
  border-radius: 999px;
  border: 1px solid transparent;
  font-size: 12px;
  font-weight: 600;
  line-height: 1.5;
}

.alert-sev.high {
  color: var(--adm-danger);
  border-color: var(--adm-danger);
  background: rgba(220, 38, 38, 0.1);
}

.alert-sev.medium {
  color: var(--adm-warn);
  border-color: var(--adm-warn);
  background: rgba(217, 119, 6, 0.12);
}

.alert-sev.low {
  color: var(--adm-accent);
  border-color: var(--adm-accent);
  background: rgba(37, 99, 235, 0.1);
}

.alert-main {
  flex: 1;
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: 2px;
}

.alert-title {
  font-size: 13px;
  font-weight: 600;
  color: var(--chat-layout-text);
  overflow-wrap: anywhere;
}

.alert-hint {
  font-size: 12px;
  line-height: 1.45;
  color: var(--chat-source-muted);
  overflow-wrap: anywhere;
}

.alert-count {
  flex-shrink: 0;
  font-size: 14px;
  font-weight: 700;
  color: var(--chat-layout-text);
}

.alert-go {
  flex-shrink: 0;
  font-size: 12px;
  color: var(--adm-accent);
  white-space: nowrap;
}

@media (max-width: 960px) {
  .metric-grid {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
}

@media (max-width: 640px) {
  .ops-panel {
    padding: 14px;
  }

  .metric-grid {
    grid-template-columns: 1fr;
  }
}
</style>
