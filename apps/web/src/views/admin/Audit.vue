<template>
  <div class="admin-page audit-page">
    <div class="page-head">
      <h2 class="page-title">内容审核</h2>
    </div>

    <el-tabs v-model="activeTab" class="audit-tabs">
      <!-- Bug 案例审核 -->
      <el-tab-pane label="Bug 案例" name="bugs">
        <div class="audit-table-wrap">
          <el-table :data="bugCases" stripe v-loading="bugsLoading">
            <el-table-column prop="id" label="ID" width="60" />
            <el-table-column prop="title" label="标题" min-width="160" />
            <el-table-column prop="severity" label="严重程度" width="90">
              <template #default="{ row }">
                <el-tag :type="severityTag(row.severity)" size="small">{{ row.severity || '—' }}</el-tag>
              </template>
            </el-table-column>
            <el-table-column prop="module" label="模块" width="100"><template #default="{ row }">{{ row.module || '—' }}</template></el-table-column>
            <el-table-column prop="root_cause" label="根因" min-width="160"><template #default="{ row }">{{ row.root_cause || '—' }}</template></el-table-column>
            <el-table-column prop="confidence" label="置信度" width="80">
              <template #default="{ row }">{{ row.confidence != null ? (row.confidence * 100).toFixed(0) + '%' : '—' }}</template>
            </el-table-column>
            <el-table-column prop="created_at" label="创建时间" width="170">
              <template #default="{ row }">{{ formatTime(row.created_at) }}</template>
            </el-table-column>
          </el-table>
          <div v-if="!bugsLoading && bugCases.length === 0" class="empty-hint">暂无 Bug 案例</div>
        </div>
      </el-tab-pane>

      <!-- 规则管理 -->
      <el-tab-pane label="诊断规则" name="rules">
        <div class="tab-header">
          <span class="tab-hint">
            规则按「匹配词是解析分类（classification）的子串」触发，每条事件最多命中一条规则。
            解析器只会产出
            <code>oom / timeout / filesystem / memory / panic / io_error / failure / unknown</code>
            这 8 个分类，因此匹配词落在这 8 个词之外的规则永远不会命中——下表已按此标注。
          </span>
          <el-button size="small" @click="fetchRules" :loading="rulesLoading">刷新</el-button>
        </div>
        <div class="audit-table-wrap">
          <el-table :data="rules" stripe v-loading="rulesLoading">
            <el-table-column prop="name" label="规则名称" min-width="150" />
            <el-table-column prop="match" label="匹配分类词" width="150">
              <template #default="{ row }"><code>{{ row.match || '—' }}</code></template>
            </el-table-column>
            <el-table-column label="是否可能命中" width="120">
              <template #default="{ row }">
                <el-tag :type="isRuleReachable(row.match) ? 'success' : 'info'" size="small">
                  {{ isRuleReachable(row.match) ? '可命中' : '永不命中' }}
                </el-tag>
              </template>
            </el-table-column>
            <el-table-column prop="suggestion" label="触发后的建议" min-width="260">
              <template #default="{ row }">{{ row.suggestion || '—' }}</template>
            </el-table-column>
          </el-table>
          <div v-if="!rulesLoading && rules.length === 0" class="empty-hint">暂无诊断规则</div>
        </div>
      </el-tab-pane>

      <!-- 知识自进化审核 -->
      <el-tab-pane label="知识自进化审核" name="drafts">
        <div class="tab-header">
          <span class="tab-hint">
            用户标记「已解决」后自动蒸馏出的知识库候选，审核通过后才会进入检索。
            通过时若黄金集里有样本依赖该文档，对应样本会被标记为「待复核」（不会自动作废），需到「黄金集回归」页人工确认。
          </span>
          <el-button size="small" @click="fetchDrafts" :loading="draftsLoading">刷新</el-button>
        </div>
        <div class="audit-table-wrap">
          <el-table :data="drafts" stripe v-loading="draftsLoading">
            <el-table-column prop="title" label="候选标题" min-width="180" />
            <el-table-column prop="symptom" label="现象" min-width="150">
              <template #default="{ row }">{{ row.symptom || '—' }}</template>
            </el-table-column>
            <el-table-column prop="log_keywords" label="日志关键词" min-width="150">
              <template #default="{ row }">{{ (row.log_keywords || []).join('、') || '—' }}</template>
            </el-table-column>
            <el-table-column prop="confidence" label="置信度" width="80">
              <template #default="{ row }">{{ row.confidence != null ? (row.confidence * 100).toFixed(0) + '%' : '—' }}</template>
            </el-table-column>
            <el-table-column prop="quality_score" label="质量分" width="80">
              <template #default="{ row }">{{ row.quality_score != null ? Math.round(row.quality_score) : '—' }}</template>
            </el-table-column>
            <el-table-column prop="created_at" label="创建时间" width="170">
              <template #default="{ row }">{{ formatTime(row.created_at) }}</template>
            </el-table-column>
            <el-table-column label="操作" width="220" fixed="right">
              <template #default="{ row }">
                <el-button size="small" @click="openDraft(row)">查看</el-button>
                <el-button size="small" type="primary" @click="approveDraft(row)">通过</el-button>
                <el-button size="small" type="danger" @click="rejectDraft(row)">驳回</el-button>
              </template>
            </el-table-column>
          </el-table>
          <div v-if="!draftsLoading && drafts.length === 0" class="empty-hint">暂无自进化候选</div>
        </div>
      </el-tab-pane>
    </el-tabs>

    <!-- 候选详情 -->
    <el-dialog v-model="viewDraftVisible" class="admin-dialog" title="候选详情" width="760px" top="6vh">
      <div v-if="viewDraftLoading" class="empty-hint">加载中…</div>
      <template v-else>
        <div class="draft-meta">
          <span>质量分：{{ viewDraftQuality != null ? Math.round(viewDraftQuality) : '—' }}</span>
        </div>
        <div v-if="viewDraftIssues.length" class="draft-issues">
          <div v-for="(it, i) in viewDraftIssues" :key="i" :class="['draft-issue', it.level]">
            {{ it.level === 'error' ? '✕' : '⚠' }} {{ it.message }}
          </div>
        </div>
        <pre class="draft-content">{{ viewDraftContent }}</pre>
      </template>
    </el-dialog>
  </div>
</template>

<script setup lang="ts">
import { ref, onMounted } from 'vue'
import client from '@/api/client'
import { ElMessage } from 'element-plus'

const activeTab = ref('bugs')

const bugCases = ref<any[]>([])
const rules = ref<any[]>([])
const drafts = ref<any[]>([])

const bugsLoading = ref(false)
const rulesLoading = ref(false)
const draftsLoading = ref(false)

/** 使用 Intl.DateTimeFormat 统一处理时区（浏览器本地时区） */
const timeFormatter = new Intl.DateTimeFormat('zh-CN', {
  year: 'numeric', month: '2-digit', day: '2-digit',
  hour: '2-digit', minute: '2-digit', second: '2-digit',
  hour12: false,
})

function formatTime(ts: string) {
  if (!ts) return ''
  try { return timeFormatter.format(new Date(ts)) } catch { return ts }
}

function severityTag(s: string) {
  if (s === 'critical') return 'danger'
  if (s === 'high') return 'warning'
  return 'info'
}

async function fetchBugCases() {
  bugsLoading.value = true
  try {
    const { data } = await client.get('/bug-cases', { params: { page_size: 50 } })
    bugCases.value = data.items || []
  } catch (e: any) {
    bugCases.value = []
    console.error('[Audit] fetchBugCases failed:', e?.response?.data?.detail || e?.message || e)
  } finally {
    bugsLoading.value = false
  }
}

/**
 * 解析器（`BaseParser._classify_error`）能产出的全部分类值。
 *
 * 规则引擎用「匹配词是 classification 的子串」判定命中，所以匹配词若不在
 * 这些字符串里出现，该规则就不可能被触发。
 */
const CLASSIFICATIONS = [
  'oom',
  'timeout',
  'filesystem',
  'memory',
  'panic',
  'io_error',
  'failure',
  'unknown',
]

/** 匹配词是否可能命中：规则判定是 `match in classification`，故只需看分类串是否包含它 */
function isRuleReachable(match: string | null | undefined): boolean {
  const needle = String(match || '').toLowerCase()
  if (!needle) return false
  return CLASSIFICATIONS.some((cls) => cls.includes(needle))
}

async function fetchRules() {
  rulesLoading.value = true
  try {
    const { data } = await client.get('/rules')
    rules.value = Array.isArray(data) ? data : []
  } catch (e: any) {
    rules.value = []
    console.error('[Audit] fetchRules failed:', e?.response?.data?.detail || e?.message || e)
  } finally {
    rulesLoading.value = false
  }
}

// ── 知识自进化审核 ─────────────────────────────────────
async function fetchDrafts() {
  draftsLoading.value = true
  try {
    const { data } = await client.get('/admin/knowledge/profiles/drafts')
    drafts.value = data.items || []
  } catch (e: any) {
    drafts.value = []
    console.error('[Audit] fetchDrafts failed:', e?.response?.data?.detail || e?.message || e)
  } finally {
    draftsLoading.value = false
  }
}

async function approveDraft(row: any) {
  try {
    await client.post(`/admin/knowledge/profiles/${row.id}/approve`)
    ElMessage.success('已通过，候选已进入知识库检索')
    await fetchDrafts()
  } catch (e: any) {
    ElMessage.error(e?.response?.data?.detail || '操作失败')
  }
}

async function rejectDraft(row: any) {
  try {
    await client.post(`/admin/knowledge/profiles/${row.id}/reject`)
    ElMessage.success('已驳回')
    await fetchDrafts()
  } catch (e: any) {
    ElMessage.error(e?.response?.data?.detail || '操作失败')
  }
}

// ── 候选详情 ──
const viewDraftVisible = ref(false)
const viewDraftLoading = ref(false)
const viewDraftContent = ref('')
const viewDraftQuality = ref<number | null>(null)
const viewDraftIssues = ref<any[]>([])

async function openDraft(row: any) {
  viewDraftVisible.value = true
  viewDraftLoading.value = true
  viewDraftContent.value = row.content || ''
  viewDraftQuality.value = row.quality_score != null ? row.quality_score : null
  viewDraftIssues.value = []
  try {
    const { data } = await client.post('/knowledge/format/preview', {
      content: row.content || '',
      doc_type: row.doc_type,
    })
    viewDraftContent.value = data.normalized_content || row.content || ''
    viewDraftQuality.value = data.quality_score != null ? data.quality_score : viewDraftQuality.value
    viewDraftIssues.value = data.issues || []
  } catch (e: any) {
    console.warn('[Audit] preview failed:', e?.response?.data?.detail || e?.message || e)
  } finally {
    viewDraftLoading.value = false
  }
}

onMounted(() => {
  fetchBugCases()
  fetchRules()
  fetchDrafts()
})
</script>

<style scoped>
.audit-tabs { background: var(--chat-popup-bg); border: 1px solid var(--chat-popup-border); border-radius: 10px; padding: 0 16px 16px; }
.tab-header { display: flex; align-items: center; gap: 12px; margin-bottom: 12px; padding-top: 8px; }
.tab-hint { font-size: 12px; color: var(--chat-copy-text); margin-right: auto; line-height: 1.7; }
.tab-hint code { font-family: ui-monospace, Menlo, Consolas, monospace; font-size: 11px; padding: 1px 4px; border-radius: 4px; background: var(--chat-source-bg); color: var(--chat-layout-text); }
.audit-table-wrap code { font-family: ui-monospace, Menlo, Consolas, monospace; font-size: 11px; padding: 1px 4px; border-radius: 4px; background: var(--chat-source-bg); color: var(--chat-layout-text); }
.draft-meta { font-size: 13px; color: var(--chat-popup-text); margin-bottom: 8px; }
.draft-issues { margin-bottom: 8px; }
.draft-issue { font-size: 12px; line-height: 1.7; }
.draft-issue.error { color: var(--adm-draft-danger); }
.draft-issue.warn { color: var(--adm-draft-warn); }
.draft-content { max-height: 55vh; overflow: auto; background: var(--chat-source-bg); border: 1px solid var(--chat-source-border); border-radius: 8px; padding: 12px; font-size: 12px; line-height: 1.6; white-space: pre-wrap; }
.audit-table-wrap { min-height: 200px; }
.empty-hint { text-align: center; padding: 40px 0; color: var(--chat-copy-text); font-size: 14px; }
</style>

<style>
/* 候选详情弹窗 teleport 到 body：语义色令牌定义在 :root 上，scoped 规则与弹窗内节点均可解析 */
:root {
  --adm-draft-danger: #dc2626;
  --adm-draft-warn: #d97706;
}
[data-theme='dark'] {
  --adm-draft-danger: #f87171;
  --adm-draft-warn: #fbbf24;
}

/* 弹窗内样式已全部使用会随主题翻转的令牌，无需重复覆盖 */
</style>
