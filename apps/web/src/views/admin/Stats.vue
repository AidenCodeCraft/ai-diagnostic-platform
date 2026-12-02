<template>
  <div class="admin-page stats-page">
    <div class="page-head">
      <h2 class="page-title">质量统计</h2>
      <div class="head-actions">
        <el-radio-group v-model="days" size="small" @change="fetchStats">
          <el-radio-button :value="7">近 7 天</el-radio-button>
          <el-radio-button :value="30">近 30 天</el-radio-button>
          <el-radio-button :value="90">近 90 天</el-radio-button>
        </el-radio-group>
        <el-button size="small" :loading="loading" @click="fetchStats">刷新</el-button>
      </div>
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
          <span class="legend-item"><i class="dot helpful"></i>有帮助</span>
          <span class="legend-item"><i class="dot not-helpful"></i>无帮助</span>
        </div>
      </div>
      <div v-if="trendRows.length === 0" class="empty-hint">当前区间暂无数据</div>
      <template v-else>
        <svg class="trend-svg" :viewBox="`0 0 ${svgWidth} ${svgHeight}`" preserveAspectRatio="none">
          <!-- 横向网格线 -->
          <line v-for="(g, i) in gridLines" :key="'g' + i" :x1="padLeft" :x2="svgWidth - padRight"
            :y1="g.y" :y2="g.y" class="grid-line" />
          <text v-for="(g, i) in gridLines" :key="'t' + i" :x="padLeft - 8" :y="g.y + 4"
            class="axis-text" text-anchor="end">{{ g.value }}</text>
          <!-- 有帮助折线 -->
          <polyline :points="helpfulPoints" class="line helpful" />
          <circle v-for="(p, i) in helpfulDots" :key="'h' + i" :cx="p.x" :cy="p.y" r="2.5" class="dot-helpful" />
          <!-- 无帮助折线 -->
          <polyline :points="notHelpfulPoints" class="line not-helpful" />
          <circle v-for="(p, i) in notHelpfulDots" :key="'n' + i" :cx="p.x" :cy="p.y" r="2.5" class="dot-not-helpful" />
          <!-- x 轴日期标签（稀疏显示） -->
          <text v-for="(label, i) in xLabels" :key="'x' + i" :x="label.x" :y="svgHeight - 6"
            class="axis-text" text-anchor="middle">{{ label.text }}</text>
        </svg>
      </template>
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
    </div>
  </div>
</template>

<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { getFeedbackStats, type FeedbackStats } from '@/api/feedback'

const days = ref(30)
const loading = ref(false)
const stats = ref<FeedbackStats | null>(null)

const timeFormatter = new Intl.DateTimeFormat('zh-CN', {
  year: 'numeric', month: '2-digit', day: '2-digit',
  hour: '2-digit', minute: '2-digit', hour12: false,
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
    stats.value = await getFeedbackStats(days.value)
  } catch (e: any) {
    stats.value = null
    console.error('[Stats] fetchStats failed:', e?.response?.data?.detail || e?.message || e)
  } finally {
    loading.value = false
  }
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

// ── 折线图几何计算（纯 SVG，不引图表依赖） ──
const svgWidth = 720
const svgHeight = 220
const padLeft = 44
const padRight = 16
const padTop = 14
const padBottom = 26

const trendRows = computed(() => stats.value?.trend ?? [])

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
  const usable = svgWidth - padLeft - padRight
  if (count <= 1) return padLeft + usable / 2
  return padLeft + (usable / (count - 1)) * index
}

function yOf(value: number): number {
  const usable = svgHeight - padTop - padBottom
  return padTop + usable * (1 - value / maxValue.value)
}

function buildPoints(key: 'helpful' | 'not_helpful') {
  return trendRows.value
    .map((row, i) => `${xOf(i)},${yOf(row[key])}`)
    .join(' ')
}

function buildDots(key: 'helpful' | 'not_helpful') {
  return trendRows.value.map((row, i) => ({ x: xOf(i), y: yOf(row[key]) }))
}

const helpfulPoints = computed(() => buildPoints('helpful'))
const notHelpfulPoints = computed(() => buildPoints('not_helpful'))
const helpfulDots = computed(() => buildDots('helpful'))
const notHelpfulDots = computed(() => buildDots('not_helpful'))

/** x 轴标签：最多 6 个，避免密集重叠 */
const xLabels = computed(() => {
  const rows = trendRows.value
  if (rows.length === 0) return []
  const step = Math.max(1, Math.ceil(rows.length / 6))
  return rows
    .map((row, i) => ({ i, row }))
    .filter(({ i }) => i % step === 0 || i === rows.length - 1)
    .map(({ i, row }) => ({ x: xOf(i), text: row.date.slice(5) }))
})

onMounted(fetchStats)
</script>

<style scoped>
.page-head { display: flex; align-items: center; justify-content: space-between; }
.head-actions { display: flex; align-items: center; gap: 12px; }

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
.type-bar-label.top { color: var(--chat-source-link); font-weight: 600; }
.type-bar-track { flex: 1; height: 10px; background: var(--chat-source-bg); border-radius: 999px; overflow: hidden; }
.type-bar-fill { height: 100%; background: var(--chat-source-muted); border-radius: 999px; transition: width 0.3s; }
.type-bar-fill.top { background: var(--chat-source-link); }
.type-bar-count { width: 40px; text-align: right; font-size: 13px; color: var(--chat-popup-text); }

.legend { display: flex; align-items: center; gap: 14px; font-size: 12px; color: var(--chat-source-muted); }
.legend-item { display: inline-flex; align-items: center; gap: 6px; }
.dot { width: 8px; height: 8px; border-radius: 50%; display: inline-block; }
.dot.helpful { background: var(--chat-source-link); }
.dot.not-helpful { background: #f59e0b; }

.trend-svg { width: 100%; height: 220px; display: block; }
.grid-line { stroke: var(--chat-popup-border); stroke-width: 1; stroke-dasharray: 3 4; }
.axis-text { font-size: 10px; fill: var(--chat-source-muted); }
.line { fill: none; stroke-width: 2; }
.line.helpful { stroke: var(--chat-source-link); }
.line.not-helpful { stroke: #f59e0b; }
.dot-helpful { fill: var(--chat-source-link); }
.dot-not-helpful { fill: #f59e0b; }

.table-wrap { background: var(--chat-popup-bg); border-radius: 8px; overflow: hidden; }
.empty-hint { text-align: center; padding: 32px 0; color: var(--chat-copy-text); font-size: 13px; }
</style>
