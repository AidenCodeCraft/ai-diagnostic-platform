/** Shared types for Chat components */

export interface ChatRecord {
  id: number
  title: string
  pinned?: boolean
  model?: string
  /** 最近更新时间（ISO 字符串），用于侧边栏按时间分组 */
  updatedAt?: string
}

export interface FileAttachment {
  id: string
  file: File
  name: string
  progress: number
  status: 'pending' | 'uploading' | 'parsing' | 'done' | 'error'
  error?: string
  /** 上传后的异步预处理进度（P2 链路） */
  ingest?: { done: number; total: number; stage: string; failed: boolean }
}

/** 对话界面截图（OCR 识别文本作为现场证据参与诊断） */
export interface ImageAttachment {
  id: string
  file: File
  name: string
  previewUrl: string
  status: 'uploading' | 'done' | 'error'
  /** 后端 chat_images.id（发送消息时用于绑定会话） */
  imageId?: number
  /** ocr | vision | ocr+vision */
  path?: string
  text?: string
  error?: string
  /** 用户校对后的识别文本；发送时优先于原始 OCR，不覆盖后端原始识别结果 */
  correctedText?: string
  /** 用户是否已显式保存校对 */
  proofreadSaved?: boolean
  /** 备注对应的设备或现场信息 */
  note?: string
  /** 前端启发式：识别失败/空文本/文本很短时要求发送前确认，不捏造置信分数值 */
  lowConfidence?: boolean
}

export interface MsgAttachment {
  name: string
  size: number
  type: string
}

export interface ThinkingData {
  text: string
  elapsed: number
  active: boolean
}
