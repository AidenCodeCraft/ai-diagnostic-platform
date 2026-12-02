<template>
  <div class="admin-page costs-page">
    <div class="page-head">
      <h2 class="page-title">费用</h2>
    </div>

    <!-- 时间范围与刷新：位于标题下方，样式与「日志与任务」工具栏对齐 -->
    <div class="costs-toolbar">
      <el-select v-model="windowHours" placeholder="选择时间范围" style="width: 200px" @change="load">
        <el-option :value="24" label="当天" />
        <el-option :value="72" label="近 3 天" />
        <el-option :value="168" label="近 7 天" />
        <el-option :value="720" label="近 30 天" />
        <el-option :value="0" label="全部" />
      </el-select>
      <el-button type="primary" @click="load">刷新</el-button>
    </div>

    <!-- 全局异常汇总：与运行监控共用同一套红/黄语义 -->
    <div v-if="alerts.length" class="alert-stack">
      <div v-for="alert in alerts" :key="alert.text" class="alert-line" :class="`level-${alert.level}`">
        <span class="alert-dot" />
        <span class="alert-text">{{ alert.text }}</span>
      </div>
    </div>

    <el-tabs v-model="activeTab" class="costs-tabs">
      <!-- ============================ Token 消耗统计 ============================ -->
      <el-tab-pane label="Token 消耗" name="token">
        <el-card shadow="never" class="card">
          <template #header>
            <div class="card-head">
              <span class="card-title">Token 消耗统计</span>
              <span class="card-sub">
                {{ windowLabel }} · {{ tokenSummary?.calls ?? 0 }} 次调用
                <template v-if="tokenSummary?.estimated_calls">
                  （其中 {{ tokenSummary.estimated_calls }} 次为估算）
                </template>
              </span>
            </div>
          </template>

          <p v-if="estimatedAlert" class="inline-note level-warn-text">{{ estimatedAlert }}</p>

          <div class="metrics">
            <div class="metric"><span class="k">总 tokens</span><span class="v">{{
              formatNumber(tokenSummary?.total_tokens)
                }}</span></div>
            <div class="metric"><span class="k">输入 tokens</span><span class="v">{{
              formatNumber(tokenSummary?.prompt_tokens)
                }}</span></div>
            <div class="metric"><span class="k">输出 tokens</span><span class="v">{{
              formatNumber(tokenSummary?.completion_tokens)
                }}</span></div>
            <div class="metric"><span class="k">缓存命中 tokens</span><span class="v">{{
              formatNumber(tokenSummary?.cached_tokens)
                }}</span></div>
            <div class="metric"><span class="k">缓存命中率</span><span class="v">{{ formatRate(tokenSummary?.cache_hit_rate)
                }}</span>
            </div>
            <div class="metric highlight">
              <span class="k">估算费用</span>
              <span class="v">¥{{ (tokenSummary?.estimated_cost_yuan ?? 0).toFixed(4) }}</span>
            </div>
            <div class="metric"><span class="k">平均每次</span><span class="v">¥{{ (tokenSummary?.avg_cost_yuan ??
              0).toFixed(6)
                }}</span></div>
            <div class="metric"><span class="k">账号数</span><span class="v">{{ tokenSummary?.account_total ??
              tokenSummary?.accounts?.length ?? 0 }}</span></div>
          </div>

          <p v-if="tokenSummary?.account_truncated" class="inline-note level-warn-text">
            账号共 {{ tokenSummary?.account_total }} 个，下表只显示消耗最高的 {{ tokenSummary?.account_limit }} 个。
          </p>

          <div class="section-title">账号维度消耗（点击展开该账号的消耗位置分布）</div>
          <el-table :data="accountRows" stripe row-key="rowKey" :expand-row-keys="expandedAccounts"
            :row-class-name="accountRowClass" @row-click="toggleAccount">
            <el-table-column type="expand">
              <template #default="{ row }">
                <div class="expand-inner">
                  <div v-if="!row.scenes?.length" class="empty-hint">该账号在此时间窗内没有可归类的消耗记录。</div>
                  <el-table v-else :data="row.scenes" stripe>
                    <el-table-column prop="label" label="消耗位置" />
                    <el-table-column label="tokens" align="center">
                      <template #default="{ row: scene }">{{ formatNumber(scene.tokens) }}</template>
                    </el-table-column>
                    <el-table-column prop="calls" label="调用次数" align="center" />
                    <el-table-column label="费用" align="center">
                      <template #default="{ row: scene }">¥{{ (scene.cost_yuan ?? 0).toFixed(6) }}</template>
                    </el-table-column>
                    <el-table-column label="占比" align="center">
                      <template #default="{ row: scene }">{{ formatShare(scene.tokens, row.tokens) }}</template>
                    </el-table-column>
                  </el-table>
                </div>
              </template>
            </el-table-column>
            <el-table-column prop="username" label="账号" align="center" />
            <el-table-column label="消耗总量" align="center">
              <template #default="{ row }">{{ formatNumber(row.tokens) }}</template>
            </el-table-column>
            <el-table-column prop="calls" label="调用次数" align="center" />
            <el-table-column label="费用" align="center">
              <template #default="{ row }">¥{{ (row.cost_yuan ?? 0).toFixed(6) }}</template>
            </el-table-column>
            <el-table-column label="占比" align="center">
              <template #default="{ row }">{{ formatShare(row.tokens, tokenSummary?.total_tokens) }}</template>
            </el-table-column>
          </el-table>
          <div v-if="!accountRows.length" class="empty-hint">此时间窗内暂无 token 记账数据。</div>

          <div class="section-title">全平台消耗位置分布</div>
          <el-table :data="sceneRows" stripe>
            <el-table-column prop="label" label="消耗位置" />
            <el-table-column label="tokens" align="center">
              <template #default="{ row }">{{ formatNumber(row.tokens) }}</template>
            </el-table-column>
            <el-table-column prop="calls" label="调用次数" align="center" />
            <el-table-column label="费用" align="center">
              <template #default="{ row }">¥{{ (row.cost_yuan ?? 0).toFixed(6) }}</template>
            </el-table-column>
            <el-table-column label="占比" align="center">
              <template #default="{ row }">{{ formatShare(row.tokens, tokenSummary?.total_tokens) }}</template>
            </el-table-column>
          </el-table>
          <div v-if="!sceneRows.length" class="empty-hint">此时间窗内暂无 token 记账数据。</div>

          <div v-if="providerRows.length" class="sub-block">
            <div class="sub-head"><span class="sub-title">供应商分布与单价来源</span></div>
            <el-table :data="providerRows" stripe>
              <el-table-column prop="provider_label" label="供应商" />
              <el-table-column prop="provider" label="原始值" align="center" />
              <el-table-column label="tokens" align="center">
                <template #default="{ row }">{{ formatNumber(row.tokens) }}</template>
              </el-table-column>
              <el-table-column prop="calls" label="调用次数" align="center" />
              <el-table-column label="费用" align="center">
                <template #default="{ row }">¥{{ (row.cost_yuan ?? 0).toFixed(6) }}</template>
              </el-table-column>
              <el-table-column label="单价（入/出，元每百万）" align="center">
                <template #default="{ row }">
                  <template v-if="row.pricing">
                    {{ formatPrice(row.pricing.input_per_million) }} / {{ formatPrice(row.pricing.output_per_million) }}
                  </template>
                  <template v-else>—</template>
                </template>
              </el-table-column>
              <el-table-column label="单价来源" align="center">
                <template #default="{ row }">
                  <el-tag :type="priceSourceType(row.pricing?.source)">
                    {{ priceSourceLabel(row.pricing?.source) }}
                  </el-tag>
                </template>
              </el-table-column>
              <el-table-column label="占比" align="center">
                <template #default="{ row }">{{ formatRate(row.share) }}</template>
              </el-table-column>
            </el-table>
          </div>

          <div v-if="sessionRows.length" class="sub-block">
            <div class="sub-head">
              <span class="sub-title">消耗最高的会话 Top {{ tokenSummary?.session_limit ?? sessionRows.length }}</span>
            </div>
            <el-table :data="sessionRows" stripe>
              <el-table-column label="会话 ID" align="center">
                <template #default="{ row }">{{ row.session_id ?? '（未归属会话）' }}</template>
              </el-table-column>
              <el-table-column label="账号" align="center">
                <template #default="{ row }">{{ row.username || '系统任务' }}</template>
              </el-table-column>
              <el-table-column label="tokens" align="center">
                <template #default="{ row }">{{ formatNumber(row.tokens) }}</template>
              </el-table-column>
              <el-table-column prop="calls" label="调用次数" align="center" />
              <el-table-column label="费用" align="center">
                <template #default="{ row }">¥{{ (row.cost_yuan ?? 0).toFixed(6) }}</template>
              </el-table-column>
              <el-table-column label="时间" align="center" min-width="150">
                <template #default="{ row }">{{ row.last_used_at ? formatUtcDateTime(row.last_used_at) : '—' }}</template>
              </el-table-column>
            </el-table>
          </div>

          <div v-if="tokenTrend.length" class="sub-block">
            <div class="sub-head"><span class="sub-title">Token 消耗趋势（{{ granularityLabel(tokenSummary?.trend_granularity)
                }}）</span>
            </div>
            <div class="trend" :class="{ 'trend-compact': isMonthTrend }">
              <div v-for="point in tokenTrend" :key="point.bucket" class="trend-col tip"
                :data-tip="`${point.bucket} ${formatNumber(point.tokens)} tokens，¥${(point.cost_yuan || 0).toFixed(6)}`">
                <div class="trend-bar bar-token" :style="{ height: trendHeight(point.tokens, tokenTrendMax) }" />
                <span class="trend-label">{{ point.bucket }}</span>
              </div>
            </div>
          </div>

          <p class="unit-price">
            单价来源：<strong>{{ priceModeLabel }}</strong>
            <template v-if="priceMode === 'auto'">
              —— 按供应商与模型自动匹配内置价格目录（输入
              <template v-for="(item, index) in catalogRows" :key="item.model_key">
                <span v-if="index"> / </span>{{ item.label }} ¥{{ formatPrice(item.input_per_million) }}→¥{{
                  formatPrice(item.output_per_million) }}（输入/输出，元每百万 token）
              </template>
              ）
            </template>
            <template v-else>
              —— 手工单价输入 ¥{{ formatPrice(tokenSummary?.unit_prices?.input_per_million) }} / 输出 ¥{{
                formatPrice(tokenSummary?.unit_prices?.output_per_million) }}（元每百万 token）
            </template>
            ·可在「系统配置 → 系统参数」切换
          </p>
          <p class="price-note">
            价格来源：{{ priceNotes.source }}；更新频率：{{ priceNotes.update_frequency }}；降级方式：{{ priceNotes.fallback }}
            <span v-if="offPeakLabel">；空闲时段 {{ offPeakLabel }} 按更低单价估算</span>
          </p>
        </el-card>
      </el-tab-pane>

      <!-- ============================ 截图识别成本 ============================ -->
      <el-tab-pane label="截图识别成本" name="image">
        <el-card shadow="never" class="card">
          <template #header>
            <div class="card-head">
              <span class="card-title">截图识别成本</span>
              <div class="card-head-right">
                <span class="card-sub">{{ windowLabel }}</span>
                <el-tag v-if="imageFailed" type="danger">有失败图片</el-tag>
              </div>
            </div>
          </template>

          <div class="metrics">
            <div class="metric"><span class="k">图片数</span><span class="v">{{ health?.image_cost?.images ?? '—' }}</span>
            </div>
            <div class="metric"><span class="k">OCR 页数</span><span class="v">{{ health?.image_cost?.ocr_pages ?? '—'
                }}</span>
            </div>
            <div class="metric">
              <span class="k">视觉 tokens</span>
              <span class="v">{{ (health?.image_cost?.vision_input_tokens ?? 0) +
                (health?.image_cost?.vision_output_tokens ??
                0) }}</span>
            </div>
            <div class="metric highlight">
              <span class="k">估算费用</span>
              <span class="v">¥{{ (health?.image_cost?.estimated_cost_yuan ?? 0).toFixed(4) }}</span>
            </div>
            <div class="metric">
              <span class="k">成功率</span>
              <span class="v" :class="imageSuccessLevel">{{ formatRate(health?.image_cost?.success_rate) }}</span>
            </div>
            <div class="metric">
              <span class="k">平均每张</span>
              <span class="v">¥{{ (health?.image_cost?.avg_cost_yuan ?? 0).toFixed(6) }}</span>
            </div>
          </div>

          <!-- 输入/输出单价 1:4，必须拆开看，否则成本结构被合计抹平 -->
          <div class="split-row">
            <span class="split-item">
              <span class="k">输入 tokens</span>
              <b>{{ formatNumber(health?.image_cost?.vision_input_tokens) }}</b>
            </span>
            <span class="split-item">
              <span class="k">输出 tokens</span>
              <b>{{ formatNumber(health?.image_cost?.vision_output_tokens) }}</b>
            </span>
            <span class="split-item">
              <span class="k">缓存复用</span>
              <b>{{ health?.image_cost?.cached_reuses ?? 0 }} 张（{{ formatRate(health?.image_cost?.cache_reuse_rate)
                }}）</b>
            </span>
          </div>

          <p v-if="imageFailed" class="inline-note level-danger-text">
            {{ health?.image_cost?.failed_images }} 张图片识别失败，这些不会产生有效内容但仍可能已计费，请核对。
          </p>

          <div class="section-title">识别路径成本</div>
          <el-table :data="pathRows" stripe>
            <el-table-column prop="label" label="识别路径" />
            <el-table-column prop="count" label="数量" align="center" />
            <el-table-column label="平均 token" align="center">
              <template #default="{ row }">{{ formatNumber(row.avg_tokens) }}</template>
            </el-table-column>
            <el-table-column label="费用" align="center">
              <template #default="{ row }">¥{{ (row.cost_yuan ?? 0).toFixed(4) }}</template>
            </el-table-column>
            <el-table-column label="费用占比" align="center">
              <template #default="{ row }">{{ formatRate(row.cost_share) }}</template>
            </el-table-column>
            <el-table-column prop="path" label="原始值" align="center" />
          </el-table>
          <div v-if="!pathRows.length" class="empty-hint">此时间窗内没有截图识别记录。</div>

          <div v-if="imageAccounts.length" class="sub-block">
            <div class="sub-head"><span class="sub-title">账号维度成本</span></div>
            <el-table :data="imageAccounts" stripe>
              <el-table-column prop="username" label="账号" />
              <el-table-column prop="images" label="图片数" align="center" />
              <el-table-column label="tokens" align="center">
                <template #default="{ row }">{{ formatNumber(row.tokens) }}</template>
              </el-table-column>
              <el-table-column label="费用" align="center">
                <template #default="{ row }">¥{{ (row.cost_yuan ?? 0).toFixed(4) }}</template>
              </el-table-column>
            </el-table>
          </div>

          <div v-if="imageDailyTrend.length" class="sub-block">
            <div class="sub-head"><span class="sub-title">截图识别成本趋势（{{
              granularityLabel(health?.image_cost?.trend_granularity)
                }}）</span></div>
            <div class="trend" :class="{ 'trend-compact': isImageMonthTrend }">
              <div v-for="point in imageDailyTrend" :key="point.bucket" class="trend-col tip"
                :data-tip="`${point.bucket} ${point.images} 张，¥${(point.cost_yuan || 0).toFixed(4)}`">
                <div class="trend-bar bar-cost" :style="{ height: trendHeight(point.cost_yuan, imageDailyMax) }" />
                <span class="trend-label">{{ point.bucket }}</span>
              </div>
            </div>
          </div>

          <p class="unit-price">
            单价：OCR ¥{{ (health?.image_cost?.unit_prices?.ocr_per_page ?? 0).toFixed(4) }}/页 ·
            视觉输入 ¥{{ ((health?.image_cost?.unit_prices?.vision_input_per_token ?? 0) * 1_000_000).toFixed(2) }}/百万 token
            ·
            视觉输出 ¥{{ ((health?.image_cost?.unit_prices?.vision_output_per_token ?? 0) * 1_000_000).toFixed(2) }}/百万
            token
          </p>
        </el-card>
      </el-tab-pane>
    </el-tabs>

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
const activeTab = ref<'token' | 'image'>('token')
const expandedAccounts = ref<string[]>([])

const tokenSummary = computed(() => health.value?.token_usage)

const accountRows = computed(() =>
  (tokenSummary.value?.accounts || []).map((account) => ({
    ...account,
    rowKey: account.user_id == null ? 'system' : String(account.user_id),
  })),
)
const sceneRows = computed(() => tokenSummary.value?.scenes || [])
const providerRows = computed(() => tokenSummary.value?.providers || [])
const sessionRows = computed(() => tokenSummary.value?.sessions || [])
const tokenTrend = computed(() => tokenSummary.value?.trend || [])
const tokenTrendMax = computed(() => Math.max(0, ...tokenTrend.value.map((point) => point.tokens)))

const pathRows = computed(() => health.value?.image_cost?.path_details || [])
const imageAccounts = computed(() => health.value?.image_cost?.accounts || [])
const imageDailyTrend = computed(() => health.value?.image_cost?.daily_trend || [])
const imageDailyMax = computed(() =>
  Math.max(0, ...imageDailyTrend.value.map((point) => point.cost_yuan || 0)),
)
const imageFailed = computed(() => (health.value?.image_cost?.failed_images ?? 0) > 0)

/** 时间窗文案：24 小时即「当天」，0 表示全部时间 */
const windowLabel = computed(() => {
  const hours = windowHours.value
  if (!hours) return '全部时间'
  if (hours === 24) return '当天'
  if (hours % 24 === 0) return `近 ${hours / 24} 天`
  return `近 ${hours} 小时`
})

function granularityLabel(value: string | undefined): string {
  if (value === 'month') return '按月'
  if (value === 'day') return '按天'
  return '按小时'
}

/** 「全部时间」按月聚合，柱子只有 12 根，标签放得下，无需缩放 */
const isMonthTrend = computed(() => tokenSummary.value?.trend_granularity === 'month')
const isImageMonthTrend = computed(
  () => health.value?.image_cost?.trend_granularity === 'month',
)

/* ---------------- 单价：按供应商 + 模型自动获取 ---------------- */

const priceMode = computed(() => tokenSummary.value?.price_mode || 'auto')
const priceModeLabel = computed(() =>
  priceMode.value === 'manual' ? '手工单价（fixed）' : '自动匹配（按供应商与模型）',
)
const priceCatalog = computed(() => tokenSummary.value?.price_catalog || [])
const catalogRows = computed(() => priceCatalog.value.filter((item) => item.provider === 'deepseek'))
/** 空闲时段固定为北京时间 00:30 ~ 08:30（与后端 model_pricing.OFF_PEAK_* 一致） */
const offPeakLabel = computed(() => (priceMode.value === 'auto' ? '00:30 ~ 08:30' : ''))
const priceNotes = computed(() => ({
  source: 'DeepSeek 官方定价页（api-docs.deepseek.com 价格与模型页）',
  update_frequency: '随版本发布的静态目录，后台服务升级时同步；运行期按 24 小时缓存，手工单价改动即时生效',
  fallback: '目录未收录 → 回退系统参数手工单价；参数读取异常 → 回退内置默认（输入 2 / 输出 8 元每百万 token）',
}))

function formatPrice(value: number | null | undefined): string {
  if (value == null) return '—'
  return value >= 1 ? value.toFixed(2) : value.toFixed(3)
}

/** 单价来源标识：catalog=目录命中，fallback=手工单价，default=内置默认 */
function priceSourceLabel(source: string | undefined): string {
  if (source === 'catalog') return '目录自动匹配'
  if (source === 'fallback') return '手工单价兜底'
  if (source === 'default') return '内置默认兜底'
  return '未知'
}

function priceSourceType(source: string | undefined): 'success' | 'warning' | 'danger' {
  if (source === 'catalog') return 'success'
  if (source === 'fallback') return 'warning'
  return 'danger'
}

/* ---------------- 异常状态标识：与运行监控同一套红/黄语义 ---------------- */

const imageSuccessLevel = computed(() => {
  const rate = health.value?.image_cost?.success_rate
  if (rate == null) return ''
  if (rate < 0.9) return 'level-danger-text'
  if (rate < 0.98) return 'level-warn-text'
  return ''
})

const estimatedAlert = computed(() => {
  const share = tokenSummary.value?.estimated_share
  if (share == null || share <= 0.5) return ''
  return `本次统计中 ${tokenSummary.value?.estimated_calls} 次调用没有拿到服务商用量，按字符数估算得出（占 ${formatRate(share)}），费用仅供参考。`
})

const alerts = computed(() => {
  const items: Array<{ level: 'danger' | 'warn'; text: string }> = []
  if (imageFailed.value) {
    items.push({
      level: 'warn',
      text: `${health.value?.image_cost?.failed_images} 张截图识别失败，费用可能已产生但没有有效输出`,
    })
  }
  if (tokenSummary.value?.account_truncated) {
    items.push({
      level: 'warn',
      text: `Token 账号列表已截断，只显示消耗最高的 ${tokenSummary.value?.account_limit} 个`,
    })
  }
  return items
})

/* ---------------- 格式化 ---------------- */

function formatRate(value: number | null | undefined): string {
  if (value == null) return '—'
  return `${(value * 100).toFixed(1)}%`
}

function formatShare(value: number | null | undefined, total: number | null | undefined): string {
  if (!total) return '—'
  return `${(((value || 0) / total) * 100).toFixed(1)}%`
}

function trendHeight(value: number | null | undefined, max: number | null | undefined): string {
  const peak = max || 0
  if (!value || !peak) return '2px'
  return `${Math.max(3, Math.round((value / peak) * 100))}%`
}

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
    ElMessage.error(e?.response?.data?.detail || '加载费用数据失败')
  }
}

onMounted(load)
</script>

<style scoped>
/* 工具栏：与「日志与任务 → 对话内容」工具栏保持同一组间距与控件宽度 */
.costs-toolbar {
  display: flex;
  align-items: center;
  gap: 12px;
  margin-bottom: 16px;
}

.alert-stack {
  display: flex;
  flex-direction: column;
  gap: 6px;
  margin-bottom: 14px;
}

.alert-line {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 8px 12px;
  border-radius: 8px;
  font-size: 13px;
  border: 1px solid transparent;
}

.alert-line.level-danger {
  background: var(--adm-danger-bg);
  border-color: var(--adm-danger-border);
  color: var(--adm-danger-text);
}

.alert-line.level-warn {
  background: var(--adm-warn-bg);
  border-color: var(--adm-warn-border);
  color: var(--adm-warn-text);
}

.alert-dot {
  width: 8px;
  height: 8px;
  border-radius: 50%;
  flex-shrink: 0;
  background: currentColor;
}

.alert-text {
  flex: 1;
  line-height: 1.5;
}

.level-danger-text {
  color: var(--adm-danger-text);
}

.level-warn-text {
  color: var(--adm-warn-text);
}

.costs-tabs {
  background: var(--chat-popup-bg);
  border: 1px solid var(--chat-popup-border);
  border-radius: 10px;
  padding: 0 16px 16px;
}

.costs-tabs :deep(.el-tabs__header) {
  margin-bottom: 16px;
}

.card-head {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 12px;
  flex-wrap: wrap;
}

.card-title {
  font-size: 15px;
  font-weight: 600;
  color: var(--chat-layout-text);
}

.card-head-right {
  display: flex;
  align-items: center;
  gap: 8px;
}

.card-sub {
  font-size: 12px;
  font-weight: 400;
  color: var(--chat-source-muted);
}

/* 指标块：等宽均分，多行时也保持列对齐 */
.metrics {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(120px, 1fr));
  gap: 12px;
  margin-bottom: 14px;
}

.metric {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 4px;
  padding: 10px 8px;
  border-radius: 8px;
  background: var(--chat-source-bg);
  text-align: center;
}

.metric .k {
  font-size: 12px;
  color: var(--el-text-color-secondary);
}

.metric .v {
  font-size: 17px;
  font-weight: 600;
  color: var(--chat-layout-text);
}

.metric.highlight .v {
  color: var(--adm-danger-text);
}

.section-title {
  margin: 18px 0 10px;
  font-size: 13px;
  font-weight: 600;
  color: var(--chat-layout-text);
}

.sub-block {
  margin-top: 16px;
  padding-top: 14px;
  border-top: 1px solid var(--chat-popup-border);
}

.sub-head {
  display: flex;
  align-items: center;
  gap: 10px;
  margin-bottom: 10px;
  flex-wrap: wrap;
}

.sub-title {
  font-size: 13px;
  font-weight: 600;
  color: var(--chat-layout-text);
}

.inline-note {
  margin: 0 0 12px;
  font-size: 12px;
  line-height: 1.6;
}

.split-row {
  display: flex;
  flex-wrap: wrap;
  gap: 16px;
  padding: 10px 12px;
  margin-bottom: 12px;
  border-radius: 8px;
  background: var(--chat-source-bg);
  font-size: 12px;
}

.split-item {
  display: inline-flex;
  align-items: baseline;
  gap: 6px;
  flex: 1;
  min-width: 180px;
}

.split-item .k {
  color: var(--el-text-color-secondary);
}

.unit-price {
  margin: 14px 0 0;
  font-size: 11px;
  line-height: 1.6;
  color: var(--chat-source-muted);
}

/* 单价来源与降级说明：比单价行更弱化，避免与正文争层级 */
.price-note {
  margin: 4px 0 0;
  font-size: 11px;
  line-height: 1.6;
  color: var(--chat-source-muted);
  opacity: 0.85;
}

/* 月粒度只有 12 根柱子，横轴标签放得下，不再缩放 */
.trend-compact .trend-label {
  transform: none;
  font-size: 11px;
}

/* 趋势条 */
.trend {
  display: flex;
  align-items: flex-end;
  gap: 2px;
  height: 80px;
  padding-top: 4px;
}

.trend-col {
  flex: 1;
  min-width: 0;
  display: flex;
  flex-direction: column;
  justify-content: flex-end;
  align-items: center;
  height: 100%;
}

/* 悬停提示：自绘浮层，鼠标进入即出（不依赖浏览器原生 title 的 ~1s 延迟） */
.tip {
  position: relative;
}

.tip::after {
  content: attr(data-tip);
  position: absolute;
  left: 50%;
  bottom: calc(100% + 6px);
  transform: translateX(-50%);
  padding: 4px 8px;
  border-radius: 6px;
  font-size: 12px;
  line-height: 1.4;
  white-space: nowrap;
  color: var(--chat-popup-text);
  background: var(--chat-popup-bg);
  border: 1px solid var(--chat-popup-border);
  box-shadow: 0 4px 12px rgb(0 0 0 / 12%);
  opacity: 0;
  visibility: hidden;
  transition: opacity 0.12s ease 0s;
  pointer-events: none;
  z-index: 20;
}

.tip:hover::after {
  opacity: 1;
  visibility: visible;
}

/* 最右一格提示向左收，避免溢出卡片 */
.trend-col:last-child::after {
  left: auto;
  right: 0;
  transform: none;
}

.trend-bar {
  width: 100%;
  max-width: 18px;
  border-radius: 2px 2px 0 0;
  background: var(--el-color-info-light-3, #c8c9cc);
  transition: height 0.2s;
}

.trend-bar.bar-cost {
  background: var(--el-color-primary-light-3, #79bbff);
}

.trend-bar.bar-token {
  background: var(--el-color-primary-light-5, #a0cfff);
}

.trend-label {
  margin-top: 4px;
  font-size: 10px;
  color: var(--chat-source-muted);
  white-space: nowrap;
  transform: scale(0.9);
}

.expand-inner {
  padding: 4px 16px 8px 32px;
}

.empty-hint {
  padding: 18px 0;
  text-align: center;
  font-size: 13px;
  color: var(--chat-source-muted);
}

:deep(.is-clickable) {
  cursor: pointer;
}

:deep(.is-expanded-account) {
  cursor: pointer;
  background: var(--chat-source-bg);
}

.foot {
  margin-top: 16px;
  font-size: 12px;
  color: var(--el-text-color-secondary);
}
</style>
