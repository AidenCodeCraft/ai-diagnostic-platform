<template>
  <div class="chat-messages" :class="{ 'is-empty': isEmpty }" ref="container">
    <div v-if="messages.length === 0" class="welcome-full">
      <div class="welcome-inner">
        <div class="welcome-icon">
          <svg width="48" height="48" viewBox="0 0 24 24" fill="none" stroke="#9ca3af" stroke-width="1.5">
            <circle cx="12" cy="12" r="10" />
            <path d="M8 14s1.5 2 4 2 4-2 4-2" />
            <line x1="9" y1="9" x2="9.01" y2="9" />
            <line x1="15" y1="9" x2="15.01" y2="9" />
          </svg>
        </div>
        <h2>有什么可以帮助你的？</h2>
      </div>
    </div>

    <template v-else>
      <div v-for="msg in sorted" :key="msg.id" class="message-row" :class="msg.role">
        <div class="message-body">
          <!-- AI 思考过程：进行中默认展开；回答结束后默认收起为一行摘要，点击可复查（手动选择按单条记住，不删除内容） -->
          <div v-if="msg.role === 'assistant' && msg.thinking && (msg.thinking.text || msg.thinking.active)"
            class="think-block">
            <div class="think-header">
              <button class="think-toggle" @click="toggleThink(msg)">
                <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
                  <circle cx="12" cy="12" r="10" />
                  <path d="M12 6v6l4 2" />
                </svg>
                <span>{{ isThinkLive(msg) ? '正在思考...' : `已思考（用时 ${msg.thinking.elapsed || 1} 秒）` }}</span>
                <span class="think-action">{{ isThinkOpen(msg) ? '收起' : '展开' }}</span>
                <svg class="think-arrow" :class="{ open: isThinkOpen(msg) }" width="12" height="12"
                  viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
                  <polyline points="6 9 12 15 18 9" />
                </svg>
              </button>
            </div>
            <div v-show="isThinkOpen(msg)" class="think-body">{{ msg.thinking.text || '正在准备回答…' }}</div>
          </div>
          <UserImageStrip
            v-if="msg.role === 'user' && msg.imageIds && msg.imageIds.length"
            :image-ids="msg.imageIds" />
          <div v-if="msg.files && msg.files.length > 0" class="msg-files">
            <div v-for="(f, i) in msg.files" :key="i" class="msg-file-card" @click="$emit('previewFile', f)"
              :title="'点击预览 ' + f.name">
              <span class="msg-file-icon">{{ fileIconEmoji(f.type) }}</span>
              <span class="msg-file-name">{{ f.name }}</span>
              <span class="msg-file-size">{{ formatSize(f.size) }}</span>
            </div>
          </div>
          <!-- PM-M1 实际模型 / 版本标注（每条回答独立，不用会话创建模型替代） -->
          <div v-if="msg.role === 'assistant' && msg.content" class="msg-model-row">
            <span class="msg-model-label">{{ currentModel(msg) }}</span>
            <span class="msg-model-version">v{{ versionIndex(msg) + 1 }}/{{ versionTotal(msg) }}</span>
          </div>
          <ConclusionCard v-if="canShowConclusion(msg)"
            :session-id="props.chatId as number" :message-id="conclusionMessageId(msg)"
            :body-collapsed="isBodyCollapsed(msg)"
            @update:body-collapsed="setBodyCollapsed(msg, $event)" />
          <div class="message-bubble" v-show="msg.role !== 'assistant' || !isBodyCollapsed(msg)"
            :class="{ 'is-editing': editingId === msg.id }">
            <div v-if="editingId === msg.id" class="msg-edit">
              <textarea ref="editTextarea" v-model="editText" class="msg-edit-textarea" rows="1" placeholder="修改提问内容…"
                @input="autoGrowEdit" @keydown.enter.exact.prevent="submitEdit(msg)"
                @keydown.escape="cancelEdit"></textarea>
              <div class="msg-edit-actions">
                <span class="msg-edit-hint">Enter 发送 · Esc 取消</span>
                <button class="msg-edit-btn" @click="cancelEdit">取消</button>
                <button class="msg-edit-btn primary" :disabled="!editText.trim()" @click="submitEdit(msg)">发送</button>
              </div>
            </div>
            <div v-else class="msg-content"
              v-html="renderContent(msg.content, msg, msg.files && msg.files.length > 0, msg.sources, msg.thinking?.active)"
              @click="onMsgContentClick($event, msg)" @mouseover="onMsgContentMouseOver" @mouseout="onMsgContentMouseOut"></div>
            <div v-if="msg.clarification && msg.clarification.length" class="clarify-block">
              <div v-for="(q, qi) in msg.clarification" :key="qi" class="clarify-item">
                <span class="clarify-label">{{ q.label }}</span>
                <div class="clarify-options">
                  <button v-for="opt in (q.options || [])" :key="opt" type="button" class="clarify-option"
                    @click="pickClarification(opt)">{{ opt }}</button>
                </div>
              </div>
            </div>
            <div v-if="msg._renderedSources && !isNoMatchResponse(msg.content)" class="msg-sources"
              v-html="msg._renderedSources" @click="onMsgContentClick($event, msg)" @mouseover="onMsgContentMouseOver"
              @mouseout="onMsgContentMouseOut"></div>
            <KnowledgeImageGallery
              v-if="msg.role === 'assistant' && msg.content && !loading && !msg.thinking?.active && !isNoMatchResponse(msg.content) && getImages(msg).length > 0"
              :images="getImages(msg)" />
          </div>
          <div v-if="msg.role === 'assistant' && msg.status === 'failed'" class="msg-failed">
            <div class="msg-failed-text">{{ msg.errorMessage || '分析失败，可重试' }}</div>
            <button v-if="msg.logId" class="msg-retry-btn" @click="emit('retryAnalysis', msg)">重试分析</button>
            <button v-else class="msg-retry-btn" @click="emit('reupload', msg)">重新上传</button>
          </div>
          <div v-if="msg.role === 'assistant' && msg.content && !msg.thinking?.active && !loading"
            class="message-actions">
            <el-tooltip :content="copiedId === msg.id ? '已复制' : '复制'" placement="bottom"
              popper-class="chat-action-tooltip" :show-after="0">
              <button class="action-btn" :class="{ active: copiedId === msg.id }" @click="copyMessage(msg)">
                <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
                  <rect x="9" y="9" width="13" height="13" rx="2" />
                  <path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1" />
                </svg>
              </button>
            </el-tooltip>
            <el-tooltip content="重新生成" placement="bottom" popper-class="chat-action-tooltip" :show-after="0">
              <button class="action-btn" @click="regenerateMessage(msg)">
                <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
                  <polyline points="23 4 23 10 17 10" />
                  <polyline points="1 20 1 14 7 14" />
                  <path d="M3.51 9a9 9 0 0 1 14.85-3.36L23 10M1 14l4.64 4.36A9 9 0 0 0 20.49 15" />
                </svg>
              </button>
            </el-tooltip>
            <el-tooltip content="有帮助" placement="bottom" popper-class="chat-action-tooltip" :show-after="0">
              <button class="action-btn like-btn" :class="{ active: isLiked(msg) }" :disabled="isFeedbackBusy(msg)"
                data-testid="answer-action-like" :aria-pressed="isLiked(msg)" @click="likeMessage(msg)">
                <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
                  <path
                    d="M14 9V5a3 3 0 0 0-3-3l-4 9v11h11.28a2 2 0 0 0 2-1.7l1.38-9a2 2 0 0 0-2-2.3zM7 22H4a2 2 0 0 1-2-2v-7a2 2 0 0 1 2-2h3" />
                </svg>
              </button>
            </el-tooltip>
            <el-tooltip content="无帮助" placement="bottom" popper-class="chat-action-tooltip" :show-after="0">
              <button class="action-btn dislike-btn" :class="{ active: isDisliked(msg) }" :disabled="isFeedbackBusy(msg)"
                data-testid="answer-action-dislike" :aria-pressed="isDisliked(msg)" @click="dislikeMessage(msg)">
                <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
                  <path
                    d="M10 15v4a3 3 0 0 0 3 3l4-9V2H5.72a2 2 0 0 0-2 1.7l-1.38 9a2 2 0 0 0 2 2.3zm7-13h2.67A2.31 2.31 0 0 1 22 4v7a2.31 2.31 0 0 1-2.33 2H17" />
                </svg>
              </button>
            </el-tooltip>
            <button type="button" class="action-btn ux-label-btn" title="打开引用证据" @click="emit('openEvidence', msg)">引用证据</button>
            <!-- 低频/场景型动作收进“更多”；场景型快捷动作嵌在同一菜单内直接渲染三项。 -->
            <div class="more-actions">
              <button type="button" class="action-btn ux-label-btn more-actions-trigger" title="更多回答操作"
                aria-haspopup="menu" :aria-expanded="isMoreOpen(msg)" :aria-controls="moreMenuId(msg)"
                :id="moreTriggerId(msg)" data-testid="answer-action-more" @click="toggleMoreMenu(msg)"
                @keydown.arrow-down.prevent="openMoreMenu(msg, 'first')"
                @keydown.arrow-up.prevent="openMoreMenu(msg, 'last')">
                更多<span class="more-actions-caret" aria-hidden="true">▾</span>
              </button>
              <div v-if="isMoreOpen(msg)" :id="moreMenuId(msg)" class="message-actions-menu" role="menu"
                aria-label="更多回答操作" data-testid="answer-actions-more-menu" @keydown="onMoreMenuKeydown($event, msg)">
                <button v-if="canAnnotateAsSample" type="button" role="menuitem" class="more-action-item annotate-btn"
                  data-testid="answer-action-annotate" @click="annotateFromMore(msg)">标注为回归样本</button>
                <button type="button" role="menuitem" class="more-action-item favorite-btn"
                  :class="{ active: isFavorited(msg) }" :title="isFavorited(msg) ? '取消收藏' : '收藏回答'"
                  :aria-pressed="isFavorited(msg)" data-testid="answer-action-favorite" @click="toggleFavoriteFromMore(msg)">
                  {{ isFavorited(msg) ? '★ 取消收藏' : '☆ 收藏' }}
                </button>
                <button v-if="versionTotal(msg) > 1" type="button" role="menuitem"
                  class="more-action-item compare-version-btn" title="对比版本" data-testid="answer-action-compare"
                  @click="compareFromMore(msg)">对比版本</button>
                <button type="button" role="menuitem" class="more-action-item export-msg-btn" title="导出交付…"
                  data-testid="answer-action-export" @click="exportFromMore(msg)">导出…</button>
                <QuickActionsDialog embedded :session-id="props.chatId" :message-id="msg._dbId ?? null"
                  :question="questionFor(msg)" @fill="emit('fillInput', $event)" @send="emit('sendAction', $event)"
                  @done="closeMoreMenu" />
              </div>
            </div>
          </div>
          <div v-else-if="msg.role === 'user' && msg.content && editingId !== msg.id" class="message-actions">
            <el-tooltip content="编辑" placement="bottom" popper-class="chat-action-tooltip" :show-after="0">
              <button class="action-btn" @click="startEdit(msg)">
                <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
                  <path d="M17 3a2.83 2.83 0 1 1 4 4L7.5 20.5 2 22l1.5-5.5Z" />
                </svg>
              </button>
            </el-tooltip>
            <el-tooltip content="复制" placement="bottom" popper-class="chat-action-tooltip" :show-after="0">
              <button class="action-btn" @click="copyMessage(msg)">
                <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
                  <rect x="9" y="9" width="13" height="13" rx="2" />
                  <path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1" />
                </svg>
              </button>
            </el-tooltip>
            <!-- 编辑重发后的版本切换（位于复制按钮之后） -->
            <div v-if="!loading && msg.versions && msg.versions.length > 1" class="msg-version-nav">
              <button class="ver-btn" :disabled="(msg.activeVersion ?? 0) <= 0"
                @click="switchVersion(msg, -1)">‹</button>
              <span class="ver-count">{{ (msg.activeVersion ?? 0) + 1 }} / {{ msg.versions.length }}</span>
              <button class="ver-btn" :disabled="(msg.activeVersion ?? 0) >= msg.versions.length - 1"
                @click="switchVersion(msg, 1)">›</button>
            </div>
          </div>
          <!-- PM-M3 回执状态（按版本归属；文案明确不承诺个人回复） -->
          <div v-if="msg.role === 'assistant' && receiptFor(msg)" class="fb-receipt"
            :class="receiptStatusClass(receiptFor(msg))" data-testid="feedback-receipt">
            <div class="fb-receipt-line">
              <span class="fb-receipt-recorded">已记录反馈 · 工单 {{ receiptIdentifier(receiptFor(msg)) }}（{{ receiptStatusLabel(receiptFor(msg)) }}）</span>
              <span v-if="receiptGolden(receiptFor(msg))" class="fb-receipt-golden">已纳入改进样本</span>
              <button v-if="isReceiptActive(receiptFor(msg)) && !isFeedbackBusy(msg)" type="button"
                class="fb-receipt-withdraw" @click="withdrawReceipt(msg)">撤回</button>
            </div>
            <div class="fb-receipt-note">已记录反馈，用于改进回答质量；不会承诺个人回复</div>
          </div>
          <div v-if="msg.role === 'assistant' && msg._feedbackError" class="fb-action-error">{{ msg._feedbackError }}</div>
        </div>
      </div>
      <div v-if="loading" class="message-row assistant">
        <div class="message-avatar">
          <svg width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="#2563eb" stroke-width="1.5">
            <circle cx="12" cy="12" r="10" />
            <path d="M8 14s1.5 2 4 2 4-2 4-2" />
          </svg>
        </div>
        <div class="message-body">
          <div class="message-bubble typing">
            <span class="dot"></span><span class="dot"></span><span class="dot"></span>
          </div>
        </div>
      </div>
    </template>

    <!-- 引用文档 Tooltip -->
    <Teleport to="body">
      <div v-if="tooltip.visible" class="ref-tooltip" :style="{ top: tooltip.y + 'px', left: tooltip.x + 'px' }"
        @mouseenter="cancelTooltipHide" @mouseleave="scheduleTooltipHide">
        <div class="ref-tooltip-title">{{ tooltip.title }}</div>
        <div class="ref-tooltip-source">{{ tooltip.source }}</div>
        <div class="ref-tooltip-excerpt" v-html="tooltip.excerptRendered"></div>
      </div>
    </Teleport>

    <!-- 右侧文档预览面板 -->
    <Teleport to="body">
      <div v-if="docPanel.visible" class="doc-panel-overlay" @click="closeDocPanel"></div>
      <div v-if="docPanel.visible" class="doc-panel">
        <div class="doc-panel-header">
          <span class="doc-panel-title">{{ docPanel.title }}</span>
          <button class="doc-panel-close" @click="closeDocPanel" title="关闭">
            <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
              <line x1="18" y1="6" x2="6" y2="18" />
              <line x1="6" y1="6" x2="18" y2="18" />
            </svg>
          </button>
        </div>
        <div class="doc-panel-body">
          <div v-if="docPanel.loading" class="doc-panel-spinner">
            <div class="spinner"></div>
          </div>
          <div v-else-if="docPanel.error" class="doc-panel-error">{{ docPanel.error }}</div>
          <div v-else class="doc-panel-content" v-html="docPanel.renderedContent" ref="docPanelContentRef"></div>
        </div>
      </div>
    </Teleport>

    <!-- 无帮助反馈弹框：类型选择 + 非必填说明 -->
    <Teleport to="body">
      <div v-if="feedbackDialog.visible" class="fb-overlay" @click.self="requestCloseFeedbackDialog">
        <div class="fb-dialog" role="dialog" aria-modal="true">
          <div class="fb-header">
            <span class="fb-title">{{ feedbackDialog.mode === 'edit' ? '修改反馈' : '这个回答哪里可以更好？' }}</span>
            <button class="fb-close" :disabled="feedbackDialog.submitting" @click="requestCloseFeedbackDialog" title="关闭">
              <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
                <line x1="18" y1="6" x2="6" y2="18" />
                <line x1="6" y1="6" x2="18" y2="18" />
              </svg>
            </button>
          </div>
          <div class="fb-body">
            <div class="fb-label">反馈类型</div>
            <div class="fb-types">
              <button v-for="t in feedbackDialog.types" :key="t.code" class="fb-type"
                :class="{ active: feedbackDialog.typeCode === t.code }"
                :disabled="feedbackDialog.submitting"
                @click="feedbackDialog.typeCode = t.code">{{ t.label }}</button>
            </div>
            <div class="fb-label">补充说明<span class="fb-optional">（可选补充设备型号、错误码或缺失的信息）</span></div>
            <div class="fb-quick-reasons" role="group" aria-label="快捷原因（可多选）">
              <button v-for="reason in FEEDBACK_QUICK_REASONS" :key="reason" type="button" class="fb-quick-reason"
                :class="{ active: feedbackDialog.quickReasons.includes(reason) }"
                :aria-pressed="feedbackDialog.quickReasons.includes(reason)" :disabled="feedbackDialog.submitting"
                @click="toggleQuickReason(reason)">{{ reason }}</button>
            </div>
            <textarea v-model="feedbackDialog.content" class="fb-textarea" rows="4" maxlength="2000"
              :disabled="feedbackDialog.submitting"
              placeholder="可补充：设备型号 / 错误码 / 缺少哪些信息…"></textarea>
            <div v-if="feedbackDialog.error" class="fb-error">{{ feedbackDialog.error }}</div>
          </div>
          <div class="fb-footer">
            <button class="fb-btn" :disabled="feedbackDialog.submitting" @click="requestCloseFeedbackDialog">取消</button>
            <button class="fb-btn primary" :disabled="feedbackDialog.submitting" @click="submitDislikeFeedback">
              {{ feedbackDialog.submitting ? '提交中…' : (feedbackDialog.mode === 'edit' ? '保存修改' : '提交') }}
            </button>
          </div>
        </div>
      </div>
    </Teleport>
    <VersionCompareDialog v-model="versionCompareVisible" :msg="versionCompareMsg" :user-msg="versionCompareUserMsg"
      @switch-version="handleCompareSwitch" />
    <FavoriteDialog v-model="favoriteDialogVisible" :favorite="favoriteDialogFavorite" :session-id="props.chatId ?? null"
      :message-id="favoriteDialogMsg?._dbId ?? null" :question="favoriteDialogMsg ? questionFor(favoriteDialogMsg) : ''"
      :answer="favoriteDialogMsg?.content || ''" @saved="onFavoriteSaved" />
  </div>
</template>

<script setup lang="ts">
import { ref, computed, watch, nextTick, onBeforeUnmount, onMounted, reactive } from 'vue'
import { getActivePinia } from 'pinia'
import { useUserStore } from '@/stores/user'
import { renderMarkdown } from '@/utils/markdown'
import { anchorCandidate } from '@/utils/markdownLine'
import { splitSourcesFromContent, normalizeCitationMarkdown, processRefLinks } from '@/utils/citations'
import { useFormat } from '@/composables/useFormat'
import { chatApi, type ChatImage } from '@/api/chat'
import {
  listFeedbackTypes, submitFeedback, listFeedbackReceipts,
  updateFeedbackReceipt, withdrawFeedbackReceipt,
  type FeedbackType, type FeedbackReceipt,
} from '@/api/feedback'
import { knowledgeApi } from '@/api/knowledge'
import { workspaceApi, type WorkspaceFavorite } from '@/api/workspace'
import { ElMessage } from 'element-plus'
import {
  versionIndex, versionTotal, receiptIdentifier, isReceiptActive,
  receiptStatusLabel, receiptStatusClass, receiptGolden, normalizeSubmitReceipt, receiptVersionIndex,
} from '@/utils/feedbackReceipt'
import KnowledgeImageGallery from './KnowledgeImageGallery.vue'
import UserImageStrip from './UserImageStrip.vue'
import ConclusionCard from './ux/ConclusionCard.vue'
import VersionCompareDialog from './ux/VersionCompareDialog.vue'
import FavoriteDialog from './ux/FavoriteDialog.vue'
import QuickActionsDialog from './ux/QuickActionsDialog.vue'

const { formatFileSize, fileIcon } = useFormat()

// 仅管理员/开发者/质量角色可把回答标注为回归样本；普通用户/工程师/未知角色一律不显示。
// 测试环境可能未安装 Pinia：无活动实例时不显示（fail-closed）。
const userStore = getActivePinia() ? useUserStore() : null
const canAnnotateAsSample = computed<boolean>(() => {
  const role = String((userStore?.user as any)?.role || '').trim().toLowerCase()
  return role === 'admin' || role === 'developer' || role === 'quality'
})

const props = defineProps<{
  messages: any[]
  loading: boolean
  isEmpty?: boolean
  chatId?: number
  /** 仅作为历史消息没有 model 时的回退展示，不代表每条回答实际模型 */
  sessionModel?: string
}>()

const emit = defineEmits<{
  (e: 'previewFile', file: { name: string; size: number; type: string }): void
  (e: 'openKnowledge', source: { id?: number; title: string }): void
  (e: 'regenerate', msg: any): void
  /** 内联编辑完成后重发（携带修改后的文本，由父组件做版本化保存） */
  (e: 'editSend', msg: any, newText: string): void
  /** 切换消息版本（编辑重发历史） */
  (e: 'switchVersion', msg: any, index: number): void
  (e: 'selectClarification', text: string): void
  /** 标注为回归样本（携带被标注的 assistant 消息） */
  (e: 'annotate', msg: any): void
  /** 失败分析消息重试（沿用消息上的 logId 重新建任务） */
  (e: 'retryAnalysis', msg: any): void
  /** 上传阶段就失败（没有 logId）：重新选择文件上传 */
  (e: 'reupload', msg: any): void
  (e: 'openEvidence', msg: any): void
  (e: 'fillInput', text: string): void
  (e: 'sendAction', text: string): void
  /** 导出…：打开统一的 ExportDialog（可一键导出当前回答 Markdown）；不再保留单独的下载图标事件 */
  (e: 'openExport', msg: any): void
  (e: 'favoriteChanged', favorite?: WorkspaceFavorite | null, msg?: any): void
}>()

// ── PM-M1 回答实际模型 ─────────────────────────────────────────
function activeVersionOf(msg: any): any {
  const versions = msg?.versions
  if (Array.isArray(versions) && versions.length) {
    return versions[versionIndex(msg)] || null
  }
  return null
}

/** 实际模型：当前激活版本 model → 消息 model → 会话模型回退 → 未知模型 */
function currentModel(msg: any): string {
  const ver = activeVersionOf(msg)
  return String(ver?.model || msg?.model || props.sessionModel || '').trim() || '未知模型'
}

function actualModelOf(msg: any): string {
  const m = currentModel(msg)
  return m === '未知模型' ? '' : m
}

// ── TU-O1 结论卡：按消息折叠正文（不删除原文） ──
const collapsedConclusionMsgs = reactive<Record<string, boolean>>({})
function messageKey(msg: any): string { return String(msg?.id ?? msg?._dbId ?? '') }
function canShowConclusion(msg: any): boolean {
  return msg?.role === 'assistant' && !!props.chatId && !!msg?._dbId && !!msg.content && !msg.thinking?.active && msg.status !== 'failed'
}
function conclusionMessageId(msg: any): number | string { return msg._dbId }
function isBodyCollapsed(msg: any): boolean { return !!collapsedConclusionMsgs[messageKey(msg)] }
function setBodyCollapsed(msg: any, value: boolean) {
  if (value) collapsedConclusionMsgs[messageKey(msg)] = true
  else delete collapsedConclusionMsgs[messageKey(msg)]
}

// ── 当前回答对应的问题（供快捷动作 / 对比 / 收藏） ──
function questionFor(msg: any): string {
  const list = props.messages || []
  const idx = list.findIndex((m: any) => m === msg || (msg?.id != null && m.id === msg.id))
  for (let i = idx - 1; i >= 0; i--) {
    if (list[i]?.role === 'user') return String(list[i].content || '')
  }
  return ''
}

// ── TU-O4 版本对比 ──
const versionCompareVisible = ref(false)
const versionCompareMsg = ref<any>(null)
const versionCompareUserMsg = computed(() => versionCompareMsg.value ? questionFor(versionCompareMsg.value) : '')

// ── 回答操作“更多”菜单：同一时刻只展开一条回答的菜单 ──
const openMoreKey = ref<string | null>(null)
/** 消息稳定标识（用于菜单 id 与开关匹配）；仅保留 id 安全字符。 */
function moreKey(msg: any): string {
  return String(msg?.id ?? msg?._dbId ?? '').replace(/[^a-zA-Z0-9_-]/g, '_')
}
function moreMenuId(msg: any): string { return `message-more-menu-${moreKey(msg)}` }
function moreTriggerId(msg: any): string { return `message-more-trigger-${moreKey(msg)}` }
function isMoreOpen(msg: any): boolean {
  const key = moreKey(msg)
  return !!key && openMoreKey.value === key
}
function focusMoreMenuItem(key: string, which: 'first' | 'last' | number = 'first') {
  const menu = document.getElementById(`message-more-menu-${key}`)
  if (!menu) return
  const items = Array.from(menu.querySelectorAll<HTMLElement>('[role="menuitem"]:not(:disabled)'))
  if (!items.length) return
  const target = which === 'first' ? items[0] : which === 'last' ? items[items.length - 1] : items[which]
  target?.focus({ preventScroll: true })
}
function openMoreMenu(msg: any, placement: 'first' | 'last' = 'first') {
  const key = moreKey(msg)
  if (!key) return
  openMoreKey.value = key
  nextTick(() => focusMoreMenuItem(key, placement))
}
function closeMoreMenu(restoreFocus = false) {
  const prev = openMoreKey.value
  if (prev === null) return
  openMoreKey.value = null
  if (restoreFocus) nextTick(() => document.getElementById(`message-more-trigger-${prev}`)?.focus())
}
function toggleMoreMenu(msg: any) {
  const key = moreKey(msg)
  if (!key) return
  if (openMoreKey.value === key) closeMoreMenu()
  else openMoreMenu(msg, 'first')
}
function onMoreMenuKeydown(e: KeyboardEvent, msg: any) {
  if (!isMoreOpen(msg)) return
  if (e.key === 'Escape') {
    e.preventDefault()
    closeMoreMenu(true)
    return
  }
  if (!['ArrowDown', 'ArrowUp', 'Home', 'End'].includes(e.key)) return
  const menu = e.currentTarget as HTMLElement
  const items = Array.from(menu.querySelectorAll<HTMLElement>('[role="menuitem"]:not(:disabled)'))
  if (!items.length) return
  e.preventDefault()
  const active = items.indexOf(document.activeElement as HTMLElement)
  let next = active
  if (e.key === 'Home') next = 0
  else if (e.key === 'End') next = items.length - 1
  else if (e.key === 'ArrowDown') next = active < 0 ? 0 : (active + 1) % items.length
  else next = active <= 0 ? items.length - 1 : active - 1
  items[next]?.focus({ preventScroll: true })
}
function onDocumentPointerDown(e: Event) {
  if (openMoreKey.value === null) return
  const target = e.target as HTMLElement | null
  if (target && typeof target.closest === 'function' && target.closest('.more-actions')) return
  closeMoreMenu()
}
function onDocumentKeydown(e: KeyboardEvent) {
  if (e.key === 'Escape' && openMoreKey.value !== null) {
    e.preventDefault()
    closeMoreMenu(true)
  }
}
function annotateFromMore(msg: any) {
  closeMoreMenu()
  emit('annotate', msg)
}
function toggleFavoriteFromMore(msg: any) {
  closeMoreMenu()
  onFavoriteClick(msg)
}
function compareFromMore(msg: any) {
  closeMoreMenu()
  openVersionCompare(msg)
}
function exportFromMore(msg: any) {
  closeMoreMenu()
  emit('openExport', msg)
}
function openVersionCompare(msg: any) {
  closeMoreMenu()
  versionCompareMsg.value = msg
  versionCompareVisible.value = true
}
function handleCompareSwitch(msg: any, index: number) {
  emit('switchVersion', msg, index)
}

// ── TU-N1 收藏：按已加载收藏集合同步每条回答的收藏态 ──
const favoriteByMsg = reactive<Record<string, WorkspaceFavorite>>({})
const favoriteDialogVisible = ref(false)
const favoriteDialogMsg = ref<any>(null)
const favoriteDialogFavorite = ref<WorkspaceFavorite | null>(null)
function favoriteKey(msg: any): string | null {
  if (!props.chatId || msg?._dbId == null) return null
  return `${props.chatId}:${msg._dbId}`
}
function isFavorited(msg: any): boolean {
  const k = favoriteKey(msg)
  return !!k && !!favoriteByMsg[k]
}
let favoritesSeq = 0
async function loadFavoriteStates() {
  const token = ++favoritesSeq
  // 未登录/自动化测试环境不发起无意义的收藏同步请求；有会话令牌时再拉取
  if (!props.chatId || !sessionStorage.getItem('token')) return
  try {
    const res: any = await workspaceApi.listFavorites({ limit: 200 })
    if (token !== favoritesSeq) return
    const items: WorkspaceFavorite[] = Array.isArray(res?.data?.items) ? res.data.items : []
    for (const k of Object.keys(favoriteByMsg)) delete favoriteByMsg[k]
    for (const fav of items) {
      if (fav.session_id === props.chatId && fav.message_id != null) {
        favoriteByMsg[`${props.chatId}:${fav.message_id}`] = fav
      }
    }
  } catch {
    // 收藏后端暂不可用时不影响聊天；用户主动收藏会显示明确失败原因
  }
}
function onFavoriteClick(msg: any) {
  const key = favoriteKey(msg)
  const existing = key ? favoriteByMsg[key] : null
  if (existing) {
    workspaceApi.deleteFavorite(existing.id).then(() => {
      if (key) delete favoriteByMsg[key]
      emit('favoriteChanged', null, msg)
      ElMessage.success('已取消收藏')
    }).catch((e: any) => ElMessage.error('取消收藏失败：' + describeWorkspaceError(e)))
    return
  }
  favoriteDialogMsg.value = msg
  favoriteDialogFavorite.value = null
  favoriteDialogVisible.value = true
}
function onFavoriteSaved(fav: WorkspaceFavorite) {
  const msg = favoriteDialogMsg.value
  const key = favoriteKey(msg)
  const normalized = { ...fav, session_id: fav.session_id ?? props.chatId, message_id: fav.message_id ?? msg?._dbId }
  if (key) favoriteByMsg[key] = normalized
  emit('favoriteChanged', normalized, msg)
  ElMessage.success('已加入我的收藏，仅自己可见，不会进入知识库或黄金集')
}
function describeWorkspaceError(e: any): string {
  const d = e?.response?.data?.detail
  return typeof d === 'string' ? d : (e?.message || '未知错误')
}
watch(() => [props.chatId, props.messages.length] as const, () => { void loadFavoriteStates() }, { immediate: true })

// ── 引用文档 Tooltip ──────────────────────────────────────────
const tooltip = reactive({
  visible: false,
  x: 0,
  y: 0,
  title: '',
  source: '',
  excerpt: '',
  excerptRendered: '',
})
let tooltipTimer: ReturnType<typeof setTimeout> | null = null

// ── 右侧文档预览面板 ──────────────────────────────────────────
const docPanel = reactive({
  lineNo: 0,
  visible: false,
  loading: false,
  error: '',
  title: '',
  content: '',
  renderedContent: '',
  anchorId: '',
})
const docPanelContentRef = ref<HTMLElement>()

// 缓存已获取的文档内容
const docCache = new Map<number, { title: string; content: string; source: string; excerpt: string }>()

function cancelTooltipHide() {
  if (tooltipTimer) {
    clearTimeout(tooltipTimer)
    tooltipTimer = null
  }
}

function scheduleTooltipHide() {
  cancelTooltipHide()
  tooltipTimer = setTimeout(() => {
    tooltip.visible = false
  }, 200)
}

async function openDocPanel(docId: number, title: string, anchorId: string, lineNo = 0) {
  docPanel.visible = true
  docPanel.title = title
  docPanel.anchorId = anchorId
  docPanel.lineNo = lineNo
  docPanel.error = ''

  // 检查缓存
  const cached = docCache.get(docId)
  if (cached) {
    docPanel.content = cached.content
    docPanel.renderedContent = renderMarkdown(cached.content)
    docPanel.loading = false
    nextTick(() => scrollToDocAnchor())
    return
  }

  docPanel.loading = true
  try {
    const { data } = await knowledgeApi.get(docId)
    const content = data.content || ''
    docCache.set(docId, {
      title: data.title,
      content,
      source: data.category || '知识库',
      excerpt: content.slice(0, 200),
    })
    docPanel.content = content
    docPanel.renderedContent = renderMarkdown(content)
    docPanel.loading = false
    await nextTick()
    scrollToDocAnchor()
  } catch (err: any) {
    docPanel.error = '加载文档失败: ' + (err.response?.data?.detail || err.message)
    docPanel.loading = false
  }
}

function scrollToDocAnchor() {
  // 使用 requestAnimationFrame 确保 v-html 渲染完成后再查找元素
  requestAnimationFrame(() => {
    requestAnimationFrame(() => {
      if (!docPanelContentRef.value) return
      const body = docPanelContentRef.value

      // 如果有明确的锚点名，先尝试精确定位
      if (docPanel.anchorId) {
        const decoded = decodeURIComponent(docPanel.anchorId).trim()
        if (!decoded) { body.scrollTop = 0; return }

        // 优先查找标题（完全匹配或包含）
        const headings = body.querySelectorAll('h1, h2, h3, h4, h5, h6')
        for (const h of headings) {
          const hText = h.textContent?.trim() || ''
          if (hText === decoded || hText.includes(decoded)) {
            h.scrollIntoView({ behavior: 'smooth', block: 'start' })
            h.classList.add('doc-anchor-highlight')
            setTimeout(() => h.classList.remove('doc-anchor-highlight'), 3000)
            tryScrollToLine(body)
            return
          }
        }
        // 查找包含锚点文本的段落/表格/列表
        const elements = body.querySelectorAll('p, li, td, th, strong, em')
        for (const el of elements) {
          const elText = el.textContent?.trim() || ''
          if (elText.includes(decoded)) {
            el.scrollIntoView({ behavior: 'smooth', block: 'center' })
            el.classList.add('doc-anchor-highlight')
            setTimeout(() => el.classList.remove('doc-anchor-highlight'), 3000)
            tryScrollToLine(body)
            return
          }
        }
        // 宽泛匹配：遍历所有包含文本的叶子节点
        const walker = document.createTreeWalker(body, NodeFilter.SHOW_TEXT, null)
        let node: Text | null
        while ((node = walker.nextNode() as Text)) {
          if (node.textContent?.includes(decoded)) {
            const parent = node.parentElement
            if (parent) {
              parent.scrollIntoView({ behavior: 'smooth', block: 'center' })
              parent.classList.add('doc-anchor-highlight')
              setTimeout(() => parent.classList.remove('doc-anchor-highlight'), 3000)
              tryScrollToLine(body)
              return
            }
          }
        }
      }

      // 无锚点 / 锚点未命中时：按 start_line 精确定位
      if (tryScrollToLine(body)) return

      // 无锚点时滚动到顶部
      body.scrollTop = 0
    })
  })
}

/** 按引用命中的 start_line 在已渲染文档中定位到对应段落并高亮 */
function tryScrollToLine(body: HTMLElement): boolean {
  const lineNo = docPanel.lineNo || 0
  if (lineNo <= 0) return false
  const lines = (docPanel.content || '').split('\n')
  const rawLine = (lines[lineNo - 1] || '').trim()
  if (!rawLine) return false
  const needle = anchorCandidate(rawLine)
  if (!needle) return false

  const candidates = body.querySelectorAll('p, li, td, th, h1, h2, h3, h4, h5, h6')
  for (const el of candidates) {
    if ((el.textContent || '').includes(needle)) {
      el.scrollIntoView({ behavior: 'smooth', block: 'center' })
      el.classList.add('doc-anchor-highlight')
      setTimeout(() => el.classList.remove('doc-anchor-highlight'), 3000)
      return true
    }
  }
  return false
}

function closeDocPanel() {
  docPanel.visible = false
  docPanel.anchorId = ''
  docPanel.lineNo = 0
}

// ── Vue 模板级事件委托（处理 v-html 中的 ref-link 元素） ──
function findRefLink(el: HTMLElement): HTMLElement | null {
  if (el.classList.contains('ref-link')) return el
  // 向上查找父级 ref-link（处理序号链接内部可能的子元素）
  let parent = el.parentElement
  while (parent) {
    if (parent.classList.contains('ref-link')) return parent
    parent = parent.parentElement
  }
  return null
}

function onMsgContentClick(e: Event, msg?: any) {
  const target = e.target as HTMLElement
  const refLink = findRefLink(target)
  if (refLink) {
    handleRefClickFor(refLink, msg)
    return
  }
  // 内联知识库图片：点击新标签打开原图
  if (target.tagName === 'IMG' && (target as HTMLImageElement).classList.contains('kb-image')) {
    const src = (target as HTMLImageElement).getAttribute('src')
    if (src && src.startsWith('/api/')) {
      window.open(src, '_blank', 'noopener')
    }
  }
}

function onMsgContentMouseOver(e: Event) {
  const target = e.target as HTMLElement
  const refLink = findRefLink(target)
  if (refLink) {
    handleRefMouseEnterFor(refLink)
  }
}

function onMsgContentMouseOut(e: Event) {
  const target = e.target as HTMLElement
  const refLink = findRefLink(target)
  if (refLink) {
    handleRefMouseLeaveFor()
  }
}

function handleRefClickFor(el: HTMLElement, msg?: any) {
  const docIdStr = el.getAttribute('data-doc-id')
  const title = el.getAttribute('data-title') || ''
  const anchorId = el.getAttribute('data-anchor') || ''
  const lineNo = parseInt(el.getAttribute('data-line') || '0', 10) || 0

  if (!docIdStr) return

  const docId = parseInt(docIdStr, 10)
  if (isNaN(docId)) return

  tooltip.visible = false
  // TU-N2：已入库回答优先打开侧边引用证据抽屉（不改变滚动位置）；抽屉中的“查看原文”
  // 与未保存消息仍沿用原有文档预览/知识库跳转。ref-link 本身已由安全渲染净化。
  if (msg && msg._dbId != null && props.chatId) {
    emit('openEvidence', msg)
    return
  }
  openDocPanel(docId, title, anchorId, lineNo)
}

function handleRefMouseEnterFor(el: HTMLElement) {
  const title = el.getAttribute('data-title') || ''
  const source = el.getAttribute('data-source') || '知识库'
  const excerpt = el.getAttribute('data-excerpt') || ''
  if (!title && !excerpt) return

  const rect = el.getBoundingClientRect()
  tooltip.title = title
  tooltip.source = source
  tooltip.excerpt = excerpt

  // 只提取 excerpt 中的标题行（# ~ #####），过滤掉正文段落
  const headingLines = excerpt
    .split('\n')
    .filter(line => /^#{1,5}\s/.test(line.trim()))
  const excerptDisplay = headingLines.length > 0
    ? headingLines.join('\n')
    : excerpt.slice(0, 200) // 无标题时截取前200字符作为摘要

  try {
    tooltip.excerptRendered = renderMarkdown(excerptDisplay)
  } catch {
    tooltip.excerptRendered = excerptDisplay.replace(/\n/g, '<br>')
  }
  tooltip.x = Math.min(rect.left + rect.width / 2, window.innerWidth - 200)
  tooltip.y = rect.top - 8
  tooltip.visible = true
  cancelTooltipHide()
}

function handleRefMouseLeaveFor() {
  scheduleTooltipHide()
}

onMounted(() => {
  document.addEventListener('error', onImageError, true)
  document.addEventListener('pointerdown', onDocumentPointerDown, true)
  document.addEventListener('keydown', onDocumentKeydown)
})

onBeforeUnmount(() => {
  cancelTooltipHide()
  document.removeEventListener('error', onImageError, true)
  document.removeEventListener('pointerdown', onDocumentPointerDown, true)
  document.removeEventListener('keydown', onDocumentKeydown)
})

// ── 消息排序 ─────────────────────────────────────────────────
const sorted = computed(() => {
  return [...props.messages].sort((a, b) => (a.createdAt || 0) - (b.createdAt || 0))
})

const container = ref<HTMLElement>()

function fileIconEmoji(type: string) {
  return fileIcon(type)
}

function formatSize(bytes: number) {
  return formatFileSize(bytes)
}

// ── 判断是否为无匹配响应 ────────────────────────────────────
function isNoMatchResponse(content: string): boolean {
  if (!content) return false
  return /知识库中暂无.*相关信息/.test(content)
}

// ── 关联图片：从 sources 中扁平化去重 ────────────────────────
function collectImages(sources: any[] | undefined): ChatImage[] {
  if (!Array.isArray(sources)) return []
  const seen = new Set<number>()
  const out: ChatImage[] = []
  for (const s of sources) {
    if (Array.isArray(s?.images)) {
      for (const img of s.images) {
        if (img && typeof img.id === 'number' && img.url && !seen.has(img.id)) {
          seen.add(img.id)
          out.push(img)
        }
      }
    }
  }
  return out
}

// 以 sources 数组引用为键做缓存：流式期间 sources 引用不变 → 图片列表稳定，不闪烁
const imagesCache = new WeakMap<object, ChatImage[]>()
function getImages(msg: any): ChatImage[] {
  if (!msg || !Array.isArray(msg.sources)) return []
  let imgs = imagesCache.get(msg.sources)
  if (!imgs) {
    imgs = collectImages(msg.sources)
    imagesCache.set(msg.sources, imgs)
  }
  return imgs
}

// ── 内联图片 id 校验（过滤 LLM 幻觉 id → 降级为占位） ────────
function validateInlineImages(html: string, sources: any[] = []): string {
  const validIds = new Set<string>()
  for (const s of sources) {
    if (Array.isArray(s?.images)) {
      for (const img of s.images) {
        if (img && img.id != null) validIds.add(String(img.id))
      }
    }
  }
  return html.replace(
    /<img[^>]*class="kb-image"[^>]*data-original-src="ref:\/\/img\/(\d+)"[^>]*>/gi,
    (m, id: string) => (validIds.has(id) ? m : '<span class="img-missing-inline">🖼 图片缺失</span>'),
  )
}

// 内联图片加载失败兜底（img error 不冒泡，需捕获阶段监听）
function onImageError(e: Event) {
  const el = e.target as HTMLElement | null
  if (!el || el.tagName !== 'IMG') return
  if (!(el as HTMLImageElement).classList.contains('kb-image')) return
  if (el.closest('.kb-image-gallery')) return  // 画廊内部自己处理
  const span = document.createElement('span')
  span.className = 'img-missing-inline'
  span.textContent = '🖼 图片缺失'
  el.replaceWith(span)
}

// ── 消息内容渲染 ──────────────────────────────────────────
function renderContent(text: string, msg: any, hasFiles?: boolean, sources: any[] = [], isStreaming = false): string {
  let display = text
  if (hasFiles) {
    display = display.replace(/\n?\[上传文件:.*?\]/g, '')
  }

  // 分离参考来源行 + 引用语法归一化
  const { body, sourcesText } = splitSourcesFromContent(display)

  try {
    let bodyHtml = renderMarkdown(normalizeCitationMarkdown(body))
    bodyHtml = validateInlineImages(bodyHtml, sources)
    const sourcesHtml = sourcesText ? renderMarkdown(normalizeCitationMarkdown(sourcesText)) : ''
    // 处理 ref:// 引用：正文 → ①②③ 标记（同知识点去重）；参考来源 → 带序号的可点击链接
    const processed = processRefLinks(bodyHtml, sourcesHtml, sources, isStreaming)
    msg._renderedBody = processed.bodyHtml
    msg._renderedSources = processed.sourcesHtml

    // 兼容旧版调用（v-html），返回值即正文 HTML
    return msg._renderedBody
  } catch {
    const escaped = display.replace(/\n/g, '<br>')
    msg._renderedBody = escaped
    msg._renderedSources = ''
    return escaped
  }
}

// Auto-scroll when new messages arrive or content grows (streaming)
watch(
  () => props.messages.length,
  () => {
    nextTick(() => {
      if (container.value) {
        container.value.scrollTop = container.value.scrollHeight
      }
    })
  },
)

// Auto-scroll during streaming: watch message content and thinking text changes
watch(
  () => props.messages.map((m: any) => ({
    id: m.id,
    contentLen: (m.content || '').length,
    thinkingLen: (m.thinking?.text || '').length,
    thinkingActive: m.thinking?.active || false,
  })),
  () => {
    nextTick(() => {
      if (container.value) {
        container.value.scrollTop = container.value.scrollHeight
      }
    })
  },
  { deep: false },
)

/** 思考过程是否进行中：只依据本条消息自身的 active 状态 */
function isThinkLive(msg: any): boolean {
  return !!msg?.thinking?.active
}
/**
 * 思考过程是否展开：
 * - 用户手动点过开/收（msg._thinkOpen 为 boolean）→ 按单条记住用户选择；
 * - 未手动选择 → 进行中/等待期间默认展开，回答完成后默认收起为一行摘要。
 */
function isThinkOpen(msg: any): boolean {
  if (typeof msg?._thinkOpen === 'boolean') return msg._thinkOpen
  return isThinkLive(msg)
}
// 展开/折叠思考过程（只改本条消息的 _thinkOpen，永不删除文本）
function toggleThink(msg: any) {
  msg._thinkOpen = !isThinkOpen(msg)
}

const copiedId = ref<string | number | null>(null)
async function copyMessage(msg: any) {
  try {
    await navigator.clipboard.writeText(msg.content)
  } catch {
    const textarea = document.createElement('textarea')
    textarea.value = msg.content
    textarea.style.position = 'fixed'
    textarea.style.opacity = '0'
    document.body.appendChild(textarea)
    textarea.select()
    document.execCommand('copy')
    textarea.remove()
  }
  copiedId.value = msg.id
  window.setTimeout(() => { if (copiedId.value === msg.id) copiedId.value = null }, 1600)
}

function regenerateMessage(msg: any) {
  emit('regenerate', msg)
}

// ── 消息内联编辑（DeepSeek 风格：编辑框覆盖在原气泡上，发送/取消在框内） ──
const editingId = ref<string | number | null>(null)
const editText = ref('')
const editTextarea = ref<HTMLTextAreaElement>()

function startEdit(msg: any) {
  editingId.value = msg.id
  // 去掉文件标签，只编辑文字（与旧版填入输入框的行为一致）
  editText.value = (msg.content || '').replace(/\n?\[上传文件:.*?\]/g, '').trim()
  nextTick(() => {
    const el = editTextarea.value
    if (!el) return
    el.style.height = 'auto'
    el.style.height = `${el.scrollHeight}px`
    el.focus()
    el.selectionStart = el.selectionEnd = el.value.length
  })
}

function autoGrowEdit(e: Event) {
  const el = e.target as HTMLTextAreaElement
  el.style.height = 'auto'
  el.style.height = `${el.scrollHeight}px`
}

function cancelEdit() {
  editingId.value = null
  editText.value = ''
}

function submitEdit(msg: any) {
  const text = editText.value.trim()
  if (!text) return
  editingId.value = null
  emit('editSend', msg, text)
}

function switchVersion(msg: any, delta: number) {
  const idx = (msg.activeVersion ?? 0) + delta
  if (idx < 0 || idx >= (msg.versions?.length ?? 0)) return
  emit('switchVersion', msg, idx)
}

// ── PM-M3 反馈闭环：以后端回执为准，不乐观伪造状态 ──────────────
function feedbackErrorText(e: any, fallback: string): string {
  const detail = e?.response?.data?.detail
  if (Array.isArray(detail)) return detail.map((d: any) => d?.msg || JSON.stringify(d)).join('; ') || fallback
  if (typeof detail === 'string' && detail) return detail
  if (typeof e?.message === 'string' && e.message) return e.message
  return fallback
}

function ensureReceiptMap(msg: any): Record<string, FeedbackReceipt> {
  if (!msg._feedbackReceiptsByVersion || typeof msg._feedbackReceiptsByVersion !== 'object') {
    msg._feedbackReceiptsByVersion = {}
  }
  return msg._feedbackReceiptsByVersion
}

/** 当前激活版本的反馈回执（版本维度，不串版本） */
function receiptFor(msg: any): FeedbackReceipt | null {
  const map = msg?._feedbackReceiptsByVersion
  if (!map) return null
  return map[String(versionIndex(msg))] || null
}

function activeReceiptFor(msg: any): FeedbackReceipt | null {
  const r = receiptFor(msg)
  return r && isReceiptActive(r) ? r : null
}

function isLiked(msg: any): boolean {
  const r = activeReceiptFor(msg)
  return !!r && r.kind === 'helpful'
}

function isDisliked(msg: any): boolean {
  const r = activeReceiptFor(msg)
  return !!r && r.kind === 'not_helpful'
}

function isFeedbackBusy(msg: any): boolean {
  return !!(msg?._feedbackSubmitting || msg?._feedbackWithdrawing)
}

/** 兼容模板/旧测试对 _liked/_disliked 的读取：始终由回执状态派生 */
function syncLegacyFlags(msg: any) {
  msg._liked = isLiked(msg)
  msg._disliked = isDisliked(msg)
}

function feedbackPayloadBase(msg: any, idx: number) {
  const payload: {
    session_id: number | null
    message_id: number | null
    answer_version: number
    model?: string
  } = {
    session_id: props.chatId ?? msg.session_id ?? null,
    message_id: feedbackMessageId(msg),
    answer_version: idx,
  }
  const model = actualModelOf(msg)
  if (model) payload.model = model
  return payload
}

function legacyPersist(msg: any, value: string | null) {
  if (props.chatId && msg?._persisted) {
    chatApi.updateFeedback(props.chatId, msg.id, value)
      .catch(e => console.warn('[feedback] legacy persist failed:', e))
  }
}

/**
 * 撤回反馈：调用 DELETE /feedbacks/{identifier}，成功后才更新本地标记。
 * 失败时保留原回执并显示错误，可重试。
 */
async function withdrawReceipt(msg: any, opts: { silentError?: boolean } = {}): Promise<boolean> {
  if (!msg || msg._feedbackWithdrawing) return false
  const receipt = activeReceiptFor(msg)
  if (!receipt) return true
  const identifier = receiptIdentifier(receipt)
  if (!identifier) {
    msg._feedbackError = '回执编号缺失，无法撤回，请刷新后重试'
    if (!opts.silentError) ElMessage.error(msg._feedbackError)
    return false
  }
  const key = String(versionIndex(msg))
  msg._feedbackWithdrawing = true
  msg._feedbackError = ''
  try {
    const res: any = await withdrawFeedbackReceipt(identifier)
    const map = ensureReceiptMap(msg)
    if (map[key] && receiptIdentifier(map[key]) === identifier) {
      map[key] = {
        ...map[key],
        ...(res?.receipt && typeof res.receipt === 'object' ? res.receipt : {}),
        status: 'withdrawn',
        is_active: false,
        withdrawn_at: res?.withdrawn_at ?? new Date().toISOString(),
      }
    }
    syncLegacyFlags(msg)
    if (props.chatId) {
      const legacy = chatApi.updateFeedback(props.chatId, msg.id, null)
      if (legacy && typeof legacy.catch === 'function') legacy.catch((e: any) => console.warn('[feedback] legacy withdraw failed:', e))
    }
    return true
  } catch (e: any) {
    msg._feedbackError = feedbackErrorText(e, '撤回失败，请稍后重试')
    if (!opts.silentError) ElMessage.error(msg._feedbackError)
    return false
  } finally {
    msg._feedbackWithdrawing = false
  }
}

/** 有帮助：一键提交，不弹窗；再次点击已评价状态 = 撤回（走后端） */
async function likeMessage(msg: any) {
  if (isFeedbackBusy(msg)) return
  const existing = activeReceiptFor(msg)
  if (existing && existing.kind === 'helpful') {
    await withdrawReceipt(msg)
    return
  }
  msg._feedbackSubmitting = true
  msg._feedbackError = ''
  try {
    // 同版本已有另一类 active 回执（无帮助）时先撤回它，失败则不提交新反馈
    if (existing && receiptIdentifier(existing)) {
      const ok = await withdrawReceipt(msg, { silentError: true })
      if (!ok) {
        msg._feedbackError = msg._feedbackError || '撤回原反馈失败，请稍后重试'
        ElMessage.error(msg._feedbackError)
        return
      }
    }
    const idx = versionIndex(msg)
    const payload: any = { kind: 'helpful', ...feedbackPayloadBase(msg, idx) }
    const res = await submitFeedback(payload)
    const receipt = normalizeSubmitReceipt(res, {
      kind: 'helpful',
      status: 'pending',
      type_code: null,
      content: null,
      message_id: payload.message_id,
      session_id: payload.session_id,
      answer_version: idx,
      model: payload.model ?? null,
    })
    // 只写入后端确认的回执；版本在请求期间若被切换，也写回提交时的版本下标
    ensureReceiptMap(msg)[String(idx)] = receipt
    syncLegacyFlags(msg)
    legacyPersist(msg, 'like')
  } catch (e: any) {
    // 失败：不留下任何乐观标记，允许直接重试
    msg._feedbackError = feedbackErrorText(e, '有帮助反馈提交失败，请重试')
    ElMessage.error(msg._feedbackError)
  } finally {
    msg._feedbackSubmitting = false
  }
}

/**
 * 反馈关联的消息主键。
 *
 * 优先取后端行 ID（`_dbId`，加载历史或保存成功后才会有）；没有时回退到
 * `msg.id`，但**只接受 PostgreSQL INTEGER 范围内的值**。
 *
 * 为什么必须限幅：前端渲染时用的是 `Date.now()` 生成的 13 位毫秒时间戳，
 * 直接写进 `answer_feedbacks.message_id`（int4，上限 2147483647）会抛
 * `NumericValueOutOfRange`，接口 500、反馈丢失。
 */
const INT32_MAX = 2_147_483_647

function feedbackMessageId(msg: any): number | null {
  const raw = msg?._dbId ?? msg?.id
  if (raw == null) return null
  const value = Number(raw)
  if (!Number.isFinite(value)) return null
  if (!Number.isInteger(value) || value <= 0 || value > INT32_MAX) return null
  return value
}

/** 无帮助：首次点击弹框；已有 active 回执时再次点击打开「修改」并预填 */
function dislikeMessage(msg: any) {
  if (isFeedbackBusy(msg)) return
  const existing = activeReceiptFor(msg)
  if (existing && existing.kind === 'not_helpful') {
    openFeedbackDialog(msg, existing)
    return
  }
  openFeedbackDialog(msg, null)
}

/** 无帮助反馈弹框状态（跨消息切换/关闭时重置） */
const feedbackDialog = reactive({
  visible: false,
  target: null as any,
  mode: 'create' as 'create' | 'edit',
  receipt: null as FeedbackReceipt | null,
  versionIndex: 0,
  typeCode: 'not_helpful',
  content: '',
  quickReasons: [] as string[],
  types: [] as FeedbackType[],
  typesRequested: false,
  submitting: false,
  error: '',
})

/** TU-M2 快捷原因：可多选；只作为反馈说明文本的一部分，不新增后端枚举。 */
const FEEDBACK_QUICK_REASONS = ['没说原因', '原因不对', '缺少下一步', '引用了错误文档', '漏看我的日志']
function toggleQuickReason(reason: string) {
  if (feedbackDialog.submitting) return
  const idx = feedbackDialog.quickReasons.indexOf(reason)
  if (idx >= 0) feedbackDialog.quickReasons.splice(idx, 1)
  else feedbackDialog.quickReasons.push(reason)
}
/** 编辑旧回执时把已含的快捷标签识别出来，避免保存时重复追加。 */
function extractQuickReasons(content: string): { rest: string; picked: string[] } {
  const picks = FEEDBACK_QUICK_REASONS.filter(label => content.includes(label))
  let rest = content
  for (const label of picks) rest = rest.replace(label, '')
  rest = rest.replace(/^[；;、\s]+|[；;、\s]+$/g, '').replace(/[；;]\s*[；;]+/g, '；').trim()
  return { rest, picked: picks }
}
function composeFeedbackContent(): string | null {
  const manual = feedbackDialog.content.trim()
  const picked = [...feedbackDialog.quickReasons]
  // 若手动输入里已经原样包含某个标签，不重复添加。
  const extra = picked.filter(label => !manual.includes(label))
  const text = [...extra, manual].filter(Boolean).join('；').trim()
  return text || null
}

const FALLBACK_FEEDBACK_TYPES: FeedbackType[] = [
  { code: 'not_helpful', label: '没有帮助', order: 10, enabled: true },
]

/** 只启用 enabled 的类型，按 order 稳定排序 */
function enabledFeedbackTypes(items: any): FeedbackType[] {
  const list = Array.isArray(items) ? items : []
  return list
    .filter((t: any) => t && typeof t.code === 'string' && t.code && t.enabled !== false)
    .map((t: any) => ({ ...t, enabled: true }))
    .sort((a: any, b: any) => (Number(a.order) || 0) - (Number(b.order) || 0))
}

async function ensureFeedbackTypes() {
  // 正在提交时不允许类型集合被异步刷新改变
  if (feedbackDialog.submitting) return
  if (feedbackDialog.types.length) {
    if (!feedbackDialog.types.some(t => t.code === feedbackDialog.typeCode)) {
      feedbackDialog.typeCode = feedbackDialog.types[0]?.code || 'not_helpful'
    }
    return
  }
  if (feedbackDialog.typesRequested && !feedbackDialog.types.length) return
  feedbackDialog.typesRequested = true
  try {
    const res: any = await listFeedbackTypes()
    let types = enabledFeedbackTypes(res?.items)
    if (!types.length) types = enabledFeedbackTypes(FALLBACK_FEEDBACK_TYPES)
    if (feedbackDialog.submitting) return
    feedbackDialog.types = types
  } catch (e) {
    console.warn('[feedback] load types failed:', e)
    // 确定性的兜底（仍只启用 enabled）：至少可以提交「没有帮助」
    if (!feedbackDialog.submitting) feedbackDialog.types = enabledFeedbackTypes(FALLBACK_FEEDBACK_TYPES)
  }
  if (!feedbackDialog.types.some(t => t.code === feedbackDialog.typeCode)) {
    feedbackDialog.typeCode = feedbackDialog.types[0]?.code || 'not_helpful'
  }
}

function resetFeedbackDialog() {
  feedbackDialog.target = null
  feedbackDialog.mode = 'create'
  feedbackDialog.receipt = null
  feedbackDialog.versionIndex = 0
  feedbackDialog.typeCode = 'not_helpful'
  feedbackDialog.content = ''
  feedbackDialog.quickReasons = []
  feedbackDialog.error = ''
  feedbackDialog.submitting = false
}

function openFeedbackDialog(msg: any, editReceipt: FeedbackReceipt | null = null) {
  if (feedbackDialog.submitting) return
  // 切消息时重置弹框状态（避免上一条的说明/错误串到下一条）
  resetFeedbackDialog()
  feedbackDialog.visible = true
  feedbackDialog.target = msg
  feedbackDialog.mode = editReceipt ? 'edit' : 'create'
  feedbackDialog.receipt = editReceipt ? { ...editReceipt } : null
  feedbackDialog.versionIndex = versionIndex(msg)
  if (editReceipt) {
    feedbackDialog.typeCode = editReceipt.type_code || 'not_helpful'
    const parsed = extractQuickReasons(editReceipt.content || '')
    feedbackDialog.content = parsed.rest
    feedbackDialog.quickReasons = parsed.picked
  }
  void ensureFeedbackTypes()
}

function closeFeedbackDialog(force = false) {
  if (feedbackDialog.submitting && !force) return
  feedbackDialog.visible = false
  resetFeedbackDialog()
}

function requestCloseFeedbackDialog() {
  closeFeedbackDialog(false)
}

async function submitDislikeFeedback() {
  const msg = feedbackDialog.target
  if (!msg || feedbackDialog.submitting) return
  feedbackDialog.submitting = true
  msg._feedbackSubmitting = true
  feedbackDialog.error = ''
  msg._feedbackError = ''
  const idx = feedbackDialog.versionIndex
  const mode = feedbackDialog.mode
  const editing = feedbackDialog.receipt
  const typeCode = feedbackDialog.typeCode
  const content = composeFeedbackContent()
  try {
    const base = feedbackPayloadBase(msg, idx)
    if (mode === 'edit' && editing && receiptIdentifier(editing)) {
      // 修改：PATCH 已提交回执，保留输入直至后端确认
      const updated: any = await updateFeedbackReceipt(receiptIdentifier(editing), {
        type_code: typeCode,
        content,
        answer_version: idx,
      })
      const merged = normalizeSubmitReceipt(updated, {
        ...editing,
        kind: 'not_helpful',
        type_code: typeCode,
        content,
        answer_version: idx,
      })
      ensureReceiptMap(msg)[String(idx)] = merged
      syncLegacyFlags(msg)
      legacyPersist(msg, 'dislike')
    } else {
      // 新建：若同版本存在其它 active 回执（如 helpful），先撤回旧回执，失败则中止且不改任何本地标记
      const existing = activeReceiptFor(msg)
      if (existing && receiptIdentifier(existing)) {
        if (!(await withdrawReceipt(msg, { silentError: true }))) {
          const text = msg._feedbackError || '撤回原反馈失败，请稍后重试'
          feedbackDialog.error = text
          msg._feedbackError = text
          feedbackDialog.submitting = false
          msg._feedbackSubmitting = false
          return
        }
      }
      const res = await submitFeedback({
        kind: 'not_helpful',
        ...base,
        type_code: typeCode,
        content,
      })
      const receipt = normalizeSubmitReceipt(res, {
        kind: 'not_helpful',
        status: 'pending',
        type_code: typeCode,
        content,
        message_id: base.message_id,
        session_id: base.session_id,
        answer_version: idx,
        model: base.model ?? null,
      })
      ensureReceiptMap(msg)[String(idx)] = receipt
      syncLegacyFlags(msg)
      legacyPersist(msg, 'dislike')
    }
    feedbackDialog.submitting = false
    msg._feedbackSubmitting = false
    closeFeedbackDialog(true)
  } catch (e: any) {
    // 失败：保留弹框、类型与输入，显示错误供重试；不改任何本地标记
    const text = feedbackErrorText(e, mode === 'edit' ? '修改失败，请稍后重试' : '提交失败，请稍后重试')
    feedbackDialog.error = text
    msg._feedbackError = text
    feedbackDialog.submitting = false
    msg._feedbackSubmitting = false
  }
}

// ── 加载会话后恢复回执（按 message_id + answer_version） ────────
let receiptLoadToken = 0

function receiptIsNewer(next: any, prev: any): boolean {
  if (isReceiptActive(next) && !isReceiptActive(prev)) return true
  if (!isReceiptActive(next) && isReceiptActive(prev)) return false
  const tn = Date.parse(next?.updated_at || next?.created_at || '') || Number(next?.id) || 0
  const tp = Date.parse(prev?.updated_at || prev?.created_at || '') || Number(prev?.id) || 0
  return tn >= tp
}

async function restoreReceipts() {
  const chatId = props.chatId
  if (!chatId) return
  const token = ++receiptLoadToken
  try {
    // 旧测试 mock '@/api/feedback' 可能没有导出 listFeedbackReceipts：在 try 内引用，失败只 warn，不影响聊天
    if (typeof listFeedbackReceipts !== 'function') return
    const res: any = await listFeedbackReceipts({ session_id: chatId })
    if (token !== receiptLoadToken) return
    const items: any[] = Array.isArray(res?.items) ? res.items : (Array.isArray(res) ? res : [])
    for (const receipt of items) {
      if (!receipt || receipt.message_id === undefined || receipt.message_id === null) continue
      if (receipt.session_id !== undefined && receipt.session_id !== null && Number(receipt.session_id) !== Number(chatId)) continue
      if (receipt.kind !== undefined && receipt.kind !== null && receipt.kind !== 'helpful' && receipt.kind !== 'not_helpful') continue
      const msg = props.messages.find((m: any) =>
        m?.role === 'assistant' && feedbackMessageId(m) !== null && Number(feedbackMessageId(m)) === Number(receipt.message_id))
      if (!msg) continue
      const map = ensureReceiptMap(msg)
      const key = String(receiptVersionIndex(msg, receipt))
      const prev = map[key]
      if (!prev || receiptIsNewer(receipt, prev)) map[key] = { ...receipt }
      syncLegacyFlags(msg)
    }
  } catch (e) {
    // 恢复失败不打扰聊天
    console.warn('[feedback] load receipts failed:', e)
  }
}

watch(
  () => [props.chatId, props.messages] as const,
  ([chatId]) => {
    if (!chatId) return
    // 同一条消息对象可能被替换：清理弹框指向已移除消息的状态
    if (feedbackDialog.visible && feedbackDialog.target && !props.messages.includes(feedbackDialog.target) && !feedbackDialog.submitting) {
      closeFeedbackDialog(true)
    }
    void restoreReceipts()
  },
  { immediate: true },
)

watch(
  () => props.chatId,
  () => {
    // 切会话重置弹窗状态（加载中不可关闭时除外，提交守卫优先）
    if (!feedbackDialog.submitting) {
      feedbackDialog.visible = false
      resetFeedbackDialog()
    }
  },
)

/** 澄清选项芯片：把选项内容回填给父组件（填入输入框） */
function pickClarification(value: string) {
  emit('selectClarification', value)
}

defineExpose({ scrollToBottom })
function scrollToBottom() {
  nextTick(() => {
    if (container.value) {
      container.value.scrollTop = container.value.scrollHeight
    }
  })
}
</script>

<style scoped>
.chat-messages {
  flex: 1;
  overflow-y: auto;
  padding: 42px 24px 24px;
  display: flex;
  flex-direction: column;
  align-items: center;
}

/* 无对话时不自撑满高度，让输入框紧贴提示语下方 */
.chat-messages.is-empty {
  flex: none;
  overflow: visible;
}

.chat-messages.is-empty .welcome-full {
  flex: none;
}

.welcome-full {
  flex: 1;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  padding: 0 24px;
  gap: 24px;
  width: 100%;
  max-width: var(--chat-content-width);
  margin: 0 auto;
}

.welcome-inner {
  text-align: center;
}

.welcome-icon {
  margin-bottom: 12px;
  opacity: 0.5;
}

.welcome-inner h2 {
  font-size: 22px;
  font-weight: 500;
  color: var(--chat-welcome-text);
  margin: 0;
}

.message-row {
  display: flex;
  gap: 10px;
  margin-bottom: 24px;
  width: 100%;
  max-width: var(--chat-content-width);
}

.message-row.user {
  justify-content: flex-end;
}

.message-row.assistant {
  justify-content: flex-start;
}

.message-body {
  flex: 1;
  max-width: 100%;
  min-width: 0;
}

.message-row.user .message-body {
  display: flex;
  flex-direction: column;
  align-items: flex-end;
  max-width: 85%;
}

.message-bubble {
  padding: 0;
  border-radius: 14px;
  line-height: 1.7;
  font-size: 15px;
  color: var(--chat-msg-text);
}

.message-row.user .message-bubble {
  max-width: 72%;
  padding: 6px 12px;
  background: var(--chat-msg-user-bg);
  border: 1px solid transparent;
  border-radius: 18px;
  border-bottom-right-radius: 6px;
  box-shadow: 0 1px 2px rgba(0, 0, 0, 0.04);
  transition: background 0.15s, border-color 0.15s;
  font-size: 15px;
  line-height: 1.5;
}

.message-row.user .msg-content :deep(p) {
  margin: 0;
  padding: 5px 8px;
}

.message-row.user .msg-content :deep(ul),
.message-row.user .msg-content :deep(ol) {
  margin: 0;
}

.message-row.user .message-bubble:hover {
  border-color: var(--chat-msg-user-border);
}

.message-row.user .message-bubble.is-editing {
  max-width: 100%;
  width: 100%;
  padding: 0;
  background: transparent;
  border-color: transparent;
  box-shadow: none;
}

.message-row.user .msg-content {
  white-space: normal;
  word-break: break-word;
}

.message-row.user .msg-content :deep(p) {
  white-space: pre-wrap;
  word-break: break-word;
}

.message-row.user .message-actions {
  justify-content: flex-end;
  margin-top: 6px;
}

.message-row.assistant .message-bubble {
  background: transparent;
}

.typing {
  display: flex;
  gap: 5px;
  align-items: center;
  padding: 14px 18px;
}

.dot {
  width: 7px;
  height: 7px;
  border-radius: 50%;
  background: #9ca3af;
  animation: bounce 1.4s infinite ease-in-out both;
}

.dot:nth-child(1) {
  animation-delay: -0.32s;
}

.dot:nth-child(2) {
  animation-delay: -0.16s;
}

@keyframes bounce {

  0%,
  80%,
  100% {
    transform: scale(0);
  }

  40% {
    transform: scale(1);
  }
}

.msg-files {
  display: flex;
  flex-direction: column;
  gap: 2px;
  margin-bottom: 4px;
  align-items: flex-end;
}

/* 澄清反问选项 */
.clarify-block {
  margin-top: 10px;
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.clarify-item {
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.clarify-label {
  font-size: 13px;
  font-weight: 600;
  color: #374151;
}

.clarify-options {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}

.clarify-option {
  padding: 4px 12px;
  border: 1px solid #bfdbfe;
  background: #eff6ff;
  color: #2563eb;
  border-radius: 999px;
  font-size: 13px;
  cursor: pointer;
  transition: all 0.15s;
}

.clarify-option:hover {
  background: #2563eb;
  color: #fff;
  border-color: #2563eb;
}

.msg-file-card {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 8px 12px;
  background: #edf3fe;
  border: 1px solid #bfdbfe;
  border-radius: 8px;
  cursor: pointer;
  transition: background 0.15s;
  max-width: 280px;
}

.msg-file-card:hover {
  background: #dbeafe;
}

.msg-file-icon {
  font-size: 18px;
  flex-shrink: 0;
}

.msg-file-name {
  font-size: 12px;
  color: #1e40af;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  flex: 1;
}

.msg-file-size {
  font-size: 11px;
  color: #93c5fd;
  flex-shrink: 0;
}

.msg-content :deep(h2) {
  font-size: 17px;
  font-weight: 600;
  margin: 12px 0 6px;
}

.msg-content :deep(h3) {
  font-size: 15px;
  font-weight: 600;
  margin: 10px 0 4px;
}

.msg-content :deep(p) {
  margin: 4px 0;
}

.msg-content :deep(ul),
.msg-content :deep(ol) {
  padding-left: 20px;
  margin: 4px 0;
}

.msg-content :deep(li) {
  margin: 2px 0;
}

/* 行内代码 */
.msg-content :deep(code) {
  background: var(--chat-msg-code-bg);
  padding: 2px 6px;
  border-radius: 4px;
  font-size: 13px;
  font-family: 'Consolas', 'Monaco', 'Courier New', monospace;
}

/* 代码块容器 */
.msg-content :deep(.code-block-wrapper) {
  position: relative;
  margin: 12px 0;
  border-radius: 8px;
  overflow: hidden;
  background: var(--chat-msg-pre-bg);
  border: 1px solid var(--chat-msg-pre-border);
}

.msg-content :deep(.code-block-header) {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 8px 12px;
  background: rgba(0, 0, 0, 0.05);
  border-bottom: 1px solid var(--chat-msg-pre-border);
}

.msg-content :deep(.code-block-lang) {
  font-size: 11px;
  font-weight: 600;
  color: var(--chat-msg-pre-text);
  opacity: 0.7;
  text-transform: uppercase;
  letter-spacing: 0.5px;
}

.msg-content :deep(.code-block-copy) {
  display: flex;
  align-items: center;
  gap: 4px;
  padding: 4px 8px;
  border: 1px solid transparent;
  border-radius: 4px;
  background: transparent;
  color: var(--chat-msg-pre-text);
  font-size: 12px;
  cursor: pointer;
  opacity: 0.6;
  transition: all 0.15s;
}

.msg-content :deep(.code-block-copy:hover) {
  opacity: 1;
  background: rgba(255, 255, 255, 0.1);
}

.msg-content :deep(.code-block-copy.copied) {
  color: #10b981;
}

.msg-content :deep(.code-block-wrapper pre) {
  margin: 0;
  padding: 14px 16px;
  background: var(--chat-msg-pre-bg);
  color: var(--chat-msg-pre-text);
  overflow-x: auto;
  font-size: 13px;
  line-height: 1.6;
}

.msg-content :deep(.code-block-wrapper pre code) {
  background: none;
  padding: 0;
  color: inherit;
  font-family: 'Consolas', 'Monaco', 'Courier New', monospace;
}

/* 兼容旧样式的普通 pre */
.msg-content :deep(pre:not(.code-block-wrapper pre)) {
  background: var(--chat-msg-pre-bg);
  color: var(--chat-msg-pre-text);
  border: 1px solid var(--chat-msg-pre-border);
  padding: 14px 16px;
  border-radius: 8px;
  overflow-x: auto;
  margin: 10px 0;
  font-size: 13px;
  line-height: 1.6;
}

.msg-content :deep(blockquote) {
  border-left: 3px solid var(--chat-msg-blockquote-border);
  padding-left: 10px;
  color: var(--chat-msg-blockquote-text);
  margin: 6px 0;
}

/* 表格容器 - 支持横向滚动 */
.msg-content :deep(.table-wrapper) {
  overflow-x: auto;
  margin: 12px 0;
  border-radius: 8px;
  border: 1px solid var(--chat-msg-table-border);
}

.msg-content :deep(table) {
  border-collapse: collapse;
  width: 100%;
  margin: 0;
  font-size: 13px;
}

.msg-content :deep(thead) {
  background: var(--chat-msg-table-head-bg);
  position: sticky;
  top: 0;
  z-index: 1;
}

.msg-content :deep(th) {
  padding: 10px 12px;
  font-weight: 600;
  text-align: left;
  border: 1px solid var(--chat-msg-table-border);
  white-space: nowrap;
}

.msg-content :deep(td) {
  padding: 8px 12px;
  border: 1px solid var(--chat-msg-table-border);
}

.msg-content :deep(tbody tr:hover) {
  background: rgba(0, 0, 0, 0.02);
}

.msg-content :deep(tbody tr:nth-child(even)) {
  background: rgba(0, 0, 0, 0.01);
}

.msg-content :deep(tbody tr:nth-child(even):hover) {
  background: rgba(0, 0, 0, 0.03);
}

.msg-content :deep(strong) {
  font-weight: 600;
}

/* 知识库图片（回答正文 + 引用文档面板共用） */
.msg-content :deep(img.kb-image),
.doc-panel-content :deep(img.kb-image) {
  max-width: 100%;
  height: auto;
  border-radius: 8px;
  margin: 8px 0;
  display: block;
  cursor: zoom-in;
  transition: opacity 0.2s;
}

/* 内联图片缺失占位 */
.msg-content :deep(.img-missing-inline),
.doc-panel-content :deep(.img-missing-inline) {
  display: inline-block;
  padding: 2px 8px;
  border: 1px dashed var(--chat-popup-border);
  border-radius: 4px;
  color: var(--chat-copy-text);
  font-size: 12px;
}

/* 思考区块 */
.think-block {
  margin: 0 0 16px;
  border-left: 1px solid var(--chat-think-border);
  overflow: hidden;
}

.think-header {
  padding: 0;
}

.think-toggle {
  width: 100%;
  border: 0;
  display: flex;
  align-items: center;
  gap: 6px;
  padding: 4px 0 8px 14px;
  font-size: 14px;
  color: var(--chat-think-text);
  user-select: none;
  background: transparent;
  cursor: pointer;
  text-align: left;
}

.think-toggle:hover {
  color: var(--chat-msg-text);
}

.think-action {
  margin-left: 4px;
  color: var(--chat-think-action);
}

.think-arrow {
  transition: transform 0.2s;
}

.think-arrow.open {
  transform: rotate(180deg);
}

.think-body {
  padding: 4px 12px 12px 14px;
  font-size: 13px;
  color: var(--chat-think-body);
  line-height: 1.75;
  white-space: pre-wrap;
  overflow-y: visible;
}

.source-list {
  margin-top: 20px;
  padding: 12px 14px;
  border-radius: 10px;
  background: var(--chat-source-bg);
  border: 1px solid var(--chat-source-border);
}

.source-title {
  margin-bottom: 4px;
  color: var(--chat-source-text);
  font-size: 13px;
  font-weight: 600;
}

.source-card {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 10px 0;
  margin: 0;
  border: 0;
  border-top: 1px solid var(--chat-source-border);
  color: var(--chat-source-text);
}

.source-card:first-of-type {
  border-top: 0;
}

.source-index {
  display: grid;
  place-items: center;
  flex: 0 0 20px;
  width: 20px;
  height: 20px;
  border-radius: 50%;
  color: var(--chat-source-index-text);
  background: var(--chat-source-index-bg);
  font-size: 11px;
}

.source-detail {
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: 3px;
  border: 0;
  padding: 0;
  background: transparent;
  color: inherit;
  text-align: left;
  cursor: pointer;
}

.source-detail strong,
.source-detail small {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.source-detail strong {
  font-size: 12px;
  font-weight: 600;
}

.source-detail small {
  font-size: 11px;
  color: var(--chat-source-muted);
}

.source-open {
  margin-left: auto;
  border: 0;
  padding: 4px;
  background: transparent;
  color: var(--chat-source-link);
  font-size: 12px;
  cursor: pointer;
  white-space: nowrap;
}

@media (max-width: 640px) {
  .chat-messages {
    padding: 28px 16px 16px;
  }

  .message-row {
    margin-bottom: 20px;
  }

  .message-body {
    max-width: 100%;
  }

  .source-card {
    align-items: flex-start;
  }

  .source-open {
    display: none;
  }
}

/* ── 引用序号标记（正文中的 ①②③） ───────────────────────── */
.msg-content :deep(.ref-link.ref-seq) {
  display: inline-block;
  margin: 0 1px;
  padding: 0 1px;
  font-size: 15px;
  font-weight: 600;
  line-height: 1;
  color: var(--chat-source-link);
  text-decoration: none;
  cursor: pointer;
  vertical-align: baseline;
  transition: transform 0.15s;
}

.msg-content :deep(.ref-link.ref-seq:hover) {
  transform: scale(1.2);
}

/* ── 参考来源独立区域 ──────────────────────────────────────── */
.msg-sources {
  margin-top: 8px;
  padding-top: 6px;
  border-top: 1px dashed var(--chat-source-border);
}

/* ── 参考来源行（管道符包裹的灰色文本） ────────────────────── */
.msg-content :deep(.ref-source-line),
.msg-sources :deep(.ref-source-line) {
  display: block;
  margin: 2px 0;
  font-size: 13px;
  line-height: 1.5;
  color: var(--chat-source-muted);
}

.msg-content :deep(.ref-source-line .ref-link.ref-source-doc),
.msg-content :deep(.ref-source-line .ref-link.ref-source-section),
.msg-sources :deep(.ref-source-line .ref-link.ref-source-doc),
.msg-sources :deep(.ref-source-line .ref-link.ref-source-section) {
  display: inline;
  color: var(--chat-source-text);
  font-size: inherit;
  font-weight: 500;
  text-decoration: none;
  border-bottom: 1px dashed var(--chat-source-muted);
  cursor: pointer;
  padding: 1px 0;
  transition: all 0.15s;
}

.msg-content :deep(.ref-source-line .ref-link.ref-source-doc:hover),
.msg-content :deep(.ref-source-line .ref-link.ref-source-section:hover),
.msg-sources :deep(.ref-source-line .ref-link.ref-source-doc:hover),
.msg-sources :deep(.ref-source-line .ref-link.ref-source-section:hover) {
  color: var(--chat-source-link);
  background: var(--chat-citation-hover-bg);
  border-radius: 3px;
  border-bottom-color: var(--chat-source-link);
}

/* ── 参考来源行的 ①②③ 序号 ─────────────────────────────── */
.msg-content :deep(.ref-source-line .ref-source-num),
.msg-sources :deep(.ref-source-line .ref-source-num) {
  color: #2563eb;
  font-weight: 600;
  margin-right: 2px;
  font-size: inherit;
}

/* ── 引用浮框 Tooltip ──────────────────────────────────────── */
.ref-tooltip {
  position: fixed;
  z-index: 9999;
  max-width: 360px;
  padding: 12px 14px;
  background: var(--chat-popup-bg);
  border: 1px solid var(--chat-popup-border);
  border-radius: 8px;
  box-shadow: 0 4px 16px rgba(0, 0, 0, 0.12);
  transform: translate(-50%, -100%);
  pointer-events: auto;
  animation: tooltipIn 0.15s ease;
}

@keyframes tooltipIn {
  from {
    opacity: 0;
    transform: translate(-50%, calc(-100% + 6px));
  }

  to {
    opacity: 1;
    transform: translate(-50%, -100%);
  }
}

.ref-tooltip-title {
  font-size: 13px;
  font-weight: 600;
  color: var(--chat-popup-text);
  margin-bottom: 4px;
}

.ref-tooltip-source {
  font-size: 11px;
  color: var(--chat-source-muted);
  margin-bottom: 6px;
}

.ref-tooltip-excerpt {
  font-size: 12px;
  color: var(--chat-source-text);
  line-height: 1.55;
  max-height: 160px;
  overflow-y: auto;
}

.ref-tooltip-excerpt :deep(p) {
  margin: 3px 0;
}

.ref-tooltip-excerpt :deep(ul),
.ref-tooltip-excerpt :deep(ol) {
  padding-left: 16px;
  margin: 3px 0;
}

.ref-tooltip-excerpt :deep(strong) {
  font-weight: 600;
  color: var(--chat-popup-text);
}

.ref-tooltip-excerpt :deep(code) {
  background: var(--chat-msg-code-bg);
  color: var(--chat-msg-text);
  padding: 1px 4px;
  border-radius: 2px;
  font-size: 11px;
}

/* ── 右侧文档预览面板 ──────────────────────────────────────── */
.doc-panel-overlay {
  position: fixed;
  inset: 0;
  z-index: 9990;
  background: rgba(0, 0, 0, 0.15);
  animation: overlayIn 0.2s ease;
}

@keyframes overlayIn {
  from {
    opacity: 0;
  }

  to {
    opacity: 1;
  }
}

.doc-panel {
  position: fixed;
  top: 0;
  right: 0;
  width: 30%;
  min-width: 380px;
  max-width: 600px;
  height: 100vh;
  z-index: 9991;
  background: var(--chat-popup-bg);
  border-left: 1px solid var(--chat-popup-border);
  box-shadow: -4px 0 24px rgba(0, 0, 0, 0.1);
  display: flex;
  flex-direction: column;
  animation: panelIn 0.25s ease;
}

@keyframes panelIn {
  from {
    transform: translateX(100%);
  }

  to {
    transform: translateX(0);
  }
}

.doc-panel-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 14px 18px;
  border-bottom: 1px solid var(--chat-popup-border);
  flex-shrink: 0;
}

.doc-panel-title {
  font-size: 15px;
  font-weight: 600;
  color: var(--chat-popup-text);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  flex: 1;
  margin-right: 12px;
}

.doc-panel-close {
  display: flex;
  align-items: center;
  justify-content: center;
  width: 32px;
  height: 32px;
  border: 0;
  background: transparent;
  color: var(--chat-copy-text);
  border-radius: 6px;
  cursor: pointer;
  flex-shrink: 0;
  transition: all 0.15s;
}

.doc-panel-close:hover {
  background: var(--chat-copy-hover-bg);
  color: var(--chat-copy-hover-text);
}

.doc-panel-body {
  flex: 1;
  overflow-y: auto;
  padding: 18px;
}

.doc-panel-spinner {
  display: flex;
  align-items: center;
  justify-content: center;
  height: 100%;
}

.spinner {
  width: 32px;
  height: 32px;
  border: 3px solid var(--chat-popup-border);
  border-top-color: var(--chat-input-focus-border);
  border-radius: 50%;
  animation: spin 0.8s linear infinite;
}

@keyframes spin {
  to {
    transform: rotate(360deg);
  }
}

.doc-panel-error {
  color: var(--chat-popup-danger-hover-text);
  font-size: 13px;
  padding: 16px;
  text-align: center;
}

.doc-panel-content {
  font-size: 14px;
  line-height: 1.75;
  color: var(--chat-msg-text);
}

.doc-panel-content :deep(h1),
.doc-panel-content :deep(h2),
.doc-panel-content :deep(h3) {
  margin: 16px 0 8px;
  font-weight: 600;
  color: var(--chat-msg-text);
}

.doc-panel-content :deep(h1) {
  font-size: 18px;
}

.doc-panel-content :deep(h2) {
  font-size: 16px;
}

.doc-panel-content :deep(h3) {
  font-size: 14px;
}

.doc-panel-content :deep(p) {
  margin: 4px 0;
}

.doc-panel-content :deep(ul),
.doc-panel-content :deep(ol) {
  padding-left: 20px;
  margin: 6px 0;
}

.doc-panel-content :deep(table) {
  width: 100%;
  border-collapse: collapse;
  margin: 10px 0;
  font-size: 13px;
}

.doc-panel-content :deep(th),
.doc-panel-content :deep(td) {
  border: 1px solid var(--chat-msg-table-border);
  padding: 8px 10px;
  text-align: left;
}

.doc-panel-content :deep(th) {
  background: var(--chat-msg-table-head-bg);
  font-weight: 600;
}

.doc-panel-content :deep(pre) {
  background: var(--chat-msg-pre-bg);
  border: 1px solid var(--chat-msg-pre-border);
  color: var(--chat-msg-pre-text);
  border-radius: 6px;
  padding: 12px;
  overflow-x: auto;
  font-size: 12px;
}

.doc-panel-content :deep(code) {
  background: var(--chat-msg-code-bg);
  color: var(--chat-msg-text);
  padding: 1px 5px;
  border-radius: 3px;
  font-size: 12px;
}

.doc-panel-content :deep(pre code) {
  background: transparent;
  padding: 0;
}

/* 锚点定位高亮 */
.doc-panel-content :deep(.doc-anchor-highlight) {
  animation: anchorFlash 1.5s ease;
}

@keyframes anchorFlash {

  0%,
  100% {
    background: transparent;
  }

  30% {
    background: var(--chat-citation-hover-bg);
  }
}

/* ── 深色模式适配 ─────────────────────────────────────────────
   组件通过 Teleport 挂载到 body，无法继承局部变量；
   --chat-* token 定义在 :root / [data-theme='dark'] 上，可直接复用。*/
[data-theme='dark'] .ref-tooltip {
  box-shadow: 0 4px 16px rgba(0, 0, 0, 0.45);
}

[data-theme='dark'] .doc-panel-overlay {
  background: rgba(0, 0, 0, 0.55);
}

[data-theme='dark'] .doc-panel {
  box-shadow: -4px 0 24px rgba(0, 0, 0, 0.45);
}

[data-theme='dark'] .doc-panel-error {
  color: #f87171;
}

/* 深色：输入卡片与气泡阴影 */
[data-theme='dark'] .msg-edit {
  box-shadow: 0 2px 12px rgba(0, 0, 0, 0.35);
}

[data-theme='dark'] .message-row.user .message-bubble {
  box-shadow: none;
}

/* 消息操作按钮 */
.message-actions {
  display: flex;
  gap: 4px;
  margin-top: 10px;
  opacity: 0.7;
  transition: opacity 0.2s;
}

.msg-failed {
  display: flex;
  align-items: center;
  gap: 12px;
  flex-wrap: wrap;
  margin-top: 8px;
  padding: 10px 12px;
  border: 1px solid #f3c2c2;
  border-radius: 8px;
  background: #fff5f5;
  color: #b42318;
  font-size: 13px;
}

.msg-failed-text {
  flex: 1;
  min-width: 200px;
  line-height: 1.5;
}

.msg-retry-btn {
  padding: 5px 12px;
  border: 1px solid #d92d20;
  border-radius: 6px;
  background: #fff;
  color: #d92d20;
  font-size: 13px;
  cursor: pointer;
  transition: all 0.15s;
}

.msg-retry-btn:hover {
  background: #d92d20;
  color: #fff;
}

.message-row:hover .message-actions {
  opacity: 1;
}

.action-btn {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 28px;
  height: 28px;
  padding: 0;
  color: var(--chat-copy-text);
  background: transparent;
  border: 0;
  border-radius: 6px;
  cursor: pointer;
  transition: all 0.15s;
}

.action-btn:hover {
  background: var(--chat-copy-hover-bg);
  color: var(--chat-copy-hover-text);
}

.action-btn.active {
  color: var(--chat-source-link);
  background: var(--chat-citation-hover-bg);
}

/* 无帮助反馈弹框 */
.fb-overlay {
  position: fixed;
  inset: 0;
  z-index: 3000;
  background: rgba(0, 0, 0, 0.42);
  display: flex;
  align-items: center;
  justify-content: center;
  padding: 24px;
}

.fb-dialog {
  width: 100%;
  max-width: 460px;
  background: var(--chat-popup-bg, #fff);
  border: 1px solid var(--chat-popup-border, #e5e7eb);
  border-radius: 12px;
  box-shadow: 0 16px 48px rgba(0, 0, 0, 0.18);
  overflow: hidden;
}

.fb-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 16px 18px 12px;
}

.fb-title {
  font-size: 15px;
  font-weight: 600;
  color: var(--chat-copy-text, #111827);
}

.fb-close {
  width: 26px;
  height: 26px;
  display: flex;
  align-items: center;
  justify-content: center;
  border: 0;
  border-radius: 6px;
  background: transparent;
  color: var(--chat-source-muted, #6b7280);
  cursor: pointer;
  transition: background 0.12s;
}

.fb-close:hover {
  background: var(--chat-copy-hover-bg, #f3f4f6);
}

.fb-body {
  padding: 0 18px 4px;
}

.fb-label {
  font-size: 12px;
  color: var(--chat-source-muted, #6b7280);
  margin: 8px 0 8px;
}

.fb-optional {
  color: var(--chat-source-muted, #9ca3af);
  margin-left: 2px;
}

.fb-types {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  margin-bottom: 8px;
}

.fb-type {
  padding: 5px 12px;
  font-size: 13px;
  border-radius: 999px;
  border: 1px solid var(--chat-popup-border, #e5e7eb);
  background: transparent;
  color: var(--chat-copy-text, #374151);
  cursor: pointer;
  transition: all 0.12s;
}

.fb-type:hover {
  border-color: var(--chat-source-link, #2563eb);
  color: var(--chat-source-link, #2563eb);
}

.fb-type.active {
  border-color: var(--chat-source-link, #2563eb);
  background: var(--chat-citation-hover-bg, #eff6ff);
  color: var(--chat-source-link, #2563eb);
  font-weight: 500;
}

.fb-textarea {
  width: 100%;
  box-sizing: border-box;
  padding: 10px 12px;
  font-size: 13px;
  line-height: 1.6;
  font-family: inherit;
  color: var(--chat-copy-text, #111827);
  background: var(--chat-input-bg, #fff);
  border: 1px solid var(--chat-popup-border, #e5e7eb);
  border-radius: 8px;
  resize: vertical;
  outline: none;
  transition: border-color 0.12s;
}

.fb-textarea:focus {
  border-color: var(--chat-source-link, #2563eb);
}

.fb-textarea::placeholder {
  color: var(--chat-source-muted, #9ca3af);
}

.fb-error {
  margin-top: 8px;
  font-size: 12px;
  color: #dc2626;
}

.fb-footer {
  display: flex;
  justify-content: flex-end;
  gap: 10px;
  padding: 16px 18px;
}

.fb-btn {
  min-width: 72px;
  padding: 7px 16px;
  font-size: 13px;
  border-radius: 8px;
  border: 1px solid var(--chat-popup-border, #e5e7eb);
  background: transparent;
  color: var(--chat-copy-text, #374151);
  cursor: pointer;
  transition: all 0.12s;
}

.fb-btn:hover {
  background: var(--chat-copy-hover-bg, #f3f4f6);
}

.fb-btn.primary {
  border-color: var(--chat-source-link, #2563eb);
  background: var(--chat-source-link, #2563eb);
  color: #fff;
}

.fb-btn.primary:hover {
  opacity: 0.9;
}

.fb-btn.primary:disabled {
  opacity: 0.6;
  cursor: not-allowed;
}

.action-btn svg {
  flex-shrink: 0;
}

/* ── 消息内联编辑（编辑框覆盖在原气泡上，参照 DeepSeek） ──── */
.msg-edit {
  width: 100%;
  min-width: 320px;
  background: var(--chat-input-bg);
  border: 1px solid var(--chat-input-border);
  border-radius: 16px;
  padding: 12px 14px 10px;
  box-shadow: 0 2px 12px rgba(0, 0, 0, 0.06);
  transition: border-color 0.15s, box-shadow 0.15s;
}

.msg-edit:focus-within {
  border-color: var(--chat-input-focus-border);
  box-shadow: 0 0 0 3px var(--chat-input-focus-ring);
}

.msg-edit-textarea {
  width: 100%;
  min-height: 44px;
  border: none;
  outline: none;
  resize: none;
  background: transparent;
  color: var(--chat-input-text);
  font-size: 15px;
  line-height: 1.75;
  font-family: inherit;
  max-height: 40vh;
  overflow-y: auto;
}

.msg-edit-textarea::placeholder {
  color: var(--chat-input-placeholder);
}

.msg-edit-actions {
  display: flex;
  align-items: center;
  justify-content: flex-end;
  gap: 8px;
  margin-top: 8px;
}

.msg-edit-hint {
  margin-right: auto;
  font-size: 11px;
  color: var(--chat-copy-text);
}

.msg-edit-btn {
  padding: 5px 14px;
  border-radius: 8px;
  border: 1px solid var(--chat-input-action-border);
  background: var(--chat-input-action-bg);
  color: var(--chat-input-action-text);
  font-size: 13px;
  cursor: pointer;
  transition: all 0.15s;
}

.msg-edit-btn:hover:not(:disabled) {
  background: var(--chat-input-action-hover-bg);
  color: var(--chat-input-action-hover-text);
}

.msg-edit-btn.primary {
  background: var(--chat-input-send-active-bg);
  border-color: var(--chat-input-send-active-border);
  color: #fff;
}

.msg-edit-btn.primary:hover:not(:disabled) {
  filter: brightness(1.05);
}

.msg-edit-btn.primary:disabled {
  opacity: 0.5;
  cursor: not-allowed;
}

/* ── 消息版本切换（‹ 1/2 ›，参照 DeepSeek） ───────────────── */
.msg-version-nav {
  display: inline-flex;
  align-items: center;
  gap: 2px;
  margin-left: 2px;
  padding: 0;
  border: none;
  background: transparent;
}

.ver-btn {
  width: 22px;
  height: 22px;
  border: none;
  background: transparent;
  color: var(--chat-input-action-text);
  border-radius: 6px;
  cursor: pointer;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  font-size: 15px;
  line-height: 1;
  transition: all 0.15s;
}

.ver-btn:hover:not(:disabled) {
  background: var(--chat-input-action-hover-bg);
  color: var(--chat-input-action-hover-text);
}

.ver-btn:disabled {
  opacity: 0.35;
  cursor: default;
}

.ver-count {
  font-size: 12px;
  color: var(--chat-copy-text);
  min-width: 36px;
  text-align: center;
  user-select: none;
}

/* ── PM-M1 回答实际模型 / 版本 ─────────────────────────────── */
.msg-model-row {
  display: flex;
  align-items: center;
  gap: 8px;
  margin: 0 0 4px 2px;
  font-size: 11px;
  color: var(--chat-source-muted, #6b7280);
}

.msg-model-label {
  font-weight: 500;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  max-width: 100%;
}

.msg-model-version {
  flex: none;
  opacity: 0.8;
}

/* ── PM-M3 反馈回执 ─────────────────────────────────────────── */
.fb-receipt {
  margin-top: 8px;
  padding: 6px 10px;
  border-radius: 8px;
  border: 1px solid var(--chat-source-border, #e5e7eb);
  background: var(--chat-source-bg, #f9fafb);
  font-size: 12px;
  line-height: 1.6;
  color: var(--chat-copy-text, #374151);
}

.fb-receipt.approved {
  border-color: #86efac;
}

.fb-receipt.withdrawn {
  opacity: 0.72;
}

.fb-receipt-line {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px;
}

.fb-receipt-recorded {
  font-weight: 500;
}

.fb-receipt-golden {
  padding: 0 6px;
  border-radius: 999px;
  background: #dcfce7;
  color: #166534;
  font-size: 11px;
}

.fb-receipt-withdraw {
  margin-left: auto;
  border: 0;
  background: transparent;
  color: var(--chat-source-link, #2563eb);
  font-size: 12px;
  cursor: pointer;
  padding: 0 2px;
}

.fb-receipt-withdraw:hover {
  text-decoration: underline;
}

.fb-receipt-note {
  margin-top: 1px;
  font-size: 11px;
  color: var(--chat-source-muted, #6b7280);
}

.fb-action-error {
  margin-top: 6px;
  font-size: 12px;
  color: #dc2626;
}

.action-btn:disabled {
  opacity: 0.4;
  cursor: not-allowed;
}

.fb-close:disabled,
.fb-btn:disabled,
.fb-type:disabled {
  opacity: 0.6;
  cursor: not-allowed;
}
.message-actions { flex-wrap: wrap; align-items: center; row-gap: 4px; }
.message-actions .ux-label-btn {
  width: auto;
  min-width: 0;
  padding: 0 7px;
  font-size: 12px;
  white-space: nowrap;
  line-height: 26px;
}
.more-actions { position: relative; display: inline-flex; align-items: center; }
.more-actions-trigger { gap: 2px; }
.more-actions-caret { font-size: 10px; line-height: 1; }
.message-actions .more-actions-trigger[aria-expanded='true'] {
  background: var(--chat-copy-hover-bg);
  color: var(--chat-copy-hover-text);
}
.message-actions-menu {
  position: absolute;
  top: calc(100% + 6px);
  right: 0;
  z-index: 40;
  min-width: 184px;
  padding: 6px;
  display: flex;
  flex-direction: column;
  align-items: stretch;
  gap: 2px;
  background: var(--chat-popup-bg, #fff);
  border: 1px solid var(--chat-popup-border, #e5e7eb);
  border-radius: 10px;
  box-shadow: 0 8px 24px rgba(0, 0, 0, 0.12);
  color: var(--chat-popup-text, #374151);
  text-align: left;
}
.more-action-item {
  width: 100%;
  display: flex;
  align-items: center;
  padding: 7px 10px;
  border: 0;
  border-radius: 6px;
  background: transparent;
  color: inherit;
  font-size: 12px;
  line-height: 1.4;
  text-align: left;
  white-space: nowrap;
  cursor: pointer;
}
.more-action-item:hover,
.more-action-item:focus-visible { background: var(--chat-popup-hover, #f3f4f6); outline: none; }
.more-action-item:focus-visible { box-shadow: inset 0 0 0 2px rgba(37, 99, 235, 0.45); }
.more-action-item.favorite-btn.active { color: #d97706; }
.more-action-item.compare-version-btn { color: var(--chat-source-link, #2563eb); }
.message-actions .ux-label-btn.active,
.message-actions .favorite-btn.active { color: #d97706; border-color: #f59e0b; }
.fb-quick-reasons { display: flex; flex-wrap: wrap; gap: 6px; margin: 6px 0 8px; }
.fb-quick-reason {
  border: 1px solid #d1d5db;
  border-radius: 999px;
  background: transparent;
  color: inherit;
  font-size: 12px;
  padding: 3px 9px;
  cursor: pointer;
}
.fb-quick-reason.active { background: #eff6ff; border-color: #2563eb; color: #1d4ed8; }
.fb-quick-reason:disabled { opacity: .6; cursor: not-allowed; }
.fb-optional { font-size: 12px; color: #6b7280; font-weight: 400; margin-left: 3px; }
</style>
