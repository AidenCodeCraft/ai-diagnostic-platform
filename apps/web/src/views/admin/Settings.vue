<template>
  <div class="admin-page settings-page">
    <div class="page-head">
      <h2 class="page-title">系统配置</h2>
    </div>

    <el-tabs v-model="activeTab" class="settings-tabs">
      <!-- LLM 配置 -->
      <el-tab-pane label="LLM 配置" name="llm">
        <div class="llm-config-section">
          <div class="llm-header">
            <h3>模型配置</h3>
            <el-button type="primary" size="small" @click="addModel">
              <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" style="margin-right:4px">
                <line x1="12" y1="5" x2="12" y2="19"/>
                <line x1="5" y1="12" x2="19" y2="12"/>
              </svg>
              添加模型
            </el-button>
          </div>

          <p class="llm-hint">模型以列表展示；点击「编辑」或任意一行展开完整参数，保存后自动收起。</p>

          <div class="models-list">
            <div
              v-for="(model, index) in llmModels"
              :key="index"
              class="model-row"
              :class="{ default: model.isDefault, editing: editingIndex === index }"
            >
              <!-- 收起态：一行摘要，点击或点「编辑」展开 -->
              <div v-if="editingIndex !== index" class="model-row-head" @click="startEdit(index)">
                <div class="model-row-main">
                  <span class="model-row-name">{{ model.name || '未命名模型' }}</span>
                  <el-tag v-if="model.isDefault" type="success" size="small" effect="light">默认</el-tag>
                  <el-tag size="small" type="info" effect="plain">{{ providerLabel(model.provider) }}</el-tag>
                </div>
                <div class="model-row-meta">
                  <span class="model-row-id">{{ model.model || '未设置模型标识' }}</span>
                  <span class="model-row-key">{{ maskKey(model.api_key) }}</span>
                </div>
                <div class="model-row-actions" @click.stop>
                  <el-button text type="primary" size="small" @click="startEdit(index)">编辑</el-button>
                  <el-button v-if="!model.isDefault" text size="small" @click="setDefault(index)">设为默认</el-button>
                  <el-button text type="danger" size="small" :disabled="llmModels.length === 1" @click="removeModel(index)">删除</el-button>
                </div>
              </div>

              <!-- 展开态：仅编辑时显示完整表单 -->
              <div v-else class="model-editor">
                <div class="model-editor-head">
                  <span class="model-editor-title">{{ model.name || '未命名模型' }}</span>
                  <el-tag v-if="model.isDefault" type="success" size="small" effect="light">默认</el-tag>
                </div>

                <div class="model-config-grid">
                  <div class="config-field">
                    <label>显示名称</label>
                    <el-input v-model="model.name" placeholder="例如 DeepSeek V4 Flash" size="small" />
                  </div>

                  <div class="config-field">
                    <label>Provider</label>
                    <el-select v-model="model.provider" size="small" style="width:100%">
                      <el-option label="DeepSeek" value="deepseek" />
                      <el-option label="OpenAI Compatible" value="openai_compatible" />
                    </el-select>
                  </div>

                  <div class="config-field">
                    <label>模型标识</label>
                    <el-select v-model="model.model" size="small" style="width:100%" :placeholder="model.provider === 'deepseek' ? '选择模型' : '输入模型名称'" allow-create filterable>
                      <template v-if="model.provider === 'deepseek'">
                        <el-option label="deepseek-v4-flash (推荐)" value="deepseek-v4-flash">
                          <span>deepseek-v4-flash</span>
                          <el-tag size="small" type="success" style="margin-left:8px">推荐</el-tag>
                        </el-option>
                        <el-option label="deepseek-v4-pro" value="deepseek-v4-pro" />
                      </template>
                    </el-select>
                  </div>

                  <div class="config-field">
                    <label>Temperature</label>
                    <el-input-number v-model="model.temperature" :min="0" :max="2" :step="0.1" :precision="1" size="small" style="width:100%" />
                  </div>

                  <div class="config-field full-width">
                    <label>Base URL</label>
                    <el-input v-model="model.base_url" size="small" :placeholder="model.provider === 'deepseek' ? 'https://api.deepseek.com' : 'https://api.openai.com/v1'" />
                  </div>

                  <div class="config-field full-width">
                    <label>API Key</label>
                    <el-input v-model="model.api_key" type="password" show-password size="small" placeholder="sk-..." />
                  </div>

                  <div class="config-field">
                    <label>Max Tokens</label>
                    <el-input-number v-model="model.max_tokens" :min="100" :max="32000" :step="100" size="small" style="width:100%" />
                  </div>
                </div>

                <div class="model-editor-actions">
                  <el-button size="small" @click="cancelEdit">取消</el-button>
                  <el-button type="primary" size="small" :loading="saving" @click="saveModelEdit(index)">保存修改</el-button>
                </div>
              </div>
            </div>
          </div>

          <div class="config-actions">
            <el-button type="primary" :loading="saving" @click="saveLLMConfig">保存全部配置</el-button>
            <el-button @click="loadLLMConfig">重置</el-button>
          </div>
        </div>
      </el-tab-pane>

      <!-- 系统参数 -->
      <el-tab-pane label="系统参数" name="system">
        <div class="config-section">
          <div class="config-item">
            <label class="config-label">最大上传大小 (MB)</label>
            <el-input-number v-model="sysConfig.max_upload_mb" :min="1" :max="500" style="width:160px" />
          </div>
          <div class="config-item">
            <label class="config-label">分析超时 (秒)</label>
            <el-input-number v-model="sysConfig.timeout_seconds" :min="30" :max="3600" style="width:160px" />
          </div>
          <div class="config-item">
            <label class="config-label">日志保留天数</label>
            <el-input-number v-model="sysConfig.log_retention_days" :min="7" :max="365" style="width:160px" />
          </div>
          <el-divider style="margin:12px 0" />
          <div class="config-item">
            <label class="config-label">允许多对话并行提问</label>
            <el-switch v-model="sysConfig.parallel_chat_enabled" />
            <span class="config-hint">开启后可在多个对话中同时发起提问，互不打断</span>
          </div>
          <div class="config-item">
            <label class="config-label">单用户最大并行提问数</label>
            <el-input-number v-model="sysConfig.max_parallel_chats" :min="1" :max="10" :disabled="!sysConfig.parallel_chat_enabled" style="width:160px" />
            <span class="config-hint">同一用户可同时进行提问的对话数量上限</span>
          </div>
          <div class="config-item">
            <label class="config-label">最大同时在线人数</label>
            <el-input-number v-model="sysConfig.max_online_users" :min="10" :max="5000" style="width:160px" />
            <span class="config-hint">全系统并发提问上限，超出的提问将提示稍后重试</span>
          </div>
          <el-button type="primary" style="margin-top:12px" @click="saveSysConfig">保存配置</el-button>
        </div>
      </el-tab-pane>
    </el-tabs>
  </div>
</template>

<script setup lang="ts">
import { ref, onMounted } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { adminApi } from '@/api/admin'

interface LLMModel {
  name: string
  provider: string
  model: string
  api_key: string
  base_url: string
  temperature: number
  max_tokens: number
  isDefault: boolean
}

const activeTab = ref('llm')
const saving = ref(false)
const editingIndex = ref<number | null>(null)
let editSnapshot: LLMModel | null = null

const llmModels = ref<LLMModel[]>([
  {
    name: 'DeepSeek V4 Flash',
    provider: 'deepseek',
    model: 'deepseek-v4-flash',
    api_key: '',
    base_url: 'https://api.deepseek.com',
    temperature: 1.0,
    max_tokens: 8000,
    isDefault: true
  }
])

const sysConfig = ref({
  max_upload_mb: 100,
  timeout_seconds: 300,
  log_retention_days: 90,
  parallel_chat_enabled: true,
  max_parallel_chats: 3,
  max_online_users: 200,
})

function providerLabel(provider: string): string {
  return provider === 'deepseek' ? 'DeepSeek' : 'OpenAI 兼容'
}

function maskKey(key: string): string {
  const value = (key || '').trim()
  if (!value) return '未配置 API Key'
  if (value.length <= 8) return '已配置'
  return `${value.slice(0, 4)}…${value.slice(-4)}`
}

function startEdit(index: number) {
  if (editingIndex.value === index) return
  cancelEdit()
  editingIndex.value = index
  editSnapshot = { ...llmModels.value[index] }
}

function cancelEdit() {
  if (editingIndex.value === null) return
  if (editSnapshot) {
    llmModels.value[editingIndex.value] = editSnapshot
  } else {
    // 新增后取消：移除尚未保存的草稿
    llmModels.value.splice(editingIndex.value, 1)
  }
  editingIndex.value = null
  editSnapshot = null
}

function addModel() {
  cancelEdit()
  llmModels.value.push({
    name: '新模型',
    provider: 'deepseek',
    model: 'deepseek-v4-flash',
    api_key: '',
    base_url: 'https://api.deepseek.com',
    temperature: 1.0,
    max_tokens: 8000,
    isDefault: false
  })
  editingIndex.value = llmModels.value.length - 1
  editSnapshot = null
}

function validateModel(model: LLMModel): string | null {
  if (!model.name.trim()) return '请填写模型名称'
  if (!model.model.trim()) return '请选择或填写模型标识'
  if (!model.api_key.trim()) return '请填写 API Key'
  return null
}

async function persistLLMConfig(): Promise<boolean> {
  saving.value = true
  try {
    await adminApi.saveLLMConfig({ models: llmModels.value })
    ElMessage.success('LLM 配置已保存，即时生效')
    window.dispatchEvent(new CustomEvent('llm-config-updated'))
    return true
  } catch (err: any) {
    console.error('[Settings] Failed to save LLM config:', err)
    ElMessage.error('保存失败: ' + (err.response?.data?.detail || err.message))
    return false
  } finally {
    saving.value = false
  }
}

async function saveModelEdit(index: number) {
  const error = validateModel(llmModels.value[index])
  if (error) {
    ElMessage.warning(error)
    return
  }
  if (await persistLLMConfig()) {
    editingIndex.value = null
    editSnapshot = null
  }
}

async function removeModel(index: number) {
  if (llmModels.value.length === 1) {
    ElMessage.warning('至少需要保留一个模型配置')
    return
  }

  try {
    await ElMessageBox.confirm('确定删除此模型配置？', '确认', {
      confirmButtonText: '删除',
      cancelButtonText: '取消',
      type: 'warning'
    })
  } catch {
    return
  }

  if (editingIndex.value === index) {
    editingIndex.value = null
    editSnapshot = null
  } else if (editingIndex.value !== null && editingIndex.value > index) {
    editingIndex.value -= 1
  }

  const wasDefault = llmModels.value[index].isDefault
  llmModels.value.splice(index, 1)

  if (wasDefault && llmModels.value.length > 0) {
    llmModels.value[0].isDefault = true
  }
}

function setDefault(index: number) {
  llmModels.value.forEach((m, i) => {
    m.isDefault = i === index
  })
}

async function loadLLMConfig() {
  try {
    const { data } = await adminApi.getLLMConfig()
    if (data && Array.isArray(data.models) && data.models.length > 0) {
      llmModels.value = data.models
    }
  } catch (err) {
    console.error('[Settings] Failed to load LLM config:', err)
    // 使用默认配置
  }
}

async function saveLLMConfig() {
  for (const model of llmModels.value) {
    const error = validateModel(model)
    if (error) {
      ElMessage.warning(error)
      return
    }
  }

  if (await persistLLMConfig()) {
    editingIndex.value = null
    editSnapshot = null
  }
}

async function saveSysConfig() {
  saving.value = true
  try {
    await adminApi.saveSystemConfig(sysConfig.value)
    ElMessage.success('系统参数已保存')
  } catch (err: any) {
    ElMessage.error('保存失败: ' + (err.response?.data?.detail || err.message))
  } finally {
    saving.value = false
  }
}

async function loadSysConfig() {
  try {
    const { data } = await adminApi.getSystemConfig()
    if (data) {
      sysConfig.value = {
        max_upload_mb: data.max_upload_mb ?? 100,
        timeout_seconds: data.timeout_seconds ?? 300,
        log_retention_days: data.log_retention_days ?? 90,
        parallel_chat_enabled: data.parallel_chat_enabled ?? true,
        max_parallel_chats: data.max_parallel_chats ?? 3,
        max_online_users: data.max_online_users ?? 200,
      }
    }
  } catch (err) {
    console.error('[Settings] Failed to load system config:', err)
  }
}

onMounted(() => {
  loadLLMConfig()
  loadSysConfig()
})
</script>

<style scoped>
/* 主题令牌：浅色为默认，深色在 [data-theme='dark'] 下覆盖 */
.settings-page {
  --adm-ok-border: #10b981;
  --adm-ok-bg: #f0fdf4;
  --adm-card-hover-shadow: 0 2px 8px rgba(0, 0, 0, 0.06);
}
[data-theme='dark'] .settings-page {
  --adm-ok-border: #34d399;
  --adm-ok-bg: #15271c;
  --adm-card-hover-shadow: 0 2px 8px rgba(0, 0, 0, 0.3);
}

.settings-tabs { background: var(--chat-popup-bg); border: 1px solid var(--chat-popup-border); border-radius: 10px; padding: 0 16px 16px; }
.config-section { padding-top: 8px; }
.config-item { display: flex; align-items: center; gap: 16px; margin-bottom: 14px; }
.config-hint { font-size: 12px; color: var(--chat-copy-text); }
.config-label { width: 130px; font-size: 14px; color: var(--chat-popup-text); text-align: right; flex-shrink: 0; }

.llm-config-section { padding-top: 16px; }
.llm-header { display: flex; justify-content: space-between; align-items: center; margin-bottom: 20px; }
.llm-header h3 { margin: 0; font-size: 16px; font-weight: 600; color: var(--chat-layout-text); }
.llm-hint { margin: -8px 0 14px; font-size: 12px; color: var(--chat-source-muted); }

.models-list { display: flex; flex-direction: column; gap: 10px; margin-bottom: 24px; }
.model-row { border: 1px solid var(--chat-popup-border); border-radius: 10px; background: var(--chat-source-bg); transition: border-color 0.2s, box-shadow 0.2s; }
.model-row:hover { box-shadow: var(--adm-card-hover-shadow); }
.model-row.default { border-color: var(--adm-ok-border); background: var(--adm-ok-bg); }
.model-row.editing { border-color: var(--el-color-primary); }

.model-row-head { display: flex; align-items: center; gap: 16px; padding: 12px 16px; cursor: pointer; }
.model-row-main { display: flex; align-items: center; gap: 8px; min-width: 220px; }
.model-row-name { font-size: 14px; font-weight: 600; color: var(--chat-layout-text); }
.model-row-meta { display: flex; align-items: center; gap: 12px; flex: 1; min-width: 0; font-size: 12px; color: var(--chat-source-muted); }
.model-row-id { font-family: var(--el-font-family-mono, monospace); }
.model-row-key { opacity: 0.8; }
.model-row-actions { display: flex; align-items: center; gap: 2px; flex-shrink: 0; }

.model-editor { padding: 16px; }
.model-editor-head { display: flex; align-items: center; gap: 10px; margin-bottom: 16px; }
.model-editor-title { font-size: 15px; font-weight: 600; color: var(--chat-layout-text); }
.model-editor-actions { display: flex; justify-content: flex-end; gap: 10px; margin-top: 16px; padding-top: 12px; border-top: 1px solid var(--chat-popup-border); }

.model-config-grid { display: grid; grid-template-columns: 1fr 1fr; gap: 16px; }
.config-field { display: flex; flex-direction: column; gap: 6px; }
.config-field.full-width { grid-column: 1 / -1; }
.config-field label { font-size: 13px; font-weight: 500; color: var(--chat-source-muted); }

.config-actions { display: flex; gap: 12px; padding-top: 8px; border-top: 1px solid var(--chat-popup-border); }

@media (max-width: 768px) {
  .config-item { flex-direction: column; align-items: flex-start; gap: 6px; }
  .config-label { text-align: left; }
  .model-row-head { flex-wrap: wrap; }
  .model-row-meta { flex-basis: 100%; }
  .model-config-grid { grid-template-columns: 1fr; }
  .config-field.full-width { grid-column: 1; }
}
</style>
