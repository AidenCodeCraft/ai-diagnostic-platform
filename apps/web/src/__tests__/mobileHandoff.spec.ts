import { beforeEach, describe, expect, it, vi } from 'vitest'
import type { MobileQueueItem } from '@/api/mobileQueue'

const http = vi.hoisted(() => ({ get: vi.fn(), post: vi.fn() }))
vi.mock('@/api/client', () => ({ default: http }))

import {
  claimMobileHandoff,
  createMobileHandoff,
  describeMobileHandoffError,
  isMobileHandoffExpired,
  listMyMobileHandoffs,
  revokeMobileHandoff,
  type MobileHandoffView,
} from '@/api/mobileHandoff'
import {
  HANDOFF_LIMITS,
  buildHandoffClaimLink,
  buildMobileHandoffRequest,
  formatHandoffRemaining,
  handoffSnapshotToPendingEvidence,
  parseHandoffClaimInput,
  summarizeHandoffCandidates,
  utf8ByteLength,
} from '@/utils/mobileHandoff'

function item(overrides: Partial<MobileQueueItem> = {}): MobileQueueItem {
  return {
    id: 'i-1',
    kind: 'image',
    name: 'screen.jpg',
    mime: 'image/jpeg',
    size: 1234,
    createdAt: 1_700_000_000_000,
    updatedAt: 1_700_000_000_000,
    status: 'recognized',
    attempts: 0,
    nextAttemptAt: null,
    requestId: 'req-1',
    remoteId: 11,
    recognizePath: '/tmp/11.png',
    text: 'raw ocr 11',
    recognizedAt: 1_700_000_010_000,
    ...overrides,
  }
}

beforeEach(() => {
  http.get.mockReset()
  http.post.mockReset()
})

describe('mobileHandoff API 真实契约路径', () => {
  it('创建：POST /mobile-handoffs 携带请求体并返回 {handoff, code}', async () => {
    const body = { title: '现场交接', image_ids: [11], log_ids: [41], input_type: 'chat' }
    http.post.mockResolvedValueOnce({ data: { handoff: { id: 'h1', status: 'pending' }, code: '123456' } })
    const res = await createMobileHandoff(body)
    expect(http.post).toHaveBeenCalledWith('/mobile-handoffs', body)
    expect(res.code).toBe('123456')
  })

  it('待接收列表：GET /mobile-handoffs?limit=50', async () => {
    http.get.mockResolvedValueOnce({ data: { items: [], total: 0, server_time: '2026-12-24T08:00:00Z' } })
    await expect(listMyMobileHandoffs()).resolves.toEqual({ items: [], total: 0, server_time: '2026-12-24T08:00:00Z' })
    expect(http.get).toHaveBeenCalledWith('/mobile-handoffs', { params: { limit: 50 } })
  })

  it('领取：POST /mobile-handoffs/{id}/claim {code}（id 做 URL 编码）', async () => {
    http.post.mockResolvedValueOnce({ data: { handoff: { id: 'h 1' } } })
    await claimMobileHandoff('h 1', '654321')
    expect(http.post).toHaveBeenCalledWith('/mobile-handoffs/h%201/claim', { code: '654321' })
  })

  it('撤销：POST /mobile-handoffs/{id}/revoke 无请求体', async () => {
    http.post.mockResolvedValueOnce({ data: { handoff: { id: 'h-9', status: 'revoked' } } })
    await revokeMobileHandoff('h-9')
    expect(http.post).toHaveBeenCalledWith('/mobile-handoffs/h-9/revoke')
  })
})

describe('describeMobileHandoffError 业务错误码中文提示', () => {
  function apiError(status: number, detail: any) {
    return { response: { status, data: { detail } } }
  }
  it('校验码错误提示剩余次数；次数为 0 时提示重新生成', () => {
    expect(describeMobileHandoffError(apiError(400, { code: 'HANDOFF_CODE_INVALID', message: '交接码不正确', remaining_attempts: 3 })))
      .toBe('交接码不正确，还可尝试 3 次')
    expect(describeMobileHandoffError(apiError(400, { code: 'HANDOFF_CODE_INVALID', message: '交接码不正确', remaining_attempts: 0 })))
      .toBe('交接码不正确，已无剩余尝试次数，请在手机上重新生成')
  })
  it('已领取/撤销/过期/锁定/归属错误都有确定性中文提示', () => {
    expect(describeMobileHandoffError(apiError(409, { code: 'HANDOFF_ALREADY_CLAIMED', message: 'x' }))).toContain('已被领取')
    expect(describeMobileHandoffError(apiError(410, { code: 'HANDOFF_REVOKED', message: 'x' }))).toContain('已被撤销')
    expect(describeMobileHandoffError(apiError(410, { code: 'HANDOFF_EXPIRED', message: 'x' }))).toContain('已过期')
    expect(describeMobileHandoffError(apiError(429, { code: 'HANDOFF_TOO_MANY_ATTEMPTS', message: 'x' }))).toContain('尝试次数过多')
    expect(describeMobileHandoffError(apiError(403, { code: 'HANDOFF_MATERIAL_NOT_OWNED', message: 'x' }))).toContain('不属于当前账号')
    expect(describeMobileHandoffError(apiError(409, { code: 'HANDOFF_CONFLICT', message: 'x' }))).toContain('状态已变化')
  })
  it('网络异常/仅有 message/字符串 detail 时也返回可读文案，不返回 undefined', () => {
    expect(describeMobileHandoffError({ message: 'Network Error' })).toContain('网络异常')
    expect(describeMobileHandoffError({ response: { status: 400, data: { detail: { code: 'UNKNOWN_X', message: '自定义说明' } } } })).toBe('自定义说明')
    expect(describeMobileHandoffError({ response: { status: 422, data: { detail: '字段不合法' } } })).toBe('字段不合法')
    expect(describeMobileHandoffError({ response: { status: 500, data: {} }, message: 'boom' })).toBe('boom')
  })
})

describe('buildMobileHandoffRequest：只引用已上传材料 + 校对后的最终文本', () => {
  it('没有任何已完成且已上传的材料时返回明确错误', () => {
    expect(buildMobileHandoffRequest([]).input).toBeNull()
    expect(buildMobileHandoffRequest([]).error).toContain('还没有已完成')
    const failed = item({ status: 'failed', remoteId: 99 })
    expect(buildMobileHandoffRequest([failed]).input).toBeNull()
    const pending = item({ status: 'queued', remoteId: undefined })
    expect(buildMobileHandoffRequest([pending]).input).toBeNull()
  })

  it('已人工校对的截图使用校对文本（原始 OCR 不再外发），未校对截图用原始 OCR，空文本不出区块', () => {
    const now = new Date(2026, 11, 24, 16, 8)
    const corrected = item({
      id: 'a', name: 'a.jpg', remoteId: 11, text: 'wrong raw OCR', correctedText: 'E42: fan failure（已校对）', proofreadAt: 1_700_000_100_000,
    })
    const raw = item({ id: 'b', name: 'b.jpg', remoteId: 12, text: 'raw ocr B' })
    const empty = item({ id: 'c', name: 'c.jpg', remoteId: 13, text: '' })
    const log = item({
      id: 'd', kind: 'log', name: 'device.log', remoteId: 41, logId: 41, analysisId: 7, text: 'E42 fan failure',
    })
    const failed = item({ id: 'e', status: 'failed', remoteId: 99, text: 'should not send' })
    const noRemote = item({ id: 'f', status: 'recognized', remoteId: null, text: 'no id must not send' })

    const result = buildMobileHandoffRequest([corrected, raw, empty, log, failed, noRemote], now)
    expect(result.error).toBe('')
    const input = result.input!
    expect(input).toMatchObject({ input_type: 'chat', scene: '移动现场入口' })
    expect(input.title).toBe('现场交接 · 2026-12-24 16:08')
    expect(input.image_ids).toEqual([11, 12, 13])
    expect(input.log_ids).toEqual([41])
    expect(input.analysis_ids).toEqual([7])
    expect(input.summary).toContain('截图 3 张、日志 1 份')
    expect(input.summary).toContain('1 张已由人工校对')

    // ocr_text：校对文本 + 未校对原文；错误原文/未完成项绝不出现
    expect(input.ocr_text).toContain('【现场截图 #11 · a.jpg】（已人工校对）\nE42: fan failure（已校对）')
    expect(input.ocr_text).toContain('【现场截图 #12 · b.jpg】\nraw ocr B')
    expect(input.ocr_text).not.toContain('wrong raw OCR')
    expect(input.ocr_text).not.toContain('#13')
    expect(input.ocr_text).not.toContain('should not send')
    expect(input.ocr_text).not.toContain('no id must not send')

    const meta = input.metadata as any
    expect(meta.items).toHaveLength(4)
    expect(meta.items[0]).toMatchObject({ kind: 'image', imageId: 11, proofread: true, text: 'E42: fan failure（已校对）' })
    expect(meta.items[1]).toMatchObject({ kind: 'image', imageId: 12, proofread: false, text: 'raw ocr B' })
    expect(meta.items[2]).toMatchObject({ kind: 'image', imageId: 13, proofread: false })
    expect(meta.items[2].text).toBeUndefined()
    expect(meta.items[3]).toMatchObject({ kind: 'log', logId: 41, analysisId: 7 })
    expect(summarizeHandoffCandidates([corrected, raw, empty, log, failed])).toEqual({ images: 3, logs: 1, proofread: 1 })
  })

  it('超出后端上限时明确报错，不静默丢弃已完成材料', () => {
    const tooManyImages = Array.from({ length: HANDOFF_LIMITS.imageIds + 1 }, (_, i) => item({ id: `i-${i}`, remoteId: 1000 + i }))
    const imgRes = buildMobileHandoffRequest(tooManyImages)
    expect(imgRes.input).toBeNull()
    expect(imgRes.error).toContain('超过单次交接上限')

    const tooManyLogs = Array.from({ length: HANDOFF_LIMITS.logIds + 1 }, (_, i) => item({ id: `l-${i}`, kind: 'log', remoteId: 2000 + i, logId: 2000 + i }))
    const logRes = buildMobileHandoffRequest(tooManyLogs)
    expect(logRes.input).toBeNull()
    expect(logRes.error).toContain('日志 21 份')

    const twentyLogs = Array.from({ length: HANDOFF_LIMITS.logIds }, (_, i) => item({
      id: `al-${i}`, kind: 'log', remoteId: 3000 + i, logId: 3000 + i, analysisId: 500 + i,
    }))
    const extraImage = item({ id: 'ai', remoteId: 4000, analysisId: 999 })
    const analysisRes = buildMobileHandoffRequest([...twentyLogs, extraImage])
    expect(analysisRes.input).toBeNull()
    expect(analysisRes.error).toContain('已完成分析 21 项')
  })

  it('metadata 超出 16KB 预算时逐级收紧文本并保持 ocr_text 完整，不静默丢弃条目', () => {
    const big = '识'.repeat(900)
    const many = Array.from({ length: 50 }, (_, i) => item({
      id: `m-${i}`, name: `s-${i}.jpg`, remoteId: 5000 + i, text: big, correctedText: `校对${i} ` + big, proofreadAt: 1,
    }))
    const res = buildMobileHandoffRequest(many)
    const input = res.input!
    expect(input.image_ids).toHaveLength(50)
    const metaBytes = utf8ByteLength(JSON.stringify(input.metadata))
    expect(metaBytes).toBeLessThanOrEqual(HANDOFF_LIMITS.metadataBytes)
    const meta = input.metadata as any
    expect(meta.items).toHaveLength(50)
    // 预算收紧到最低档时省略 metadata 内文本（完整文本仍在 ocr_text），但 50 个条目全部保留
    expect(meta.items[0].text === undefined || meta.items[0].text.length < 900).toBe(true)
    // 完整校对文本仍在 ocr_text（100000 字上限内：50*约900字=约4.5万字）
    expect(input.ocr_text).toContain(`校对0 `)
    expect(input.ocr_text!.length).toBeGreaterThan(50 * 900)
  })
})

describe('handoffSnapshotToPendingEvidence：桌面端领取快照 → 既有移动证据桥接', () => {
  const snapshot: any = {
    id: 'h-1',
    title: '现场交接 · 2026-12-24 16:08',
    input_type: 'chat',
    device_model: null,
    scene: '移动现场入口',
    summary: '移动现场交接：已完成 3 项',
    ocr_text: '完整 OCR 兜底文本',
    image_ids: [11, 12, 11, 0, 'x'],
    log_ids: [41, 41],
    analysis_ids: [7],
    metadata: {
      version: 1,
      source: 'mobile-field',
      items: [
        { kind: 'image', name: 'a.jpg', size: 1234, imageId: 11, logId: null, analysisId: null, text: 'E42: fan failure（已校对）', proofread: true, recognizePath: '/tmp/11.png', recognizedAt: '2026-12-24T08:00:00.000Z' },
        { kind: 'log', name: 'device.log', size: 5678, imageId: null, logId: 41, analysisId: 7, proofread: false, recognizePath: null, recognizedAt: null },
      ],
    },
    status: 'claimed',
    created_at: '2026-12-24T08:00:00Z',
    expires_at: '2026-12-24T08:15:00Z',
    claimed_at: '2026-12-24T08:05:00Z',
  }

  it('只复用已上传 id，校对文本优先，缺失元数据的图片用 ocr_text 兜底', () => {
    const ev = handoffSnapshotToPendingEvidence(snapshot)!
    expect(ev.version).toBe(1)
    expect(ev.source).toBe('mobile-field')
    expect(ev.imageIds).toEqual([11, 12])
    expect(ev.logIds).toEqual([41])
    expect(ev.title).toBe('现场交接 · 2026-12-24 16:08')
    expect(ev.handoffId).toBe('h-1')
    expect(ev.createdAt).toBe('2026-12-24T08:00:00Z')
    expect(ev.items).toHaveLength(3)
    const img11 = ev.items.find((i) => i.imageId === 11)!
    expect(img11).toMatchObject({ kind: 'image', name: 'a.jpg', text: 'E42: fan failure（已校对）', proofread: true, recognizePath: '/tmp/11.png' })
    // #12 无 metadata 条目：名称回落“现场截图 #12”，文本用完整 ocr_text 兜底，不丢失 OCR 证据
    const img12 = ev.items.find((i) => i.imageId === 12)!
    expect(img12).toMatchObject({ kind: 'image', name: '现场截图 #12', text: '完整 OCR 兜底文本', proofread: false })
    const log = ev.items.find((i) => i.logId === 41)!
    expect(log).toMatchObject({ kind: 'log', name: 'device.log', analysisId: 7, text: '' })
  })

  it('没有任何可引用材料时返回 null（不伪造草稿）', () => {
    expect(handoffSnapshotToPendingEvidence({ ...snapshot, image_ids: [], log_ids: [], metadata: null })).toBeNull()
    expect(handoffSnapshotToPendingEvidence({ ...snapshot, image_ids: [], log_ids: [], metadata: { items: 'bad' } })).toBeNull()
  })

  it('metadata 被省略时仍可用 ocr_text + id 构建草稿', () => {
    const ev = handoffSnapshotToPendingEvidence({ ...snapshot, metadata: null })!
    expect(ev.imageIds).toEqual([11, 12])
    expect(ev.logIds).toEqual([41])
    expect(ev.items[0].name).toBe('现场截图 #11')
    expect(ev.items[0].text).toBe('完整 OCR 兜底文本')
    expect(ev.items[2]).toMatchObject({ kind: 'log', name: '现场日志 #41' })
  })
})

describe('领取码/链接解析与格式化（纯函数）', () => {
  it('parseHandoffClaimInput：纯码、完整链接、深链相对地址都能解析；非法输入给出原因', () => {
    expect(parseHandoffClaimInput('  123456  ')).toEqual({ code: '123456' })
    expect(parseHandoffClaimInput('http://localhost:5173/chat?handoff=h-1&code=654321'))
      .toEqual({ handoffId: 'h-1', code: '654321' })
    expect(parseHandoffClaimInput('/chat?code=777777')).toEqual({ code: '777777' })
    expect(parseHandoffClaimInput('')).toMatchObject({ error: expect.stringContaining('请输入') })
    expect(parseHandoffClaimInput('12 34')).toMatchObject({ error: expect.stringContaining('空格') })
    expect(parseHandoffClaimInput('http://localhost/chat?handoff=h-1')).toMatchObject({ error: expect.stringContaining('缺少领取码') })
    expect(parseHandoffClaimInput('x'.repeat(33))).toMatchObject({ error: expect.stringContaining('格式不正确') })
    expect(parseHandoffClaimInput('http://localhost/chat?handoff=h-1&code=' + '9'.repeat(33))).toMatchObject({ error: expect.stringContaining('格式不正确') })
  })

  it('buildHandoffClaimLink 保留 origin 路径并编码参数', () => {
    expect(buildHandoffClaimLink('h-1', '123456', 'http://localhost:5173/')).toBe('http://localhost:5173/chat?handoff=h-1&code=123456')
    const link = buildHandoffClaimLink('h 1/2', '123456', 'https://diag.example.com/app')
    expect(link.startsWith('https://diag.example.com/app/chat?')).toBe(true)
    expect(parseHandoffClaimInput(link)).toEqual({ handoffId: 'h 1/2', code: '123456' })
  })

  it('formatHandoffRemaining：mm:ss / hh:mm:ss / 过期归零', () => {
    expect(formatHandoffRemaining(900)).toBe('15:00')
    expect(formatHandoffRemaining(59)).toBe('00:59')
    expect(formatHandoffRemaining(3661)).toBe('01:01:01')
    expect(formatHandoffRemaining(0)).toBe('00:00')
    expect(formatHandoffRemaining(-5)).toBe('00:00')
  })

  it('isMobileHandoffExpired 以 expires_at 为准', () => {
    const view: Pick<MobileHandoffView, 'expires_at'> = { expires_at: '2026-12-24T08:15:00Z' }
    expect(isMobileHandoffExpired(view, Date.parse('2026-12-24T08:14:59Z'))).toBe(false)
    expect(isMobileHandoffExpired(view, Date.parse('2026-12-24T08:15:00Z'))).toBe(true)
    expect(isMobileHandoffExpired({ expires_at: 'not-a-date' }, Date.now())).toBe(true)
  })
})
