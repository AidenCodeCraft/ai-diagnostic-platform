<template>
  <div class="admin-page stats-page">
    <div class="page-head">
      <h2 class="page-title">质量统计</h2>
    </div>

    <!-- 时间范围与刷新：位于标题下方，样式与「运行监控」工具栏一致 -->
    <div class="monitor-toolbar">
      <el-select v-model="days" placeholder="选择时间范围" style="width: 200px" @change="onDaysChange">
        <el-option :value="1" label="当天" />
        <el-option :value="3" label="近 3 天" />
        <el-option :value="7" label="近 7 天" />
        <el-option :value="30" label="近 30 天" />
        <el-option :value="0" label="全部" />
      </el-select>
      <el-button type="primary" :loading="loading" @click="fetchStats">刷新</el-button>
      <span v-if="granularityHint" class="toolbar-hint">{{ granularityHint }}</span>
      <span v-if="updatedAt" class="toolbar-updated">更新于 {{ updatedAt }}</span>
    </div>

    <!-- 汇总 -->
    <div class="stat-cards">
      <div class="stat-card">
        <div class="stat-label">有帮助</div>
        <div class="stat-value">{{ stats?.summary.helpful ?? 0 }}</div>
        <div class="stat-sub">用户点击「有帮助」</div>
      </div>
      <div class="stat-card">
        <div class="stat-label">无帮助</div>
        <div class="stat-value">{{ stats?.summary.not_helpful ?? 0 }}</div>
        <div class="stat-sub">用户提交的反馈</div>
      </div>
      <div class="stat-card">
        <div class="stat-label">有帮助率</div>
        <div class="stat-value">{{ helpfulRateText }}</div>
        <div class="stat-sub">有帮助 /（有帮助 + 无帮助）</div>
      </div>
      <div class="stat-card">
        <div class="stat-label">待审核</div>
        <div class="stat-value">{{ stats?.summary.pending_review ?? 0 }}</div>
        <div class="stat-sub">已通过 {{ stats?.summary.approved ?? 0 }} · 已驳回 {{ stats?.summary.rejected ?? 0 }}</div>
      </div>
    </div>

    <!-- 提问类型分布 -->
    <div class="chart-card">
      <div class="chart-head">
        <span class="chart-title">无帮助反馈类型分布</span>
        <span class="chart-hint" v-if="stats?.top_type">
          最集中的是「{{ stats.top_type.label }}」，共 {{ stats.top_type.count }} 条
        </span>
      </div>
      <div v-if="typeBars.length === 0" class="empty-hint">当前区间暂无反馈数据</div>
      <div v-else class="type-bars">
        <div v-for="item in typeBars" :key="item.code" class="type-bar-row">
          <span class="type-bar-label" :class="{ top: item.isTop }">{{ item.label }}</span>
          <div class="type-bar-track">
            <div class="type-bar-fill" :class="{ top: item.isTop }" :style="{ width: item.width + '%' }"></div>
          </div>
          <span class="type-bar-count">{{ item.count }}</span>
        </div>
      </div>
    </div>

    <!-- 趋势图 -->
    <div class="chart-card">
      <div class="chart-head">
        <span class="chart-title">有帮助 / 无帮助趋势</span>
        <div class="legend">
          <span class="legend-item">
            <i class="legend-line helpful"></i>有帮助
            <b class="legend-total">{{ totalHelpful }}</b>
          </span>
          <span class="legend-item">
            <i class="legend-line not-helpful"></i>无帮助
            <b class="legend-total">{{ totalNotHelpful }}</b>
          </span>
        </div>
      </div>
      <div v-if="trendRows.length === 0" class="empty-hint">当前区间暂无数据</div>
      <div v-else ref="chartWrap" class="trend-wrap">
        <!-- preserveAspectRatio=none：viewBox 宽高比与容器不一致时不被居中留白，
             折线完整平铺到显示区域，鼠标位置与数据点严格对应 -->
        <svg ref="chartSvg" :viewBox="`0 0 ${svgWidth} ${svgHeight}`" :width="svgWidth" :height="svgHeight"
          preserveAspectRatio="none" class="trend-svg" @mousemove="onChartMove" @mouseleave="onChartLeave">
          <defs>
            <linearGradient id="fillHelpful" x1="0" y1="0" x2="0" y2="1">
              <stop offset="0%" class="grad-helpful-top" />
              <stop offset="100%" class="grad-helpful-bottom" />
            </linearGradient>
            <linearGradient id="fillNotHelpful" x1="0" y1="0" x2="0" y2="1">
              <stop offset="0%" class="grad-not-helpful-top" />
              <stop offset="100%" class="grad-not-helpful-bottom" />
            </linearGradient>
          </defs>

          <!-- 横向网格线：只保留极简实线，去掉虚线噪点 -->
          <line v-for="(g, i) in gridLines" :key="'g' + i" :x1="0" :x2="svgWidth"
            :y1="g.y" :y2="g.y" class="grid-line" :class="{ baseline: i === gridLines.length - 1 }" />
          <text v-for="(g, i) in gridLines" :key="'t' + i" :x="4" :y="g.y - 4"
            class="axis-text" text-anchor="start">{{ g.value }}</text>

          <!-- 面积 + 折线 -->
          <path :d="helpfulArea" class="area helpful" />
          <path :d="notHelpfulArea" class="area not-helpful" />
          <path :d="helpfulLine" class="line helpful" />
          <path :d="notHelpfulLine" class="line not-helpful" />

          <!-- 悬浮辅助线 -->
          <line v-if="hover" :x1="hover.x" :x2="hover.x" :y1="padTop" :y2="svgHeight - padBottom"
            class="hover-line" />

          <!-- 数据点：仅在高亮时显示，避免密集散点 -->
          <template v-if="hover">
            <circle :cx="hover.x" :cy="hover.helpfulY" r="4.5" class="dot-helpful" />
            <circle :cx="hover.x" :cy="hover.notHelpfulY" r="4.5" class="dot-not-helpful" />
          </template>
          <template v-else>
            <circle v-if="trendRows.length === 1" :cx="xOf(0)" :cy="yOf(trendRows[0].helpful)"
              r="3" class="dot-helpful" />
            <circle v-if="trendRows.length === 1" :cx="xOf(0)" :cy="yOf(trendRows[0].not_helpful)"
              r="3" class="dot-not-helpful" />
          </template>

          <!-- x 轴刻度标签（稀疏显示，首尾贴边对齐避免被裁切） -->
          <text v-for="(label, i) in xLabels" :key="'x' + i" :x="label.x" :y="svgHeight - 8"
            class="axis-text" :text-anchor="label.anchor">{{ label.text }}</text>
        </svg>

        <!-- 悬浮提示 -->
        <div v-if="hover" class="chart-tooltip" :style="tooltipStyle">
          <div class="tooltip-date">{{ hover.date }}</div>
          <div class="tooltip-row">
            <i class="legend-dot helpful"></i>有帮助
            <b>{{ hover.helpful }}</b>
          </div>
          <div class="tooltip-row">
            <i class="legend-dot not-helpful"></i>无帮助
            <b>{{ hover.notHelpful }}</b>
          </div>
        </div>
      </div>
    </div>

    <!-- 最近反馈 -->
    <div class="chart-card">
      <div class="chart-head">
        <span class="chart-title">最近反馈</span>
      </div>
      <div class="table-wrap">
        <el-table :data="stats?.recent ?? []" stripe>
          <el-table-column label="类型" width="120">
            <template #default="{ row }">
              <el-tag :type="row.kind === 'helpful' ? 'success' : 'warning'" size="small">
                {{ row.kind === 'helpful' ? '有帮助' : (row.type_label || '无帮助') }}
              </el-tag>
            </template>
          </el-table-column>
          <el-table-column prop="question" label="提问" min-width="220" show-overflow-tooltip>
            <template #default="{ row }">{{ row.question || '—' }}</template>
          </el-table-column>
          <el-table-column prop="content" label="说明" min-width="180" show-overflow-tooltip>
            <template #default="{ row }">{{ row.content || '—' }}</template>
          </el-table-column>
          <el-table-column label="时间" width="150">
            <template #default="{ row }">{{ formatTime(row.created_at) }}</template>
          </el-table-column>
        </el-table>
        <div v-if="!loading && (stats?.recent?.length ?? 0) === 0" class="empty-hint">暂无反馈记录</div>
      </div>
      <!-- 分页：与「日志与任务」同款，保留当前时间范围筛选 -->
      <div class="conv-pager">
        <el-pagination background layout="slot, prev, pager, sizes, next" :total="stats?.recent_total ?? 0"
          :page-size="recentPageSize" :page-sizes="PAGE_SIZES" :current-page="recentPage" :pager-count="7"
          @size-change="onRecentSizeChange" @current-change="onRecentPageChange">
          <span class="pager-total">共 {{ stats?.recent_total ?? 0 }} 条</span>
        </el-pagination>
      </div>
    </div>
  </div>
</template>

<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { getFeedbackStats, type FeedbackStats, type FeedbackTrendPoint as ApiTrendPoint } from '@/api/feedback'

const days = ref(30)
const PAGE_SIZES = [10, 50, 100]
const recentPage = ref(1)
const recentPageSize = ref(10)
const loading = ref(false)
const stats = ref<FeedbackStats | null>(null)
const updatedAt = ref('')

const timeFormatter = new Intl.DateTimeFormat('zh-CN', {
  year: 'numeric', month: '2-digit', day: '2-digit',
  hour: '2-digit', minute: '2-digit', hour12: false,
})

const clockFormatter = new Intl.DateTimeFormat('zh-CN', {
  hour: '2-digit', minute: '2-digit', second: '2-digit', hour12: false,
})

function formatTime(ts: string | null) {
  if (!ts) return '—'
  try { return timeFormatter.format(new Date(ts)) } catch { return ts }
}

const helpfulRateText = computed(() => {
  const rate = stats.value?.summary.helpful_rate ?? 0
  return `${(rate * 100).toFixed(1)}%`
})

async function fetchStats() {
  loading.value = true
  try {
    stats.value = await getFeedbackStats(days.value, recentPage.value, recentPageSize.value)
    updatedAt.value = clockFormatter.format(new Date())
  } catch (e: any) {
    stats.value = null
    console.error('[Stats] fetchStats failed:', e?.response?.data?.detail || e?.message || e)
  } finally {
    loading.value = false
  }
}

/** 切换时间范围：最近反馈列表回到第一页，保留 days 语义 */
function onDaysChange() {
  recentPage.value = 1
  fetchStats()
}

/** 最近反馈翻页 / 切换每页条数：保留当前时间范围，只重新请求对应页 */
let recentPagingGuard = false

function onRecentPageChange(next: number) {
  if (recentPagingGuard) {
    recentPagingGuard = false
    return
  }
  const target = Math.max(1, Math.floor(next || 1))
  if (target === recentPage.value) return
  recentPage.value = target
  fetchStats()
}

function onRecentSizeChange(next: number) {
  const size = PAGE_SIZES.includes(next) ? next : 10
  if (size === recentPageSize.value) return
  recentPagingGuard = true
  recentPageSize.value = size
  recentPage.value = 1
  fetchStats()
}

/** 类型条形图：按数量降序，最多展示前 8 项 */
const typeBars = computed(() => {
  const list = stats.value?.type_breakdown ?? []
  const max = Math.max(1, ...list.map(item => item.count))
  const topCode = stats.value?.top_type?.code
  return list
    .filter(item => item.count > 0)
    .slice(0, 8)
    .map(item => ({
      ...item,
      width: Math.max(2, Math.round((item.count / max) * 100)),
      isTop: item.code === topCode,
    }))
})

const trendRows = computed(() => stats.value?.trend ?? [])

/** 粒度提示：让「当天按小时 / 多天按天 / 全部按月」一眼可见 */
const granularityHint = computed(() => {
  const g = stats.value?.granularity
  if (g === 'hour') return '粒度：按小时（00:00 ~ 23:00）'
  if (g === 'month') return '粒度：按月（最近 12 个月）'
  if (g === 'day') return `粒度：按天（${stats.value?.range_days ?? days.value} 天）`
  return ''
})

const totalHelpful = computed(() => trendRows.value.reduce((sum, r) => sum + r.helpful, 0))
const totalNotHelpful = computed(() => trendRows.value.reduce((sum, r) => sum + r.not_helpful, 0))

// ── 折线图几何计算（纯 SVG，不引图表依赖） ──
const svgHeight = 240
// 左右不再留白：折线平铺整个显示区域，避免「图表左右空出来」且让悬停位置与
// 数据点严格对齐（配合 svg 的 preserveAspectRatio="none"）。
const padLeft = 8
const padRight = 8
const padTop = 16
const padBottom = 30

/** 画布宽度跟随容器，保证 1:1 像素坐标（文字不会被拉伸） */
const chartWrap = ref<HTMLElement | null>(null)
const chartSvg = ref<SVGSVGElement | null>(null)
const svgWidth = ref(720)
let observer: ResizeObserver | null = null

function measure() {
  const el = chartWrap.value
  if (!el) return
  const width = Math.max(320, Math.round(el.clientWidth))
  if (Math.abs(width - svgWidth.value) > 1) svgWidth.value = width
}

const maxValue = computed(() => {
  const values = trendRows.value.flatMap(r => [r.helpful, r.not_helpful])
  return Math.max(1, ...values)
})

const gridLines = computed(() => {
  const steps = 4
  const max = maxValue.value
  const usable = svgHeight - padTop - padBottom
  return Array.from({ length: steps + 1 }, (_, i) => {
    const value = Math.round((max / steps) * (steps - i))
    return { value, y: padTop + (usable / steps) * i }
  })
})

function xOf(index: number): number {
  const count = trendRows.value.length
  const usable = svgWidth.value - padLeft - padRight
  if (count <= 1) return padLeft + usable / 2
  return padLeft + (usable / (count - 1)) * index
}

function yOf(value: number): number {
  const usable = svgHeight - padTop - padBottom
  return padTop + usable * (1 - value / maxValue.value)
}

function buildLine(key: 'helpful' | 'not_helpful') {
  const rows = trendRows.value
  if (rows.length === 0) return ''
  if (rows.length === 1) {
    const y = yOf(rows[0][key])
    return `M ${padLeft} ${y} L ${svgWidth.value - padRight} ${y}`
  }
  return rows
    .map((row, i) => `${i === 0 ? 'M' : 'L'} ${xOf(i)} ${yOf(row[key])}`)
    .join(' ')
}

function buildArea(key: 'helpful' | 'not_helpful') {
  const rows = trendRows.value
  if (rows.length === 0) return ''
  const baseline = svgHeight - padBottom
  const first = xOf(0)
  const last = xOf(rows.length - 1)
  const body = rows
    .map((row, i) => `${i === 0 ? 'M' : 'L'} ${xOf(i)} ${yOf(row[key])}`)
    .join(' ')
  return `${body} L ${rows.length === 1 ? svgWidth.value - padRight : last} ${baseline} L ${first} ${baseline} Z`
}

const helpfulLine = computed(() => buildLine('helpful'))
const notHelpfulLine = computed(() => buildLine('not_helpful'))
const helpfulArea = computed(() => buildArea('helpful'))
const notHelpfulArea = computed(() => buildArea('not_helpful'))

/** x 轴标签：最多 8 个，首/尾对齐到图表边缘避免被裁切 */
const xLabels = computed(() => {
  const rows = trendRows.value
  if (rows.length === 0) return []
  const step = Math.max(1, Math.ceil(rows.length / 8))
  return rows
    .map((row, i) => ({ i, row }))
    .filter(({ i }) => i % step === 0 || i === rows.length - 1)
    .map(({ i, row }) => {
      const anchor = i === 0 ? 'start' : (i === rows.length - 1 ? 'end' : 'middle')
      return { x: xOf(i), text: axisLabel(row), anchor }
    })
})

/** 轴标签：小时用 HH:00，按月用 YYYY-MM，按天用 MM-DD（优先取后端给的 label） */
function axisLabel(row: ApiTrendPoint): string {
  if (row.label) return row.label
  const value = String(row.date || '')
  if (/^\d{4}-\d{2}-\d{2} \d{2}:00$/.test(value)) return value.slice(11)
  if (/^\d{4}-\d{2}$/.test(value)) return value
  return value.slice(5)
}

// ── 悬浮交互 ──
const hoverIndex = ref<number | null>(null)

const hover = computed(() => {
  const idx = hoverIndex.value
  const rows = trendRows.value
  if (idx === null || idx < 0 || idx >= rows.length) return null
  const row = rows[idx]
  return {
    index: idx,
    // 提示框用完整桶 key（按小时 `YYYY-MM-DD HH:00`、按天 `YYYY-MM-DD`、按月 `YYYY-MM`），
    // 横轴才用短标签，两者不会互相误导。
    date: row.date,
    helpful: row.helpful,
    notHelpful: row.not_helpful,
    x: xOf(idx),
    helpfulY: yOf(row.helpful),
    notHelpfulY: yOf(row.not_helpful),
  }
})

const tooltipStyle = computed(() => {
  const h = hover.value
  if (!h) return {}
  const total = Math.max(1, svgWidth.value)
  // 用百分比定位：svg 会被 CSS 缩放（width:100%），而 h.x 是 viewBox 用户坐标，
  // 直接写 px 会让提示框横向偏移，从而看起来「悬停位置与日期对不上」。
  const leftPct = Math.min(Math.max(h.x / total, 0), 1) * 100
  const topY = Math.min(h.helpfulY, h.notHelpfulY)
  return {
    left: `${leftPct}%`,
    top: `${Math.max(8, topY - 12)}px`,
  }
})

/** 取最近数据点：直接比较各点 x 距离，避免「比例 → 取整」在缩放下的漂移 */
function nearestIndex(clientX: number): number {
  const rows = trendRows.value
  if (rows.length === 0) return -1
  if (rows.length === 1) return 0
  const svg = chartSvg.value
  let rect = svg ? svg.getBoundingClientRect() : null
  // 兜底：svg 尚未布局（或测试环境无尺寸）时退回外层容器，避免恒为第 0 个点
  if (!rect || rect.width === 0) {
    rect = chartWrap.value ? chartWrap.value.getBoundingClientRect() : null
  }
  if (!rect || rect.width === 0) return 0
  // 先把鼠标像素换算到 svg 用户坐标
  const x = ((clientX - rect.left) / rect.width) * svgWidth.value
  let best = 0
  let bestDist = Number.POSITIVE_INFINITY
  for (let i = 0; i < rows.length; i += 1) {
    const dist = Math.abs(xOf(i) - x)
    if (dist < bestDist) {
      bestDist = dist
      best = i
    }
  }
  return best
}

function onChartMove(event: MouseEvent) {
  const rows = trendRows.value
  if (rows.length === 0) return
  const idx = nearestIndex(event.clientX)
  if (idx >= 0) hoverIndex.value = idx
}

function onChartLeave() {
  hoverIndex.value = null
}

onMounted(() => {
  measure()
  if (typeof ResizeObserver !== 'undefined' && chartWrap.value) {
    observer = new ResizeObserver(measure)
    observer.observe(chartWrap.value)
  }
  fetchStats()
})

onBeforeUnmount(() => {
  observer?.disconnect()
  observer = null
})
</script>

<style scoped>
.page-head { display: flex; align-items: center; justify-content: space-between; }

/* 与「运行监控」的 monitor-toolbar 完全一致：标题下方、12px 间距、primary 按钮 */
.monitor-toolbar { display: flex; align-items: center; gap: 12px; margin-bottom: 16px; }
.toolbar-hint { font-size: 12px; color: var(--chat-source-muted); }
.toolbar-updated { font-size: 12px; color: var(--chat-source-muted); }

.stat-cards { display: grid; grid-template-columns: repeat(auto-fit, minmax(180px, 1fr)); gap: 14px; margin-bottom: 18px; }
.stat-card {
  background: var(--chat-popup-bg); border: 1px solid var(--chat-popup-border);
  border-radius: 10px; padding: 16px 18px;
}
.stat-label { font-size: 12px; color: var(--chat-source-muted); margin-bottom: 8px; }
.stat-value { font-size: 26px; font-weight: 600; color: var(--chat-layout-text); line-height: 1.2; }
.stat-sub { font-size: 12px; color: var(--chat-source-muted); margin-top: 6px; }

.chart-card {
  background: var(--chat-popup-bg); border: 1px solid var(--chat-popup-border);
  border-radius: 10px; padding: 16px 18px; margin-bottom: 18px;
}
.chart-head { display: flex; align-items: center; justify-content: space-between; margin-bottom: 14px; }
.chart-title { font-size: 14px; font-weight: 600; color: var(--chat-layout-text); }
.chart-hint { font-size: 12px; color: var(--chat-source-muted); }

.type-bars { display: flex; flex-direction: column; gap: 10px; }
.type-bar-row { display: flex; align-items: center; gap: 12px; }
.type-bar-label { width: 110px; font-size: 13px; color: var(--chat-popup-text); flex-shrink: 0; }
.type-bar-label.top { color: var(--chart-not-helpful); font-weight: 600; }
.type-bar-track { flex: 1; height: 10px; background: var(--chat-source-bg); border-radius: 999px; overflow: hidden; }
.type-bar-fill { height: 100%; background: var(--chart-not-helpful-soft); border-radius: 999px; transition: width 0.3s; }
.type-bar-fill.top { background: var(--chart-not-helpful); }
.type-bar-count { width: 40px; text-align: right; font-size: 13px; color: var(--chat-popup-text); }

.legend { display: flex; align-items: center; gap: 16px; font-size: 12px; color: var(--chat-source-muted); }
.legend-item { display: inline-flex; align-items: center; gap: 6px; }
.legend-total { font-size: 12px; font-weight: 600; color: var(--chat-popup-text); }
.legend-line { width: 14px; height: 3px; border-radius: 2px; display: inline-block; }
.legend-line.helpful { background: var(--chart-helpful); }
.legend-line.not-helpful { background: var(--chart-not-helpful); }
.legend-dot { width: 7px; height: 7px; border-radius: 50%; display: inline-block; }
.legend-dot.helpful { background: var(--chart-helpful); }
.legend-dot.not-helpful { background: var(--chart-not-helpful); }

.trend-wrap { position: relative; width: 100%; }
.trend-svg { display: block; width: 100%; height: 240px; overflow: visible; }

.grid-line { stroke: var(--chart-grid); stroke-width: 1; }
.grid-line.baseline { stroke: var(--chat-popup-border); }
.axis-text { font-size: 11px; fill: var(--chart-axis-text); }
.hover-line { stroke: var(--chart-axis-text); stroke-width: 1; stroke-dasharray: 4 3; opacity: 0.6; }

.line { fill: none; stroke-width: 2.25; stroke-linecap: round; stroke-linejoin: round; }
.line.helpful { stroke: var(--chart-helpful); }
.line.not-helpful { stroke: var(--chart-not-helpful); }
.area { stroke: none; }
.area.helpful { fill: url(#fillHelpful); }
.area.not-helpful { fill: url(#fillNotHelpful); }
.grad-helpful-top { stop-color: var(--chart-helpful); stop-opacity: 0.22; }
.grad-helpful-bottom { stop-color: var(--chart-helpful); stop-opacity: 0; }
.grad-not-helpful-top { stop-color: var(--chart-not-helpful); stop-opacity: 0.22; }
.grad-not-helpful-bottom { stop-color: var(--chart-not-helpful); stop-opacity: 0; }

.dot-helpful { fill: var(--chart-helpful); stroke: var(--chat-popup-bg); stroke-width: 2; }
.dot-not-helpful { fill: var(--chart-not-helpful); stroke: var(--chat-popup-bg); stroke-width: 2; }

.chart-tooltip {
  position: absolute;
  transform: translate(-50%, -100%);
  min-width: 132px;
  padding: 8px 10px;
  border-radius: 8px;
  background: var(--chart-tooltip-bg);
  border: 1px solid var(--chat-popup-border);
  box-shadow: 0 6px 18px rgba(0, 0, 0, 0.12);
  font-size: 12px;
  color: var(--chat-popup-text);
  pointer-events: none;
  z-index: 2;
}
.tooltip-date { font-size: 11px; color: var(--chat-source-muted); margin-bottom: 4px; }
.tooltip-row { display: flex; align-items: center; gap: 6px; line-height: 1.8; }
.tooltip-row b { margin-left: auto; font-weight: 600; color: var(--chat-layout-text); }

.table-wrap { background: var(--chat-popup-bg); border-radius: 8px; overflow: hidden; }

/* 分页：与「日志与任务」同一套右下角布局 */
.conv-pager { display: flex; justify-content: flex-end; margin-top: 12px; }
.conv-pager .pager-total { margin-right: 12px; font-size: 13px; color: var(--chat-source-muted); line-height: 32px; }
.empty-hint { text-align: center; padding: 32px 0; color: var(--chat-copy-text); font-size: 13px; }
</style>
