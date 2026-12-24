<template>
  <el-drawer :model-value="modelValue" title="我的收藏 · 故障手册" size="520px" append-to-body
    @update:model-value="emit('update:modelValue', $event)" @open="load">
    <div class="fd-root">
      <div class="fd-disclaimer">个人收藏空间：仅自己可见，不会默认公开，也不会自动进入黄金样本集。</div>
      <div class="fd-filters">
        <input v-model.trim="filters.q" class="fd-input fd-search" placeholder="搜索标题、问题、内容、标签…" aria-label="搜索收藏" @keyup.enter="load" />
        <input v-model.trim="filters.device_model" class="fd-input" placeholder="设备型号" aria-label="按设备型号筛选" @keyup.enter="load" />
        <input v-model.trim="filters.fault_code" class="fd-input" placeholder="故障码" aria-label="按故障码筛选" @keyup.enter="load" />
        <button type="button" class="fd-btn primary" @click="load">{{ loading ? '加载中…' : '搜索' }}</button>
        <button type="button" class="fd-btn" @click="resetFilters">重置</button>
      </div>
      <div v-if="error" class="fd-error" role="alert">{{ error }} <button type="button" class="fd-link" @click="load">重试</button></div>
      <div v-if="citeError" class="fd-error" role="alert">{{ citeError }}</div>
      <div class="fd-summary fd-total" data-testid="favorites-summary" aria-live="polite">共 {{ total }} 条 · 已加载 {{ items.length }} 条</div>
      <div v-if="!loading && !items.length && !error" class="fd-empty">暂无收藏。可在助手回答下方点击星标收藏。</div>
      <div v-for="item in items" :key="item.id" class="fd-card">
        <div class="fd-card-head">
          <strong>{{ item.title || '未命名收藏' }}</strong>
        </div>
        <div class="fd-meta">
          <span v-if="item.device_model">设备：{{ item.device_model }}</span>
          <span v-if="item.fault_code">故障码：{{ item.fault_code }}</span>
          <span v-for="t in (item.tags || [])" :key="t" class="fd-tag">{{ t }}</span>
        </div>
        <div class="fd-source" data-testid="favorite-source">
          <span>{{ sourceVersionText(item) }}</span>
          <span v-if="item.source_model">模型：{{ item.source_model }}</span>
          <span v-if="item.source_created_at">来源时间：{{ formatFavoriteTime(item.source_created_at) }}</span>
          <span v-if="item.has_newer_version === true" class="fd-newer" data-testid="favorite-newer">
            有更新版本<template v-if="latestVersionLabel(item)">：{{ latestVersionLabel(item) }}</template><template v-if="item.latest_model">（{{ item.latest_model }}）</template>
          </span>
          <span v-if="item.original_available === false" class="fd-warn">原快照不可用</span>
        </div>
        <div v-if="item.has_newer_version === true" class="fd-cite-choice" role="group" :aria-label="`引用 ${item.title || '收藏'} 的版本`">
          <label>
            <input type="radio" :name="`fd-cite-mode-${item.id}`" value="snapshot" :checked="citeModeFor(item) === 'snapshot'"
              :disabled="citingId !== 0 || item.original_available === false" @change="setCiteMode(item, 'snapshot')" />
            引用原快照（默认）
          </label>
          <label>
            <input type="radio" :name="`fd-cite-mode-${item.id}`" value="latest" :checked="citeModeFor(item) === 'latest'"
              :disabled="citingId !== 0" @change="setCiteMode(item, 'latest')" />
            引用最新版<template v-if="latestVersionLabel(item)"> {{ latestVersionLabel(item) }}</template>
          </label>
        </div>
        <p v-if="item.question" class="fd-question">问：{{ item.question }}</p>
        <p class="fd-excerpt">{{ expanded === item.id ? item.content : (item.excerpt || item.content) }}</p>
        <p v-if="item.note" class="fd-note">备注：{{ item.note }}</p>
        <div class="fd-actions">
          <button type="button" class="fd-link" @click="expanded = expanded === item.id ? 0 : item.id">{{ expanded === item.id ? '收起' : '查看' }}</button>
          <button type="button" class="fd-btn fd-cite-btn" :disabled="citingId !== 0 || (citeModeFor(item) === 'snapshot' && item.original_available === false)"
            @click="cite(item)">{{ citingId === item.id ? '引用中…' : citeButtonLabel(item) }}</button>
          <button type="button" class="fd-btn" @click="openEdit(item)">编辑</button>
          <button type="button" class="fd-btn danger" :disabled="deletingId === item.id" @click="remove(item)">{{ deletingId === item.id ? '删除中…' : '删除' }}</button>
        </div>
      </div>
      <div v-if="loadMoreError" class="fd-error fd-load-more-error" role="alert">{{ loadMoreError }}</div>
      <div v-if="hasMore && items.length" class="fd-load-more">
        <button type="button" class="fd-btn fd-load-more-btn" :disabled="loading || loadingMore" data-testid="favorites-load-more" @click="loadMore">
          {{ loadingMore ? '加载中…' : (loadMoreError ? '重试加载更多' : '加载更多') }}
        </button>
      </div>
      <div v-else-if="items.length && !loading && !error" class="fd-end-note" data-testid="favorites-end">已全部加载</div>
      <FavoriteDialog v-model="editVisible" :favorite="editing" :answer="editing?.content || ''" @saved="load" />
    </div>
  </el-drawer>
</template>

<script setup lang="ts">
import { computed, reactive, ref } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { workspaceApi, type FavoriteCitation, type WorkspaceFavorite } from '@/api/workspace'
import { mergePageById, normalizePageTotal, resolveHasMore } from '@/utils/pagedList'
import FavoriteDialog from './FavoriteDialog.vue'

const FAVORITE_PAGE_SIZE = 20
const props = defineProps<{ modelValue: boolean }>()
const emit = defineEmits<{ (e: 'update:modelValue', value: boolean): void; (e: 'cite', text: string): void }>()
const loading = ref(false)
const loadingMore = ref(false)
const error = ref('')
const loadMoreError = ref('')
const hasMore = ref(false)
/** 已从后端收到的原始条目数（去重前），作为下一页 offset，避免重复 id 造成分页卡死 */
const nextOffset = ref(0)
/** 最后一次成功加载的页码（后端按 page/page_size 计算偏移并返回 has_more） */
const currentPage = ref(0)
const citeError = ref('')
const items = ref<WorkspaceFavorite[]>([])
const total = ref(0)
const expanded = ref<number>(0)
const deletingId = ref(0)
const citingId = ref(0)
const editVisible = ref(false)
const editing = ref<WorkspaceFavorite | null>(null)
const filters = reactive({ q: '', device_model: '', fault_code: '' })
/** 当前列表实际应用的筛选快照；输入框改动但未搜索时，「加载更多」不会混用新旧条件 */
const activeFilters = reactive({ q: '', device_model: '', fault_code: '' })
const citeModes = reactive<Record<number, 'snapshot' | 'latest'>>({})
let seq = 0

const filtersDirty = computed(() =>
  filters.q !== activeFilters.q || filters.device_model !== activeFilters.device_model || filters.fault_code !== activeFilters.fault_code)

function describeError(e: any): string {
  const d = e?.response?.data?.detail
  return typeof d === 'string' ? d : (e?.message || '未知错误')
}
function versionOrdinal(value: unknown): number | null {
  if (typeof value === 'number' && Number.isFinite(value)) return Math.trunc(value)
  if (typeof value === 'string' && /^-?\d+$/.test(value.trim())) return Number(value.trim())
  return null
}
function versionLabel(value: unknown): string {
  const n = versionOrdinal(value)
  if (n !== null) return `v${Math.max(0, n) + 1}`
  return String(value ?? '').trim()
}
function sourceVersionText(item: WorkspaceFavorite): string {
  const hasVersion = item.source_version !== undefined && item.source_version !== null && String(item.source_version).trim() !== ''
  return hasVersion ? `来源版本：${versionLabel(item.source_version)}` : '来源版本：旧收藏未记录'
}
function latestVersionLabel(item: WorkspaceFavorite): string {
  const hasVersion = item.latest_version !== undefined && item.latest_version !== null && String(item.latest_version).trim() !== ''
  return hasVersion ? versionLabel(item.latest_version) : ''
}
function formatFavoriteTime(value: unknown): string {
  if (!value) return ''
  const d = new Date(String(value))
  return Number.isNaN(d.getTime()) ? String(value) : d.toLocaleString('zh-CN')
}
function citeModeFor(item: WorkspaceFavorite): 'snapshot' | 'latest' {
  return item.has_newer_version === true && citeModes[item.id] === 'latest' ? 'latest' : 'snapshot'
}
function setCiteMode(item: WorkspaceFavorite, mode: 'snapshot' | 'latest') {
  citeModes[item.id] = mode === 'latest' && item.has_newer_version === true ? 'latest' : 'snapshot'
  citeError.value = ''
}
function citeButtonLabel(item: WorkspaceFavorite): string {
  return citeModeFor(item) === 'latest' ? '引用最新版' : '引用原快照'
}
function errorStatus(e: any): number {
  return Number(e?.response?.status ?? e?.status ?? 0)
}
function endpointUnavailable(e: any): boolean {
  return [404, 405, 501].includes(errorStatus(e))
}
function localSnapshot(item: WorkspaceFavorite): FavoriteCitation {
  return {
    id: item.id, favorite_id: item.id, title: item.title, question: item.question || null,
    content: item.content || item.excerpt || '', version: item.source_version ?? null,
    version_index: versionOrdinal(item.source_version), model: item.source_model ?? null,
    source_model: item.source_model ?? null, source_version: item.source_version ?? null,
    source_created_at: item.source_created_at ?? null,
  }
}
function citationWasFallback(citation: FavoriteCitation): boolean {
  return citation.fallback === true
    || citation.actual_version === 'snapshot'
    || citation.version_mode === 'snapshot'
    || (citation.actual_version !== undefined && citation.actual_version !== null && citation.actual_version !== 'latest')
}
interface CitationResult {
  data: FavoriteCitation
  fallbackFromLatest: boolean
  localFallback: boolean
}
async function fetchFavoriteCitation(item: WorkspaceFavorite, requested: 'snapshot' | 'latest'): Promise<CitationResult> {
  const apiMethod = workspaceApi.getFavoriteCitation
  if (typeof apiMethod !== 'function') {
    return { data: localSnapshot(item), fallbackFromLatest: requested === 'latest', localFallback: true }
  }
  const getCitation = async (mode: 'snapshot' | 'latest'): Promise<FavoriteCitation> => {
    const res = await apiMethod.call(workspaceApi, item.id, mode)
    const data = res?.data
    if (!data || typeof data.content !== 'string' || !data.content.trim()) {
      throw new Error('引用接口未返回可引用内容')
    }
    return data
  }
  if (requested === 'snapshot') {
    try {
      return { data: await getCitation('snapshot'), fallbackFromLatest: false, localFallback: false }
    } catch (e: any) {
      if (endpointUnavailable(e)) return { data: localSnapshot(item), fallbackFromLatest: false, localFallback: true }
      throw e
    }
  }
  try {
    const data = await getCitation('latest')
    return { data, fallbackFromLatest: citationWasFallback(data), localFallback: false }
  } catch {
    // 最新版不可用（未实现、无更新或读取失败）时明确回退原快照，不把原快照说成最新版。
    try {
      const data = await getCitation('snapshot')
      return { data, fallbackFromLatest: true, localFallback: false }
    } catch (snapshotError: any) {
      if (endpointUnavailable(snapshotError)) {
        return { data: localSnapshot(item), fallbackFromLatest: true, localFallback: true }
      }
      throw snapshotError
    }
  }
}
async function load() {
  const token = ++seq
  loading.value = true
  loadingMore.value = false
  error.value = ''
  loadMoreError.value = ''
  citeError.value = ''
  activeFilters.q = filters.q
  activeFilters.device_model = filters.device_model
  activeFilters.fault_code = filters.fault_code
  try {
    const res = await workspaceApi.listFavorites({
      q: activeFilters.q || undefined, device_model: activeFilters.device_model || undefined,
      fault_code: activeFilters.fault_code || undefined, page: 1, page_size: FAVORITE_PAGE_SIZE,
    })
    if (token !== seq) return
    const merged = mergePageById<WorkspaceFavorite>([], res.data?.items)
    items.value = merged.items
    currentPage.value = 1
    nextOffset.value = merged.received
    total.value = normalizePageTotal(res.data?.total, merged.items.length)
    hasMore.value = resolveHasMore({
      hasMore: res.data?.has_more, nextOffset: nextOffset.value, total: total.value, received: merged.received, loaded: items.value.length,
    })
  } catch (e: any) {
    if (token !== seq) return
    error.value = '收藏加载失败：' + describeError(e)
    items.value = []
    total.value = 0
    currentPage.value = 0
    nextOffset.value = 0
    hasMore.value = false
  } finally {
    if (token === seq) loading.value = false
  }
}
async function loadMore() {
  if (loading.value || loadingMore.value || !hasMore.value) return
  // 筛选输入已改动但尚未搜索：先按新条件回到第一页，不把新条件拼到旧列表尾部。
  if (filtersDirty.value) { await load(); return }
  const token = seq
  const offset = nextOffset.value
  const nextPage = currentPage.value + 1
  loadingMore.value = true
  loadMoreError.value = ''
  try {
    const res = await workspaceApi.listFavorites({
      q: activeFilters.q || undefined, device_model: activeFilters.device_model || undefined,
      fault_code: activeFilters.fault_code || undefined, page: nextPage, page_size: FAVORITE_PAGE_SIZE,
    })
    if (token !== seq) return
    const merged = mergePageById<WorkspaceFavorite>(items.value, res.data?.items)
    items.value = merged.items
    currentPage.value = nextPage
    nextOffset.value = offset + merged.received
    total.value = normalizePageTotal(res.data?.total, Math.max(total.value, merged.items.length))
    hasMore.value = resolveHasMore({
      hasMore: res.data?.has_more, nextOffset: nextOffset.value, total: total.value, received: merged.received, loaded: items.value.length,
    })
  } catch (e: any) {
    if (token !== seq) return
    loadMoreError.value = '加载更多失败：' + describeError(e) + '（已保留已加载的收藏）'
  } finally {
    if (token === seq) loadingMore.value = false
  }
}
function resetFilters() {
  filters.q = ''; filters.device_model = ''; filters.fault_code = ''
  void load()
}
async function cite(item: WorkspaceFavorite) {
  if (citingId.value) return
  const requested = citeModeFor(item)
  if (requested === 'snapshot' && item.original_available === false) {
    citeError.value = '原快照不可用；如后端标记有更新版本，请选择“引用最新版”。'
    return
  }
  citingId.value = item.id
  citeError.value = ''
  try {
    const result = await fetchFavoriteCitation(item, requested)
    const data = result.data
    const content = String(data.content || '').trim()
    if (!content) throw new Error('未返回可引用的内容')
    const usedLatest = requested === 'latest' && !result.fallbackFromLatest && !result.localFallback
    const modeLabel = usedLatest ? '最新版' : '原快照'
    const version = data.version !== undefined && data.version !== null
      ? versionLabel(data.version)
      : (data.version_index !== undefined && data.version_index !== null ? versionLabel(data.version_index) : '')
    const title = data.title || item.title || '未命名收藏'
    const body = [
      `【收藏背景：${title} · ${modeLabel}${version ? ` ${version}` : ''}】`,
      item.device_model ? `设备型号：${item.device_model}` : '',
      item.fault_code ? `故障码：${item.fault_code}` : '',
      content,
    ].filter(Boolean).join('\n')
    emit('cite', `请结合以下已收藏的诊断资料回答我的新问题（仅作为背景引用，不代表已公开或入选黄金集）：\n${body}\n\n我的新问题：`)
    emit('update:modelValue', false)
    if (usedLatest) ElMessage.success('已引用最新版并填入输入框，可继续编辑后发送')
    else if (requested === 'latest') ElMessage.info('最新版不可用，已回退引用原快照并填入输入框')
    else if (result.localFallback) ElMessage.info('引用接口不可用，已按原快照填入输入框')
    else ElMessage.success('已引用原快照并填入输入框，可继续编辑后发送')
  } catch (e: any) {
    citeError.value = '引用失败：' + describeError(e)
    ElMessage.error(citeError.value)
  } finally {
    citingId.value = 0
  }
}
function openEdit(item: WorkspaceFavorite) {
  editing.value = item
  editVisible.value = true
}
async function remove(item: WorkspaceFavorite) {
  if (deletingId.value) return
  try {
    await ElMessageBox.confirm('删除后不可恢复，确认删除这条个人收藏？', '删除收藏', {
      confirmButtonText: '删除', cancelButtonText: '取消', type: 'warning',
    })
  } catch { return }
  deletingId.value = item.id
  try {
    await workspaceApi.deleteFavorite(item.id)
    items.value = items.value.filter(i => i.id !== item.id)
    total.value = Math.max(0, total.value - 1)
    nextOffset.value = Math.max(0, nextOffset.value - 1)
    ElMessage.success('收藏已删除')
  } catch (e: any) {
    ElMessage.error('删除失败：' + describeError(e))
  } finally {
    deletingId.value = 0
  }
}
</script>

<style scoped>
.fd-root { display: flex; flex-direction: column; gap: 10px; font-size: 13px; }
.fd-disclaimer { font-size: 12px; color: #1d4ed8; background: #eff6ff; border-radius: 6px; padding: 7px 9px; line-height: 1.6; }
.fd-filters { display: grid; grid-template-columns: 1fr 1fr 1fr; gap: 6px; }
.fd-search { grid-column: 1 / -1; }
.fd-input { border: 1px solid #d1d5db; background: var(--el-bg-color, #fff); color: inherit; border-radius: 6px; padding: 6px 8px; font: inherit; min-width: 0; }
.fd-btn { border: 1px solid #d1d5db; background: var(--el-bg-color, #fff); color: inherit; border-radius: 6px; padding: 4px 10px; cursor: pointer; font-size: 12px; }
.fd-btn.primary { background: #2563eb; color: #fff; border-color: #2563eb; }
.fd-btn.danger { color: #b91c1c; }
.fd-btn:disabled { opacity: .55; cursor: not-allowed; }
.fd-link { border: 0; background: transparent; color: #2563eb; cursor: pointer; padding: 2px 4px; font-size: 12px; }
.fd-card { border: 1px solid #e5e7eb; border-radius: 9px; padding: 10px; }
.fd-card-head { display: flex; gap: 8px; justify-content: space-between; align-items: baseline; }
.fd-total { font-size: 11px; color: #6b7280; flex-shrink: 0; }
.fd-meta { display: flex; flex-wrap: wrap; gap: 6px; margin: 5px 0; font-size: 12px; color: #4b5563; }
.fd-tag { background: #eef2ff; color: #4338ca; border-radius: 999px; padding: 0 7px; }
.fd-source { display: flex; flex-wrap: wrap; align-items: center; gap: 4px 10px; margin: 6px 0; padding: 5px 7px; border-radius: 6px; background: #f8fafc; color: #475569; font-size: 12px; line-height: 1.6; }
.fd-newer { color: #92400e; background: #fef3c7; border-radius: 4px; padding: 0 5px; font-weight: 600; }
.fd-warn { color: #b91c1c; background: #fee2e2; border-radius: 4px; padding: 0 5px; }
.fd-cite-choice { display: flex; flex-wrap: wrap; gap: 5px 14px; margin: 5px 0 7px; font-size: 12px; color: #374151; }
.fd-cite-choice label { display: inline-flex; align-items: center; gap: 4px; cursor: pointer; }
.fd-cite-choice input:disabled { cursor: not-allowed; }
.fd-question { margin: 5px 0; color: #4b5563; }
.fd-excerpt { margin: 6px 0; line-height: 1.7; white-space: pre-wrap; word-break: break-word; max-height: 160px; overflow: hidden; }
.fd-note { font-size: 12px; color: #6b7280; margin: 4px 0; }
.fd-actions { display: flex; flex-wrap: wrap; gap: 5px; align-items: center; }
.fd-empty, .fd-error { padding: 16px 4px; color: #6b7280; }
.fd-error { color: #b91c1c; }
.fd-summary { padding: 0 2px; }
.fd-load-more { display: flex; justify-content: center; padding: 2px 0 6px; }
.fd-load-more-error { padding: 4px 4px; font-size: 12px; }
.fd-end-note { text-align: center; font-size: 12px; color: #9ca3af; padding: 2px 0 4px; }
</style>
