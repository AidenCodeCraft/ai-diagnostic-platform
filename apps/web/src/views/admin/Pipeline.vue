<template>
  <div class="admin-page pipeline-page">
    <div class="page-head">
      <h2 class="page-title">运行监控</h2>
      <div class="head-actions">
        <el-select v-model="windowHours" size="small" style="width: 120px" @change="load">
          <el-option :value="24" label="近 24 小时" />
          <el-option :value="72" label="近 3 天" />
          <el-option :value="168" label="近 7 天" />
          <el-option :value="720" label="近 30 天" />
          <el-option :value="0" label="全部" />
        </el-select>
        <el-button size="small" @click="load">刷新</el-button>
      </div>
    </div>

    <p class="page-hint">
      本页只读数据库与进程状态，不访问消息队列——队列故障时本页仍应可打开。
      「估算费用」按高峰单价计算（宁高估不低估），真实账单以服务商为准。
      Token 统计来自本服务记账（`token_usage` 表），服务商未返回用量时按字符数估算并单独标注。
    </p>

    <el-alert
      v-if="vectorAlert"
      :title="vectorAlert"
      type="warning"
      :closable="false"
      show-icon
      class="vector-alert"
    />

    <div class="cards">
      <el-card shadow="never" class="card">
        <template #header>
          <div class="card-head">
            <span>预处理链</span>
            <el-tag size="small" :type="health?.ingest?.healthy ? 'success' : 'danger'">
              {{ health?.ingest?.healthy ? '正常' : '有失败任务' }}
            </el-tag>
          </div>
        </template>
        <div class="metrics">
          <div class="metric"><span class="k">任务总数</span><span class="v">{{ health?.ingest?.total ?? '—' }}</span></div>
          <div class="metric">
            <span class="k">运行最久</span>
            <span class="v">{{ formatSeconds(health?.ingest?.running_oldest_seconds) }}</span>
          </div>
        </div>
        <el-table :data="stageRows" size="small" stripe>
          <el-table-column prop="stage" label="阶段" width="120" />
          <el-table-column prop="succeeded" label="成功" width="80" />
          <el-table-column prop="failed" label="失败" width="80" />
          <el-table-column prop="running" label="运行中" width="90" />
        </el-table>
        <div v-if="failedTasks.length" class="failed-block">
          <div class="failed-title">失败任务</div>
          <div v-for="task in failedTasks" :key="task.task_id" class="failed-item">
            <code>{{ task.task_id }}</code> · {{ task.error || '无错误信息' }}
          </div>
        </div>
      </el-card>

      <el-card shadow="never" class="card">
        <template #header><span>检索质量</span></template>
        <div class="metrics">
          <div class="metric"><span class="k">提问数</span><span class="v">{{ health?.retrieval?.count ?? '—' }}</span></div>
          <div class="metric">
            <span class="k">零命中率</span>
            <span class="v">{{ formatRate(health?.retrieval?.zero_hit_rate) }}</span>
          </div>
          <div class="metric"><span class="k">P50</span><span class="v">{{ health?.retrieval?.latency_ms?.p50 ?? '—' }} ms</span></div>
          <div class="metric"><span class="k">P95</span><span class="v">{{ health?.retrieval?.latency_ms?.p95 ?? '—' }} ms</span></div>
        </div>
        <el-table :data="conclusionRows" size="small" stripe>
          <el-table-column prop="conclusion" label="结论分支" />
          <el-table-column prop="count" label="次数" width="90" />
        </el-table>
      </el-card>

      <el-card shadow="never" class="card">
        <template #header><span>截图识别成本</span></template>
        <div class="metrics">
          <div class="metric"><span class="k">图片数</span><span class="v">{{ health?.image_cost?.images ?? '—' }}</span></div>
          <div class="metric"><span class="k">OCR 页数</span><span class="v">{{ health?.image_cost?.ocr_pages ?? '—' }}</span></div>
          <div class="metric">
            <span class="k">视觉 tokens</span>
            <span class="v">{{ (health?.image_cost?.vision_input_tokens ?? 0) + (health?.image_cost?.vision_output_tokens ?? 0) }}</span>
          </div>
          <div class="metric highlight">
            <span class="k">估算费用</span>
            <span class="v">¥{{ (health?.image_cost?.estimated_cost_yuan ?? 0).toFixed(4) }}</span>
          </div>
        </div>
        <el-table :data="pathRows" size="small" stripe>
          <el-table-column prop="path" label="识别路径" />
          <el-table-column prop="count" label="数量" width="90" />
        </el-table>
      </el-card>
    </div>

    <el-card shadow="never" class="token-card">
      <template #header>
        <div class="card-head">
          <span>Token 消耗统计</span>
          <span class="card-sub">
            {{ tokenWindowLabel }} · {{ tokenSummary?.calls ?? 0 }} 次调用
            <template v-if="tokenSummary?.estimated_calls">
              （其中 {{ tokenSummary.estimated_calls }} 次为估算）
            </template>
          </span>
        </div>
      </template>

      <div class="metrics">
        <div class="metric"><span class="k">总 tokens</span><span class="v">{{ formatNumber(tokenSummary?.total_tokens) }}</span></div>
        <div class="metric"><span class="k">输入 tokens</span><span class="v">{{ formatNumber(tokenSummary?.prompt_tokens) }}</span></div>
        <div class="metric"><span class="k">输出 tokens</span><span class="v">{{ formatNumber(tokenSummary?.completion_tokens) }}</span></div>
        <div class="metric"><span class="k">账号数</span><span class="v">{{ tokenSummary?.accounts?.length ?? 0 }}</span></div>
      </div>

      <div class="section-title">账号维度消耗（点击展开该账号的消耗位置分布）</div>
      <el-table
        :data="accountRows"
        size="small"
        stripe
        row-key="rowKey"
        :expand-row-keys="expandedAccounts"
        :row-class-name="accountRowClass"
        @row-click="toggleAccount"
      >
        <el-table-column type="expand">
          <template #default="{ row }">
            <div class="expand-inner">
              <div v-if="!row.scenes?.length" class="empty-hint">该账号在此时间窗内没有可归类的消耗记录。</div>
              <el-table v-else :data="row.scenes" size="small">
                <el-table-column prop="label" label="消耗位置" />
                <el-table-column prop="tokens" label="tokens" width="120">
                  <template #default="{ row: scene }">{{ formatNumber(scene.tokens) }}</template>
                </el-table-column>
                <el-table-column prop="calls" label="调用次数" width="100" />
                <el-table-column label="占比" width="120">
                  <template #default="{ row: scene }">{{ formatShare(scene.tokens, row.tokens) }}</template>
                </el-table-column>
              </el-table>
            </div>
          </template>
        </el-table-column>
        <el-table-column prop="username" label="账号" min-width="160" />
        <el-table-column prop="tokens" label="消耗总量" width="140">
          <template #default="{ row }">{{ formatNumber(row.tokens) }}</template>
        </el-table-column>
        <el-table-column prop="calls" label="调用次数" width="110" />
        <el-table-column label="占比" width="120">
          <template #default="{ row }">{{ formatShare(row.tokens, tokenSummary?.total_tokens) }}</template>
        </el-table-column>
      </el-table>
      <div v-if="!accountRows.length" class="empty-hint">此时间窗内暂无 token 记账数据。</div>

      <div class="section-title">全平台消耗位置分布</div>
      <el-table :data="sceneRows" size="small" stripe>
        <el-table-column prop="label" label="消耗位置" />
        <el-table-column prop="tokens" label="tokens" width="140">
          <template #default="{ row }">{{ formatNumber(row.tokens) }}</template>
        </el-table-column>
        <el-table-column prop="calls" label="调用次数" width="110" />
        <el-table-column label="占比" width="120">
          <template #default="{ row }">{{ formatShare(row.tokens, tokenSummary?.total_tokens) }}</template>
        </el-table-column>
      </el-table>
      <div v-if="!sceneRows.length" class="empty-hint">此时间窗内暂无 token 记账数据。</div>
    </el-card>

    <p class="foot">快照时间：{{ formatUtcDateTime(health?.generated_at) }}</p>
  </div>
</template>

<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { ElMessage } from 'element-plus'
import { pipelineApi, type PipelineHealth } from '@/api/pipeline'
import { formatNumber, formatUtcDateTime } from '@/utils/format'

const health = ref<PipelineHealth | null>(null)
const windowHours = ref(24)
const expandedAccounts = ref<string[]>([])

const stageRows = computed(() => {
  const byStage = health.value?.ingest?.by_stage || {}
  return Object.entries(byStage).map(([stage, stats]) => ({
    stage,
    succeeded: stats.succeeded || 0,
    failed: stats.failed || 0,
    running: stats.running || 0,
  }))
})

const conclusionRows = computed(() =>
  Object.entries(health.value?.retrieval?.conclusions || {}).map(([conclusion, count]) => ({
    conclusion,
    count,
  })),
)

const pathRows = computed(() =>
  Object.entries(health.value?.image_cost?.by_path || {}).map(([path, count]) => ({ path, count })),
)

const failedTasks = computed(() => health.value?.ingest?.failed || [])

const tokenSummary = computed(() => health.value?.token_usage)

const accountRows = computed(() =>
  (tokenSummary.value?.accounts || []).map((account) => ({
    ...account,
    rowKey: account.user_id == null ? 'system' : String(account.user_id),
  })),
)

const sceneRows = computed(() => tokenSummary.value?.scenes || [])

/** 时间窗文案：0 表示全部时间 */
const tokenWindowLabel = computed(() => {
  const hours = windowHours.value
  if (!hours) return '全部时间'
  if (hours % 24 === 0) return `近 ${hours / 24} 天`
  return `近 ${hours} 小时`
})

/** 向量侧异常必须显式提示：它决定检索是否有语义能力 */
const vectorAlert = computed(() => {
  const vector = health.value?.vector
  if (!vector) return ''
  if (vector.error) return `向量服务不可用：${vector.error}`
  if (vector.schema_error) return `集合与配置不兼容：${vector.schema_error}`
  if (vector.is_semantic === false) return `当前 embedding 是哈希兜底（非语义），检索质量不可信`
  if (vector.milvus_available === false) return 'Milvus 未连通，检索已退化为关键词'
  return ''
})

function formatSeconds(value: number | null | undefined): string {
  if (value == null) return '—'
  if (value < 60) return `${Math.round(value)} 秒`
  if (value < 3600) return `${Math.round(value / 60)} 分钟`
  return `${(value / 3600).toFixed(1)} 小时`
}

function formatRate(value: number | null | undefined): string {
  if (value == null) return '—'
  return `${(value * 100).toFixed(1)}%`
}

/** 占比：分母为 0 时显示破折号，避免出现 NaN% */
function formatShare(value: number | null | undefined, total: number | null | undefined): string {
  if (!total) return '—'
  return `${(((value || 0) / total) * 100).toFixed(1)}%`
}

/** 让整行可点：点击表格行即展开该账号的消耗分布 */
function accountRowClass({ row }: { row: { rowKey: string } }): string {
  return expandedAccounts.value.includes(row.rowKey) ? 'is-expanded-account' : 'is-clickable'
}

function toggleAccount(row: { rowKey: string }) {
  const key = row.rowKey
  expandedAccounts.value = expandedAccounts.value.includes(key)
    ? expandedAccounts.value.filter((item) => item !== key)
    : [...expandedAccounts.value, key]
}

async function load() {
  try {
    const { data } = await pipelineApi.health(windowHours.value)
    health.value = data
    expandedAccounts.value = []
  } catch (e: any) {
    ElMessage.error(e?.response?.data?.detail || '加载运行监控失败')
  }
}

onMounted(load)
</script>

<style scoped>
.vector-alert {
  margin-bottom: 12px;
}
.cards {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(340px, 1fr));
  gap: 16px;
}
.token-card {
  margin-top: 16px;
}
.card-head {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 12px;
  flex-wrap: wrap;
}
.card-sub {
  font-size: 12px;
  font-weight: 400;
  color: var(--chat-source-muted);
}
.metrics {
  display: flex;
  flex-wrap: wrap;
  gap: 18px;
  margin-bottom: 12px;
}
.metric {
  display: flex;
  flex-direction: column;
  gap: 2px;
}
.metric .k {
  font-size: 12px;
  color: var(--el-text-color-secondary);
}
.metric .v {
  font-size: 16px;
  font-weight: 600;
}
.metric.highlight .v {
  color: var(--el-color-danger);
}
.section-title {
  margin: 16px 0 8px;
  font-size: 13px;
  font-weight: 600;
  color: var(--chat-layout-text);
}
.expand-inner {
  padding: 4px 16px 8px 32px;
}
.empty-hint {
  padding: 16px 0;
  text-align: center;
  font-size: 13px;
  color: var(--chat-source-muted);
}
.failed-block {
  margin-top: 12px;
  font-size: 12px;
}
.failed-title {
  color: var(--el-color-danger);
  margin-bottom: 4px;
}
.failed-item {
  color: var(--el-text-color-regular);
  line-height: 1.6;
  word-break: break-all;
}
.foot {
  margin-top: 16px;
  font-size: 12px;
  color: var(--el-text-color-secondary);
}
</style>
