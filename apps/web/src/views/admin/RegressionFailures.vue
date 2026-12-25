<template>
  <div class="admin-page failure-page" :class="{ embedded: props.embedded }">
    <div v-if="!props.embedded" class="page-head">
      <div>
        <h2 class="page-title">失败归因工作台</h2>
      </div>
    </div>

    <div class="failure-toolbar">
      <el-input v-model="filters.run_id" placeholder="回归 Run ID" clearable style="width: 240px"
        @keyup.enter="applyFilters" />
      <el-select v-model="filters.stage" placeholder="失败阶段" clearable style="width: 140px" @change="applyFilters">
        <el-option label="检索阶段" value="retrieval" />
        <el-option label="生成阶段" value="generation" />
        <el-option label="未知阶段" value="unknown" />
      </el-select>
      <el-select v-model="filters.status" placeholder="处理状态" clearable style="width: 130px" @change="applyFilters">
        <el-option v-for="item in statusOptions" :key="item.code" :label="item.label" :value="item.code" />
      </el-select>
      <el-select v-model="filters.cause_code" placeholder="归因标签" clearable style="width: 160px" @change="applyFilters">
        <el-option v-for="item in causeOptions" :key="item.code" :label="item.label" :value="item.code" />
      </el-select>
      <el-button type="primary" @click="applyFilters">查询</el-button>
      <el-button :loading="loading" @click="reload">刷新</el-button>
      <el-button type="warning" :disabled="!selectedIds.length" :loading="rerunning" @click="doRerun">
        批量重跑选中（{{ selectedIds.length }}）
      </el-button>
    </div>

    <div class="failure-summary">
      <span>共 <b>{{ total }}</b> 条失败样本</span>
      <span>本页已选 <b>{{ selectedIds.length }}</b> 条</span>
      <span>本页已归因 <b>{{ pageTriaged }}</b> / {{ items.length }}</span>
      <span class="failure-boundary">重跑范围仅限勾选项；同步执行后由后端回写结果，不会伪造通过；未执行或未知时只保留请求记录。</span>
    </div>

    <div class="table-wrap">
      <el-table :data="items" v-loading="loading" stripe row-key="id" @selection-change="onSelectionChange">
        <el-table-column type="selection" width="46" :selectable="isRowSelectable" />
        <el-table-column prop="id" label="ID" width="70" />
        <el-table-column prop="run_id" label="回归 Run" min-width="190" show-overflow-tooltip />
        <el-table-column label="样本" width="82">
          <template #default="{ row }">#{{ row.sample_id ?? '—' }}</template>
        </el-table-column>
        <el-table-column label="阶段" width="92">
          <template #default="{ row }">
            <el-tag size="small" :type="row.stage === 'retrieval' ? 'warning' : 'info'">{{ stageLabel(row.stage)
            }}</el-tag>
          </template>
        </el-table-column>
        <el-table-column prop="question" label="问题" min-width="220" show-overflow-tooltip>
          <template #default="{ row }">{{ row.question || '—' }}</template>
        </el-table-column>
        <el-table-column label="归因" width="140">
          <template #default="{ row }">
            <el-tag v-if="row.cause_code" size="small"
              :type="row.cause_code === 'service_error' ? 'warning' : 'danger'">{{ causeLabel(row.cause_code)
              }}</el-tag>
            <span v-else class="muted">待归因</span>
          </template>
        </el-table-column>
        <el-table-column label="状态" width="100">
          <template #default="{ row }">
            <el-tag size="small" :type="statusTag(row.status)">{{ statusLabel(row.status) }}</el-tag>
          </template>
        </el-table-column>
        <el-table-column label="模型" width="150" show-overflow-tooltip>
          <template #default="{ row }">{{ row.model || '未知模型' }}</template>
        </el-table-column>
        <el-table-column label="操作" width="150" fixed="right">
          <template #default="{ row }">
            <el-button link type="primary" @click="openDetail(row.id)">对比与归因</el-button>
          </template>
        </el-table-column>
      </el-table>
      <div v-if="!loading && items.length === 0" class="empty-hint">当前筛选暂无回归失败样本。若刚完成回归，请点击刷新从回归记录回填。</div>
      <div class="conv-pager">
        <el-pagination background layout="slot, prev, pager, next, sizes" :total="total" :page-size="filters.page_size"
          :page-sizes="[10, 20, 50]" :current-page="filters.page" @size-change="onSizeChange"
          @current-change="onPageChange">
          <span class="pager-total">共 {{ total }} 条</span>
        </el-pagination>
      </div>
    </div>

    <el-drawer v-model="detailVisible" title="失败样本 · 对比与归因" size="760px" @closed="onDetailClosed">
      <div v-if="detailLoading" class="detail-loading">正在加载证据…</div>
      <div v-else-if="detailError" class="detail-error" role="alert">
        {{ detailError }} <el-button link type="primary" @click="reloadDetail">重试</el-button>
      </div>
      <div v-else-if="detail" class="failure-detail">
        <div class="meta-grid">
          <div><span>失败案例</span><b>#{{ detail.id }} · {{ runId(detail) }}</b></div>
          <div><span>样本</span><b>{{ detail.sample_id ? '#' + detail.sample_id : '—' }}</b></div>
          <div><span>阶段</span><b>{{ stageLabel(detail.stage) }}</b></div>
          <div><span>模型版本</span><b>{{ detail.model || detail.session?.model || '未知模型' }}</b></div>
          <div><span>检索/流水线</span><b>{{ detail.pipeline_version || detail.trace?.pipeline_version || '—' }}</b></div>
          <div><span>知识库版本</span><b>{{ detail.kb_version || detail.trace?.kb_version || '—' }}</b></div>
          <div><span>提示词版本</span><b>{{ detail.prompt_version || detail.trace?.prompt_version || '—' }}</b></div>
          <div><span>Trace</span><b>{{ detail.trace_id || detail.trace?.id || '—' }}</b></div>
        </div>
        <div class="question-line"><span>问题</span>
          <p>{{ detail.question || detail.sample?.question || '—' }}</p>
        </div>

        <h4 class="section-title">标准答案 vs 实际回答</h4>
        <p class="diff-legend"><i class="legend-changed"></i> 高亮为差异内容；仅展示文本差异，不包含思考过程。</p>
        <div class="compare-grid">
          <div class="compare-pane">
            <div class="pane-head">标准答案 <small>{{ detail.expected_answer || detail.sample?.expected_answer ? '' :
              '（未配置标准答案）' }}</small></div>
            <p class="compare-text"><template v-for="(part, idx) in diff.expected" :key="'e' + idx"><mark
                  v-if="part.changed" class="diff-changed">{{ part.text }}</mark><span v-else>{{ part.text
                  }}</span></template><span v-if="!diff.expected.length" class="muted">—</span></p>
            <div class="expected-note">期望结论：{{ detail.expected_conclusion || detail.sample?.expected_conclusion || '—'
            }} ·
              失败详情期望：{{ detail.expected || '—' }}</div>
          </div>
          <div class="compare-pane">
            <div class="pane-head">实际回答 <small>{{ detail.actual_conclusion || detail.trace?.conclusion ? '结论：' +
              (detail.actual_conclusion || detail.trace?.conclusion) : '' }}</small></div>
            <p class="compare-text"><template v-for="(part, idx) in diff.actual" :key="'a' + idx"><mark
                  v-if="part.changed" class="diff-changed">{{ part.text }}</mark><span v-else>{{ part.text
                  }}</span></template><span v-if="!diff.actual.length" class="muted">—</span></p>
          </div>
        </div>

        <h4 class="section-title">命中知识</h4>
        <div v-if="knowledgeHits.length" class="knowledge-hits">
          <div v-for="(hit, idx) in knowledgeHits" :key="idx" class="hit-card">
            <b>#{{ idx + 1 }} {{ hit.title || hit.doc_title || ('文档 #' + (hit.doc_id ?? '—')) }}</b>
            <span v-if="hit.section || hit.section_title" class="hit-section">{{ hit.section || hit.section_title
            }}</span>
            <span v-if="hit.score != null" class="hit-score">score {{ Number(hit.score).toFixed(3) }}</span>
            <p v-if="hit.text || hit.content">{{ hit.text || hit.content }}</p>
          </div>
        </div>
        <div v-else class="empty-block">未命中任何知识条目。请核对是知识缺失、检索未召回，还是样本期望本身需要修订。</div>

        <h4 class="section-title">人工归因与处置</h4>
        <el-form label-position="top" class="attribution-form">
          <div class="form-row">
            <el-form-item label="归因标签">
              <el-select v-model="form.cause_code" placeholder="选择失败原因" style="width: 240px">
                <el-option v-for="item in causeOptions" :key="item.code" :label="item.label" :value="item.code" />
              </el-select>
            </el-form-item>
            <el-form-item label="处理状态">
              <el-select v-model="form.status" style="width: 180px">
                <el-option v-for="item in statusOptions" :key="item.code" :label="item.label" :value="item.code" />
              </el-select>
            </el-form-item>
            <el-form-item label="负责人用户 ID（可选）">
              <el-input-number v-model="form.assigned_to" :min="1" :max="2147483647" :value-on-clear="null"
                controls-position="right" />
            </el-form-item>
          </div>
          <el-form-item label="归因说明">
            <el-input v-model="form.cause_note" type="textarea" :rows="3" maxlength="2000" show-word-limit
              placeholder="说明判断依据、修复建议或待核问题；不要写凭据/个人信息。" />
          </el-form-item>
          <div class="form-actions">
            <el-button type="primary" :loading="saving" @click="saveAttribution">保存归因</el-button>
            <el-button :disabled="saving" @click="detailVisible = false">关闭</el-button>
            <el-button type="warning" plain :loading="rerunning" @click="rerunSingle">只重跑本失败项</el-button>
          </div>
          <p v-if="rerunSummary" class="rerun-link" :class="{ 'rerun-executed': rerunSummary.executed }">{{
            rerunSummary.text }}</p>
          <p v-if="rerunLimitation" class="rerun-limitation">{{ rerunLimitation }}</p>
        </el-form>
      </div>
    </el-drawer>
  </div>
</template>

<script setup lang="ts">
import { computed, onMounted, reactive, ref } from 'vue'
import { ElMessage } from 'element-plus'
import {
  getRegressionFailure,
  getRegressionFailureOptions,
  listRegressionFailures,
  requestFailureRerun,
  updateRegressionFailure,
  type FailureOption,
  type RerunResponse,
  type RegressionFailureCase,
  type RegressionFailureDetail,
} from '@/api/regressionFailures'
import { diffText } from '@/utils/textDiff'

const props = defineProps<{ embedded?: boolean }>()

type RerunOutcome = RerunResponse & {
  total_samples?: number
  passed?: number
  failed?: number
  results?: unknown[]
  samples?: unknown[]
  cases?: unknown[]
  run?: Record<string, unknown> | null
  replay_mode?: string | null
  limitations?: string | null
}

const FALLBACK_CAUSES: FailureOption[] = [
  { code: 'sample_revision', label: '样本需修订' },
  { code: 'knowledge_missing', label: '知识缺失' },
  { code: 'retrieval_error', label: '检索错误' },
  { code: 'model_regression', label: '模型缺陷' },
  { code: 'service_error', label: '临时服务错误' },
  { code: 'unknown', label: '未知/待定' },
]
const FALLBACK_STATUSES: FailureOption[] = [
  { code: 'open', label: '待归因' },
  { code: 'triaged', label: '已归因' },
  { code: 'fixed', label: '已修复' },
  { code: 'ignored', label: '已忽略' },
]
const causeOptions = ref<FailureOption[]>(FALLBACK_CAUSES)
const statusOptions = ref<FailureOption[]>(FALLBACK_STATUSES)
const loading = ref(false)
const items = ref<RegressionFailureCase[]>([])
const total = ref(0)
const filters = reactive({ run_id: '', stage: '', status: '', cause_code: '', page: 1, page_size: 20 })
const selectedIds = ref<number[]>([])
const rerunning = ref(false)

const pageTriaged = computed(() => items.value.filter(item => !!item.cause_code).length)

function errorMessage(error: any): string {
  const detail = error?.response?.data?.detail
  if (typeof detail === 'string') return detail
  if (Array.isArray(detail)) return detail.map((item: any) => item?.msg || JSON.stringify(item)).join('；')
  return error?.message || '未知错误'
}

function stageLabel(stage: string): string {
  if (stage === 'retrieval') return '检索阶段'
  if (stage === 'generation') return '生成阶段'
  return stage || '未知阶段'
}
function causeLabel(code: string | null): string {
  return causeOptions.value.find(item => item.code === code)?.label || code || '待归因'
}
function statusLabel(status: string): string {
  return statusOptions.value.find(item => item.code === status)?.label || status
}
function statusTag(status: string): 'danger' | 'warning' | 'info' | 'success' | 'primary' {
  if (status === 'open') return 'danger'
  if (status === 'triaged') return 'warning'
  if (status === 'fixed') return 'success'
  return 'info'
}
function runId(detail: RegressionFailureDetail): string {
  return detail.run_id.length > 24 ? `${detail.run_id.slice(0, 24)}…` : detail.run_id
}

async function loadOptions() {
  try {
    const data = await getRegressionFailureOptions()
    if (Array.isArray(data.cause_codes) && data.cause_codes.length) causeOptions.value = data.cause_codes
    if (Array.isArray(data.statuses) && data.statuses.length) statusOptions.value = data.statuses
  } catch {
    // 选项失败用内置枚举继续工作，列表仍可独立使用
  }
}

async function load() {
  loading.value = true
  try {
    const params: Record<string, any> = { page: filters.page, page_size: filters.page_size }
    for (const key of ['run_id', 'stage', 'status', 'cause_code'] as const) {
      const value = filters[key].trim?.() ?? filters[key]
      if (value) params[key] = value
    }
    const data = await listRegressionFailures(params)
    items.value = data.items || []
    total.value = data.total || 0
    selectedIds.value = []
  } catch (error: any) {
    ElMessage.error('加载失败归因清单失败：' + errorMessage(error))
  } finally {
    loading.value = false
  }
}

function reload() { void load() }
function applyFilters() { filters.page = 1; void load() }
function onSelectionChange(rows: RegressionFailureCase[]) { selectedIds.value = rows.map(row => row.id) }
function isRowSelectable(row: RegressionFailureCase): boolean { return row.status !== 'ignored' }
function onPageChange(page: number) { filters.page = page; void load() }
function onSizeChange(size: number) { filters.page_size = size; filters.page = 1; void load() }

const detailVisible = ref(false)
const detailLoading = ref(false)
const detailError = ref('')
const detail = ref<RegressionFailureDetail | null>(null)
const detailId = ref<number | null>(null)
const saving = ref(false)
const lastRerunResponse = ref<RerunOutcome | null>(null)
const form = reactive<{ cause_code: string; cause_note: string; status: string; assigned_to: number | null }>({
  cause_code: '', cause_note: '', status: 'open', assigned_to: null,
})

const rerunSummary = computed<{ executed: boolean; text: string } | null>(() => {
  const runId = detail.value?.rerun_run_id
  if (!runId) return null
  const result = lastRerunResponse.value
  if (!result || result.rerun_run_id !== runId || result.executed !== true) {
    return { executed: false, text: `最近重跑请求：${runId}（请求记录不代表已经执行或通过）` }
  }
  const resultLabel = result.status === 'passed'
    ? '通过'
    : result.status === 'failed'
      ? '未通过'
      : (result.status || '未知')
  const counts: string[] = []
  if (typeof result.passed === 'number') counts.push(`通过 ${result.passed}`)
  if (typeof result.failed === 'number') counts.push(`未通过 ${result.failed}`)
  const countText = counts.length ? `；${counts.join('，')}` : ''
  return {
    executed: true,
    text: `最近重跑结果：${runId}（已执行；结果：${resultLabel}${countText}）`,
  }
})
const rerunLimitation = computed(() => {
  const runId = detail.value?.rerun_run_id
  const result = lastRerunResponse.value
  if (!runId || !result || result.rerun_run_id !== runId || result.executed !== true) return ''
  return result.limitations || ''
})

const diff = computed(() => {
  if (!detail.value) return { expected: [], actual: [] }
  const exp = detail.value.expected_answer || detail.value.sample?.expected_answer || detail.value.expected || ''
  const act = detail.value.actual || detail.value.actual_answer || detail.value.actual_conclusion || ''
  return diffText(String(exp || ''), String(act || ''))
})

const knowledgeHits = computed<Array<Record<string, any>>>(() => {
  if (!detail.value) return []
  const candidateLists = [
    detail.value.hit_knowledge,
    detail.value.trace?.kb_candidates?.candidates,
    detail.value.trace?.kb_candidates,
  ]
  for (const list of candidateLists) {
    if (Array.isArray(list)) return list.filter((item): item is Record<string, any> => !!item && typeof item === 'object')
  }
  return []
})

async function loadDetail() {
  if (detailId.value == null) return
  detailLoading.value = true
  detailError.value = ''
  try {
    detail.value = await getRegressionFailure(detailId.value)
    form.cause_code = detail.value.cause_code || ''
    form.cause_note = detail.value.cause_note || ''
    form.status = detail.value.status || 'open'
    form.assigned_to = detail.value.assigned_to ?? null
  } catch (error: any) {
    detailError.value = '加载失败：' + errorMessage(error)
  } finally {
    detailLoading.value = false
  }
}
function openDetail(id: number) {
  detailId.value = id
  detail.value = null
  detailVisible.value = true
  void loadDetail()
}
function reloadDetail() { void loadDetail() }
function onDetailClosed() { detail.value = null; detailId.value = null; detailError.value = '' }

async function saveAttribution() {
  if (detailId.value == null || saving.value) return
  if (!form.cause_code.trim()) {
    ElMessage.warning('请先选择归因标签')
    return
  }
  if (form.status === 'ignored' && !form.cause_note.trim()) {
    ElMessage.warning('标记为已忽略时请填写原因')
    return
  }
  saving.value = true
  try {
    const previousStatus = detail.value?.status || 'open'
    const payload: {
      cause_code: string
      note: string
      assigned_to: number | null
      status?: string
    } = {
      cause_code: form.cause_code,
      note: form.cause_note.trim(),
      assigned_to: form.assigned_to ?? null,
    }
    // 状态未变化时不传 status：后端会在已有归因标签且仍为 open 时自动流转到 triaged。
    if (form.status !== previousStatus) payload.status = form.status
    const saved = await updateRegressionFailure(detailId.value, payload)
    detail.value = saved
    if (saved?.status) form.status = saved.status
    ElMessage.success('归因已保存')
    await load()
  } catch (error: any) {
    ElMessage.error('保存失败：' + errorMessage(error))
  } finally {
    saving.value = false
  }
}

function reportRerun(result: Awaited<ReturnType<typeof requestFailureRerun>>) {
  if (result.executed === true) {
    ElMessage.success(result.message || '失败样本重跑已执行，请查看重跑结果')
  } else {
    ElMessage.warning(result.message || '重跑请求已记录，但执行器尚未接入；未执行回归、未修改归因状态')
  }
}

async function doRerun() {
  if (!selectedIds.value.length || rerunning.value) return
  rerunning.value = true
  try {
    const ids = [...selectedIds.value]
    const result = await requestFailureRerun(ids) as RerunOutcome
    lastRerunResponse.value = result
    reportRerun(result)
    await load()
    if (detailVisible.value && detailId.value != null && ids.includes(detailId.value)) await loadDetail()
  } catch (error: any) {
    ElMessage.error('重跑请求失败：' + errorMessage(error))
  } finally {
    rerunning.value = false
  }
}

async function rerunSingle() {
  if (detailId.value == null || rerunning.value) return
  rerunning.value = true
  try {
    const result = await requestFailureRerun([detailId.value]) as RerunOutcome
    lastRerunResponse.value = result
    reportRerun(result)
    await load()
    await loadDetail()
  } catch (error: any) {
    ElMessage.error('重跑请求失败：' + errorMessage(error))
  } finally {
    rerunning.value = false
  }
}

onMounted(async () => {
  await loadOptions()
  await load()
})
</script>

<style scoped>
.failure-page.embedded {
  padding: 0;
}

.failure-toolbar {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 10px;
  margin-bottom: 12px;
}

.failure-summary {
  display: flex;
  flex-wrap: wrap;
  gap: 8px 20px;
  align-items: center;
  margin-bottom: 12px;
  padding: 10px 14px;
  border-radius: 8px;
  background: var(--chat-popup-bg);
  border: 1px solid var(--chat-popup-border);
  font-size: 13px;
  color: var(--chat-layout-text);
}

.failure-summary b {
  font-variant-numeric: tabular-nums;
}

.failure-boundary {
  flex: 1 1 320px;
  color: #b88230;
  font-size: 12px;
  line-height: 1.5;
}

.table-wrap {
  background: var(--chat-popup-bg);
  border: 1px solid var(--chat-popup-border);
  border-radius: 10px;
  padding: 12px;
  overflow-x: auto;
}

.conv-pager {
  display: flex;
  justify-content: flex-end;
  margin-top: 12px;
}

.pager-total {
  margin-right: 10px;
  color: var(--chat-sidebar-section, #909399);
  font-size: 13px;
}

.muted {
  color: #909399;
}

.detail-loading,
.empty-block {
  padding: 24px 12px;
  text-align: center;
  color: #909399;
  font-size: 13px;
}

.detail-error {
  padding: 12px;
  border-radius: 6px;
  background: #fef0f0;
  color: #f56c6c;
}

.failure-detail {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.meta-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 8px 14px;
  padding: 12px;
  border-radius: 8px;
  background: var(--adm-page-bg, #f5f7fa);
}

.meta-grid>div {
  display: flex;
  flex-direction: column;
  gap: 2px;
  min-width: 0;
}

.meta-grid span {
  font-size: 12px;
  color: #909399;
}

.meta-grid b {
  font-size: 13px;
  color: var(--chat-layout-text, #303133);
  overflow-wrap: anywhere;
  font-weight: 500;
}

.question-line {
  display: flex;
  gap: 12px;
  padding: 10px 12px;
  border-radius: 8px;
  border: 1px solid var(--chat-popup-border);
}

.question-line span {
  flex: 0 0 42px;
  font-size: 12px;
  color: #909399;
  padding-top: 2px;
}

.question-line p {
  margin: 0;
  white-space: pre-wrap;
  overflow-wrap: anywhere;
  line-height: 1.6;
  color: var(--chat-layout-text, #303133);
}

.section-title {
  margin: 10px 0 0;
  font-size: 14px;
  color: var(--chat-layout-text, #303133);
}

.diff-legend {
  margin: 0;
  font-size: 12px;
  color: #909399;
}

.legend-changed {
  display: inline-block;
  width: 10px;
  height: 10px;
  margin-right: 4px;
  border-radius: 2px;
  background: #fde2e2;
  border: 1px solid #f56c6c;
  vertical-align: -1px;
}

.compare-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 10px;
}

.compare-pane {
  min-width: 0;
  border: 1px solid var(--chat-popup-border);
  border-radius: 8px;
  overflow: hidden;
}

.pane-head {
  padding: 8px 10px;
  font-size: 13px;
  font-weight: 600;
  background: var(--adm-page-bg, #f5f7fa);
  color: var(--chat-layout-text, #303133);
}

.pane-head small {
  display: block;
  margin-top: 2px;
  font-size: 12px;
  font-weight: 400;
  color: #909399;
}

.compare-text {
  margin: 0;
  padding: 10px;
  min-height: 90px;
  max-height: 260px;
  overflow: auto;
  white-space: pre-wrap;
  overflow-wrap: anywhere;
  font-family: ui-monospace, SFMono-Regular, Consolas, monospace;
  font-size: 12px;
  line-height: 1.7;
  color: var(--chat-layout-text, #303133);
}

.diff-changed {
  padding: 0 1px;
  border-radius: 2px;
  background: #fde2e2;
  color: #c45656;
}

.expected-note {
  padding: 8px 10px;
  border-top: 1px dashed var(--chat-popup-border);
  font-size: 12px;
  line-height: 1.5;
  color: #909399;
  overflow-wrap: anywhere;
}

.knowledge-hits {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.hit-card {
  padding: 10px;
  border: 1px solid var(--chat-popup-border);
  border-radius: 8px;
  font-size: 13px;
  line-height: 1.6;
}

.hit-card b {
  color: var(--chat-layout-text, #303133);
}

.hit-section {
  margin-left: 8px;
  color: #606266;
}

.hit-score {
  margin-left: 8px;
  color: #409eff;
  font-variant-numeric: tabular-nums;
}

.hit-card p {
  margin: 6px 0 0;
  white-space: pre-wrap;
  overflow-wrap: anywhere;
  color: var(--chat-sidebar-nav-text, #606266);
  max-height: 160px;
  overflow: auto;
}

.attribution-form {
  padding: 12px;
  border: 1px solid var(--chat-popup-border);
  border-radius: 8px;
}

.form-row {
  display: flex;
  flex-wrap: wrap;
  gap: 0 16px;
}

.form-actions {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}

.rerun-link {
  margin: 10px 0 0;
  font-size: 12px;
  color: #b88230;
  overflow-wrap: anywhere;
}

.rerun-link.rerun-executed {
  color: #529b2e;
}

.rerun-limitation {
  margin: 4px 0 0;
  font-size: 12px;
  line-height: 1.5;
  color: #909399;
  overflow-wrap: anywhere;
}

@media (max-width: 700px) {

  .compare-grid,
  .meta-grid {
    grid-template-columns: 1fr;
  }
}
</style>
