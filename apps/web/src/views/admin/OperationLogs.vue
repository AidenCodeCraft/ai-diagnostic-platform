<template>
  <div class="admin-page op-logs">
    <div class="page-head">
      <h2 class="page-title">操作审计</h2>
    </div>

    <!-- 工具栏：与「用户反馈」页下方工具条同一套布局与交互 -->
    <div class="audit-toolbar">
      <el-input v-model="filters.operator" placeholder="操作人" clearable style="width:160px" @clear="reload"
        @keyup.enter="reload">
        <template #prefix><el-icon>
            <Search />
          </el-icon></template>
      </el-input>
      <el-select v-model="filters.action" placeholder="全部动作" clearable style="width:190px" @change="reload">
        <el-option v-for="opt in actionOptions" :key="opt.value" :label="opt.label" :value="opt.value" />
      </el-select>
      <el-select v-model="filters.result" placeholder="全部结果" clearable style="width:130px" @change="reload">
        <el-option label="成功" value="success" />
        <el-option label="失败" value="failed" />
      </el-select>
      <el-button type="primary" :loading="loading" @click="fetch">刷新</el-button>
    </div>

    <div ref="tableWrapRef" class="op-table-wrap">
      <el-table :data="items" stripe v-loading="loading" :fit="false" style="width: 100%">
        <el-table-column label="时间" :width="colWidths.time">
          <template #default="{ row }">{{ formatTime(row.created_at) }}</template>
        </el-table-column>
        <el-table-column label="操作人" :width="colWidths.operator" show-overflow-tooltip>
          <template #default="{ row }">{{ row.operator_name || '—' }}</template>
        </el-table-column>
        <el-table-column label="动作" :width="colWidths.action" show-overflow-tooltip>
          <template #default="{ row }">{{ actionText(row.action) }}</template>
        </el-table-column>
        <el-table-column label="对象" :width="colWidths.target" show-overflow-tooltip>
          <template #default="{ row }">{{ targetText(row) }}</template>
        </el-table-column>
        <el-table-column label="结果" :width="colWidths.result">
          <template #default="{ row }">
            <el-tag :type="row.result === 'success' ? 'success' : 'danger'" size="small">
              {{ row.result === 'success' ? '成功' : '失败' }}
            </el-tag>
          </template>
        </el-table-column>
        <el-table-column label="IP" :width="colWidths.ip">
          <template #default="{ row }">{{ row.ip || '—' }}</template>
        </el-table-column>
        <el-table-column label="详情" :width="colWidths.detail">
          <template #default="{ row }">
            <el-button v-if="row.detail" link type="primary" size="small" @click="showDetail(row)">查看</el-button>
            <span v-else>—</span>
          </template>
        </el-table-column>
        <template #empty>
          <div class="empty-hint">暂无操作记录</div>
        </template>
      </el-table>
    </div>

    <!-- 左下快照时间 + 右下分页：与「黄金集」页同一套布局 -->
    <div class="conv-pager">
      <span class="snapshot-time">快照时间：{{ snapshotLabel }}</span>
      <el-pagination background layout="slot, prev, pager, sizes, next" :total="total" :page-size="pageSize"
        :page-sizes="PAGE_SIZES" :current-page="page" :pager-count="7" @size-change="onPageSizeChange"
        @current-change="onPageChange">
        <span class="pager-total">共 {{ total }} 条记录</span>
      </el-pagination>
    </div>

    <el-dialog v-model="detailVisible" class="admin-dialog" title="操作详情" width="640px">
      <div class="detail-head">{{ detailTitle }}</div>
      <pre class="detail-pre">{{ prettyDetail }}</pre>
    </el-dialog>
  </div>
</template>

<script setup lang="ts">
import { computed, onMounted, reactive, ref } from 'vue'
import { ElMessage } from 'element-plus'
import { Search } from '@element-plus/icons-vue'
import { adminApi, type AdminAuditLog } from '@/api/admin'
import { formatUtcDateTime } from '@/utils/format'
import { COL_BASE, layoutColumns, textMax } from '@/utils/tableLayout'
import { useTableWidth } from '@/composables/useTableWidth'

/** 动作英文标识 → 中文描述（表格与筛选下拉共用同一张表） */
const ACTION_LABELS: Record<string, string> = {
  'user.create': '新增用户',
  'user.update': '修改用户',
  'user.delete': '删除用户',
  'user.permissions': '用户权限管理',
  'config.llm.save': '保存模型配置',
  'config.system.save': '保存系统参数',
}

/** 对象类型英文标识 → 中文描述 */
const TARGET_LABELS: Record<string, string> = {
  user: '用户',
  llm_config: '模型配置',
  system_config: '系统参数',
  knowledge: '知识库',
  session: '对话',
}

const actionOptions = Object.entries(ACTION_LABELS).map(([value, label]) => ({ value, label }))

const PAGE_SIZES = [10, 50, 100]

/* 列宽：全部走全局基准（与其余四个后台表格同宽）。
 * - 时间 170 / 操作人 140（名称类）/ 结果 100（状态类）/ IP 140 / 详情 120，乘统一缩放 k；
 * - 动作与对象两个文本列权重相同，各自上限 textMax（可用宽 30%、硬顶 480px），
 *   典型文本列走 480 顶，而不是像主文本列那样放宽到 560；
 * - 超长动作名靠 show-overflow-tooltip 省略 + 悬浮查看；表格 :fit="false"，余量留白。 */
const TABLE_FALLBACK_WIDTH = 1184

const { tableWrapRef, tableWidth } = useTableWidth()

const colWidths = computed(() => {
  const total = tableWidth.value || TABLE_FALLBACK_WIDTH
  return layoutColumns(
    total,
    [
      { key: 'time', width: COL_BASE.time },
      { key: 'operator', width: COL_BASE.name },
      { key: 'result', width: COL_BASE.short },
      { key: 'ip', width: COL_BASE.ip },
      { key: 'detail', width: COL_BASE.detail },
    ],
    [
      { key: 'action', weight: 1.4, min: 160, max: textMax(total) },
      { key: 'target', weight: 1.4, min: 160, max: textMax(total) },
    ],
  ) as Record<'time' | 'operator' | 'action' | 'target' | 'result' | 'ip' | 'detail', number>
})

const items = ref<AdminAuditLog[]>([])
const total = ref(0)
const page = ref(1)
const pageSize = ref(10)
const snapshotAt = ref<string | null>(null)
const loading = ref(false)
const filters = reactive({ operator: '', action: '', result: '' })

const detailVisible = ref(false)
const detailTitle = ref('')
const detailRaw = ref('')

const snapshotLabel = computed(() => formatUtcDateTime(snapshotAt.value))

const prettyDetail = computed(() => {
  if (!detailRaw.value) return ''
  try {
    return JSON.stringify(JSON.parse(detailRaw.value), null, 2)
  } catch {
    return detailRaw.value
  }
})

function formatTime(value?: string | null) {
  return formatUtcDateTime(value)
}

function actionText(action?: string | null) {
  if (!action) return '—'
  return ACTION_LABELS[action] || '其他操作'
}

function targetText(row: AdminAuditLog) {
  if (!row.target_type && !row.target_id) return '—'
  const type = row.target_type ? TARGET_LABELS[row.target_type] || '其他对象' : '—'
  return `${type}${row.target_id ? ' #' + row.target_id : ''}`
}

function showDetail(row: AdminAuditLog) {
  detailTitle.value = `${actionText(row.action)} · ${formatTime(row.created_at)}`
  detailRaw.value = row.detail || ''
  detailVisible.value = true
}

async function fetch() {
  loading.value = true
  try {
    const { data } = await adminApi.listAuditLogs({
      page: page.value,
      page_size: pageSize.value,
      operator: filters.operator || undefined,
      action: filters.action || undefined,
      result: filters.result || undefined,
    })
    items.value = data.items || []
    total.value = data.total || 0
    snapshotAt.value = data.snapshot_at || null
  } catch (e: any) {
    ElMessage.error('加载操作审计失败: ' + (e?.response?.data?.detail || e?.message))
  } finally {
    loading.value = false
  }
}

/** 筛选条件变化：回到第 1 页重新查询 */
function reload() {
  page.value = 1
  fetch()
}

/** 分页：与「黄金集」页一致，翻页保留筛选条件；条数变化回到第 1 页 */
function onPageChange(next: number) {
  if (next === page.value) return
  page.value = next
  fetch()
}

function onPageSizeChange(next: number) {
  if (next === pageSize.value) return
  pageSize.value = next
  page.value = 1
  fetch()
}

onMounted(fetch)
</script>

<style scoped>
.audit-toolbar {
  display: flex;
  align-items: center;
  gap: 12px;
  margin-bottom: 16px;
  flex-wrap: wrap;
}

.audit-intro {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(280px, 1fr));
  gap: 12px;
  margin-bottom: 16px;
}

.intro-item {
  background: var(--chat-popup-bg);
  border: 1px solid var(--chat-popup-border);
  border-radius: 10px;
  padding: 14px 16px;
}

.intro-label {
  font-size: 13px;
  font-weight: 600;
  color: var(--chat-layout-text);
  margin-bottom: 6px;
}

.intro-body {
  font-size: 12px;
  line-height: 1.7;
  color: var(--chat-source-muted);
}

.intro-body code {
  font-family: ui-monospace, Menlo, Consolas, monospace;
  font-size: 11px;
  padding: 1px 4px;
  border-radius: 4px;
  background: var(--chat-source-bg);
  color: var(--chat-layout-text);
}

/* 分页与快照时间：与「黄金集」页同一套左右布局 */
.conv-pager {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  margin-top: 16px;
  flex-wrap: wrap;
}

/* 表格容器：与其余四个后台表格同一套外框（圆角、底色、裁切横向滚动条） */
.op-table-wrap {
  width: 100%;
  background: var(--chat-popup-bg);
  border: 1px solid var(--chat-popup-border);
  border-radius: 10px;
  overflow: hidden;
}

.snapshot-time {
  font-size: 12px;
  color: var(--el-text-color-secondary);
  line-height: 32px;
}

.conv-pager .pager-total {
  margin-right: 12px;
  font-size: 13px;
  color: var(--chat-source-muted);
  line-height: 32px;
}

.empty-hint {
  padding: 24px;
  text-align: center;
  color: var(--chat-copy-text);
  font-size: 13px;
}

.detail-head {
  margin-bottom: 8px;
  color: var(--chat-copy-text);
  font-size: 12px;
}

.detail-pre {
  margin: 0;
  max-height: 55vh;
  overflow: auto;
  white-space: pre-wrap;
  word-break: break-word;
  background: var(--chat-msg-pre-bg);
  color: var(--chat-msg-pre-text);
  border: 1px solid var(--chat-msg-pre-border);
  border-radius: 8px;
  padding: 12px;
  font-size: 12px;
  line-height: 1.6;
}
</style>
