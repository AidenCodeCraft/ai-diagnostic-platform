<template>
  <el-dialog :model-value="modelValue" :title="favorite ? '编辑回答收藏' : '收藏回答'" width="min(620px, 94vw)" append-to-body
    @update:model-value="emit('update:modelValue', $event)" @open="reset">
    <div class="fav-form">
      <div v-if="!favorite" class="fav-note">收藏仅保存在你的个人空间，不会自动公开，也不会进入黄金样本集。</div>
      <div v-if="favorite" class="fav-source" data-testid="favorite-dialog-source">
        <span>{{ sourceVersionText(favorite) }}</span>
        <span v-if="favorite.source_model">模型：{{ favorite.source_model }}</span>
        <span v-if="favorite.source_created_at">来源时间：{{ formatFavoriteTime(favorite.source_created_at) }}</span>
        <span v-if="favorite.has_newer_version === true" class="fav-newer">有更新版本{{ latestVersionText(favorite) ? `：${latestVersionText(favorite)}` : '' }}</span>
      </div>
      <label>标题 <span class="fav-req">*</span>
        <el-input v-model="form.title" maxlength="120" placeholder="例如：某车型无法上电的排查思路" />
      </label>
      <label>节选
        <el-input v-model="form.excerpt" type="textarea" :rows="3" maxlength="500" placeholder="默认摘录回答开头，可修改" />
      </label>
      <div class="fav-grid">
        <label>标签（逗号分隔）
          <el-input v-model="form.tags" maxlength="200" placeholder="电源, 上电, 排查" />
        </label>
        <label>设备型号
          <el-input v-model="form.device_model" maxlength="80" placeholder="如：DT-100" />
        </label>
        <label>故障码
          <el-input v-model="form.fault_code" maxlength="80" placeholder="如：P0A1F" />
        </label>
        <label>备注
          <el-input v-model="form.note" maxlength="500" placeholder="可选：适用条件、注意事项" />
        </label>
      </div>
      <div v-if="!favorite && excerpt" class="fav-preview"><span>回答节选预览：</span>{{ excerpt }}</div>
      <div v-if="error" class="fav-error" role="alert">{{ error }}</div>
    </div>
    <template #footer>
      <button type="button" class="fav-btn" :disabled="saving" @click="emit('update:modelValue', false)">取消</button>
      <button type="button" class="fav-btn primary" :disabled="saving" @click="save">{{ saving ? '保存中…' : favorite ? '保存修改' : '收藏' }}</button>
    </template>
  </el-dialog>
</template>

<script setup lang="ts">
import { computed, reactive, ref } from 'vue'
import { ElMessage } from 'element-plus'
import { workspaceApi, type WorkspaceFavorite } from '@/api/workspace'

const props = defineProps<{
  modelValue: boolean
  favorite?: WorkspaceFavorite | null
  sessionId?: number | null
  messageId?: number | string | null
  question?: string
  answer?: string
}>()
const emit = defineEmits<{ (e: 'update:modelValue', value: boolean): void; (e: 'saved', value: WorkspaceFavorite): void }>()

const saving = ref(false)
const error = ref('')
const form = reactive({ title: '', excerpt: '', tags: '', device_model: '', fault_code: '', note: '' })

function plainExcerpt(answer: string): string {
  return String(answer || '')
    .replace(/```[\s\S]*?```/g, ' ')
    .replace(/!\[[^\]]*\]\([^)]*\)/g, ' ')
    .replace(/\[([^\]]+)\]\([^)]*\)/g, '$1')
    .replace(/[#>*`_~|-]/g, ' ')
    .replace(/\s+/g, ' ')
    .trim()
    .slice(0, 180)
}
const questionText = computed(() => String(props.question || '').trim())
const excerpt = computed(() => plainExcerpt(props.answer || ''))

function versionLabel(value: unknown): string {
  if (typeof value === 'number' && Number.isFinite(value)) return `v${Math.max(0, Math.trunc(value)) + 1}`
  if (typeof value === 'string' && /^-?\d+$/.test(value.trim())) return `v${Math.max(0, Number(value.trim())) + 1}`
  return String(value ?? '').trim()
}
function sourceVersionText(favorite: WorkspaceFavorite): string {
  const hasVersion = favorite.source_version !== undefined && favorite.source_version !== null && String(favorite.source_version).trim() !== ''
  return hasVersion ? `来源版本：${versionLabel(favorite.source_version)}` : '来源版本：旧收藏未记录'
}
function latestVersionText(favorite: WorkspaceFavorite): string {
  return favorite.latest_version !== undefined && favorite.latest_version !== null && String(favorite.latest_version).trim() !== ''
    ? versionLabel(favorite.latest_version)
    : ''
}
function formatFavoriteTime(value: unknown): string {
  if (!value) return ''
  const d = new Date(String(value))
  return Number.isNaN(d.getTime()) ? String(value) : d.toLocaleString('zh-CN')
}

function reset() {
  const f = props.favorite
  form.title = f?.title || (questionText.value ? questionText.value.slice(0, 30) : '诊断回答收藏')
  form.excerpt = f?.excerpt || f?.content?.slice(0, 180) || excerpt.value
  form.tags = Array.isArray(f?.tags) ? f!.tags.join(', ') : ''
  form.device_model = f?.device_model || ''
  form.fault_code = f?.fault_code || ''
  form.note = f?.note || ''
  error.value = ''
  saving.value = false
}

async function save() {
  if (saving.value) return
  const title = form.title.trim()
  if (!title) { error.value = '请填写标题'; return }
  if (!props.favorite && !String(props.answer || '').trim()) { error.value = '当前回答没有可收藏的内容'; return }
  const tags = form.tags.split(/[,，]/).map(s => s.trim()).filter(Boolean).slice(0, 20)
  saving.value = true
  error.value = ''
  try {
    let res
    if (props.favorite) {
      res = await workspaceApi.updateFavorite(props.favorite.id, {
        title, excerpt: form.excerpt.trim() || undefined, tags,
        device_model: form.device_model.trim() || undefined, fault_code: form.fault_code.trim() || undefined,
        note: form.note.trim() || undefined,
      })
    } else {
      res = await workspaceApi.createFavorite({
        session_id: props.sessionId || undefined,
        message_id: props.messageId ?? undefined,
        title,
        question: questionText.value || undefined,
        content: String(props.answer || ''),
        excerpt: form.excerpt.trim() || undefined,
        tags,
        device_model: form.device_model.trim() || undefined,
        fault_code: form.fault_code.trim() || undefined,
        note: form.note.trim() || undefined,
      })
    }
    ElMessage.success(props.favorite ? '收藏已更新' : '已收藏到“我的收藏”，仅自己可见')
    emit('saved', res.data)
    emit('update:modelValue', false)
  } catch (e: any) {
    error.value = '保存失败：' + (typeof e?.response?.data?.detail === 'string' ? e.response.data.detail : e?.message || '未知错误')
  } finally {
    saving.value = false
  }
}
</script>

<style scoped>
.fav-form { display: flex; flex-direction: column; gap: 12px; font-size: 13px; }
.fav-form label { display: flex; flex-direction: column; gap: 5px; color: var(--el-text-color-regular, #374151); }
.fav-req { color: #dc2626; }
.fav-note { font-size: 12px; color: #1d4ed8; background: #eff6ff; padding: 7px 9px; border-radius: 6px; }
.fav-source { display: flex; flex-wrap: wrap; gap: 4px 10px; font-size: 12px; color: #475569; background: #f8fafc; padding: 6px 8px; border-radius: 6px; line-height: 1.6; }
.fav-newer { color: #92400e; background: #fef3c7; border-radius: 4px; padding: 0 5px; font-weight: 600; }
.fav-grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 10px; }
.fav-preview { font-size: 12px; color: #6b7280; background: #f8fafc; padding: 8px; border-radius: 6px; line-height: 1.6; }
.fav-error { color: #b91c1c; font-size: 12px; }
.fav-btn { border: 1px solid #d1d5db; background: var(--el-bg-color, #fff); color: inherit; border-radius: 6px; padding: 6px 14px; cursor: pointer; }
.fav-btn.primary { background: #2563eb; color: #fff; border-color: #2563eb; margin-left: 8px; }
.fav-btn:disabled { opacity: .55; cursor: not-allowed; }
@media (max-width: 560px) { .fav-grid { grid-template-columns: 1fr; } }
</style>
