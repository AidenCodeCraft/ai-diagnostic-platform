/** 会话命名建议与侧栏检索元数据（纯前端启发式，不调用额外后端接口）。 */
export interface SessionMeta {
  device?: string
  fault?: string
  question?: string
  summary?: string
  attachments?: string[]
}

export type SessionMetaMap = Record<string, SessionMeta>

const PHENOMENA: Array<[RegExp, string]> = [
  [/无法上电|不能上电|不上电|无法开机|不能开机|不开机|黑屏/, '无法上电'],
  [/无法启动|不能启动|启动失败|打不着火/, '无法启动'],
  [/无法通信|不能通信|通信异常|通讯异常|通信中断|离线/, '通信异常'],
  [/充电|充不进|无法充电/, '充电异常'],
  [/过流|过载|短路/, '过流保护'],
  [/过热|温度过高|高温/, '过热'],
  [/异响|噪声/, '异响'],
  [/报错|错误码|故障码|告警/, '故障告警'],
]

export function normalizeSearchText(value?: string | null): string {
  return String(value || '').toLowerCase().trim()
}

function cleanQuestion(text?: string | null): string {
  return String(text || '')
    .replace(/\[上传文件:[^\]]*\]/g, ' ')
    .replace(/\[上传文件[：:][^\]]*\]/g, ' ')
    .replace(/\[截图校对文本[^\]]*\]/g, ' ')
    .replace(/\s+/g, ' ')
    .trim()
}

export function inferDeviceModel(text?: string | null): string {
  const s = String(text || '')
  const explicit = s.match(/(?:设备型号|设备类型|机型|车型|控制器型号)\s*[:：]?\s*([A-Za-z0-9\u4e00-\u9fa5._-]{2,24})/)
  if (explicit?.[1]) return explicit[1].replace(/[，。,.；;]+$/, '')
  const code = s.match(/\b([A-Za-z]{1,4}[-_]?\d{2,}[A-Za-z0-9_-]*)\b/)
  return code?.[1] || ''
}

export function inferFaultCode(text?: string | null): string {
  const s = String(text || '')
  const explicit = s.match(/(?:故障码|错误码|故障代码|DTC|error\s*code|code)\s*[:：#=]?\s*([A-Za-z0-9_.-]{2,24})/i)
  if (explicit?.[1]) return explicit[1].replace(/[，。,.；;]+$/, '')
  const dtc = s.match(/\b([PCBU]\d{4}|E\d{2,4}|ERR[-_]?\d{1,4})\b/i)
  return dtc?.[1]?.toUpperCase() || ''
}

export function inferPhenomenon(text?: string | null): string {
  const s = String(text || '')
  for (const [re, label] of PHENOMENA) if (re.test(s)) return label
  return ''
}

export function firstSentence(text?: string | null, max = 90): string {
  const s = String(text || '').replace(/\s+/g, ' ').trim()
  if (!s) return ''
  const m = s.match(/^(.{4,90}?[。！？!?；;])/)
  return (m?.[1] || s).slice(0, max)
}

/** 从问题、回答和附件名生成检索元数据；保存的是摘要而不是全文。 */
export function buildSessionMeta(question?: string | null, answer?: string | null, attachments: string[] = []): SessionMeta {
  const q = cleanQuestion(question)
  const a = String(answer || '').replace(/\s+/g, ' ').trim()
  const all = `${q} ${a.slice(0, 500)} ${attachments.join(' ')}`
  return {
    device: inferDeviceModel(all) || undefined,
    fault: inferFaultCode(all) || inferPhenomenon(all) || undefined,
    question: q.slice(0, 240) || undefined,
    summary: firstSentence(a, 160) || undefined,
    attachments: attachments.slice(0, 8),
  }
}

/** 标题建议：设备型号-故障现象-关键词。无明确设备型号时用“设备”，不编造型号。 */
export function suggestSessionTitle(question?: string | null, answer?: string | null, attachments: string[] = []): string {
  const q = cleanQuestion(question)
  const all = `${q} ${String(answer || '').slice(0, 400)} ${attachments.join(' ')}`
  const device = inferDeviceModel(q) || inferDeviceModel(all) || '设备'
  const fault = inferPhenomenon(q) || inferPhenomenon(String(answer || '').slice(0, 300)) || inferFaultCode(q) || '故障排查'
  const keyword = /日志|log|上传文件|文件/i.test(`${q} ${attachments.join(' ')}`)
    ? '日志复核'
    : /怎么|如何|步骤|排查|检查/.test(q) ? '排查步骤' : '原因排查'
  return `${device}-${fault}-${keyword}`.slice(0, 60)
}

/** 侧栏检索：标题 + 本会话缓存的设备型号/故障码/问题关键词/回答摘要/附件名。 */
export function filterChatsByMeta<T extends { id: number; title?: string }>(
  chats: T[], metaByChat: Record<string, SessionMeta> | Map<number, SessionMeta>, query: string,
): T[] {
  const q = normalizeSearchText(query)
  if (!q) return chats
  const getMeta = (id: number): SessionMeta | undefined => {
    if (metaByChat instanceof Map) return metaByChat.get(id)
    return (metaByChat as Record<string, SessionMeta>)[String(id)] || (metaByChat as Record<string, SessionMeta>)[id as any]
  }
  return chats.filter(chat => {
    const meta = getMeta(chat.id) || {}
    const haystack = normalizeSearchText([
      chat.title, meta.device, meta.fault, meta.question, meta.summary, ...(meta.attachments || []),
    ].filter(Boolean).join(' '))
    return haystack.includes(q)
  })
}

export function mergeSessionMeta(previous: SessionMeta | undefined, next: SessionMeta): SessionMeta {
  return {
    device: next.device || previous?.device,
    fault: next.fault || previous?.fault,
    question: next.question || previous?.question,
    summary: next.summary || previous?.summary,
    attachments: next.attachments?.length ? next.attachments : previous?.attachments,
  }
}
