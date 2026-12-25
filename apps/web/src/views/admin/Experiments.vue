<template>
  <div class="admin-page experiments-page">
    <div class="page-head">
      <div>
        <h2 class="page-title">模型实验台</h2>
      </div>
      <div class="head-actions">
        <el-button :loading="loading" @click="loadExperiments">刷新</el-button>
        <el-button type="primary" @click="openCreate">新建实验</el-button>
      </div>
    </div>

    <p v-if="adoptionState && adoptionState.traffic?.available !== true" class="page-env-banner" role="status"
      data-testid="traffic-global-off">
      线上自动分流未开启，仍可离线实验。
      <template v-if="adoptionState.traffic?.reason">后端说明：{{ adoptionState.traffic.reason }}</template>
      <template v-else>需由后端配置 {{ adoptionState.traffic?.env_switch || 'EXPERIMENT_TRAFFIC_ENABLED' }}=true
        后才可启用。</template>
    </p>

    <section class="routing-panel" data-testid="routing-panel" aria-label="默认聊天模型路由">
      <div class="routing-head">
        <div>
          <h3>默认聊天模型路由</h3>
          <p class="routing-sub">实验胜者需显式采纳后才会成为默认聊天路由；采纳或回滚只改变默认聊天路由，不会自动开始或停止线上实验分流。</p>
        </div>
        <div class="routing-actions">
          <el-button size="small" :loading="adoptionLoading" data-testid="adoption-refresh"
            @click="loadAdoption">刷新路由状态</el-button>
          <el-button v-if="adoptionState?.active && adoptionState.rollback?.available" size="small" type="warning" plain
            data-testid="rollback-adoption" :loading="rollbackLoading"
            :disabled="rollbackLoading || adopting || adoptionLoading"
            @click="rollbackDefaultRoute">一键回滚默认路由</el-button>
        </div>
      </div>
      <div v-if="adoptionLoading && !adoptionState" class="empty-hint" data-testid="adoption-loading">正在加载当前默认模型路由…
      </div>
      <div v-else-if="adoptionError && !adoptionState" class="error-box" role="alert" data-testid="adoption-error">
        {{ adoptionError }} <el-button link type="primary" data-testid="adoption-retry"
          @click="loadAdoption">重试</el-button>
      </div>
      <template v-else-if="adoptionState">
        <p v-if="adoptionError" class="routing-stale-warning" role="status" data-testid="adoption-stale">
          {{ adoptionError }}（下方为上次成功加载的信息）<el-button link type="primary" @click="loadAdoption">重试</el-button>
        </p>
        <div v-if="adoptionState.active" class="routing-current" data-testid="adoption-active">
          <div class="routing-item">
            <span>当前默认采用版本</span>
            <b data-testid="adoption-active-version">版本 v{{ adoptionState.active.adoption_id }}</b>
          </div>
          <div class="routing-item">
            <span>默认聊天路由模型</span>
            <b data-testid="adoption-active-model">{{ adoptionState.active.provider || '自动路由' }} / {{
              adoptionState.active.model }}<template v-if="adoptionState.active.prompt_version"> · prompt {{
                adoptionState.active.prompt_version }}</template></b>
          </div>
          <div class="routing-item">
            <span>来源实验</span>
            <b data-testid="adoption-active-source">{{ adoptionState.active.experiment_name }}（#{{
              adoptionState.active.experiment_id }} · 变体 #{{ adoptionState.active.variant_id }}）</b>
          </div>
          <div class="routing-item">
            <span>采用时间</span>
            <b data-testid="adoption-active-time">{{ formatTime(adoptionState.active.adopted_at) }}</b>
          </div>
          <div class="routing-item">
            <span>操作人</span>
            <b>{{ adoptionState.active.adopted_by?.username || '—' }}</b>
          </div>
        </div>
        <p v-else class="routing-empty" data-testid="adoption-empty">尚未采纳实验胜者；当前默认聊天路由沿用系统原默认模型。</p>
        <p v-if="adoptionState.active?.note" class="routing-note">采纳备注：{{ adoptionState.active.note }}</p>
        <p v-if="adoptionState.active ? adoptionState.rollback?.available : false" class="routing-rollback-hint"
          data-testid="rollback-target">
          可回滚到：{{ rollbackTargetText }}
        </p>
        <details v-if="adoptionState.history?.length" class="routing-history">
          <summary>采用审计记录（{{ adoptionState.history.length }}）</summary>
          <ul>
            <li v-for="row in adoptionState.history.slice(0, 8)" :key="row.adoption_id">
              <b>版本 v{{ row.adoption_id }}</b> · {{ adoptionStatusLabel(row.status) }} · {{ row.provider || '自动路由' }} /
              {{
                row.model }} ·
              {{ row.experiment_name }}（#{{ row.experiment_id }}）· {{ formatTime(row.adopted_at) }}<span
                v-if="row.ended_at">
                → 结束于 {{ formatTime(row.ended_at) }}</span>
            </li>
          </ul>
        </details>
      </template>
    </section>

    <div class="experiment-layout">
      <section class="experiment-list-panel">
        <div class="panel-head">
          <h3>实验记录</h3>
          <el-select v-model="statusFilter" placeholder="全部状态" clearable size="small" style="width: 140px"
            @change="loadExperiments">
            <el-option label="待运行" value="pending" />
            <el-option label="已完成" value="completed" />
            <el-option label="失败" value="failed" />
          </el-select>
        </div>
        <div v-if="loading" class="empty-hint">正在加载实验…</div>
        <div v-else-if="loadError" class="error-box" role="alert">
          {{ loadError }} <el-button link type="primary" @click="loadExperiments">重试</el-button>
        </div>
        <div v-else-if="experiments.length === 0" class="empty-state">
          <b>还没有模型实验</b>
          <p>选择任务类型与候选模型，用固定黄金集做一次离线评测。<br />实验结果只作为放量依据，不会自动切换线上流量。</p>
          <el-button type="primary" @click="openCreate">创建第一个实验</el-button>
        </div>
        <div v-else class="experiment-cards">
          <button v-for="exp in experiments" :key="exp.id" type="button" class="experiment-card"
            :class="{ active: selectedId === exp.id }" @click="selectExperiment(exp.id)">
            <div class="card-top">
              <b class="card-name">{{ exp.name }}</b>
              <el-tag size="small" :type="statusTag(exp.status)">{{ statusLabel(exp.status) }}</el-tag>
            </div>
            <div class="card-meta">
              <span>{{ exp.scene_label || sceneLabel(exp.scene) }}</span>
              <span>{{ exp.total_samples }} 条样本</span>
              <span>{{ exp.variants?.length || 0 }} 个候选</span>
            </div>
            <div class="card-bottom">
              <span class="gate-badge" :class="gateClass(exp)">{{ gateText(exp) }}</span>
              <span class="card-time">{{ formatTime(exp.created_at) }}</span>
            </div>
          </button>
        </div>
      </section>

      <section class="experiment-detail-panel">
        <div v-if="!detail && !detailLoading" class="detail-placeholder">
          <p>选择左侧实验查看对比结果，或新建一个实验。</p>
        </div>
        <div v-else-if="detailLoading" class="empty-hint">正在加载实验详情…</div>
        <div v-else-if="detailError" class="error-box" role="alert">
          {{ detailError }} <el-button link type="primary" @click="selectExperiment(selectedId!)">重试</el-button>
        </div>
        <template v-else-if="detail">
          <div class="detail-head">
            <div>
              <h3>{{ detail.name }}</h3>
              <p class="detail-desc">{{ detail.description || '未填写实验说明' }}</p>
            </div>
            <div class="detail-actions">
              <el-button v-if="detail.status === 'pending' || detail.status === 'failed'" type="primary"
                :loading="running" @click="runSelected">运行评测（{{ detail.total_samples }} 条）</el-button>
              <el-button v-if="detail.status === 'completed'" data-testid="adopt-winner"
                :type="isAdoptedWinner ? 'success' : 'primary'" plain :disabled="!canAdoptWinner || isAdoptedWinner"
                :loading="adopting" @click="adoptWinner">
                {{ isAdoptedWinner ? '已是默认聊天路由' : '采纳胜者为默认路由' }}
              </el-button>
              <el-button v-if="detail.status === 'completed'" data-testid="traffic-toggle"
                :type="detail.traffic_enabled ? 'warning' : 'success'"
                :disabled="!detail.traffic_enabled && !canEnableTraffic" :loading="togglingTraffic"
                @click="toggleTraffic">{{ detail.traffic_enabled ? '停止实验流量' : '按比例启用实验流量' }}</el-button>
              <el-button
                v-if="detail.status === 'pending' || detail.status === 'failed' || detail.status === 'completed'"
                type="danger" plain :loading="deleting" @click="removeSelected">删除</el-button>
            </div>
          </div>
          <p v-if="detail.status === 'completed'" class="traffic-switch-note" data-testid="traffic-switch-note">{{
            trafficSwitchNote }}</p>
          <p v-if="detail.traffic_available !== true" class="traffic-env-off" role="status"
            data-testid="traffic-env-off">{{ trafficAvailabilityText }}</p>

          <div class="meta-cards">
            <div><span>任务类型</span><b>{{ detail.scene_label || sceneLabel(detail.scene) }}</b></div>
            <div><span>样本 / 候选</span><b>{{ detail.total_samples }} / {{ detail.variants.length }}</b></div>
            <div><span>计划流量比例</span><b>{{ detail.traffic_ratio }}%</b></div>
            <div><span>启用时间</span><b>{{ detail.enabled_at ? formatTime(detail.enabled_at) : '立即（启用时记录）' }}</b></div>
            <div><span>门禁结论</span><b :class="gateClass(detail)">{{ gateText(detail) }}</b></div>
            <div>
              <span>当前流量</span>
              <b class="traffic-status" :class="`traffic-${trafficStatus.tone}`" data-testid="traffic-status">{{
                trafficStatus.label }}<template v-if="trafficStatus.detail">：{{ trafficStatus.detail }}</template></b>
            </div>
          </div>
          <p v-if="detail.traffic_note" class="traffic-note">{{ detail.traffic_note }}</p>
          <p v-if="detail.error_message" class="error-box">{{ detail.error_message }}</p>

          <div v-if="detail.status === 'completed'" class="gate-panel"
            :class="{ fail: detail.gate_result?.passed === false }">
            <div class="gate-head">
              <b>质量与成本门禁</b>
              <span>{{ detail.gate_result?.reason || detail.gate_reason || '等待门禁评估' }}</span>
            </div>
            <div v-if="detail.gate_result?.checks?.length" class="gate-checks">
              <div v-for="check in detail.gate_result.checks" :key="check.key" class="gate-check" :class="check.status">
                <span class="check-icon">{{ check.status === 'pass' ? '✓' : check.status === 'fail' ? '✕' : '—'
                }}</span>
                <b>{{ check.label }}</b>
                <span>实际 {{ formatMetric(check.actual) }} / 阈值 {{ check.op || '' }} {{ formatMetric(check.threshold)
                }}</span>
                <em>{{ check.status === 'pass' ? '达标' : check.status === 'fail' ? '未达标' : '数据不足' }}</em>
              </div>
            </div>
            <div v-if="detail.gate_result?.fallback_to_default" class="fallback-line">
              未达门禁：建议回落到默认模型 {{ detail.gate_result.fallback?.provider || fallbackProvider }} / {{
                detail.gate_result.fallback?.model || '默认模型' }}，不扩大实验流量。
            </div>
            <div v-else-if="detail.gate_result?.passed" class="pass-line">
              已达门禁，可按计划流量比例灰度；启用后由后端路由按会话/用户稳定分桶，随时可停止并回落默认模型。
            </div>
            <div v-if="detail.recommendation" class="recommendation-line">
              推荐候选：<b>{{ detail.recommendation.label || detail.recommendation.model }}</b>
              <span v-if="detail.recommendation.prompt_version">（提示词 {{ detail.recommendation.prompt_version }}）</span>
              · {{ detail.recommendation.reason }}
            </div>
          </div>

          <h4 class="section-title">候选模型对比</h4>
          <div class="table-wrap">
            <el-table :data="sortedVariants" stripe>
              <el-table-column label="候选模型" min-width="180">
                <template #default="{ row }">
                  <b>{{ row.label || row.model }}</b>
                  <div class="row-sub">{{ row.provider || '自动路由' }} · {{ row.model }}<span v-if="row.prompt_version"> ·
                      prompt {{ row.prompt_version }}</span></div>
                </template>
              </el-table-column>
              <el-table-column label="状态" width="96">
                <template #default="{ row }"><el-tag size="small" :type="statusTag(row.status)">{{
                  statusLabel(row.status) }}</el-tag></template>
              </el-table-column>
              <el-table-column label="通过率" width="96">
                <template #default="{ row }">{{ rateText(row.metrics?.pass_rate ?? variantPassRate(row)) }}</template>
              </el-table-column>
              <el-table-column label="通过/失败/错误" width="140">
                <template #default="{ row }">{{ row.passed_count }} / {{ row.failed_count }} / {{ row.error_count
                }}</template>
              </el-table-column>
              <el-table-column label="平均相似度" width="112">
                <template #default="{ row }">{{ metricOrDash(row.metrics?.avg_similarity, 3) }}</template>
              </el-table-column>
              <el-table-column label="P95 延迟" width="112">
                <template #default="{ row }">{{ msOrDash(row.metrics?.p95_latency_ms) }}</template>
              </el-table-column>
              <el-table-column label="平均延迟" width="112">
                <template #default="{ row }">{{ msOrDash(row.metrics?.avg_latency_ms ?? row.avg_latency_ms)
                }}</template>
              </el-table-column>
              <el-table-column label="Token / 估算成本" width="146">
                <template #default="{ row }">
                  {{ row.total_tokens ?? row.metrics?.total_tokens ?? '—' }}
                  <div class="row-sub">¥ {{ metricOrDash(row.estimated_cost ?? row.metrics?.estimated_cost, 4) }}</div>
                </template>
              </el-table-column>
            </el-table>
          </div>
          <div v-if="bestVariantId" class="recommend-badge">推荐候选：{{ recommendationName }}</div>

          <h4 class="section-title">逐样本评测明细</h4>
          <div v-if="!sortedVariants.some(v => (v.results || []).length)" class="empty-hint">
            运行实验后在这里查看每条样本的期望答案、实际回答与相似度。</div>
          <div v-else class="variant-results">
            <details v-for="variant in sortedVariants" :key="variant.id" class="variant-result-block"
              :open="variant.id === bestVariantId">
              <summary><b>{{ variant.label || variant.model }}</b> · {{ (variant.results || []).length }} 条样本 · 通过率 {{
                rateText(variant.metrics?.pass_rate ?? variantPassRate(variant)) }}</summary>
              <p v-if="variant.error_message" class="error-box">{{ variant.error_message }}</p>
              <div v-for="(result, idx) in variant.results || []" :key="idx" class="sample-result"
                :class="{ pass: result.passed === true, fail: result.passed === false, error: result.error }">
                <div class="sample-result-head">
                  <b>样本 #{{ result.sample_id ?? '—' }}</b>
                  <span class="result-status">{{ result.error ? '调用错误' : result.passed === true ? '通过' : result.passed
                    === false ?
                    '未通过' : '待评估' }}</span>
                  <span>相似度 {{ metricOrDash(result.similarity, 3) }} · {{ msOrDash(result.latency_ms) }}</span>
                </div>
                <p class="sample-question">{{ result.question || '—' }}</p>
                <div v-if="result.error" class="result-error">{{ result.error }}</div>
                <div class="result-compare">
                  <div><span>期望答案</span>
                    <pre>{{ result.expected_answer || '—' }}</pre>
                  </div>
                  <div><span>实际回答</span>
                    <pre>{{ result.actual_answer || '（空回答）' }}</pre>
                  </div>
                </div>
              </div>
            </details>
          </div>
        </template>
      </section>
    </div>

    <el-dialog v-model="createVisible" title="新建模型对比实验" width="640px" :close-on-click-modal="!creating">
      <el-form label-position="top" class="experiment-form">
        <div class="form-grid-2">
          <el-form-item label="实验名称（必填）">
            <el-input v-model="form.name" maxlength="160" show-word-limit placeholder="例如：知识问答 V4 Pro 质量对比" />
          </el-form-item>
          <el-form-item label="任务类型">
            <el-select v-model="form.scene" style="width: 100%">
              <el-option label="日志诊断" value="log_diagnosis" />
              <el-option label="截图识别" value="screenshot_ocr" />
              <el-option label="知识问答" value="knowledge_qa" />
            </el-select>
          </el-form-item>
        </div>
        <el-form-item label="实验说明（可选）">
          <el-input v-model="form.description" type="textarea" :rows="2" maxlength="500" placeholder="说明假设、比较目标、负责人等" />
        </el-form-item>
        <el-form-item label="候选模型（至少 1 个，可多选）">
          <el-select v-model="form.models" multiple filterable allow-create default-first-option
            placeholder="选择已配置模型，或输入模型标识后回车" style="width: 100%">
            <el-option v-for="model in availableModels" :key="model.value"
              :label="model.label + (model.is_mock ? '（演示）' : '')" :value="model.value" />
          </el-select>
          <div class="field-hint">同一请求只可选同一模型一次；比较提示词版本可创建不同实验或在变体 label 中区分（当前界面按模型对比）。默认模型：{{ defaultModelName ||
            '未配置'
          }}。当前真实可用模型 {{ availableModels.length }} 个。</div>
        </el-form-item>
        <div class="form-grid-4">
          <el-form-item label="样本数（最多20）">
            <el-input-number v-model="form.sampleCount" :min="1" :max="20" style="width: 100%" />
          </el-form-item>
          <el-form-item label="计划流量比例 (%)">
            <el-input-number v-model="form.trafficRatio" :min="0" :max="100" style="width: 100%" />
          </el-form-item>
          <el-form-item label="最低通过率 (%)">
            <el-input-number v-model="form.minPassRate" :min="1" :max="100" style="width: 100%" />
          </el-form-item>
          <el-form-item label="最大失败率 (%)">
            <el-input-number v-model="form.maxFailureRate" :min="0" :max="99" style="width: 100%" />
          </el-form-item>
        </div>
        <div class="form-grid-3">
          <el-form-item label="P95 延迟上限 (ms，可选)">
            <el-input-number v-model="form.maxP95LatencyMs" :min="1" :max="600000" :value-on-clear="null"
              controls-position="right" style="width: 100%" />
          </el-form-item>
          <el-form-item label="每样本成本上限 (¥，可选)">
            <el-input-number v-model="form.maxCostPerSample" :min="0" :max="100000" :precision="4"
              :value-on-clear="null" controls-position="right" style="width: 100%" />
          </el-form-item>
          <el-form-item label="基线通过率 (%)（可选）">
            <el-input-number v-model="form.baselinePassRate" :min="0" :max="100" :value-on-clear="null"
              controls-position="right" style="width: 100%" />
          </el-form-item>
        </div>
        <el-form-item label="计划启用时间（可选；否则仅在手动启用时记录）">
          <input v-model="form.enabledLocal" type="datetime-local" class="native-datetime" aria-label="计划启用时间" />
        </el-form-item>
        <p v-if="formError" class="error-box" role="alert">{{ formError }}</p>
        <p class="field-hint">创建后先离线运行并评估门禁；门禁通过前不会启用实验流量。若调用真实模型会产生 API 费用。</p>
      </el-form>
      <template #footer>
        <el-button :disabled="creating" @click="createVisible = false">取消</el-button>
        <el-button type="primary" :loading="creating" @click="submitCreate">创建实验</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<script setup lang="ts">
import { computed, onMounted, reactive, ref } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { adminApi, type ModelOption } from '@/api/admin'
import {
  adoptExperimentWinner,
  createExperiment,
  deleteExperiment,
  getAdoptionState,
  getExperiment,
  listExperiments,
  rollbackAdoption,
  runExperiment,
  setExperimentTraffic,
  type AdoptableWinner,
  type ExperimentAdoptionState,
  type ModelExperiment,
  type ExperimentStatus,
} from '@/api/experiments'

const loading = ref(false)
const loadError = ref('')
const statusFilter = ref('')
const experiments = ref<ModelExperiment[]>([])
const selectedId = ref<number | null>(null)
const detail = ref<ModelExperiment | null>(null)
const detailLoading = ref(false)
const detailError = ref('')
const running = ref(false)
const togglingTraffic = ref(false)
const deleting = ref(false)
const deletingId = ref<number | null>(null)
const availableModels = ref<ModelOption[]>([])
const adoptionState = ref<ExperimentAdoptionState | null>(null)
const adoptionLoading = ref(false)
const adoptionError = ref('')
const adopting = ref(false)
const rollbackLoading = ref(false)

function errorMessage(error: any): string {
  const detailVal = error?.response?.data?.detail
  if (typeof detailVal === 'string') return detailVal
  if (Array.isArray(detailVal)) return detailVal.map((item: any) => item?.msg || JSON.stringify(item)).join('；')
  return error?.message || '未知错误'
}
function sceneLabel(scene: string): string {
  return ({ log_diagnosis: '日志诊断', screenshot_ocr: '截图识别', knowledge_qa: '知识问答' } as Record<string, string>)[scene] || scene
}
function statusLabel(status: string): string {
  return ({ pending: '待运行', running: '运行中', completed: '已完成', failed: '失败', passed: '通过', error: '错误' } as Record<string, string>)[status] || status
}
function statusTag(status: string): 'primary' | 'success' | 'warning' | 'danger' | 'info' {
  if (status === 'completed' || status === 'passed') return 'success'
  if (status === 'running' || status === 'pending') return 'warning'
  if (status === 'failed' || status === 'error') return 'danger'
  return 'info'
}
function gateText(exp: ModelExperiment): string {
  if (exp.status !== 'completed') return '尚未评估'
  const passed = exp.gate_result?.passed ?? exp.gate_passed
  if (passed === true) return '门禁通过'
  if (passed === false) return '门禁未通过'
  return '门禁数据不足'
}
function gateClass(exp: ModelExperiment): string {
  if (exp.status !== 'completed') return 'not-ready'
  const passed = exp.gate_result?.passed ?? exp.gate_passed
  return passed === true ? 'ok' : passed === false ? 'bad' : 'warn'
}
function rateText(value: any): string {
  if (value === null || value === undefined || Number.isNaN(Number(value))) return '—'
  return `${(Number(value) * 100).toFixed(1)}%`
}
function metricOrDash(value: any, digits = 2): string {
  if (value === null || value === undefined || Number.isNaN(Number(value))) return '—'
  return Number(value).toFixed(digits)
}
function variantPassRate(variant: any): number | null {
  const passed = Number(variant.passed_count || 0)
  const failed = Number(variant.failed_count || 0)
  const denom = passed + failed
  return denom > 0 ? passed / denom : null
}
function msOrDash(value: any): string {
  if (value === null || value === undefined || Number.isNaN(Number(value))) return '—'
  return `${Math.round(Number(value))} ms`
}
function formatMetric(value: any): string {
  if (value === null || value === undefined) return '—'
  if (typeof value === 'number') return Number.isInteger(value) ? String(value) : value.toFixed(3)
  return String(value)
}
function formatTime(value: string | null): string {
  if (!value) return '—'
  const date = new Date(value)
  return Number.isNaN(date.getTime()) ? value : date.toLocaleString('zh-CN')
}
type TrafficTone = 'active' | 'pending' | 'off'
interface TrafficDescriptor { label: string; detail: string; tone: TrafficTone }
/**
 * 灰度是否真正生效以后端 traffic_state / traffic_effective 为准，而不是仅看计划开关
 * traffic_enabled。后端 traffic_state 为 disabled/blocked/scheduled/active；此外
 * 路由解析对 traffic_ratio=0 的实验不会分流（此时后端 traffic_state 仍可能为 active）。
 */
function trafficMeta(exp: ModelExperiment | null): TrafficDescriptor {
  if (!exp) return { label: '未启用', detail: '', tone: 'off' }
  const fields = exp as ModelExperiment & { traffic_state?: string | null; traffic_effective?: boolean | null }
  const state = fields.traffic_state || ''
  const effective = fields.traffic_effective
  const ratio = Number(exp.traffic_ratio)
  const envOff = fields.traffic_available === false || fields.traffic_state === 'disabled'
  if (!exp.traffic_enabled) {
    return {
      label: '未启用',
      detail: envOff ? '线上自动分流未开启，仅离线评测，不参与线上流量' : '仅离线评测，不参与线上流量',
      tone: 'off',
    }
  }
  if (fields.traffic_available === false) {
    const reason = typeof exp.traffic_blocked_reason === 'string' ? exp.traffic_blocked_reason.trim() : ''
    return {
      label: '已启用未生效',
      detail: reason || '线上自动分流未开启（traffic_available=false），后端暂不分流',
      tone: 'pending',
    }
  }
  if (!Number.isFinite(ratio) || ratio <= 0) {
    return {
      label: '已启用未生效',
      detail: Number.isFinite(ratio) ? `计划流量比例为 ${ratio}%，后端不会分流` : '计划流量比例无效，后端不会分流',
      tone: 'pending',
    }
  }
  if (state === 'blocked') {
    const backendReason = typeof exp.traffic_blocked_reason === 'string' ? exp.traffic_blocked_reason.trim() : ''
    const detail = backendReason || (
      exp.status !== 'completed'
        ? '实验尚未完成，后端暂不路由流量'
        : (exp.gate_result?.passed === false || exp.gate_passed === false)
          ? '门禁未通过，后端暂不路由流量'
          : '未满足后端灰度条件，暂不分流'
    )
    return { label: '已启用未生效', detail, tone: 'pending' }
  }
  if (state === 'scheduled') {
    return {
      label: '已启用未生效',
      detail: exp.enabled_at
        ? `尚未到计划启用时间（${formatTime(exp.enabled_at)}）`
        : '尚未到计划启用时间（未记录生效时间）',
      tone: 'pending',
    }
  }
  if (state === 'disabled') {
    return { label: '已启用未生效', detail: '后端流量状态为停用，暂不分流', tone: 'pending' }
  }
  if ((state === 'active' || !state) && (effective === true || (state === 'active' && effective !== false))) {
    return { label: '生效中', detail: `按 ${ratio}% 计划比例灰度分流`, tone: 'active' }
  }
  if (effective === false) {
    return { label: '已启用未生效', detail: '后端标记尚未实际生效（traffic_effective=false），暂不分流', tone: 'pending' }
  }
  if (state) {
    return { label: '已启用未生效', detail: `后端流量状态为 ${state}，尚未生效`, tone: 'pending' }
  }
  return { label: '已启用未生效', detail: '后端未返回生效状态，无法确认已生效，暂不视为分流', tone: 'pending' }
}
/** 仅当后端明确返回 traffic_available=true 才允许开启；缺省/加载失败一律 fail-closed。 */
const trafficEnvAvailable = computed(() => detail.value?.traffic_available === true)
const canEnableTraffic = computed(() => {
  if (!detail.value) return false
  if (!trafficEnvAvailable.value) return false
  const passed = detail.value.gate_result?.passed ?? detail.value.gate_passed
  return detail.value.status === 'completed' && passed === true
})
const trafficStatus = computed<TrafficDescriptor>(() => trafficMeta(detail.value))
const trafficAvailabilityText = computed(() => {
  const exp = detail.value
  if (!exp || exp.traffic_available === true) return ''
  if (exp.traffic_available === false) {
    const reason = typeof exp.traffic_blocked_reason === 'string' ? exp.traffic_blocked_reason.trim() : ''
    const switchName = exp.traffic_env_switch || 'EXPERIMENT_TRAFFIC_ENABLED'
    return `线上自动分流未开启，仍可离线实验。${reason ? `后端说明：${reason}` : `如需开启须由后端配置 ${switchName}=true。`}`
  }
  return '尚未确认线上自动分流是否开启（后端未返回 traffic_available），本页不会启用实验流量；离线评测仍可使用。'
})
const trafficSwitchNote = computed(() => {
  if (!detail.value) return ''
  if (detail.value.traffic_enabled) {
    if (trafficStatus.value.tone === 'active') {
      return '后端灰度开关 traffic_enabled=true，按钮为「停止实验流量」；当前已实际生效。'
    }
    return `后端灰度开关 traffic_enabled=true，按钮仍为「停止实验流量」；当前尚未实际分流（${trafficStatus.value.label}：${trafficStatus.value.detail}），可点击按钮停止该计划。`
  }
  const disabledHint = canEnableTraffic.value
    ? ''
    : (trafficEnvAvailable.value ? '（当前不满足启用条件，按钮禁用）' : '（线上自动分流未开启，按钮禁用，仍可离线实验）')
  return `后端灰度开关 traffic_enabled=false，按钮为「按比例启用实验流量」${disabledHint}；当前未启用（仅离线评测）。`
})
const sortedVariants = computed(() => {
  return [...(detail.value?.variants || [])].sort((a, b) => Number(variantPassRate(b) ?? -1) - Number(variantPassRate(a) ?? -1))
})
const bestVariantId = computed(() => detail.value?.recommendation?.variant_id || null)
const recommendationName = computed(() => {
  const rec = detail.value?.recommendation
  return rec ? `${rec.label || rec.model}（${rec.model}）` : ''
})
const defaultModelName = computed(() => availableModels.value.find(model => model.isDefault)?.label || '')
const fallbackProvider = computed(() => detail.value?.gate_result?.fallback?.provider || '默认')

/* ---- 默认聊天路由：采纳 / 回滚 ---- */
const adoptableEntry = computed<AdoptableWinner | null>(() => {
  const exp = detail.value
  if (!exp || exp.status !== 'completed') return null
  return adoptionState.value?.adoptable?.find(item => item.experiment_id === exp.id) || null
})
const isAdoptedWinner = computed(() => {
  const entry = adoptableEntry.value
  const active = adoptionState.value?.active
  if (!entry) return false
  if (active) return active.experiment_id === entry.experiment_id && active.variant_id === entry.variant_id
  return entry.is_active === true
})
const canAdoptWinner = computed(() => {
  return !!detail.value && detail.value.status === 'completed' && !!adoptableEntry.value
    && !isAdoptedWinner.value && !!adoptionState.value
})
const rollbackTargetText = computed(() => {
  const state = adoptionState.value
  if (!state?.active || !state.rollback?.available) return ''
  const view = state.rollback
  if (view.target_kind === 'adoption' && view.target) {
    const target = view.target
    return `版本 v${target.adoption_id}（${target.provider || '自动路由'} / ${target.model}，来源实验「${target.experiment_name}」#${target.experiment_id}）`
  }
  if (view.target_kind === 'baseline') {
    const prev: any = state.active.previous || {}
    const model = (typeof prev.model === 'string' && prev.model) || view.target?.model || ''
    if (model) {
      const provider = (typeof prev.provider === 'string' && prev.provider) || view.target?.provider || '默认提供方'
      return `采纳前的系统默认路由（${provider} / ${model}）`
    }
    return '采纳前的系统默认路由（基线配置）'
  }
  return '—'
})
function adoptionStatusLabel(status: string): string {
  if (status === 'active') return '生效中'
  if (status === 'superseded') return '已被新版本取代'
  if (status === 'rolled_back') return '已回滚'
  return status || '—'
}

async function loadModels() {
  try {
    const { data } = await adminApi.getAvailableModels()
    availableModels.value = data.models || []
  } catch {
    availableModels.value = []
  }
}

let adoptionRequestSeq = 0
/** 读取后端真实的默认路由采用状态；失败时保留上次成功值并明确暴露错误，绝不在前端伪造。 */
async function loadAdoption() {
  const seq = ++adoptionRequestSeq
  adoptionLoading.value = true
  adoptionError.value = ''
  try {
    const data = await getAdoptionState()
    if (seq !== adoptionRequestSeq) return
    adoptionState.value = data
  } catch (error: any) {
    if (seq !== adoptionRequestSeq) return
    adoptionError.value = '加载默认模型路由状态失败：' + errorMessage(error)
  } finally {
    if (seq === adoptionRequestSeq) adoptionLoading.value = false
  }
}

async function adoptWinner() {
  if (adopting.value) return
  const target = detail.value
  const entry = adoptableEntry.value
  if (!target || !entry || !canAdoptWinner.value) {
    ElMessage.warning('仅已完成、通过质量门禁且有有效胜者的实验可采纳为默认聊天路由')
    return
  }
  try {
    await ElMessageBox.confirm(
      `确认将实验「${target.name}」的胜者 ${entry.provider || '自动路由'} / ${entry.model}（变体 #${entry.variant_id}）采纳为默认聊天模型路由？\n\n`
      + '影响：采纳后，默认聊天请求将改用该模型路由；旧默认路由会被保留用于回滚。\n'
      + '不会自动开启线上实验流量，也不会开始、停止或修改已有实验分流计划。',
      '采纳为默认聊天路由',
      { type: 'warning', confirmButtonText: '确认采纳', cancelButtonText: '取消' },
    )
  } catch {
    return
  }
  adopting.value = true
  try {
    const res = await adoptExperimentWinner(target.id, { confirm: true, variant_id: entry.variant_id })
    const previousActive = adoptionState.value?.active
    if (adoptionState.value) {
      const history = [...(adoptionState.value.history || [])]
        .map(row => (previousActive && row.adoption_id === previousActive.adoption_id && res.unchanged !== true
          ? { ...row, ...(res.unchanged === false && res.adoption.adoption_id !== row.adoption_id ? { status: 'superseded' as const } : {}) }
          : row))
      if (!history.some(row => row.adoption_id === res.adoption.adoption_id)) history.unshift(res.adoption)
      adoptionState.value = {
        ...adoptionState.value,
        active: res.active ?? res.adoption,
        history,
        adoptable: adoptionState.value.adoptable.map(item => ({
          ...item,
          is_active: item.experiment_id === res.adoption.experiment_id && item.variant_id === res.adoption.variant_id,
        })),
      }
    }
    if (res.unchanged) {
      ElMessage.info(res.message || '该实验胜者已是当前生效的默认聊天路由，无需重复采纳')
    } else {
      ElMessage.success(res.message || '已采纳实验胜者为默认聊天路由（不会自动开启线上实验流量）')
    }
    await loadAdoption()
  } catch (error: any) {
    ElMessage.error('采纳为默认模型路由失败：' + errorMessage(error))
  } finally {
    adopting.value = false
  }
}

async function rollbackDefaultRoute() {
  if (rollbackLoading.value || adopting.value) return
  const active = adoptionState.value?.active
  if (!active || !adoptionState.value?.rollback?.available) return
  const targetText = rollbackTargetText.value
  try {
    await ElMessageBox.confirm(
      `确认将当前默认聊天模型路由（版本 v${active.adoption_id}：${active.provider || '自动路由'} / ${active.model}）回滚到 ${targetText}？\n\n`
      + '影响：回滚后，默认聊天请求将改用恢复后的路由，本次采用版本记为已回滚。\n'
      + '回滚只作用于默认聊天路由，不会自动开始或停止线上实验流量。',
      '回滚默认模型路由',
      { type: 'warning', confirmButtonText: '确认回滚', cancelButtonText: '取消' },
    )
  } catch {
    return
  }
  rollbackLoading.value = true
  try {
    const res = await rollbackAdoption()
    if (adoptionState.value) {
      const history = [...(adoptionState.value.history || [])].map(row => {
        if (row.adoption_id === res.rolled_back.adoption_id) return { ...row, ...res.rolled_back, status: 'rolled_back' as const }
        if (res.active && row.adoption_id === res.active.adoption_id) return { ...row, ...res.active, status: 'active' as const }
        return row
      })
      adoptionState.value = {
        ...adoptionState.value,
        active: res.active,
        rollback: res.rollback,
        history,
        adoptable: adoptionState.value.adoptable.map(item => ({
          ...item,
          is_active: !!res.active && item.experiment_id === res.active.experiment_id && item.variant_id === res.active.variant_id,
        })),
      }
    }
    ElMessage.success(res.message || '已回滚默认聊天模型路由（不会自动开始或停止线上实验流量）')
    await loadAdoption()
  } catch (error: any) {
    ElMessage.error('回滚默认模型路由失败：' + errorMessage(error))
  } finally {
    rollbackLoading.value = false
  }
}

async function loadExperiments() {
  loading.value = true
  loadError.value = ''
  try {
    const data = await listExperiments(statusFilter.value || undefined)
    experiments.value = data.items || []
    if (selectedId.value && !experiments.value.some(exp => exp.id === selectedId.value)) {
      selectedId.value = null
      detail.value = null
    }
  } catch (error: any) {
    loadError.value = '加载实验失败：' + errorMessage(error)
  } finally {
    loading.value = false
  }
}

async function selectExperiment(id: number) {
  selectedId.value = id
  detailLoading.value = true
  detailError.value = ''
  try {
    detail.value = await getExperiment(id)
  } catch (error: any) {
    detailError.value = '加载实验详情失败：' + errorMessage(error)
  } finally {
    detailLoading.value = false
  }
}

async function refreshDetail(showError = true) {
  if (selectedId.value == null) return
  try {
    detail.value = await getExperiment(selectedId.value)
  } catch (error: any) {
    if (showError) ElMessage.error('刷新实验失败：' + errorMessage(error))
  }
}

async function runSelected() {
  if (!detail.value || running.value) return
  running.value = true
  try {
    detail.value = await runExperiment(detail.value.id)
    ElMessage.success('实验运行完成')
    await loadExperiments()
  } catch (error: any) {
    ElMessage.error('实验运行失败：' + errorMessage(error))
    await refreshDetail(false)
  } finally {
    running.value = false
  }
}

async function toggleTraffic() {
  if (!detail.value || togglingTraffic.value) return
  const enable = !detail.value.traffic_enabled
  if (enable) {
    if (detail.value.traffic_available !== true) {
      ElMessage.error('无法启用线上实验流量：线上自动分流未开启，仍可离线实验')
      return
    }
    try {
      await ElMessageBox.confirm(
        `确认让「${detail.value.name}」按 ${detail.value.traffic_ratio}% 比例接管对应任务流量？门禁通过且达到启用时间后才生效，可随时停止并回落默认模型。`,
        '启用实验流量',
        { type: 'warning', confirmButtonText: '确认启用', cancelButtonText: '取消' },
      )
    } catch {
      return
    }
  }
  togglingTraffic.value = true
  try {
    const updated = await setExperimentTraffic(detail.value.id, enable)
    detail.value = updated
    const savedTraffic = trafficMeta(updated)
    ElMessage.success(
      !enable
        ? '实验流量已停止'
        : savedTraffic.tone === 'active'
          ? '实验流量已生效'
          : `实验流量开关已开启，但当前尚未生效：${savedTraffic.detail}`,
    )
    await loadExperiments()
  } catch (error: any) {
    ElMessage.error('切换实验流量失败：' + errorMessage(error))
    await refreshDetail(false)
  } finally {
    togglingTraffic.value = false
  }
}

async function removeSelected() {
  if (!detail.value || deleting.value) return
  const target = detail.value
  try {
    await ElMessageBox.confirm(`确认删除实验「${target.name}」及其评测结果？`, '删除实验', {
      type: 'warning', confirmButtonText: '删除', cancelButtonText: '取消',
    })
  } catch {
    return
  }
  deleting.value = true
  deletingId.value = target.id
  try {
    await deleteExperiment(target.id)
    ElMessage.success('实验已删除')
    if (selectedId.value === target.id) {
      selectedId.value = null
      detail.value = null
    }
    await loadExperiments()
  } catch (error: any) {
    ElMessage.error('删除失败：' + errorMessage(error))
  } finally {
    deleting.value = false
    deletingId.value = null
  }
}

/* ---- 新建实验 ---- */
const createVisible = ref(false)
const creating = ref(false)
const formError = ref('')
const form = reactive({
  name: '',
  description: '',
  scene: 'knowledge_qa',
  models: [] as string[],
  sampleCount: 5,
  trafficRatio: 10,
  minPassRate: 80,
  maxFailureRate: 20,
  maxP95LatencyMs: null as number | null,
  maxCostPerSample: null as number | null,
  baselinePassRate: null as number | null,
  enabledLocal: '',
})

function openCreate() {
  formError.value = ''
  form.name = ''
  form.description = ''
  form.scene = 'knowledge_qa'
  const preset = availableModels.value.filter(model => !model.is_mock)
  form.models = preset.length
    ? (availableModels.value.find(model => model.isDefault) ? [availableModels.value.find(model => model.isDefault)!.value] : [preset[0].value])
    : []
  form.sampleCount = 5
  form.trafficRatio = 10
  form.minPassRate = 80
  form.maxFailureRate = 20
  form.maxP95LatencyMs = null
  form.maxCostPerSample = null
  form.baselinePassRate = null
  form.enabledLocal = ''
  createVisible.value = true
  if (!availableModels.value.length) void loadModels()
}

async function submitCreate() {
  if (creating.value) return
  formError.value = ''
  const name = form.name.trim()
  if (!name) { formError.value = '请填写实验名称'; return }
  const models = [...new Set(form.models.map(item => String(item || '').trim()).filter(Boolean))]
  if (!models.length) { formError.value = '请至少选择一个候选模型'; return }
  if (models.length > 5) { formError.value = '一次实验最多比较 5 个候选模型'; return }
  if (!Number.isInteger(form.sampleCount) || form.sampleCount < 1 || form.sampleCount > 20) {
    formError.value = '样本数必须为 1–20 的整数'; return
  }
  if (!Number.isInteger(form.trafficRatio) || form.trafficRatio < 0 || form.trafficRatio > 100) {
    formError.value = '流量比例必须为 0–100 的整数'; return
  }
  let enabledAt: string | null = null
  if (form.enabledLocal) {
    const parsed = new Date(form.enabledLocal)
    if (Number.isNaN(parsed.getTime())) { formError.value = '计划启用时间格式无效'; return }
    enabledAt = parsed.toISOString()
  }
  creating.value = true
  try {
    const created = await createExperiment({
      name,
      description: form.description.trim() || undefined,
      scene: form.scene,
      models,
      sample_count: form.sampleCount,
      traffic_ratio: form.trafficRatio,
      enabled_at: enabledAt,
      min_pass_rate: Number(form.minPassRate) / 100,
      max_failure_rate: Number(form.maxFailureRate) / 100,
      max_p95_latency_ms: form.maxP95LatencyMs || null,
      max_cost_per_sample: form.maxCostPerSample ?? null,
      baseline_pass_rate: form.baselinePassRate == null ? null : Number(form.baselinePassRate) / 100,
    })
    createVisible.value = false
    ElMessage.success('实验已创建，可点击运行评测')
    await loadExperiments()
    await selectExperiment(created.id)
  } catch (error: any) {
    formError.value = '创建失败：' + errorMessage(error)
  } finally {
    creating.value = false
  }
}

onMounted(async () => {
  await Promise.all([loadModels(), loadExperiments(), loadAdoption()])
})
</script>

<style scoped>
.experiments-page {
  display: flex;
  flex-direction: column;
  gap: 14px;
}

.page-head {
  display: flex;
  justify-content: space-between;
  align-items: flex-start;
  gap: 16px;
  flex-wrap: wrap;
  margin-bottom: 0;
}

.head-actions {
  display: flex;
  gap: 8px;
  flex-shrink: 0;
}

.experiment-layout {
  display: grid;
  grid-template-columns: 320px minmax(0, 1fr);
  gap: 16px;
  align-items: start;
}

.experiment-list-panel,
.experiment-detail-panel {
  background: var(--chat-popup-bg);
  border: 1px solid var(--chat-popup-border);
  border-radius: 12px;
  padding: 14px;
  min-width: 0;
}

.experiment-detail-panel {
  min-height: 300px;
}

.panel-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  margin-bottom: 12px;
}

.panel-head h3 {
  margin: 0;
  font-size: 15px;
  color: var(--chat-layout-text);
}

.experiment-cards {
  display: flex;
  flex-direction: column;
  gap: 8px;
  max-height: calc(100vh - 240px);
  overflow-y: auto;
  padding-right: 2px;
}

.experiment-card {
  text-align: left;
  border: 1px solid var(--chat-popup-border);
  border-radius: 10px;
  padding: 11px 12px;
  background: var(--adm-page-bg, #f8f9fb);
  cursor: pointer;
  display: flex;
  flex-direction: column;
  gap: 7px;
  color: inherit;
  transition: border-color .15s, box-shadow .15s, background .15s;
}

.experiment-card:hover {
  border-color: #409eff;
}

.experiment-card.active {
  border-color: #409eff;
  box-shadow: 0 0 0 2px rgba(64, 158, 255, .16);
  background: var(--chat-popup-bg);
}

.experiment-card:focus-visible {
  outline: 2px solid #409eff;
  outline-offset: 2px;
}

.card-top {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 8px;
}

.card-name {
  font-size: 14px;
  line-height: 1.4;
  color: var(--chat-layout-text);
  word-break: break-word;
}

.card-meta {
  display: flex;
  flex-wrap: wrap;
  gap: 4px 10px;
  font-size: 12px;
  color: #909399;
}

.card-bottom {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  font-size: 12px;
}

.card-time {
  color: #909399;
  font-variant-numeric: tabular-nums;
  white-space: nowrap;
}

.gate-badge {
  font-weight: 600;
}

.gate-badge.ok,
.ok {
  color: #10b981;
}

.gate-badge.bad,
.bad {
  color: #f56c6c;
}

.gate-badge.warn,
.warn {
  color: #e6a23c;
}

.gate-badge.not-ready {
  color: #909399;
}

.empty-state {
  display: flex;
  flex-direction: column;
  align-items: center;
  text-align: center;
  padding: 34px 12px;
  gap: 8px;
  color: var(--chat-sidebar-section, #909399);
  font-size: 13px;
  line-height: 1.6;
}

.empty-state b {
  font-size: 15px;
  color: var(--chat-layout-text);
}

.empty-state p {
  margin: 0 0 6px;
}

.detail-placeholder {
  min-height: 240px;
  display: flex;
  align-items: center;
  justify-content: center;
  color: #909399;
  font-size: 13px;
  padding: 24px;
  text-align: center;
}

.detail-head {
  display: flex;
  justify-content: space-between;
  align-items: flex-start;
  gap: 14px;
  flex-wrap: wrap;
  margin-bottom: 14px;
}

.detail-head h3 {
  margin: 0 0 4px;
  font-size: 18px;
  color: var(--chat-layout-text);
}

.detail-desc {
  margin: 0;
  font-size: 13px;
  line-height: 1.5;
  color: #909399;
  white-space: pre-wrap;
  overflow-wrap: anywhere;
}

.detail-actions {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}

.meta-cards {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 8px;
  margin-bottom: 12px;
}

.meta-cards>div {
  padding: 9px 10px;
  border-radius: 8px;
  border: 1px solid var(--chat-popup-border);
  display: flex;
  flex-direction: column;
  gap: 3px;
  min-width: 0;
}

.meta-cards span {
  font-size: 12px;
  color: #909399;
}

.meta-cards b {
  font-size: 13px;
  color: var(--chat-layout-text);
  overflow-wrap: anywhere;
}

.meta-cards b.traffic-status.traffic-active {
  color: #529b2e;
}

.meta-cards b.traffic-status.traffic-pending {
  color: #b88230;
}

.meta-cards b.traffic-status.traffic-off {
  color: #909399;
}

.traffic-switch-note {
  margin: -4px 0 12px;
  padding: 8px 10px;
  border-radius: 6px;
  font-size: 12px;
  line-height: 1.6;
  color: var(--chat-sidebar-nav-text, #606266);
  background: var(--adm-page-bg, #f5f7fa);
  overflow-wrap: anywhere;
}

.traffic-env-off {
  margin: -6px 0 12px;
  padding: 8px 10px;
  border-radius: 6px;
  font-size: 12px;
  line-height: 1.6;
  color: #8a5a00;
  background: #fdf6ec;
  border: 1px solid #f5dab1;
  overflow-wrap: anywhere;
}

.page-env-banner {
  margin: 0;
  padding: 9px 12px;
  border-radius: 8px;
  font-size: 13px;
  line-height: 1.6;
  color: #8a5a00;
  background: #fdf6ec;
  border: 1px solid #f5dab1;
  overflow-wrap: anywhere;
}

.routing-panel {
  background: var(--chat-popup-bg);
  border: 1px solid var(--chat-popup-border);
  border-radius: 12px;
  padding: 13px 14px;
  display: flex;
  flex-direction: column;
  gap: 9px;
}

.routing-head {
  display: flex;
  justify-content: space-between;
  align-items: flex-start;
  gap: 12px;
  flex-wrap: wrap;
}

.routing-head h3 {
  margin: 0 0 3px;
  font-size: 15px;
  color: var(--chat-layout-text);
}

.routing-sub {
  margin: 0;
  font-size: 12px;
  line-height: 1.6;
  color: #909399;
}

.routing-actions {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  flex-shrink: 0;
}

.routing-current {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(190px, 1fr));
  gap: 8px;
}

.routing-item {
  display: flex;
  flex-direction: column;
  gap: 3px;
  padding: 8px 10px;
  border-radius: 8px;
  border: 1px solid var(--chat-popup-border);
  min-width: 0;
}

.routing-item span {
  font-size: 12px;
  color: #909399;
}

.routing-item b {
  font-size: 13px;
  line-height: 1.5;
  color: var(--chat-layout-text);
  overflow-wrap: anywhere;
}

.routing-empty {
  margin: 0;
  font-size: 13px;
  line-height: 1.6;
  color: var(--chat-sidebar-section, #909399);
}

.routing-note,
.routing-rollback-hint {
  margin: 0;
  font-size: 12px;
  line-height: 1.6;
  color: #606266;
  overflow-wrap: anywhere;
}

.routing-stale-warning {
  margin: 0;
  padding: 7px 10px;
  border-radius: 6px;
  font-size: 12px;
  line-height: 1.6;
  color: #8a5a00;
  background: #fdf6ec;
  overflow-wrap: anywhere;
}

.routing-history {
  font-size: 12px;
  line-height: 1.6;
  color: #606266;
}

.routing-history summary {
  cursor: pointer;
  color: var(--chat-layout-text);
}

.routing-history ul {
  margin: 6px 0 0;
  padding-left: 18px;
  display: flex;
  flex-direction: column;
  gap: 3px;
}

.traffic-note {
  margin: 0 0 12px;
  padding: 8px 10px;
  border-radius: 6px;
  font-size: 12px;
  line-height: 1.6;
  color: #606266;
  background: var(--adm-page-bg, #f5f7fa);
}

.error-box {
  margin: 8px 0;
  padding: 9px 11px;
  border-radius: 6px;
  background: #fef0f0;
  color: #f56c6c;
  font-size: 13px;
  line-height: 1.5;
  overflow-wrap: anywhere;
}

.gate-panel {
  border: 1px solid #b3e19d;
  background: #f0f9eb;
  border-radius: 10px;
  padding: 12px;
  margin-bottom: 14px;
  color: #529b2e;
  font-size: 13px;
  line-height: 1.6;
}

.gate-panel.fail {
  border-color: #fab6b6;
  background: #fef0f0;
  color: #f56c6c;
}

.gate-head {
  display: flex;
  flex-wrap: wrap;
  justify-content: space-between;
  gap: 4px 14px;
  margin-bottom: 6px;
}

.gate-checks {
  display: flex;
  flex-direction: column;
  gap: 4px;
  margin: 6px 0;
}

.gate-check {
  display: flex;
  flex-wrap: wrap;
  gap: 4px 8px;
  align-items: baseline;
  padding: 4px 6px;
  border-radius: 5px;
  background: rgba(255, 255, 255, .55);
  color: #303133;
}

.gate-check.pass .check-icon {
  color: #529b2e;
}

.gate-check.fail .check-icon {
  color: #f56c6c;
}

.gate-check.fail {
  background: rgba(245, 108, 108, .08);
}

.gate-check em {
  margin-left: auto;
  font-style: normal;
  font-weight: 600;
}

.gate-check.pass em {
  color: #529b2e;
}

.gate-check.fail em {
  color: #f56c6c;
}

.fallback-line {
  margin-top: 6px;
  font-weight: 500;
}

.pass-line {
  margin-top: 6px;
}

.recommendation-line {
  margin-top: 6px;
  color: var(--chat-layout-text);
}

.section-title {
  margin: 16px 0 8px;
  font-size: 14px;
  color: var(--chat-layout-text);
}

.table-wrap {
  overflow-x: auto;
}

.row-sub {
  font-size: 12px;
  color: #909399;
  line-height: 1.4;
  overflow-wrap: anywhere;
}

.recommend-badge {
  display: inline-block;
  margin-top: 8px;
  padding: 4px 10px;
  border-radius: 12px;
  font-size: 12px;
  color: #529b2e;
  background: #f0f9eb;
}

.variant-results {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.variant-result-block {
  border: 1px solid var(--chat-popup-border);
  border-radius: 8px;
  padding: 9px 11px;
}

.variant-result-block summary {
  cursor: pointer;
  font-size: 13px;
  color: var(--chat-layout-text);
}

.sample-result {
  margin-top: 10px;
  padding: 10px;
  border-radius: 6px;
  border-left: 3px solid #909399;
  background: var(--adm-page-bg, #f8f9fb);
  font-size: 12px;
}

.sample-result.pass {
  border-left-color: #10b981;
}

.sample-result.fail {
  border-left-color: #f56c6c;
}

.sample-result.error {
  border-left-color: #e6a23c;
}

.sample-result-head {
  display: flex;
  flex-wrap: wrap;
  gap: 4px 10px;
  align-items: baseline;
  color: #606266;
  margin-bottom: 5px;
}

.result-status {
  font-weight: 600;
}

.sample-result.pass .result-status {
  color: #529b2e;
}

.sample-result.fail .result-status {
  color: #f56c6c;
}

.sample-result.error .result-status {
  color: #e6a23c;
}

.sample-question {
  margin: 0 0 7px;
  color: var(--chat-layout-text);
  line-height: 1.5;
  overflow-wrap: anywhere;
}

.result-error {
  margin-bottom: 6px;
  padding: 6px 8px;
  border-radius: 4px;
  background: #fdf6ec;
  color: #b88230;
  overflow-wrap: anywhere;
}

.result-compare {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 8px;
}

.result-compare>div {
  min-width: 0;
}

.result-compare span {
  display: block;
  margin-bottom: 3px;
  color: #909399;
}

.result-compare pre {
  margin: 0;
  padding: 7px 8px;
  border-radius: 4px;
  background: var(--chat-popup-bg);
  color: var(--chat-layout-text);
  white-space: pre-wrap;
  overflow-wrap: anywhere;
  font-family: inherit;
  max-height: 180px;
  overflow: auto;
  line-height: 1.55;
}

.form-grid-2 {
  display: grid;
  grid-template-columns: 1.4fr 1fr;
  gap: 0 14px;
}

.form-grid-4 {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 0 10px;
}

.form-grid-3 {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 0 10px;
}

.field-hint {
  margin: 4px 0 0;
  font-size: 12px;
  line-height: 1.5;
  color: #909399;
  overflow-wrap: anywhere;
}

.native-datetime {
  width: 100%;
  height: 32px;
  border: 1px solid #dcdfe6;
  border-radius: 4px;
  padding: 0 9px;
  font-size: 13px;
  color: #606266;
  background: transparent;
  box-sizing: border-box;
}

.native-datetime:focus {
  outline: none;
  border-color: #409eff;
}

@media (max-width: 1100px) {
  .experiment-layout {
    grid-template-columns: 260px minmax(0, 1fr);
  }

  .meta-cards {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
}

@media (max-width: 820px) {
  .experiment-layout {
    grid-template-columns: 1fr;
  }

  .experiment-cards {
    max-height: none;
  }

  .form-grid-4,
  .form-grid-3,
  .form-grid-2 {
    grid-template-columns: 1fr;
  }

  .result-compare {
    grid-template-columns: 1fr;
  }
}
</style>
