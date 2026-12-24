<template>
  <!--
    黄金集出题弹窗：新增 / 编辑共用。
    设计原则（写死在界面上，避免后来者改回去）：
    1. 问题用自然语言写，不手写 JSON —— 槽位是五个独立字段；
    2. 标准答案只有人能写，系统不代写（代写 = 模型给自己判卷）；
    3. 期望章节的候选由检索实时给出，点一下即选中，不必回知识库翻页；
    4. 日志期望由所选章节的诊断剧本带出，只读；
    5. 提交前必过一遍 /validate，blocking 项阻断提交。
  -->
  <el-dialog
    v-model="visible"
    class="admin-dialog"
    :title="isEdit ? '编辑黄金集样本' : '新增黄金集'"
    width="860px"
    top="5vh"
  >
    <div class="create-form">
      <div v-if="sourceFeedbackId != null" class="source-feedback-hint" data-testid="dialog-source-feedback">
        来源反馈：#{{ sourceFeedbackId }}（由审核页转入；期望答案需人工填写，保存后仍按既有审核 / 回归流程验证）
      </div>
      <!-- 第 1 步：问题 + 智能预填 -->
      <div class="form-row">
        <label class="form-label">问题 <em>*</em></label>
        <el-input
          v-model="form.question"
          type="textarea"
          :rows="2"
          placeholder="按用户的原话写，例如：L10 在 2026-08-02 14:22 深圳黑屏，GPS 不上报"
        />
        <div class="prefill-bar">
          <el-button size="small" type="primary" plain :loading="prefilling" @click="doPrefill">
            智能预填
          </el-button>
          <span class="form-hint">
            从这句话里自动抽城市 / 设备 / 现象 / 时间，并按现有检索能力列出候选章节，你只需确认或改一处。
          </span>
        </div>
        <div v-if="prefillWarnings.length" class="prefill-warnings">
          <div v-for="(msg, i) in prefillWarnings" :key="i">· {{ msg }}</div>
        </div>
      </div>

      <!-- 第 2 步：槽位五键 -->
      <div class="form-row">
        <label class="form-label">槽位（检索与日志定位的依据）</label>
        <div class="slot-grid">
          <div class="slot-cell">
            <span class="slot-label">{{ vocab.labels.city || '城市' }}</span>
            <el-select v-model="form.slots.city" filterable allow-create clearable placeholder="选择或输入城市"
              size="small" style="width:100%">
              <el-option v-for="city in vocab.cities" :key="city" :label="city" :value="city" />
            </el-select>
          </div>
          <div class="slot-cell">
            <span class="slot-label">{{ vocab.labels.device || '设备名（型号）' }}</span>
            <el-input v-model="form.slots.device" size="small" placeholder="如 L10 / NL668" />
          </div>
          <div class="slot-cell slot-cell-wide">
            <span class="slot-label">{{ vocab.labels.phenomenon || '现象描述' }}</span>
            <el-select v-model="form.slots.phenomenon" filterable allow-create clearable
              placeholder="从现象词表里选，或输入后回车新增" size="small" style="width:100%">
              <el-option v-for="word in vocab.phenomenons" :key="word" :label="word" :value="word" />
            </el-select>
          </div>
          <div class="slot-cell">
            <span class="slot-label">{{ vocab.labels.time || '时间点（北京时间）' }}</span>
            <el-input v-model="form.slots.time" size="small" placeholder="2026-08-02 14:22" />
          </div>
          <div class="slot-cell slot-cell-check">
            <span class="slot-label">{{ vocab.labels.attachment || '日志附件' }}</span>
            <el-checkbox v-model="form.slots.attachment" size="small">该题附带日志</el-checkbox>
          </div>
        </div>
        <div class="form-hint">
          少填不会挡住提交，但回归时该题容易被判成「该追问」；若本来就想考追问，把期望结论选成 ask_slot 即可。
        </div>
      </div>

      <!-- 第 3 步：标准答案（人写）+ 结论 / 类别 / 设备 -->
      <div class="form-row">
        <label class="form-label">
          标准答案
          <em v-if="requiresAnswer">*</em>
        </label>
        <el-input v-model="form.expected_answer" type="textarea" :rows="4"
          placeholder="写出正确答案本身（不是「应命中的章节」，也不是解释）。这段话就是回归时的判卷依据。" />
        <div class="form-hint">
          期望结论为 answered / partially_answered 时必须填：没有标准答案的题无法判定答得对不对，也无法说清「差在哪一部分」，
          <strong>只能由人写</strong> —— 让模型写答案等于模型给自己判卷。
        </div>
      </div>

      <div class="form-row form-row-inline">
        <div class="form-col">
          <label class="form-label">期望结论 <em>*</em></label>
          <el-select v-model="form.expected_conclusion" style="width:100%" size="small">
            <el-option label="answered（应作答）" value="answered" />
            <el-option label="refused（应拒答）" value="refused" />
            <el-option label="ask_slot（应追问）" value="ask_slot" />
            <el-option label="time_mismatch（时间不符）" value="time_mismatch" />
            <el-option label="no_kb_entry（知识库无条目）" value="no_kb_entry" />
            <el-option label="partially_answered（答不全）" value="partially_answered" />
          </el-select>
          <div v-if="form.expected_conclusion === 'partially_answered'" class="form-hint">
            应作答但答不全：自动回归只能校验它落在「作答」分支，缺了哪一部分要人在标准答案里写清。
          </div>
        </div>
        <div class="form-col">
          <label class="form-label">类别</label>
          <el-select v-model="form.category" size="small" filterable allow-create clearable
            default-first-option placeholder="选择业务域（可输入词表外的值）">
            <el-option v-for="item in vocab.categories" :key="item" :label="item" :value="item">
              <span class="cat-opt">{{ item }}</span>
              <span v-if="vocab.category_descriptions[item]" class="cat-opt-desc">
                {{ vocab.category_descriptions[item] }}
              </span>
            </el-option>
          </el-select>
          <div v-if="categoryHint" class="form-hint">{{ categoryHint }}</div>
          <div v-if="categoryOutOfVocab" class="form-hint form-hint-warn">
            「{{ form.category }}」不在词表内，按域筛选会漏掉该题{{ categorySuggest ? `，是否改用「${categorySuggest}」？` : '' }}
            <el-button v-if="categorySuggest" link type="primary" size="small"
              @click="form.category = categorySuggest">改用</el-button>
          </div>
        </div>
        <div class="form-col">
          <label class="form-label">设备型号</label>
          <el-input v-model="form.device_model" size="small" placeholder="如：L10" />
        </div>
      </div>

      <!-- 第 4 步：期望章节 —— 候选点选，不回知识库翻 -->
      <div class="form-row">
        <label class="form-label">期望章节</label>
        <div v-if="selectedSections.length" class="kb-chips">
          <el-tag v-for="(ref, i) in selectedSections" :key="i" closable type="success" @close="removeSection(i)">
            #{{ ref.doc_id }} · {{ ref.section || '整篇' }}
          </el-tag>
        </div>
        <div v-else class="empty-inline">尚未选择：点下面的候选项即可加入</div>

        <div v-if="candidates.length" class="cand-list">
          <div v-for="(item, i) in candidates" :key="i" class="cand-item"
            :class="{ 'cand-item-active': isSectionSelected(item) }" role="button" tabindex="0"
            @click="toggleCandidate(item)" @keydown.enter.prevent="toggleCandidate(item)"
            @keydown.space.prevent="toggleCandidate(item)">
            <div class="cand-head">
              <span class="cand-title">#{{ item.doc_id }} · {{ item.title }}</span>
              <span class="cand-section">{{ item.section || '（整篇）' }}</span>
              <span v-if="item.has_profile" class="cand-flag">含诊断剧本</span>
              <span class="cand-score">{{ item.score != null ? Number(item.score).toFixed(3) : '—' }}</span>
            </div>
            <div class="cand-snippet">{{ item.snippet || '（无摘要）' }}</div>
          </div>
        </div>
        <div v-else class="empty-inline">
          还没有候选：先在问题里写清楚现象再点「智能预填」，或下面手动填文档 ID 与章节。
        </div>

        <div class="manual-kb">
          <el-input v-model="manualDocId" size="small" placeholder="文档 ID" style="width:110px" />
          <el-input v-model="manualSection" size="small" placeholder="章节标题（可留空表示整篇）" style="width:280px" />
          <el-button size="small" @click="addManualSection">手动添加</el-button>
        </div>
        <div class="form-hint">
          期望章节决定「检索是否找对了地方」。选了含诊断剧本的文档，下面的日志期望会自动带出，不需要你写。
        </div>
      </div>

      <!-- 第 5 步：日志期望（只读，由诊断剧本带出） -->
      <div class="form-row">
        <label class="form-label">日志期望（自动带出）</label>
        <div class="log-hint-box">
          <template v-if="logHints.length">
            <div v-for="(hint, i) in logHints" :key="i" class="log-hint-row">
              <span class="log-hint-doc">#{{ hint.doc_id }}</span>
              <span class="log-hint-label">关键词</span>
              <span>{{ hint.keywords.join('、') || '—' }}</span>
              <span class="log-hint-label">正则</span>
              <span>{{ hint.patterns.join('、') || '—' }}</span>
              <span class="log-hint-label">排除</span>
              <span>{{ hint.negatives.join('、') || '—' }}</span>
            </div>
          </template>
          <div v-else class="empty-inline">
            所选章节没有诊断剧本，或尚未选择章节 —— 该题将只校验知识库命中，不校验日志命中。
          </div>
        </div>
      </div>

      <div class="form-row">
        <label class="form-label">备注</label>
        <el-input v-model="form.note" type="textarea" :rows="2" placeholder="标注依据、证据链接等（可选）" />
      </div>

      <!-- 校验结果 -->
      <div v-if="issues.length" class="issue-box">
        <div v-for="(issue, i) in issues" :key="i" class="issue-line" :class="'issue-' + issue.level">
          <strong>{{ issue.level === 'blocking' ? '必须修正' : '建议' }}</strong>
          <span>{{ issue.message }}</span>
          <div v-if="issue.available && issue.available.length" class="issue-extra">
            该文档可用章节：{{ issue.available.map((a) => a.title).join('、') }}
          </div>
          <!-- 现象词表外的说法：给出近似词，点一下就替换，不必自己猜该改成什么 -->
          <div v-if="issue.suggested && issue.suggested.length" class="issue-extra">
            改成词表内的说法：
            <el-tag v-for="word in issue.suggested" :key="word" size="small" type="info"
              class="suggest-tag" @click="applyPhenomenon(word)">{{ word }}</el-tag>
          </div>
        </div>
      </div>

      <div v-if="!isEdit" class="form-row">
        <el-checkbox v-model="form.submit">直接提交审核（不勾选则存为草稿）</el-checkbox>
      </div>
      <div v-else class="form-hint">
        保存后样本版本号 +1，并重新回到审核链起点等待审核；「已失效」样本不会因编辑而自动复效。
      </div>
      <div class="form-hint form-hint-block">
        提交后按你的角色进入审核链：管理员直接生效；开发 → 管理员终审；
        测试 → 开发 → 管理员；普通用户 → 测试 → 开发 → 管理员。只有
        <strong>已生效</strong> 的样本参与 CI 回归。
      </div>
    </div>

    <template #footer>
      <el-button @click="visible = false">取消</el-button>
      <el-button :loading="validating" @click="runValidate">校验</el-button>
      <el-button type="primary" :loading="creating" :disabled="hasBlocking" @click="submitCreate">
        {{ isEdit ? '保存并重新提交审核' : '提交' }}
      </el-button>
    </template>
  </el-dialog>
</template>

<script setup lang="ts">
import { computed, reactive, ref, watch } from 'vue'
import { ElMessage } from 'element-plus'
import {
  createGoldenSample,
  getSlotVocabulary,
  prefillGoldenSample,
  updateGoldenSample,
  validateGoldenSample,
  type GoldenSample,
  type PrefillCandidate,
  type SlotVocabulary,
  type ValidateIssue,
} from '@/api/quality'

const props = defineProps<{
  modelValue: boolean
  /** 非 null 表示编辑模式（仅「已失效」样本可进） */
  sample: GoldenSample | null
  /** 来源反馈 id：API 返回 source_feedback_id 时优先，否则由黄金集页 query 上下文传入 */
  sourceFeedbackId?: number | null
}>()

const emit = defineEmits<{
  'update:modelValue': [value: boolean]
  saved: []
}>()

const visible = computed({
  get: () => props.modelValue,
  set: (value: boolean) => emit('update:modelValue', value),
})

const isEdit = computed(() => props.sample != null)
const sourceFeedbackId = computed<number | null>(() => {
  const row = props.sample
  if (row && typeof row.source_feedback_id === 'number' && row.source_feedback_id > 0) return row.source_feedback_id
  return typeof props.sourceFeedbackId === 'number' && props.sourceFeedbackId > 0 ? props.sourceFeedbackId : null
})

/* ---- 槽位五键：口径与后端 slot_gate 同源，前端不另抄一份 ---- */
const SLOT_KEYS = ['city', 'device', 'phenomenon', 'time', 'attachment'] as const

const vocab = reactive<SlotVocabulary>({
  keys: [...SLOT_KEYS],
  labels: {},
  cities: [],
  phenomenons: [],
  legacy_keys: {},
  categories: [],
  category_descriptions: {},
})

const form = reactive({
  question: '',
  expected_answer: '',
  expected_conclusion: 'answered',
  category: '',
  device_model: '',
  slots: {
    city: '' as string | null,
    device: '' as string | null,
    phenomenon: '' as string | null,
    time: '' as string | null,
    attachment: false,
  },
  note: '',
  submit: true,
})

const selectedSections = ref<Array<{ doc_id: number; section?: string }>>([])
const candidates = ref<PrefillCandidate[]>([])
const prefillWarnings = ref<string[]>([])
const prefilling = ref(false)
const validating = ref(false)
const creating = ref(false)
const issues = ref<ValidateIssue[]>([])
const manualDocId = ref('')
const manualSection = ref('')
/** 类别推断依据：让「填了的类别是哪来的」可见，避免人以为是自己填的 */
const categorySource = ref('')

const hasBlocking = computed(() => issues.value.some((i) => i.level === 'blocking'))

// 与后端 ANSWER_REQUIRING_CONCLUSIONS 同口径：这两类都靠标准答案判分，
// 答不全尤其需要它才能说清「缺了哪一块」。
const requiresAnswer = computed(() => (
  form.expected_conclusion === 'answered' || form.expected_conclusion === 'partially_answered'
))

const categoryHint = computed(() => {
  switch (categorySource.value) {
    case 'no_candidates':
      return '自动判为负样本（没有命中任何知识条目）'
    case 'doc_category':
      return '取自命中文档的类别（知识库维护者填的那个）'
    case 'sample_majority':
      return '沿用了引用该文档的样本的多数类别'
    case 'doc_title':
      return '取自命中文档的标题'
    default:
      return ''
  }
})

/** 词表外的类别：只提示不拦截 —— 挡死会让人绕过界面直接改库 */
const categoryOutOfVocab = computed(() => {
  const value = form.category.trim()
  return !!value && !vocab.categories.includes(value)
})

/** 词表外写法的近似建议（「苏标协议」→「苏标」），供一键替换 */
const categorySuggest = computed(() => {
  const value = form.category.trim()
  if (!value) return ''
  const hit = vocab.categories.find(
    (item) => value.includes(item) || item.includes(value),
  )
  return hit && hit !== value ? hit : ''
})

/** 日志期望：由已选中章节的诊断剧本带出（同一文档取一次） */
const logHints = computed(() => {
  const byDoc = new Map<number, { doc_id: number; keywords: string[]; patterns: string[]; negatives: string[] }>()
  for (const item of candidates.value) {
    if (!item.has_profile || item.doc_id == null) continue
    if (!selectedSections.value.some((s) => s.doc_id === item.doc_id)) continue
    if (byDoc.has(item.doc_id)) continue
    byDoc.set(item.doc_id, {
      doc_id: item.doc_id,
      keywords: item.log_keywords || [],
      patterns: item.log_patterns || [],
      negatives: item.negative_patterns || [],
    })
  }
  return Array.from(byDoc.values())
})

let vocabLoaded = false
async function loadVocabulary() {
  if (vocabLoaded) return
  try {
    const data = await getSlotVocabulary()
    vocab.keys = data.keys?.length ? data.keys : [...SLOT_KEYS]
    vocab.labels = data.labels || {}
    vocab.cities = data.cities || []
    vocab.phenomenons = data.phenomenons || []
    vocab.legacy_keys = data.legacy_keys || {}
    vocab.categories = data.categories || []
    vocab.category_descriptions = data.category_descriptions || {}
    vocabLoaded = true
  } catch {
    /* 词表拉不到不影响手填 */
  }
}

function resetForm() {
  form.question = ''
  form.expected_answer = ''
  form.expected_conclusion = 'answered'
  form.category = ''
  form.device_model = ''
  categorySource.value = ''
  applySlots(null)
  form.note = ''
  form.submit = true
  selectedSections.value = []
  candidates.value = []
  prefillWarnings.value = []
  issues.value = []
  manualDocId.value = ''
  manualSection.value = ''
}

/** 任意槽位对象 → 五个字段（兼容历史键 time_beijing / has_attachment 已由后端归一化） */
function applySlots(raw: Record<string, unknown> | null | undefined) {
  form.slots.city = (raw?.city as string) || ''
  form.slots.device = (raw?.device as string) || ''
  form.slots.phenomenon = (raw?.phenomenon as string) || ''
  form.slots.time = (raw?.time as string) || ''
  form.slots.attachment = Boolean(raw?.attachment)
}

/** 表单槽位 → 后端对象：空值不落，attachment 为 false 时不落 */
function slotsPayload(): Record<string, unknown> | null {
  const out: Record<string, unknown> = {}
  for (const key of SLOT_KEYS) {
    if (key === 'attachment') {
      if (form.slots.attachment) out.attachment = true
      continue
    }
    const value = (form.slots[key] || '').trim()
    if (value) out[key] = value
  }
  return Object.keys(out).length ? out : null
}

function currentPayload() {
  return {
    question: form.question.trim(),
    expected_answer: form.expected_answer.trim() || null,
    expected_conclusion: form.expected_conclusion,
    category: form.category.trim() || null,
    device_model: form.device_model.trim() || null,
    slots: slotsPayload(),
    kb_expected: selectedSections.value.length
      ? selectedSections.value.map((s) =>
          s.section ? { doc_id: s.doc_id, section: s.section } : { doc_id: s.doc_id },
        )
      : null,
    note: form.note.trim() || null,
  }
}

function isSectionSelected(item: PrefillCandidate): boolean {
  if (item.doc_id == null) return false
  return selectedSections.value.some(
    (s) => s.doc_id === item.doc_id && (s.section || '') === (item.section || ''),
  )
}

function toggleCandidate(item: PrefillCandidate) {
  if (item.doc_id == null) return
  const idx = selectedSections.value.findIndex(
    (s) => s.doc_id === item.doc_id && (s.section || '') === (item.section || ''),
  )
  if (idx >= 0) selectedSections.value.splice(idx, 1)
  else selectedSections.value.push({ doc_id: item.doc_id, section: item.section || undefined })
  issues.value = []
}

function removeSection(index: number) {
  selectedSections.value.splice(index, 1)
  issues.value = []
}

function addManualSection() {
  const docId = Number(manualDocId.value.trim())
  if (!docId || Number.isNaN(docId)) {
    ElMessage.warning('文档 ID 必须是数字')
    return
  }
  const section = manualSection.value.trim() || undefined
  if (selectedSections.value.some((s) => s.doc_id === docId && (s.section || '') === (section || ''))) {
    ElMessage.warning('该章节已在列表中')
    return
  }
  selectedSections.value.push({ doc_id: docId, section })
  manualDocId.value = ''
  manualSection.value = ''
  issues.value = []
}

/** 一句自然语言 → 槽位 + 候选章节 + 推断类别/结论 */
async function doPrefill() {
  const question = form.question.trim()
  if (!question) {
    ElMessage.warning('先把问题写完再预填')
    return
  }
  prefilling.value = true
  try {
    const result = await prefillGoldenSample({
      question,
      expected_answer: form.expected_answer.trim() || null,
      has_attachment: form.slots.attachment,
      limit: 5,
    })
    applySlots(result.slots)
    candidates.value = result.candidates || []
    prefillWarnings.value = result.warnings || []
    if (result.derived?.category && !form.category.trim()) {
      form.category = result.derived.category
      categorySource.value = result.derived.category_source || ''
    }
    if (result.derived?.device_model && !form.device_model.trim()) {
      form.device_model = result.derived.device_model
    }
    form.expected_conclusion = result.derived?.expected_conclusion || form.expected_conclusion
    /* 候选章节不自动选中：期望章节是判卷基准，必须由人确认 */
    ElMessage.success(
      result.complete ? '已预填，请确认期望章节' : `已预填，还差：${(result.missing || []).join('、')}`,
    )
  } catch (error: any) {
    ElMessage.error('预填失败：' + (error?.response?.data?.detail || error?.message || '未知错误'))
  } finally {
    prefilling.value = false
  }
}

/** 点一下把现象换成词表内的说法，并立刻重校验（建议项点了就该消失） */
async function applyPhenomenon(word: string) {
  form.slots.phenomenon = word
  await runValidate()
}

async function runValidate(): Promise<boolean> {
  if (!form.question.trim()) {
    ElMessage.warning('问题不能为空')
    return false
  }
  validating.value = true
  try {
    const result = await validateGoldenSample({
      ...currentPayload(),
      sample_id: props.sample?.id ?? null,
    })
    issues.value = result.issues || []
    if (result.ok) {
      ElMessage.success('校验通过')
      return true
    }
    ElMessage.warning(`有 ${result.blocking_count} 处必须修正`)
    return false
  } catch (error: any) {
    ElMessage.error('校验失败：' + (error?.response?.data?.detail || error?.message || '未知错误'))
    return false
  } finally {
    validating.value = false
  }
}

async function submitCreate() {
  if (!form.question.trim()) {
    ElMessage.warning('问题不能为空')
    return
  }
  /* 提交前必过校验：blocking 项拦在本地，既不进后端也不落库 */
  const passed = await runValidate()
  if (!passed) return
  const payload = currentPayload()
  creating.value = true
  try {
    if (props.sample == null) {
      const sample = await createGoldenSample({ ...payload, submit: form.submit })
      ElMessage.success(sample.status === 'approved' ? '已创建并生效' : '已提交，等待审核')
    } else {
      const sample = await updateGoldenSample(props.sample.id, payload)
      ElMessage.success(
        sample.status === 'approved' ? '已保存并生效（管理员样本）' : '已保存，重新提交审核',
      )
    }
    visible.value = false
    emit('saved')
  } catch (error: any) {
    ElMessage.error(
      (props.sample == null ? '创建失败：' : '保存失败：')
      + (error?.response?.data?.detail || error?.message || '未知错误'),
    )
  } finally {
    creating.value = false
  }
}

/** 打开时装载：新增清空，编辑回填（含槽位结构化与章节 chip） */
watch(
  () => props.modelValue,
  (open) => {
    if (!open) return
    const sample = props.sample
    if (sample == null) {
      resetForm()
    } else {
      form.question = sample.question || ''
      form.expected_answer = sample.expected_answer || ''
      form.expected_conclusion = sample.expected_conclusion || 'answered'
      form.category = sample.category || ''
      categorySource.value = ''
      form.device_model = sample.device_model || ''
      applySlots(sample.slots)
      form.note = sample.note || ''
      form.submit = true
      selectedSections.value = (sample.kb_expected || [])
        .filter((ref) => ref && ref.doc_id != null)
        .map((ref) => ({ doc_id: Number(ref.doc_id), section: ref.section || undefined }))
      candidates.value = []
      prefillWarnings.value = []
      issues.value = []
      manualDocId.value = ''
      manualSection.value = ''
    }
    void loadVocabulary()
  },
  { immediate: true },
)
</script>

<style scoped>
.source-feedback-hint {
  margin-bottom: 12px;
  padding: 8px 10px;
  border-radius: 6px;
  font-size: 13px;
  line-height: 1.6;
  color: var(--el-color-primary, #409eff);
  background: var(--el-color-primary-light-9, #ecf5ff);
}
/* 新增表单 */
.form-row {
  margin-bottom: 14px;
}

.form-row-inline {
  display: flex;
  gap: 12px;
}

.form-col {
  flex: 1;
  min-width: 0;
}

.form-label {
  display: block;
  margin-bottom: 6px;
  font-size: 13px;
  color: var(--chat-popup-text, #303133);
}

.form-label em {
  color: #f56c6c;
  font-style: normal;
}

.form-hint {
  margin-top: 4px;
  font-size: 12px;
  color: var(--chat-source-muted, #909399);
}

.form-hint-warn {
  color: #b88230;
}

.cat-opt {
  display: inline-block;
  min-width: 72px;
}

.cat-opt-desc {
  margin-left: 12px;
  font-size: 12px;
  color: #909399;
}

.form-hint-block {
  margin-top: 10px;
  line-height: 1.7;
}

/* ---- 预填、槽位、候选章节、校验 ---- */
.prefill-bar {
  display: flex;
  align-items: center;
  gap: 10px;
  margin-top: 6px;
}

.prefill-bar .form-hint {
  margin-top: 0;
  flex: 1;
}

.prefill-warnings {
  margin-top: 6px;
  padding: 6px 10px;
  font-size: 12px;
  line-height: 1.7;
  color: #b88230;
  background: #fdf6ec;
  border-radius: 4px;
}

.slot-grid {
  display: grid;
  grid-template-columns: repeat(4, 1fr);
  gap: 10px;
}

.slot-cell {
  display: flex;
  flex-direction: column;
  gap: 4px;
  min-width: 0;
}

.slot-cell-wide {
  grid-column: span 2;
}

.slot-cell-check {
  justify-content: flex-end;
}

.slot-label {
  font-size: 12px;
  color: var(--chat-source-muted, #909399);
}

.empty-inline {
  font-size: 12px;
  color: #b0b3b8;
}

.kb-chips {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  margin-bottom: 6px;
}

.cand-list {
  display: flex;
  flex-direction: column;
  gap: 6px;
  max-height: 260px;
  overflow: auto;
  margin-bottom: 8px;
}

.cand-item {
  padding: 8px 10px;
  border: 1px solid var(--chat-popup-border, #e4e7ed);
  border-radius: 6px;
  cursor: pointer;
  transition: border-color .15s, background .15s;
}

.cand-item:hover {
  border-color: var(--el-color-primary, #409eff);
}

.cand-item-active {
  border-color: var(--el-color-success, #67c23a);
  background: #f0f9eb;
}

.cand-head {
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: 13px;
}

.cand-title {
  font-weight: 600;
}

.cand-section {
  font-size: 12px;
  color: var(--el-color-primary, #409eff);
}

.cand-flag {
  padding: 0 5px;
  font-size: 11px;
  color: #67c23a;
  border: 1px solid #b3e19d;
  border-radius: 3px;
}

.cand-score {
  margin-left: auto;
  font-size: 11px;
  color: #909399;
  font-variant-numeric: tabular-nums;
}

.cand-snippet {
  margin-top: 4px;
  font-size: 12px;
  line-height: 1.6;
  color: #606266;
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
}

.manual-kb {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-top: 4px;
}

.log-hint-box {
  padding: 8px 10px;
  min-height: 40px;
  font-size: 12px;
  background: var(--el-fill-color-light, #f5f7fa);
  border-radius: 6px;
}

.log-hint-row {
  display: flex;
  flex-wrap: wrap;
  align-items: baseline;
  gap: 6px;
  line-height: 1.8;
}

.log-hint-doc {
  font-weight: 600;
  color: var(--el-color-primary, #409eff);
}

.log-hint-label {
  color: #909399;
}

.issue-box {
  margin-top: 4px;
  padding: 8px 10px;
  font-size: 12px;
  line-height: 1.7;
  background: var(--el-fill-color-light, #f5f7fa);
  border-radius: 6px;
}

.issue-line {
  display: flex;
  gap: 8px;
}

.issue-line + .issue-line {
  margin-top: 4px;
}

.issue-blocking strong {
  color: #f56c6c;
  white-space: nowrap;
}

.issue-warning strong {
  color: #e6a23c;
  white-space: nowrap;
}

.issue-extra {
  padding-left: 8px;
  color: #909399;
}
.suggest-tag {
  margin: 0 4px;
  cursor: pointer;
}
</style>
