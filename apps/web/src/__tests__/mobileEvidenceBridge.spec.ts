import { describe, it, expect } from 'vitest'
import { buildMobileEvidenceDraft, parseMobilePendingEvidence } from '@/utils/mobileEvidence'

describe('移动现场证据桥接', () => {
  it('保留已上传的截图/日志 ID 和 OCR 文本，不产生重复 ID', () => {
    const evidence = parseMobilePendingEvidence(JSON.stringify({
      version: 1,
      source: 'mobile-field',
      items: [
        { id: 'a', kind: 'image', name: '面板.jpg', imageId: 31, text: 'ERR 故障代码 12', size: 1024 },
        { id: 'b', kind: 'image', name: '重复.jpg', imageId: 31, text: '' },
        { id: 'c', kind: 'log', name: 'run.log', logId: 9, analysisId: 8, text: 'timeout' },
        { id: 'd', kind: 'image', name: '未完成.jpg', imageId: null, text: '不应出现' },
        { id: 'e', kind: 'log', name: '未完成.log', logId: null },
      ],
    }))
    expect(evidence).not.toBeNull()
    expect(evidence!.imageIds).toEqual([31])
    expect(evidence!.logIds).toEqual([9])
    expect(evidence!.items).toHaveLength(3)
  })

  it('拒绝其它来源或损坏的数据', () => {
    expect(parseMobilePendingEvidence('not-json')).toBeNull()
    expect(parseMobilePendingEvidence(JSON.stringify({ version: 1, source: 'desktop', items: [] }))).toBeNull()
    expect(parseMobilePendingEvidence(JSON.stringify({ version: 2, source: 'mobile-field', items: [] }))).toBeNull()
  })

  it('生成包含现场截图 OCR 与日志名称的提问草稿，并截断过长文本', () => {
    const evidence = parseMobilePendingEvidence(JSON.stringify({
      version: 1, source: 'mobile-field', items: [
        { id: 'a', kind: 'image', name: '报警截图.png', imageId: 7, text: 'A'.repeat(1100) },
        { id: 'b', kind: 'log', name: '现场日志.tar', logId: 12, analysisId: 3, text: '' },
      ],
    }))!
    const draft = buildMobileEvidenceDraft(evidence)
    expect(draft).toContain('移动现场入口')
    expect(draft).toContain('现场截图 #7')
    expect(draft).toContain('报警截图.png')
    expect(draft).toContain('识别文本：')
    expect(draft).toContain('已截断')
    expect(draft).toContain('现场日志 #12')
    expect(draft).toContain('现场日志.tar')
    expect(draft).not.toContain('A'.repeat(950))
  })
})
