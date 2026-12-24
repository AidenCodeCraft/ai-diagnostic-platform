<template>
  <div class="admin-page overview-page">
    <div class="page-head">
      <div>
        <h2 class="page-title">运营概览</h2>
        <p class="page-desc">
          回答质量与运营闭环：对话会话 → 回答消息 → 回答反馈 → 黄金集回归。
          有帮助率只统计用户主动评价，不是回答成功率，也不等于黄金集通过率；Mock 演示流量不计入正式统计。
        </p>
      </div>
    </div>

    <!-- 时间范围 + 刷新 -->
    <div class="ops-toolbar">
      <div class="range-group" role="group" aria-label="时间范围">
        <button
          v-for="opt in RANGE_OPTIONS"
          :key="opt.value"
          type="button"
          class="range-btn"
          :class="{ active: days === opt.value }"
          :aria-pressed="days === opt.value"
          @click="selectDays(opt.value)"
        >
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

      <!-- Mock 演示流量提示 -->
      <div v-if="mockActive" class="mock-banner" :class="{ danger: !!mockAlertText }" role="alert">
        <div class="mock-main">
          <span class="mock-badge">Mock 演示</span>
          <span>当前存在 Mock 演示模型流量：不计入正式质量与费用统计</span>
        </div>
        <div v-if="mockAlertText" class="mock-alert">{{ mockAlertText }}</div>
        <div v-if="mockDetail" class="mock-detail">{{ mockDetail }}</div>
      </div>

      <!-- 闭环漏斗：每个环节可点击、可键盘操作 -->
      <section class="ops-panel funnel-panel" aria-label="运营闭环漏斗">
        <div class="panel-head">
          <h3 class="panel-title">运营闭环漏斗</h3>
          <span class="panel-hint">
            点击任一环节直达对应明细；转化率相对上一步（黄金样本相对回答消息）
          </span>
        </div>
        <div v-if="!funnelSteps.length" class="panel-empty small">暂无漏斗数据</div>
        <div v-else class="funnel-grid">
          <button
            v-for="(step, idx) in funnelSteps"
            :key="step.key || idx"
            type="button"
            class="funnel-step"
            :class="{ clickable: !!step.route }"
            :disabled="!step.route"
            :aria-label="stepAria(step)"
            @click="go(step.route)"
          >
            <span class="funnel-top">
              <span class="funnel-label">{{ step.label }}</span>
              <span v-if="step.route" class="funnel-arrow" aria-hidden="true">→</span>
            </span>
            <span class="funnel-count">{{ formatNumber(step.count) }}</span>
            <span v-if="!step.isStart" class="funnel-rate">
              转化 {{ step.rateText }}<span v-if="step.baseLabel" class="funnel-base"> / {{ step.baseLabel }}</span>
            </span>
            <span v-else class="funnel-rate start">流程起点</span>
          </button>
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
            <button
              type="button"
              class="alert-item"
              :disabled="!alert.route"
              :title="alert.route ? '查看相关页面' : undefined"
              @click="go(alert.route)"
            >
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

      <!-- 四个口径分区 -->
      <div class="sections-grid">
        <section class="ops-panel section-panel" data-section="quality" aria-label="回答质量">
          <div class="panel-head">
            <h3 class="panel-title">回答质量</h3>
            <span class="panel-hint">评价来自用户主动反馈；有帮助率不是回答成功率</span>
          </div>
          <div class="metric-grid">
            <div v-for="m in qualityMetrics" :key="m.label" class="metric-item">
              <div class="metric-label">{{ m.label }}</div>
              <div class="metric-value" :class="[m.tone, { small: m.small }]">{{ m.value }}</div>
              <div class="metric-def">{{ m.def }}</div>
            </div>
          </div>
        </section>

        <section class="ops-panel section-panel" data-section="feedback" aria-label="反馈闭环">
          <div class="panel-head">
            <h3 class="panel-title">反馈闭环</h3>
            <span class="panel-hint">评价、审核、转黄金样本的处理进度；有帮助 + 无帮助 = 反馈总数</span>
          </div>
          <div class="metric-grid">
            <div v-for="m in feedbackMetrics" :key="m.label" class="metric-item">
              <div class="metric-label">{{ m.label }}</div>
              <div class="metric-value" :class="[m.tone, { small: m.small }]">{{ m.value }}</div>
              <div class="metric-def">{{ m.def }}</div>
            </div>
          </div>
        </section>

        <section class="ops-panel section-panel" data-section="knowledge" aria-label="知识运营">
          <div class="panel-head">
            <h3 class="panel-title">知识运营</h3>
            <span class="panel-hint">知识引用、检索命中与核验状态；零命中率按 0-1 口径</span>
          </div>
          <div class="metric-grid">
            <div v-for="m in knowledgeMetrics" :key="m.label" class="metric-item">
              <div class="metric-label">{{ m.label }}</div>
              <div class="metric-value" :class="[m.tone, { small: m.small }]">{{ m.value }}</div>
              <div class="metric-def">{{ m.def }}</div>
            </div>
          </div>
        </section>

        <section class="ops-panel section-panel" data-section="golden" aria-label="黄金集与回归">
          <div class="panel-head">
            <h3 class="panel-title">黄金集与回归</h3>
            <span class="panel-hint">黄金集回归独立于用户评价；回归通过率不与有帮助率混用</span>
          </div>
          <div class="metric-grid">
            <div v-for="m in goldenMetrics" :key="m.label" class="metric-item">
              <div class="metric-label">{{ m.label }}</div>
              <div class="metric-value" :class="[m.tone, { small: m.small }]">{{ m.value }}</div>
              <div class="metric-def">{{ m.def }}</div>
            </div>
          </div>
        </section>
      </div>

      <!-- 模型表现 -->
      <section class="ops-panel" aria-label="模型表现">
        <div class="panel-head">
          <h3 class="panel-title">模型表现</h3>
          <span class="panel-hint">有帮助率为评价口径（有帮助 ÷ 有效回答反馈），不代表回答成功率</span>
        </div>
        <div v-if="!modelRows.length" class="panel-empty small">暂无模型调用数据</div>
        <div v-else class="table-scroll">
          <table class="ops-table model-table">
            <thead>
              <tr>
                <th>模型</th>
                <th>会话</th>
                <th>回答</th>
                <th>有帮助 / 无帮助</th>
                <th>有帮助率</th>
                <th>Token</th>
                <th>估算费用</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="(m, idx) in modelRows" :key="(m.model || 'model') + '-' + idx">
                <td class="model-name">
                  <span v-if="m.is_mock" class="mock-tag">演示</span>{{ m.model || '未知模型' }}
                </td>
                <td>{{ formatNumber(m.sessions) }}</td>
                <td>{{ formatNumber(m.answers) }}</td>
                <td>{{ formatNumber(m.helpful) }} / {{ formatNumber(m.not_helpful) }}</td>
                <td>{{ formatPercent(m.helpful_rate) }}</td>
                <td>{{ formatNumber(m.tokens) }}</td>
                <td>{{ formatEstimatedCost(m.estimated_cost) }}</td>
              </tr>
            </tbody>
          </table>
        </div>
        <p class="panel-foot">
          估算费用按模型定价折算，不等同于实际账单；Mock 演示模型流量不计入正式质量与费用统计。
        </p>
      </section>

      <!-- 每日趋势：简单 CSS 迷你条 + 表格，窄屏横向滚动 -->
      <section class="ops-panel" aria-label="每日趋势">
        <div class="panel-head">
          <h3 class="panel-title">每日趋势</h3>
          <span v-if="dailyRows.length" class="panel-hint">
            共 {{ dailyRows.length }} 天；蓝条 = 有帮助，橙条 = 无帮助（回答反馈计数）
          </span>
        </div>
        <div v-if="!dailyRows.length" class="panel-empty small">暂无每日趋势数据</div>
        <div v-else class="table-scroll daily-scroll">
          <table class="ops-table daily-table">
            <thead>
              <tr>
                <th>日期</th>
                <th>对话会话</th>
                <th>回答消息</th>
                <th>有帮助</th>
                <th>无帮助</th>
                <th class="bar-col">回答反馈对比</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="(row, idx) in dailyRows" :key="row.date || idx">
                <td class="nowrap">{{ row.date || '—' }}</td>
                <td>{{ formatNumber(row.sessions) }}</td>
                <td>{{ formatNumber(row.answers) }}</td>
                <td>{{ formatNumber(row.helpful) }}</td>
                <td>{{ formatNumber(row.not_helpful) }}</td>
                <td class="bar-cell">
                  <div
                    class="mini-bars"
                    :title="`${row.date || ''}：有帮助 ${formatNumber(row.helpful)}，无帮助 ${formatNumber(row.not_helpful)}`"
                  >
                    <div class="mini-bar helpful" :style="{ width: dailyBarWidth(row.helpful) }"></div>
                    <div class="mini-bar not-helpful" :style="{ width: dailyBarWidth(row.not_helpful) }"></div>
                  </div>
                </td>
              </tr>
            </tbody>
          </table>
        </div>
      </section>
    </template>
  </div>
</template>

<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import * as operationsModule from '@/api/operations'
import type {
  OperationsAlert,
  OperationsDailyRow,
  OperationsFunnelItem,
  OperationsMockInfo,
  OperationsModelRow,
  OperationsOverview,
} from '@/api/operations'
import { formatNumber, formatUtcDateTime } from '@/utils/format'

const RANGE_OPTIONS = [
  { value: 1, label: '近 1 天' },
  { value: 7, label: '近 7 天' },
  { value: 30, label: '近 30 天' },
  { value: 90, label: '近 90 天' },
] as const

const days = ref<number>(30)
const overview = ref<OperationsOverview | null>(null)
const loading = ref(true)
const loadError = ref(false)
const router = useRouter()

// ── 漏斗环节：label / 目标路由 / 转化率分母（上一步；黄金样本相对回答消息） ──
interface StepMeta {
  label: string
  route: string
  base?: string
}

const STEP_META: Record<string, StepMeta> = {
  sessions: { label: '对话会话', route: '/admin/logs' },
  answers: { label: '回答消息', route: '/admin/logs', base: 'sessions' },
  feedback: { label: '已评价', route: '/admin/stats', base: 'answers' },
  negative: { label: '无帮助', route: '/admin/audit', base: 'feedback' },
  pending: { label: '待处理反馈', route: '/admin/audit', base: 'negative' },
  golden: { label: '黄金样本', route: '/admin/quality', base: 'answers' },
  regression: { label: '最近回归通过', route: '/admin/quality', base: 'golden' },
}

interface RawStep {
  key: string
  label?: string
  count: number | null
}

interface FunnelStepView {
  key: string
  label: string
  count: number | null
  baseLabel: string
  rateText: string
  route: string
  isStart: boolean
}

interface MetricItem {
  label: string
  value: string
  def: string
  tone?: string
  small?: boolean
}

// ── 格式化：0 是真实数值，null / undefined 才显示 — ──
function formatPercent(value: number | null | undefined): string {
  if (value == null) return '—'
  const n = Number(value)
  if (!Number.isFinite(n)) return '—'
  return `${(n * 100).toFixed(1)}%`
}

function formatCostNumber(value: number | null | undefined): string {
  if (value == null) return '—'
  const n = Number(value)
  if (!Number.isFinite(n)) return '—'
  const fixed = n.toFixed(6).replace(/\.?0+$/, '')
  return fixed === '-0' ? '0' : fixed
}

/** 币种未约定：以「估算 + 数值」展示，不臆造货币符号；空值显示 — */
function formatEstimatedCost(value: number | null | undefined): string {
  if (value == null || !Number.isFinite(Number(value))) return '—'
  return `估算 ${formatCostNumber(value)}`
}

const RUN_STATUS_LABELS: Record<string, string> = {
  passed: '通过',
  pass: '通过',
  success: '通过',
  ok: '通过',
  failed: '未通过',
  fail: '未通过',
  error: '执行失败',
  running: '执行中',
  pending: '排队中',
  skipped: '已跳过',
  never: '尚未运行',
}

function lastRunStatusLabel(status: string | null | undefined): string {
  if (!status) return '—'
  return RUN_STATUS_LABELS[status] ?? status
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
 * 若不改写会被 router 的 catch-all 吞到 /chat。仅映射确实存在的页面。
 */
const ROUTE_ALIASES: Record<string, string> = {
  '/admin/knowledge': '/knowledge',
  '/admin': '/admin/overview',
}

/**
 * 允许跳转的站内路由白名单，必须与 apps/web/src/router/index.ts 中真实注册的路由保持一致。
 * 不用 startsWith('/admin') 之类的宽松判断：不存在的路径会被 catch-all 重定向到 /chat，
 * 未知/外链/协议路由一律返回 ''（对应按钮禁用，不发起跳转）。
 */
const INTERNAL_ROUTE_PATHS = new Set([
  '/chat',
  '/knowledge',
  '/admin/overview',
  '/admin/users',
  '/admin/logs',
  '/admin/audit',
  '/admin/stats',
  '/admin/quality',
  '/admin/regression-failures',
  '/admin/experiments',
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
  // 解析 pathname 与查询串/hash；只对 pathname 做白名单校验，后缀原样保留（如 /admin/quality?tab=golden）
  const suffixIndex = value.search(/[?#]/)
  const rawPath = suffixIndex === -1 ? value : value.slice(0, suffixIndex)
  const suffix = suffixIndex === -1 ? '' : value.slice(suffixIndex)
  // 去掉末尾多余斜杠后匹配；逐段字面量匹配，不做前缀放行
  const pathname = rawPath.replace(/\/+$/, '') || '/'
  const mapped = ROUTE_ALIASES[pathname] ?? pathname
  if (!INTERNAL_ROUTE_PATHS.has(mapped)) return ''
  return `${mapped}${suffix}`
}

function normalizeOverview(raw: unknown, fallbackDays: number): OperationsOverview | null {
  if (!isRecord(raw)) return null
  const dataKeys = ['funnel', 'rates', 'feedback', 'knowledge', 'golden', 'models', 'daily', 'alerts', 'mock']
  if (!dataKeys.some(key => key in raw && raw[key] != null)) return null

  const ratesRaw = isRecord(raw.rates) ? raw.rates : {}
  const feedbackRaw = isRecord(raw.feedback) ? raw.feedback : {}
  const knowledgeRaw = isRecord(raw.knowledge) ? raw.knowledge : {}
  const goldenRaw = isRecord(raw.golden) ? raw.golden : {}

  const helpful = asNumber(feedbackRaw.helpful)
  const notHelpful = asNumber(feedbackRaw.not_helpful)
  const feedbackRate = asNullableNumber(feedbackRaw.helpful_rate)

  const funnel: OperationsFunnelItem[] = Array.isArray(raw.funnel)
    ? raw.funnel.filter(isRecord).map((item: Record<string, any>) => ({
        key: String(item.key ?? ''),
        label: typeof item.label === 'string' ? item.label : undefined,
        count: asNullableNumber(item.count),
      }))
    : []

  const models: OperationsModelRow[] = Array.isArray(raw.models)
    ? raw.models.filter(isRecord).map((item: Record<string, any>) => ({
        model: typeof item.model === 'string' && item.model ? item.model : '未知模型',
        sessions: asNumber(item.sessions),
        answers: asNumber(item.answers),
        helpful: asNumber(item.helpful),
        not_helpful: asNumber(item.not_helpful),
        helpful_rate: asNullableNumber(item.helpful_rate),
        tokens: asNumber(item.tokens),
        estimated_cost: asNullableNumber(item.estimated_cost),
        is_mock: item.is_mock === true,
      }))
    : []

  const daily: OperationsDailyRow[] = Array.isArray(raw.daily)
    ? raw.daily.filter(isRecord).map((item: Record<string, any>) => ({
        date: String(item.date ?? ''),
        sessions: asNumber(item.sessions),
        answers: asNumber(item.answers),
        helpful: asNumber(item.helpful),
        not_helpful: asNumber(item.not_helpful),
      }))
    : []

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

  const mock: OperationsMockInfo | null = isRecord(raw.mock)
    ? {
        active: raw.mock.active === true,
        provider: typeof raw.mock.provider === 'string' ? raw.mock.provider : null,
        model: typeof raw.mock.model === 'string' ? raw.mock.model : null,
        sessions: asNullableNumber(raw.mock.sessions) ?? undefined,
        cost: asNullableNumber(raw.mock.cost),
        token: asNullableNumber(raw.mock.token),
        alert: typeof raw.mock.alert === 'string' && raw.mock.alert.trim() ? raw.mock.alert.trim() : null,
      }
    : null

  return {
    generated_at: typeof raw.generated_at === 'string' ? raw.generated_at : null,
    window_days: asNumber(raw.window_days, fallbackDays),
    funnel,
    rates: {
      helpful_rate: asNullableNumber(ratesRaw.helpful_rate) ?? feedbackRate,
      resolution_rate: asNullableNumber(ratesRaw.resolution_rate),
      golden_pass_rate: asNullableNumber(ratesRaw.golden_pass_rate),
      feedback_coverage: asNullableNumber(ratesRaw.feedback_coverage),
    },
    feedback: {
      helpful,
      not_helpful: notHelpful,
      total: asNumber(feedbackRaw.total, helpful + notHelpful),
      helpful_rate: feedbackRate,
      pending_review: asNumber(feedbackRaw.pending_review),
      open: asNumber(feedbackRaw.open),
      closed: asNumber(feedbackRaw.closed),
      golden_converted: asNumber(feedbackRaw.golden_converted),
      withdrawn: asNumber(feedbackRaw.withdrawn),
    },
    knowledge: {
      total: asNumber(knowledgeRaw.total),
      active: asNumber(knowledgeRaw.active),
      cited_docs: asNumber(knowledgeRaw.cited_docs),
      uncited_docs: asNumber(knowledgeRaw.uncited_docs),
      zero_hit_questions: asNumber(knowledgeRaw.zero_hit_questions),
      zero_hit_rate: asNullableNumber(knowledgeRaw.zero_hit_rate),
      needs_recheck: asNumber(knowledgeRaw.needs_recheck),
      verified: asNumber(knowledgeRaw.verified),
      unverified: asNumber(knowledgeRaw.unverified),
      stale_unverified: asNumber(knowledgeRaw.stale_unverified),
    },
    golden: {
      total: asNumber(goldenRaw.total),
      approved: asNumber(goldenRaw.approved),
      draft: asNumber(goldenRaw.draft),
      in_review: asNumber(goldenRaw.in_review),
      needs_recheck: asNumber(goldenRaw.needs_recheck),
      pass_rate: asNullableNumber(goldenRaw.pass_rate),
      last_run_at: typeof goldenRaw.last_run_at === 'string' ? goldenRaw.last_run_at : null,
      last_run_status: typeof goldenRaw.last_run_status === 'string' ? goldenRaw.last_run_status : null,
    },
    models,
    daily,
    alerts,
    mock,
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

// ── 漏斗计算 ──
function fallbackRawSteps(ov: OperationsOverview): RawStep[] {
  const sumModels = (field: 'sessions' | 'answers'): number | null => {
    if (!ov.models.length) return null
    return ov.models.reduce((sum, m) => sum + (Number.isFinite(m[field]) ? m[field] : 0), 0)
  }
  const sumDaily = (field: 'sessions' | 'answers'): number | null => {
    if (!ov.daily.length) return null
    return ov.daily.reduce((sum, d) => sum + (Number.isFinite(d[field]) ? d[field] : 0), 0)
  }
  return [
    { key: 'sessions', count: sumModels('sessions') ?? sumDaily('sessions') },
    { key: 'answers', count: sumModels('answers') ?? sumDaily('answers') },
    { key: 'feedback', count: ov.feedback.total },
    { key: 'negative', count: ov.feedback.not_helpful },
    { key: 'pending', count: ov.feedback.pending_review },
    { key: 'golden', count: ov.golden.total },
    { key: 'regression', count: null },
  ]
}

const funnelSteps = computed<FunnelStepView[]>(() => {
  const ov = overview.value
  if (!ov) return []
  const list: RawStep[] = ov.funnel.length
    ? ov.funnel.map(item => ({ key: String(item.key ?? ''), label: item.label, count: asNullableNumber(item.count) }))
    : fallbackRawSteps(ov)

  const labelOf = (key: string, given?: string) => given || STEP_META[key]?.label || key || '未命名环节'
  const countOf = (key: string): number | null => {
    const hit = list.find(item => item.key === key)
    return hit ? hit.count : null
  }

  return list.map((item, index) => {
    const meta = STEP_META[item.key]
    let baseKey: string | undefined
    let baseLabel = ''
    if (meta?.base) {
      baseKey = meta.base
      const baseItem = list.find(entry => entry.key === meta.base)
      baseLabel = labelOf(meta.base, baseItem?.label)
    } else if (!meta && index > 0) {
      baseKey = list[index - 1].key
      baseLabel = labelOf(baseKey, list[index - 1].label)
    }

    let rateText = '—'
    let isStart = false
    if (!baseKey) {
      isStart = item.key === 'sessions' || index === 0
    } else if (item.count != null) {
      const baseCount = countOf(baseKey)
      if (baseCount != null && baseCount > 0) rateText = formatPercent(item.count / baseCount)
    }

    return {
      key: item.key || `step-${index}`,
      label: labelOf(item.key, item.label),
      count: item.count,
      baseLabel,
      rateText,
      route: safeAdminRoute(meta?.route),
      isStart,
    }
  })
})

function stepCount(key: string): number | null {
  const step = funnelSteps.value.find(item => item.key === key)
  return step ? step.count : null
}

function stepAria(step: FunnelStepView): string {
  const rate = step.isStart
    ? '流程起点'
    : `转化率 ${step.rateText}${step.baseLabel ? `（相对${step.baseLabel}）` : ''}`
  const action = step.route ? '，点击查看明细' : ''
  return `${step.label}：${formatNumber(step.count)}，${rate}${action}`
}

// ── 四个口径分区 ──
// 指标卡只保留关键 KPI、待处理与风险项；可从漏斗、模型表或指标定义直接得到的
// 明细（回答消息数、有帮助率副本、已通过/草稿/审核中、生效/核验计数等）不再单独占卡。
const qualityMetrics = computed<MetricItem[]>(() => {
  const ov = overview.value
  if (!ov) return []
  return [
    {
      label: '有帮助率',
      value: formatPercent(ov.rates.helpful_rate),
      def: '有帮助 ÷（有帮助 + 无帮助），仅有效回答反馈',
      tone: 'ok',
    },
    {
      label: '反馈覆盖率',
      value: formatPercent(ov.rates.feedback_coverage),
      def: '已评价回答 ÷ 回答消息',
    },
    {
      label: '解决率',
      value: formatPercent(ov.rates.resolution_rate),
      def: '已解决会话 ÷ 对话会话（以业务判定为准）',
      tone: 'accent',
    },
  ]
})

const feedbackMetrics = computed<MetricItem[]>(() => {
  const ov = overview.value
  if (!ov) return []
  const f = ov.feedback
  return [
    {
      label: '反馈总数',
      value: formatNumber(f.total),
      def: `有帮助 ${formatNumber(f.helpful)} · 无帮助 ${formatNumber(f.not_helpful)}（有效回答反馈）`,
    },
    {
      label: '待审核',
      value: formatNumber(f.pending_review),
      def: '待审核处理的无帮助反馈',
      tone: f.pending_review > 0 ? 'warn' : '',
    },
    {
      label: '未关闭',
      value: formatNumber(f.open),
      def: `当前开启（未关闭）的反馈；已关闭 ${formatNumber(f.closed)} 条`,
    },
    {
      label: '转黄金样本',
      value: formatNumber(f.golden_converted),
      def: `已采纳并转为黄金样本的反馈；用户已撤回 ${formatNumber(f.withdrawn)} 条`,
      tone: 'accent',
    },
  ]
})

const knowledgeMetrics = computed<MetricItem[]>(() => {
  const ov = overview.value
  if (!ov) return []
  const k = ov.knowledge
  return [
    {
      label: '知识文档',
      value: formatNumber(k.total),
      def: `文档总数；生效 ${formatNumber(k.active)} · 已核验 ${formatNumber(k.verified)} · 未核验 ${formatNumber(k.unverified)}`,
    },
    { label: '被引用文档', value: formatNumber(k.cited_docs), def: '窗口内被回答引用过的文档', tone: 'ok' },
    { label: '未被引用文档', value: formatNumber(k.uncited_docs), def: '窗口内未被回答引用的文档' },
    { label: '零命中提问', value: formatNumber(k.zero_hit_questions), def: '知识检索未命中的提问数' },
    {
      label: '零命中率',
      value: formatPercent(k.zero_hit_rate),
      def: '零命中提问 ÷ 全部提问（0-1 口径）',
      tone: k.zero_hit_rate != null && k.zero_hit_rate > 0 ? 'warn' : '',
    },
    {
      label: '需复核',
      value: formatNumber(k.needs_recheck),
      def: '需要人工复核的文档',
      tone: k.needs_recheck > 0 ? 'warn' : '',
    },
    {
      label: '过期未核验',
      value: formatNumber(k.stale_unverified),
      def: '已过期且未核验的文档',
      tone: k.stale_unverified > 0 ? 'danger' : '',
    },
  ]
})

const goldenMetrics = computed<MetricItem[]>(() => {
  const ov = overview.value
  if (!ov) return []
  const g = ov.golden
  const status = g.last_run_status
  const statusTone = status && ['passed', 'pass', 'success', 'ok'].includes(status)
    ? 'ok'
    : status && ['failed', 'fail', 'error'].includes(status)
      ? 'danger'
      : ''
  return [
    {
      label: '黄金样本',
      value: formatNumber(g.total),
      def: `样本总数；已通过 ${formatNumber(g.approved)} · 草稿 ${formatNumber(g.draft)} · 审核中 ${formatNumber(g.in_review)}`,
    },
    {
      label: '黄金集通过率',
      value: formatPercent(g.pass_rate),
      def: '审核通过的样本 ÷ 黄金样本总数',
      tone: 'ok',
    },
    {
      label: '最近回归通过率',
      value: formatPercent(ov.rates.golden_pass_rate),
      def: '最近一次回归的通过率，独立于用户评价',
      tone: 'accent',
    },
    {
      label: '需复核',
      value: formatNumber(g.needs_recheck),
      def: '需要重新复核的黄金样本',
      tone: g.needs_recheck > 0 ? 'warn' : '',
    },
    {
      label: '最近回归结果',
      value: lastRunStatusLabel(status),
      def: '最近一次回归执行状态',
      tone: statusTone,
      small: true,
    },
    {
      label: '最近回归时间',
      value: formatUtcDateTime(g.last_run_at),
      def: '最近一次回归执行时间',
      small: true,
    },
  ]
})

// ── Mock 演示提示 ──
const mockInfo = computed<OperationsMockInfo | null>(() => overview.value?.mock ?? null)
const mockActive = computed(() => {
  const m = mockInfo.value
  if (!m) return false
  return m.active === true || !!m.alert || (m.sessions != null && m.sessions > 0)
})
const mockAlertText = computed(() => mockInfo.value?.alert || '')
const mockDetail = computed(() => {
  const m = mockInfo.value
  if (!m) return ''
  const parts: string[] = []
  const source = [m.provider, m.model].filter(Boolean).join(' / ')
  if (source) parts.push(source)
  if (m.sessions != null) parts.push(`Mock 会话 ${formatNumber(m.sessions)}`)
  if (m.token != null) parts.push(`Mock Token ${formatNumber(m.token)}`)
  if (m.cost != null) parts.push(`Mock 估算费用 ${formatCostNumber(m.cost)}`)
  return parts.join(' · ')
})

// ── 模型表 / 异动提醒 / 每日趋势 ──
const modelRows = computed(() => overview.value?.models ?? [])
const alerts = computed(() => overview.value?.alerts ?? [])
const dailyRows = computed(() => overview.value?.daily ?? [])

function severityLabel(severity: string): string {
  if (severity === 'high') return '高'
  if (severity === 'medium') return '中'
  if (severity === 'low') return '低'
  return severity || '提醒'
}

function severityClass(severity: string): string {
  return ['high', 'medium', 'low'].includes(severity) ? severity : 'low'
}

const dailyMaxFeedback = computed(() => {
  let max = 0
  for (const row of dailyRows.value) {
    max = Math.max(max, row.helpful, row.not_helpful)
  }
  return Math.max(1, max)
})

function dailyBarWidth(value: number): string {
  const n = Number(value)
  if (!Number.isFinite(n) || n <= 0) return '0%'
  return `${Math.max(2, Math.round((n / dailyMaxFeedback.value) * 100))}%`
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

.page-desc {
  margin: 6px 0 12px;
  max-width: 920px;
  font-size: 13px;
  line-height: 1.6;
  color: var(--chat-source-muted);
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
.range-btn + .range-btn { border-left: 1px solid var(--chat-popup-border); }
.range-btn:hover:not(.active) { background: var(--chat-source-bg); }
.range-btn.active { background: var(--adm-accent); color: #fff; }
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
.refresh-btn:disabled { opacity: 0.6; cursor: default; }
.ops-window { font-size: 12px; color: var(--chat-source-muted); }

.range-btn:focus-visible,
.refresh-btn:focus-visible,
.funnel-step:focus-visible,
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
.panel-title { font-size: 14px; font-weight: 600; color: var(--chat-popup-text); margin: 0; }
.panel-hint { font-size: 12px; color: var(--chat-source-muted); line-height: 1.5; }
.panel-empty {
  font-size: 13px;
  color: var(--chat-copy-text);
  text-align: center;
  padding: 20px 0;
}
.panel-empty.small { padding: 12px 0; }
.panel-foot {
  margin: 10px 0 0;
  font-size: 12px;
  line-height: 1.5;
  color: var(--chat-source-muted);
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

/* ── Mock 演示提示 ── */
.mock-banner {
  display: flex;
  flex-direction: column;
  gap: 4px;
  padding: 12px 16px;
  margin-bottom: 14px;
  border-radius: 10px;
  border: 1px solid var(--adm-warn);
  background: rgba(245, 158, 11, 0.12);
  color: var(--chat-popup-text);
  font-size: 13px;
  line-height: 1.5;
}
.mock-banner.danger {
  border-color: var(--adm-danger);
  background: rgba(220, 38, 38, 0.1);
}
.mock-main { display: flex; align-items: center; flex-wrap: wrap; gap: 8px; font-weight: 600; color: var(--chat-layout-text); }
.mock-badge {
  display: inline-block;
  padding: 0 8px;
  border-radius: 4px;
  font-size: 12px;
  line-height: 20px;
  color: var(--adm-warn);
  border: 1px solid var(--adm-warn);
}
.mock-alert { font-weight: 600; color: var(--adm-danger); overflow-wrap: anywhere; }
.mock-detail { font-size: 12px; color: var(--chat-source-muted); overflow-wrap: anywhere; }

/* ── 漏斗 ── */
.funnel-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(150px, 1fr));
  gap: 10px;
}
.funnel-step {
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  gap: 4px;
  min-width: 0;
  padding: 14px;
  border-radius: 10px;
  border: 1px solid var(--adm-soft-border);
  background: var(--adm-soft);
  color: var(--chat-popup-text);
  font: inherit;
  text-align: left;
  cursor: pointer;
  transition: border-color 0.15s ease, transform 0.15s ease;
}
.funnel-step.clickable:hover { border-color: var(--adm-accent); transform: translateY(-1px); }
.funnel-step:disabled { cursor: default; opacity: 1; }
.funnel-top {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 6px;
  width: 100%;
}
.funnel-label { font-size: 13px; color: var(--chat-source-muted); line-height: 1.4; }
.funnel-arrow { font-size: 14px; color: var(--adm-accent); flex-shrink: 0; }
.funnel-count {
  font-size: 26px;
  font-weight: 700;
  line-height: 1.2;
  color: var(--chat-layout-text);
  overflow-wrap: anywhere;
}
.funnel-rate { font-size: 12px; line-height: 1.45; color: var(--adm-accent); overflow-wrap: anywhere; }
.funnel-base { color: var(--chat-source-muted); }
.funnel-rate.start { color: var(--chat-source-muted); }

/* ── 异动提醒 ── */
.alert-list { list-style: none; margin: 0; padding: 0; display: flex; flex-direction: column; gap: 8px; }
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
.alert-item:hover:not(:disabled) { border-color: var(--adm-accent); }
.alert-item:disabled { cursor: default; }
.alert-sev {
  flex-shrink: 0;
  padding: 1px 8px;
  border-radius: 999px;
  border: 1px solid transparent;
  font-size: 12px;
  font-weight: 600;
  line-height: 1.5;
}
.alert-sev.high { color: var(--adm-danger); border-color: var(--adm-danger); background: rgba(220, 38, 38, 0.1); }
.alert-sev.medium { color: var(--adm-warn); border-color: var(--adm-warn); background: rgba(217, 119, 6, 0.12); }
.alert-sev.low { color: var(--adm-accent); border-color: var(--adm-accent); background: rgba(37, 99, 235, 0.1); }
.alert-main { flex: 1; min-width: 0; display: flex; flex-direction: column; gap: 2px; }
.alert-title { font-size: 13px; font-weight: 600; color: var(--chat-layout-text); overflow-wrap: anywhere; }
.alert-hint { font-size: 12px; line-height: 1.45; color: var(--chat-source-muted); overflow-wrap: anywhere; }
.alert-count { flex-shrink: 0; font-size: 14px; font-weight: 700; color: var(--chat-layout-text); }
.alert-go { flex-shrink: 0; font-size: 12px; color: var(--adm-accent); white-space: nowrap; }

/* ── 四个口径分区 ── */
.sections-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 14px;
  margin-bottom: 14px;
}
.sections-grid .ops-panel { margin-bottom: 0; }
.metric-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(125px, 1fr));
  gap: 10px;
}
.metric-item {
  min-width: 0;
  padding: 10px 12px;
  border-radius: 8px;
  border: 1px solid var(--adm-soft-border);
  background: var(--adm-soft);
}
.metric-label { font-size: 12px; color: var(--chat-source-muted); line-height: 1.4; }
.metric-value {
  margin: 2px 0;
  font-size: 22px;
  font-weight: 700;
  line-height: 1.3;
  color: var(--chat-layout-text);
  overflow-wrap: anywhere;
}
.metric-value.small { font-size: 15px; line-height: 1.4; }
.metric-value.ok { color: var(--adm-ok); }
.metric-value.danger { color: var(--adm-danger); }
.metric-value.accent { color: var(--adm-accent); }
.metric-value.warn { color: var(--adm-warn); }
.metric-def { font-size: 12px; line-height: 1.45; color: var(--chat-source-muted); overflow-wrap: anywhere; }

/* ── 表格 ── */
.table-scroll { width: 100%; overflow-x: auto; -webkit-overflow-scrolling: touch; }
.ops-table {
  width: 100%;
  border-collapse: collapse;
  font-size: 13px;
  color: var(--chat-popup-text);
}
.ops-table th,
.ops-table td {
  padding: 9px 12px;
  border-bottom: 1px solid var(--chat-popup-border);
  text-align: right;
  white-space: nowrap;
}
.ops-table th {
  font-weight: 500;
  color: var(--chat-source-muted);
  background: var(--adm-soft);
}
.ops-table th:first-child,
.ops-table td:first-child { text-align: left; }
.ops-table tbody tr:last-child td { border-bottom: none; }
.ops-table tbody tr:hover td { background: var(--adm-soft); }
.ops-table .nowrap { white-space: nowrap; }
.model-name {
  min-width: 140px;
  max-width: 280px;
  font-weight: 600;
  white-space: normal !important;
  overflow-wrap: anywhere;
}
.mock-tag {
  display: inline-block;
  margin-right: 6px;
  padding: 0 6px;
  border-radius: 4px;
  border: 1px solid rgba(245, 158, 11, 0.5);
  background: rgba(245, 158, 11, 0.18);
  color: #b45309;
  font-size: 11px;
  font-weight: 600;
  line-height: 18px;
}
[data-theme='dark'] .mock-tag { color: #fbbf24; }

/* ── 每日趋势 ── */
.daily-scroll { max-height: 340px; overflow-y: auto; }
.daily-table th { position: sticky; top: 0; z-index: 1; }
.bar-col { width: 150px; min-width: 130px; }
.bar-cell { width: 150px; min-width: 130px; }
.mini-bars { display: flex; flex-direction: column; gap: 3px; }
.mini-bar { height: 5px; border-radius: 2px; }
.mini-bar.helpful { background: var(--chart-helpful); }
.mini-bar.not-helpful { background: var(--chart-not-helpful); }

@media (max-width: 960px) {
  .sections-grid { grid-template-columns: 1fr; }
}
@media (max-width: 640px) {
  .ops-panel { padding: 14px; }
  .funnel-grid { grid-template-columns: repeat(auto-fit, minmax(130px, 1fr)); }
  .page-desc { font-size: 12px; }
}
</style>
