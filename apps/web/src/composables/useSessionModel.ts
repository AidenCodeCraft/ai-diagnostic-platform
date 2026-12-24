/**
 * 会话模型绑定纯逻辑：新会话沿用当前选择，已有消息的会话固定使用自己的模型。
 * 所有函数不读写 localStorage，副作用由调用方执行，便于单测。
 */
export interface SessionModelLike {
  id: number
  model?: string | null
}

export function normalizeModel(value: unknown): string {
  return typeof value === 'string' ? value.trim() : ''
}

/** 当前会话应使用的模型：会话自己的 model 优先；没有时回退当前选择。 */
export function boundModelFor(chat: SessionModelLike | null | undefined, selectedModel: string): string {
  return normalizeModel(chat?.model) || normalizeModel(selectedModel)
}

/** 切换会话后下拉框应显示的模型：旧会话恢复 session.model，新会话保留全局选择。 */
export function modelForSelectedChat(chat: SessionModelLike | null | undefined, selectedModel: string): string {
  if (!chat) return normalizeModel(selectedModel)
  return normalizeModel(chat.model) || normalizeModel(selectedModel)
}

export interface ModelChangeDecision {
  /** 模型是否只作用于当前已有会话（不改变新会话默认选择） */
  sessionOnly: boolean
  /** 是否需要 PUT /chat-sessions/{id} {model} */
  shouldPersist: boolean
  /** 提示信息；null 表示不提示 */
  notice: string | null
}

export function decideModelChange(hasSessionMessages: boolean, previousModel: string, nextModel: string): ModelChangeDecision {
  if (previousModel === nextModel) return { sessionOnly: hasSessionMessages, shouldPersist: false, notice: null }
  if (hasSessionMessages) {
    return {
      sessionOnly: true,
      shouldPersist: true,
      notice: '仅影响当前会话，历史回答保留原模型',
    }
  }
  return { sessionOnly: false, shouldPersist: false, notice: null }
}

/** 消息实际模型展示：版本 model → 消息 model → 会话 model → 未知 */
export function displayMessageModel(message: any, sessionModel?: string | null): string {
  const versions = Array.isArray(message?.versions) ? message.versions : []
  const idx = Number(message?.activeVersion ?? message?.active_version ?? (versions.length ? versions.length - 1 : 0))
  const version = versions.length ? versions[Math.min(Math.max(Number.isFinite(idx) ? idx : 0, 0), versions.length - 1)] : null
  return normalizeModel(version?.model) || normalizeModel(message?.model) || normalizeModel(sessionModel) || '未知模型'
}

export function isDemoModel(model?: string | null): boolean {
  return !!model && /mock|demo|演示/i.test(String(model))
}
