<template>
  <div class="admin-page stats-page satisfaction-page" :class="{ embedded }">
    <div v-if="!embedded" class="page-head">
      <h2 class="page-title">用户满意度</h2>
    </div>
    <p class="satisfaction-scope">
      基于用户主动提交的有帮助 / 无帮助反馈，反映主观使用体验，不等同于标准答案正确率。
    </p>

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
    </div>

    <!-- 汇总 -->
    <div class="stat-cards">
      <div class="stat-card">
        <div class="stat-label">有帮助</div>
        <div class="stat-value">{{ stats?.summary.helpful ?? 0 }}</div>
        <div class="stat-sub">用户点击「有帮助」的回答反馈</div>
      </div>
      <div class="stat-card">
        <div class="stat-label">无帮助</div>
        <div class="stat-value">{{ stats?.summary.not_helpful ?? 0 }}</div>
        <div class="stat-sub">用户提交的「无帮助」反馈</div>
      </div>
      <div class="stat-card">
        <div class="stat-label">好评率（有帮助占比）</div>
        <div class="stat-value">{{ helpfulRateText }}</div>
        <div class="stat-sub">有帮助 ÷（有帮助 + 无帮助），仅有效回答反馈</div>
      </div>
      <div class="stat-card">
        <div class="stat-label">待审核</div>
        <div class="stat-value">{{ stats?.summary.pending_review ?? 0 }}</div>
        <div class="stat-sub">已通过 {{ stats?.summary.approved ?? 0 }} · 已驳回 {{ stats?.summary.rejected ?? 0 }}</div>
      </div>
    </div>

    <!-- 按回答模型：仅使用 getFeedbackStats 返回的 model_breakdown（旧接口无此字段时显示空态，不额外发请求） -->
    <div class="chart-card model-card" data-section="model-breakdown">
      <div class="chart-head">
        <span class="chart-title-group">
          <span class="chart-title">按回答模型</span>
          <span class="chart-sub">回答反馈口径</span>
        </span>
        <span class="chart-hint">有帮助 / 无帮助均来自用户主动评价，不代表回答成功率</span>
      </div>
      <div v-if="modelRows.length === 0" class="model-empty">暂无模型评价数据</div>
      <div v-else class="model-scroll">
        <table class="model-table">
          <thead>
            <tr>
              <th>模型</th>
              <th>有帮助</th>
              <th>无帮助</th>
              <th>好评率</th>
              <th>待处理</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="(row, idx) in modelRows" :key="(row.model || 'model') + '-' + idx">
              <td class="model-cell">
                <span>{{ row.model || '未知模型' }}</span>
              </td>
              <td>{{ formatNumber(row.helpful) }}</td>
              <td>{{ formatNumber(row.not_helpful) }}</td>
              <td>{{ modelRateText(row) }}</td>
              <td>{{ formatNumber(row.pending_review) }}</td>
            </tr>
          </tbody>
        </table>
      </div>
      <p v-if="modelRows.length" class="model-foot">
        好评率 = 有帮助 ÷（有帮助 + 无帮助），无有效评价时显示 —。
      </p>
    </div>

    <!-- 无帮助类型分布（负反馈聚类） -->
    <div class="chart-card">
      <div class="chart-head">
        <span class="chart-title-group">
          <span class="chart-title">无帮助类型分布</span>
          <span class="chart-sub">负反馈聚类</span>
        </span>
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

    <!-- 趋势图：与「运行监控」的柱列图同款布局与配色 -->
    <div class="chart-card">
      <div class="chart-head">
        <span class="chart-title">回答反馈趋势（有帮助 / 无帮助）</span>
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
        <!-- 内层可横向滚动：每个区间都带日期后总宽可能超出卡片 -->
        <div class="trend-scroll">
          <div class="trend" role="img" :aria-label="chartAriaLabel">
            <div v-for="(row, i) in trendRows" :key="row.date" class="trend-col" :style="{ minWidth: labelMinWidth }"
              :class="{ active: hoverIndex === i }" @mouseenter="onColumnEnter(row, i, $event)"
              @mouseleave="onColumnLeave" @focus="onColumnFocus(row, i, $event)" @blur="onColumnLeave" tabindex="0"
              :aria-label="`${row.date}：有帮助 ${row.helpful}，无帮助 ${row.not_helpful}`">
              <!-- 每个区间两根柱：蓝=有帮助，橙=无帮助，同一刻度内并排 -->
              <div class="bar-pair">
                <div class="trend-bar helpful" :style="{ height: barHeight(row.helpful) }"></div>
                <div class="trend-bar not-helpful" :style="{ height: barHeight(row.not_helpful) }"></div>
              </div>
              <!-- 每个区间都标出对应日期，不再抽稀，读数与柱位严格一一对应 -->
              <span class="trend-label">{{ axisLabel(row) }}</span>
            </div>
          </div>
        </div>

        <!-- 悬浮提示：位置由该列真实 DOM 矩形决定，与显示的区间严格对应 -->
        <div v-if="hover" class="chart-tooltip" :style="tooltipStyle">
          <div class="tooltip-date">{{ hover.row.date }}</div>
          <div class="tooltip-row">
            <i class="legend-dot helpful"></i>有帮助
            <b>{{ hover.row.helpful }}</b>
          </div>
          <div class="tooltip-row">
            <i class="legend-dot not-helpful"></i>无帮助
            <b>{{ hover.row.not_helpful }}</b>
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
        <el-pagination background layout="slot, prev, pager, next, sizes" :total="stats?.recent_total ?? 0"
          :page-size="recentPageSize" :page-sizes="PAGE_SIZES" :current-page="recentPage" :pager-count="7"
          @size-change="onRecentSizeChange" @current-change="onRecentPageChange">
          <span class="pager-total">共 {{ stats?.recent_total ?? 0 }} 条</span>
        </el-pagination>
      </div>
    </div>

    <!-- 快照时间：与「运行监控」页脚完全一致 -->
    <p class="foot">快照时间：{{ formatUtcDateTime(stats?.until) }}</p>
  </div>
</template>

<script setup lang="ts">
import { computed, ref } from 'vue'
import { getFeedbackStats, type FeedbackStats, type FeedbackTrendPoint as ApiTrendPoint } from '@/api/feedback'
import { formatNumber, formatUtcDateTime } from '@/utils/format'
import { isHiddenMockModel } from '@/utils/publicModel'

withDefaults(defineProps<{ embedded?: boolean }>(), { embedded: false })

/** 可选扩展：后端新增的按回答模型评价拆分（旧响应没有该字段） */
interface ModelBreakdownRow {
  model?: string
  helpful?: number
  not_helpful?: number
  total?: number
  helpful_rate?: number | null
  pending_review?: number
}

type StatsWithModels = FeedbackStats & { model_breakdown?: ModelBreakdownRow[] }

const days = ref(30)
const PAGE_SIZES = [10, 50, 100]
const recentPage = ref(1)
const recentPageSize = ref(10)
const loading = ref(false)
const stats = ref<StatsWithModels | null>(null)

/** 时间列与后台其它页面统一为 YYYY-MM-DD HH:mm:ss（不带时区后缀） */
function formatTime(ts: string | null) {
  if (!ts) return '—'
  return formatUtcDateTime(ts)
}

const helpfulRateText = computed(() => {
  const rate = stats.value?.summary.helpful_rate ?? 0
  return `${(rate * 100).toFixed(1)}%`
})

/** 按回答模型：旧接口 / mock 没有 model_breakdown 时按空数组处理，不影响原有渲染 */
const modelRows = computed<ModelBreakdownRow[]>(() =>
  (stats.value?.model_breakdown ?? []).filter(row => !isHiddenMockModel(row)),
)

/** 好评率：total 为 0 显示 —；只有后端给了有效 rate 才用，否则按有帮助/无帮助兜底计算 */
function modelRateText(row: ModelBreakdownRow): string {
  const helpful = typeof row.helpful === 'number' && Number.isFinite(row.helpful) ? row.helpful : 0
  const notHelpful = typeof row.not_helpful === 'number' && Number.isFinite(row.not_helpful) ? row.not_helpful : 0
  const total = typeof row.total === 'number' && Number.isFinite(row.total) ? row.total : helpful + notHelpful
  if (total <= 0) return '—'
  if (typeof row.helpful_rate === 'number' && Number.isFinite(row.helpful_rate)) {
    return `${(row.helpful_rate * 100).toFixed(1)}%`
  }
  return `${(helpful / total * 100).toFixed(1)}%`
}

async function fetchStats() {
  loading.value = true
  try {
    stats.value = await getFeedbackStats(days.value, recentPage.value, recentPageSize.value) as StatsWithModels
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

const totalHelpful = computed(() => trendRows.value.reduce((sum, r) => sum + r.helpful, 0))
const totalNotHelpful = computed(() => trendRows.value.reduce((sum, r) => sum + r.not_helpful, 0))

/** 柱高上限：两个系列共用一个比例尺，蓝橙柱高低可直接比较 */
const maxValue = computed(() => {
  const values = trendRows.value.flatMap(r => [r.helpful, r.not_helpful])
  return Math.max(1, ...values)
})

/** 柱高百分比：0 值留 2px 底线，避免「有区间但看不见」 */
function barHeight(value: number): string {
  if (!value) return '2px'
  return `${Math.max(3, Math.round((value / maxValue.value) * 100))}%`
}

/**
 * 横轴标签：每个区间都标注，不再抽稀。
 * 区间多时靠 .trend-label 的窄字号与省略号收敛，保证「柱在哪、日期就是哪个」。
 */
function axisLabel(row: ApiTrendPoint): string {
  if (row.label) return row.label
  const value = String(row.date || '')
  if (/^\d{4}-\d{2}-\d{2} \d{2}:00$/.test(value)) return value.slice(11)
  if (/^\d{4}-\d{2}$/.test(value)) return value
  return value.slice(5)
}

/**
 * 每列最小宽度：每个区间都要显示日期，列太窄会挤在一起。
 * 宽度由「最长标签的字数」推算，区间多时容器出现横向滚动，而不是压扁标签。
 */
const labelMinWidth = computed(() => {
  const longest = trendRows.value.reduce((max, row) => Math.max(max, axisLabel(row).length), 0)
  return `${Math.max(24, longest * 8 + 6)}px`
})

const chartAriaLabel = computed(() => {
  const g = stats.value?.granularity
  const unit = g === 'hour' ? '按小时' : g === 'month' ? '按月' : '按天'
  return `有帮助与无帮助趋势（${unit}，共 ${trendRows.value.length} 个区间）`
})

// ── 悬浮交互：位置取自该列真实 DOM 矩形，无需坐标换算，因此不会与区间错位 ──
const chartWrap = ref<HTMLElement | null>(null)
const hoverIndex = ref<number | null>(null)
const hover = ref<{ row: ApiTrendPoint; left: number; top: number } | null>(null)

function showTooltip(row: ApiTrendPoint, index: number, el: HTMLElement | null) {
  const wrap = chartWrap.value
  let left = 0
  let top = 0
  if (el && wrap) {
    const colRect = el.getBoundingClientRect()
    const wrapRect = wrap.getBoundingClientRect()
    left = colRect.left - wrapRect.left + colRect.width / 2
    top = Math.max(8, colRect.top - wrapRect.top + 4)
  }
  hoverIndex.value = index
  hover.value = { row, left, top }
}

function onColumnEnter(row: ApiTrendPoint, index: number, event: Event) {
  showTooltip(row, index, event.currentTarget as HTMLElement | null)
}

function onColumnFocus(row: ApiTrendPoint, index: number, event: Event) {
  showTooltip(row, index, event.currentTarget as HTMLElement | null)
}

function onColumnLeave() {
  hoverIndex.value = null
  hover.value = null
}

const tooltipStyle = computed(() => {
  const h = hover.value
  if (!h) return {}
  return { left: `${h.left}px`, top: `${h.top}px` }
})

fetchStats()
</script>

<style scoped>
.satisfaction-page.embedded {
  padding: 0;
  background: transparent;
}

.satisfaction-scope {
  margin: 6px 0 12px;
  max-width: 920px;
  font-size: 13px;
  line-height: 1.6;
  color: var(--chat-source-muted);
}

.page-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
}

.page-desc {
  margin: 6px 0 12px;
  max-width: 920px;
  font-size: 13px;
  line-height: 1.6;
  color: var(--chat-source-muted);
}

/* 与「运行监控」的 monitor-toolbar 完全一致：标题下方、12px 间距、primary 按钮 */
.monitor-toolbar {
  display: flex;
  align-items: center;
  gap: 12px;
  margin-bottom: 16px;
}

.stat-cards {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(180px, 1fr));
  gap: 14px;
  margin-bottom: 18px;
}

.stat-card {
  background: var(--chat-popup-bg);
  border: 1px solid var(--chat-popup-border);
  border-radius: 10px;
  padding: 16px 18px;
}

.stat-label {
  font-size: 13px;
  color: var(--chat-source-muted);
  margin-bottom: 8px;
}

.stat-value {
  font-size: 26px;
  font-weight: 600;
  color: var(--chat-layout-text);
  line-height: 1.2;
}

.stat-sub {
  font-size: 12px;
  color: var(--chat-source-muted);
  margin-top: 6px;
}

.chart-card {
  background: var(--chat-popup-bg);
  border: 1px solid var(--chat-popup-border);
  border-radius: 10px;
  padding: 16px 18px;
  margin-bottom: 18px;
}

.chart-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 6px 12px;
  margin-bottom: 14px;
}

.chart-title {
  font-size: 15px;
  font-weight: 600;
  color: var(--chat-layout-text);
}

.chart-hint {
  font-size: 13px;
  color: var(--chat-source-muted);
}

.chart-title-group {
  display: inline-flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 4px 8px;
  min-width: 0;
}

.chart-sub {
  display: inline-block;
  padding: 1px 8px;
  border: 1px solid var(--chat-popup-border);
  border-radius: 999px;
  font-size: 12px;
  line-height: 1.5;
  color: var(--chat-source-muted);
  white-space: nowrap;
}

/* 按回答模型表：原生 table + 外层横向滚动，窄屏不挤压不截断 */
.model-empty {
  text-align: center;
  padding: 20px 0;
  color: var(--chat-source-muted);
  font-size: 13px;
}

.model-scroll {
  width: 100%;
  overflow-x: auto;
  -webkit-overflow-scrolling: touch;
}

.model-table {
  width: 100%;
  border-collapse: collapse;
  font-size: 13px;
  color: var(--chat-popup-text);
}

.model-table th,
.model-table td {
  padding: 9px 12px;
  border-bottom: 1px solid var(--chat-popup-border);
  text-align: right;
  white-space: nowrap;
}

.model-table th {
  font-weight: 500;
  color: var(--chat-source-muted);
  background: var(--chat-source-bg);
}

.model-table th:first-child,
.model-table td:first-child {
  text-align: left;
}

.model-table tbody tr:last-child td {
  border-bottom: none;
}

.model-cell {
  min-width: 140px;
  max-width: 320px;
  font-weight: 600;
  white-space: normal !important;
  overflow-wrap: anywhere;
}

.model-foot {
  margin: 10px 0 0;
  font-size: 12px;
  line-height: 1.5;
  color: var(--chat-source-muted);
}

.type-bars {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.type-bar-row {
  display: flex;
  align-items: center;
  gap: 12px;
}

.type-bar-label {
  width: 110px;
  font-size: 13px;
  color: var(--chat-popup-text);
  flex-shrink: 0;
}

.type-bar-label.top {
  color: var(--chart-not-helpful);
  font-weight: 600;
}

.type-bar-track {
  flex: 1;
  height: 10px;
  background: var(--chat-source-bg);
  border-radius: 999px;
  overflow: hidden;
}

.type-bar-fill {
  height: 100%;
  background: var(--chart-not-helpful-soft);
  border-radius: 999px;
  transition: width 0.3s;
}

.type-bar-fill.top {
  background: var(--chart-not-helpful);
}

.type-bar-count {
  width: 40px;
  text-align: right;
  font-size: 13px;
  color: var(--chat-popup-text);
}

.legend {
  display: flex;
  align-items: center;
  gap: 16px;
  font-size: 13px;
  color: var(--chat-source-muted);
}

.legend-item {
  display: inline-flex;
  align-items: center;
  gap: 6px;
}

.legend-total {
  font-size: 13px;
  font-weight: 600;
  color: var(--chat-popup-text);
}

.legend-line {
  width: 14px;
  height: 4px;
  border-radius: 2px;
  display: inline-block;
}

.legend-line.helpful {
  background: var(--chart-helpful);
}

.legend-line.not-helpful {
  background: var(--chart-not-helpful);
}

.legend-dot {
  width: 8px;
  height: 8px;
  border-radius: 50%;
  display: inline-block;
}

.legend-dot.helpful {
  background: var(--chart-helpful);
}

.legend-dot.not-helpful {
  background: var(--chart-not-helpful);
}

/* ============================== 柱列图 ==============================
   与「运行监控」的失败趋势/零命中趋势同一套布局：flex 均分、每列一柱、
   底部一行刻度。这里一个区间放两根并排柱（蓝=有帮助、橙=无帮助）。 */
.trend-wrap {
  position: relative;
  width: 100%;
}

/* 每个区间都带日期后总宽可能超出卡片：只让这一层横向滚动，
   外层保持不滚动，悬浮提示才不会跟着滚动条错位 */
.trend-scroll {
  overflow-x: auto;
  overflow-y: hidden;
}

.trend {
  display: flex;
  align-items: flex-end;
  gap: 4px;
  height: 168px;
  padding: 8px 2px 0;
  min-width: 100%;
}

.trend-col {
  flex: 1 1 0;
  min-width: 0;
  height: 100%;
  display: flex;
  flex-direction: column;
  justify-content: flex-end;
  align-items: center;
  border: none;
  background: transparent;
  padding: 0;
  border-radius: 6px;
  cursor: default;
  transition: background-color 0.15s ease;
}

/* 悬停/聚焦高亮整列，进一步明确「提示属于这一列」 */
.trend-col.active {
  background: var(--chat-source-bg);
}

.trend-col:focus-visible {
  outline: 2px solid var(--chart-helpful);
  outline-offset: 1px;
}

.bar-pair {
  display: flex;
  align-items: flex-end;
  justify-content: center;
  gap: 2px;
  width: 100%;
  height: calc(100% - 22px);
}

.trend-bar {
  width: 50%;
  max-width: 14px;
  border-radius: 2px 2px 0 0;
  transition: height 0.2s ease;
}

.trend-bar.helpful {
  background: var(--chart-helpful);
}

.trend-bar.not-helpful {
  background: var(--chart-not-helpful);
}

.trend-label {
  margin-top: 6px;
  height: 16px;
  line-height: 16px;
  /* 12px 下限，保证刻度文字可读；不再抽稀，每个区间都带日期 */
  font-size: 12px;
  color: var(--chat-source-muted);
  white-space: nowrap;
  text-align: center;
  /* 列宽趋紧时宁可让相邻标签贴边，也不要把日期裁掉 */
  overflow: visible;
}

.chart-tooltip {
  position: absolute;
  transform: translate(-50%, -100%);
  min-width: 148px;
  padding: 10px 12px;
  border-radius: 8px;
  background: var(--chart-tooltip-bg);
  border: 1px solid var(--chat-popup-border);
  box-shadow: 0 6px 18px rgb(0 0 0 / 14%);
  font-size: 13px;
  line-height: 1.6;
  color: var(--chat-popup-text);
  pointer-events: none;
  z-index: 20;
}

.tooltip-date {
  font-size: 13px;
  font-weight: 600;
  color: var(--chat-layout-text);
  margin-bottom: 4px;
}

.tooltip-row {
  display: flex;
  align-items: center;
  gap: 8px;
}

.tooltip-row b {
  margin-left: auto;
  font-weight: 600;
  color: var(--chat-layout-text);
}

.table-wrap {
  background: var(--chat-popup-bg);
  border-radius: 8px;
  overflow: hidden;
}

/* 分页：与「日志与任务」同一套右下角布局 */
.conv-pager {
  display: flex;
  justify-content: flex-end;
  margin-top: 12px;
}

.conv-pager .pager-total {
  margin-right: 12px;
  font-size: 13px;
  color: var(--chat-source-muted);
  line-height: 32px;
}

.empty-hint {
  text-align: center;
  padding: 32px 0;
  color: var(--chat-source-muted);
  font-size: 13px;
}

/* 快照时间：与「运行监控」页脚完全一致 */
.foot {
  margin-top: 16px;
  font-size: 12px;
  color: var(--el-text-color-secondary);
}
</style>
