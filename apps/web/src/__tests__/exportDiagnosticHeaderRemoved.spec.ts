import { describe, expect, it } from 'vitest'
import {
  buildExportPrintableHtml,
  buildTargetMarkdown,
  defaultExportOptions,
  previewExport,
} from '@/utils/targetExport'

const messages = [
  { id: 'u1', _dbId: 1, role: 'user', content: '为什么报超速', createdAt: 1700000000000 },
  {
    id: 'a1', _dbId: 2, role: 'assistant', content: '## 诊断报告\n根因：供电电压异常。',
    createdAt: 1700000001000, model: 'diag-model', activeVersion: 0,
    sources: [{ title: '维修手册' }],
    metadata: { trace_id: 'trace-internal-xyz', diagnosticHeader: '不应导出' },
  },
]

describe('第四批导出回归：客户端诊断抬头已彻底移除', () => {
  it('默认导出选项不含 diagnosticHeader 字段', () => {
    for (const scope of ['session', 'last', 'selected'] as const) {
      for (const format of ['markdown', 'pdf'] as const) {
        const opts = defaultExportOptions(scope, format)
        expect(opts).not.toHaveProperty('diagnosticHeader')
        expect(Object.keys(opts).sort()).toEqual([
          'attachmentMode', 'deliveryMode', 'format', 'hideInternal', 'scope', 'selectedIds',
        ])
        expect(JSON.stringify(opts)).not.toContain('diagnosticHeader')
        expect(JSON.stringify(opts)).not.toContain('诊断抬头')
      }
    }
  })

  it('预览结果、Markdown 与打印 HTML 都不拼装诊断抬头', () => {
    const opts = defaultExportOptions('session', 'markdown')
    const now = new Date('2026-12-25T00:00:00Z')
    const preview = previewExport(messages, opts, { sessionId: 42, title: '超速诊断', now, model: 'diag-model' })
    expect(preview).not.toHaveProperty('diagnosticHeader')
    expect(Object.keys(preview).sort()).toEqual([
      'characters', 'estimatedPages', 'excerptEnd', 'excerptStart', 'filename',
      'included', 'includedCount', 'lines', 'notIncluded', 'title',
    ])
    expect(JSON.stringify(preview)).not.toContain('diagnosticHeader')
    expect(JSON.stringify(preview)).not.toContain('诊断抬头')

    const md = buildTargetMarkdown(messages, opts, { sessionId: 42, title: '超速诊断', now, model: 'diag-model' })
    expect(md).toContain('为什么报超速')
    expect(md).toContain('根因：供电电压异常。')
    expect(md).toContain('维修手册')
    for (const forbidden of ['diagnosticHeader', '诊断抬头', 'trace-internal-xyz', '不应导出', '设备型号：', '故障标题：', '故障码：']) {
      expect(md).not.toContain(forbidden)
    }

    const html = buildExportPrintableHtml(md, '超速诊断')
    for (const forbidden of ['diagnosticHeader', '诊断抬头', 'trace-internal-xyz', '不应导出']) {
      expect(html).not.toContain(forbidden)
    }
  })

  it('其他导出证据仍保留：引用来源、附件摘要、交付模式与隐藏内部信息', () => {
    const fullOpts = {
      ...defaultExportOptions('session', 'markdown'),
      attachmentMode: 'full' as const,
      deliveryMode: 'package' as const,
    }
    const withFiles = [
      { id: 'u1', role: 'user', content: '为什么报超速', files: [{ name: 'fault.log', type: 'log', size: 2048 }] },
      messages[1],
    ]
    const md = buildTargetMarkdown(withFiles, fullOpts, { title: '超速诊断', now: new Date('2026-12-25T00:00:00Z'), model: 'diag-model' })
    expect(md).toContain('附件清单')
    expect(md).toContain('fault.log')
    expect(md).toContain('维修手册')
    expect(md).toContain('引用来源')
    expect(md).toContain('交付包证据')
    expect(md).not.toContain('trace-internal-xyz')
    expect(md).not.toContain('诊断抬头')
  })
})
