import { describe, expect, it } from 'vitest'
import {
  boundModelFor,
  decideModelChange,
  displayMessageModel,
  isDemoModel,
  modelForSelectedChat,
} from '@/composables/useSessionModel'
import {
  buildVersionDiffMarkdown,
  compareMessageVersions,
  defaultVersionPair,
  toComparableVersion,
} from '@/utils/versionCompare'
import {
  buildDeliveryAppendix,
  buildExportPrintableHtml,
  buildTargetMarkdown,
  collectDeliveryEvidence,
  defaultExportOptions,
  deriveSessionMeta,
  exportableMessages,
  previewExport,
  sanitizeAnswerForExport,
  selectExportMessages,
  type ExportOptions,
} from '@/utils/targetExport'

describe('TU-O4 版本对比纯逻辑', () => {
  const msg = {
    id: 'm1', _dbId: 42, activeVersion: 2, createdAt: Date.parse('2026-03-01T08:00:00Z'), content: '第三版回答',
    versions: [
      { content: '检查保险丝是否熔断。', model: 'model-a', createdAt: '2026-03-01 08:00', sources: [{ title: '维修手册A' }] },
      { content: '检查保险丝是否熔断。', model: 'model-b', createdAt: '2026-03-01 08:05', sources: [{ title: '维修手册B' }] },
      { content: '检查保险丝是否熔断，并测量供电电压。', createdAt: '2026-03-01 08:10', sources: ['现场截图'] },
    ],
  }
  const userMsg = {
    content: '无法上电怎么办？',
    versions: [{ content: '无法上电怎么办？' }, { content: '设备 DT-100 无法上电怎么办？' }, { content: '设备 DT-100 无法上电，已检查保险丝怎么办？' }],
  }

  it('默认对比最近两版，缺 model/时间时明确未知且正确归属问题', () => {
    expect(defaultVersionPair(3)).toEqual([1, 2])
    expect(defaultVersionPair(1)).toEqual([0, 0])
    const cmp = compareMessageVersions(msg, 1, 2, userMsg)
    expect(cmp.left.label).toBe('v2')
    expect(cmp.right.label).toBe('v3')
    expect(cmp.left.model).toBe('model-b')
    expect(cmp.right.model).toBe('未知模型')
    expect(cmp.right.time).toBe('2026-03-01 08:10')
    expect(cmp.question).toEqual({
      left: '设备 DT-100 无法上电怎么办？',
      right: '设备 DT-100 无法上电，已检查保险丝怎么办？',
      changed: true,
    })
    expect(cmp.summary).toContain('v2 → v3')
    expect(cmp.added).toBeGreaterThan(0)
    expect(cmp.answer.right.some(p => p.changed && p.text.includes('测量供电电压'))).toBe(true)
    expect(cmp.right.sources).toEqual(['现场截图'])
  })

  it('左右两侧严格按所选下标展示：反向选择不调换、同索引如实标为同一版本', () => {
    const reversed = compareMessageVersions(msg, 2, 1)
    expect(reversed.left.label).toBe('v3')
    expect(reversed.right.label).toBe('v2')
    expect(reversed.leftIndex).toBe(2)
    expect(reversed.rightIndex).toBe(1)
    expect(reversed.left.content).toContain('测量供电电压')
    expect(reversed.right.content).toBe('检查保险丝是否熔断。')
    expect(reversed.sameVersion).toBe(false)
    expect(reversed.summary).toContain('v3 → v2')
    // 方向固定为左侧 → 右侧：v3 比 v2 多出的内容在右侧视角下是“删除”
    expect(reversed.added).toBe(0)
    expect(reversed.removed).toBeGreaterThan(0)
    const same = compareMessageVersions(msg, 2, 2)
    expect(same.left.label).toBe('v3')
    expect(same.right.label).toBe('v3')
    expect(same.sameVersion).toBe(true)
    expect(same.left.content).toBe(same.right.content)
    expect(same.added).toBe(0)
    expect(same.removed).toBe(0)
    expect(same.summary).toContain('同一版本')
    const sameZero = compareMessageVersions(msg, 0, 0)
    expect(sameZero.left.label).toBe('v1')
    expect(sameZero.right.label).toBe('v1')
    expect(sameZero.sameVersion).toBe(true)
    // 非相邻版本任意选择：v1 与 v3 也各自对应真实下标
    const extremes = compareMessageVersions(msg, 0, 2)
    expect(extremes.left.label).toBe('v1')
    expect(extremes.right.label).toBe('v3')
    expect(extremes.left.index).toBe(0)
    expect(extremes.right.index).toBe(2)
    expect(extremes.left.sources).toEqual(['维修手册A'])
    expect(extremes.right.sources).toEqual(['现场截图'])
  })

  it('版本自身缺失 model/时间时诚实显示未知，不借消息 createdAt 或相邻版本冒充', () => {
    const legacy = { content: '旧答案', versions: [{ content: '第一版' }, { content: '第二版' }], createdAt: '2026-02-01T10:00:00Z' }
    const cmp = compareMessageVersions(legacy, 0, 1, { content: '原始问题' })
    expect(cmp.left.model).toBe('未知模型')
    expect(cmp.right.model).toBe('未知模型')
    expect(cmp.left.time).toBe('未知时间')
    expect(cmp.right.time).toBe('未知时间')
    expect(cmp.left.timeUnknown).toBe(true)
    expect(cmp.right.timeUnknown).toBe(true)
    expect(cmp.left.time).not.toContain('Invalid')
    expect(cmp.question).toEqual({ left: '原始问题', right: '原始问题', changed: false })
    expect(cmp.left.content).toBe('第一版')
    expect(cmp.right.content).toBe('第二版')
    // 只有一侧带版本时间时，另一侧保持未知，不借用相邻版本
    const partial = compareMessageVersions({ versions: [{ content: '甲', created_at: '2026-01-01 09:00', model: 'm1' }, { content: '乙' }] }, 0, 1)
    expect(partial.left.time).toBe('2026-01-01 09:00')
    expect(partial.left.timeUnknown).toBe(false)
    expect(partial.right.time).toBe('未知时间')
    expect(partial.right.timeUnknown).toBe(true)
    expect(partial.right.model).toBe('未知模型')
    // 数值时间戳按真实毫秒格式化，非法值回退未知
    const numeric = toComparableVersion({ versions: [{ content: '甲', createdAt: Date.parse('2026-03-01T08:00:00Z') }] }, 0)
    expect(numeric.timeUnknown).toBe(false)
    expect(numeric.time).not.toBe('未知时间')
    expect(numeric.time).not.toContain('Invalid')
    expect(toComparableVersion({ versions: [{ content: '甲', createdAt: Number.NaN }] }, 0).time).toBe('未知时间')
    const onlyOne = toComparableVersion({ versions: [], createdAt: undefined }, 0)
    expect(onlyOne.time).toBe('未知时间')
    expect(onlyOne.timeUnknown).toBe(true)
    expect(onlyOne.content).toBe('')
    expect(() => compareMessageVersions({ versions: [{ content: 'x' }] }, 0, 0)).toThrow('该回答只有一个版本，无需对比')
  })

  it('用户问题为 ChatMessageList 传入的纯字符串时仍归属为两侧问题，缺版本内容仅显式当前版本回退', () => {
    const cmp = compareMessageVersions(msg, 1, 2, '无法上电怎么办？')
    expect(cmp.question).toEqual({ left: '无法上电怎么办？', right: '无法上电怎么办？', changed: false })
    // 版本对象存在但内容缺失：只有显式 activeVersion 指向该下标时才允许回退写透字段
    const sparse = { content: '消息级正文', activeVersion: 1, sources: ['消息级来源'], versions: [{ content: '甲' }, { model: 'm2' }] }
    const active = toComparableVersion(sparse, 1)
    expect(active.content).toBe('消息级正文')
    expect(active.sources).toEqual(['消息级来源'])
    const unknownActive = toComparableVersion({ content: '消息级正文', sources: ['消息级来源'], versions: [{ content: '甲' }, { model: 'm2' }] }, 1)
    expect(unknownActive.content).toBe('')
    expect(unknownActive.sources).toEqual([])
    // activeVersion 越界/缺失不猜测当前版本
    expect(toComparableVersion({ ...sparse, activeVersion: 5 }, 1).content).toBe('')
    expect(toComparableVersion({ ...sparse, activeVersion: undefined }, 1).content).toBe('')
  })

  it('差异摘要 Markdown 保留模型/时间/问题/来源与增删标记，不读取 thinking', () => {
    const withThinking = { ...msg, thinking: { text: '绝不应导出的内部推理' } }
    const cmp = compareMessageVersions(withThinking, 1, 2, userMsg)
    const md = buildVersionDiffMarkdown(withThinking, cmp)
    expect(md).toContain('# 回答版本对比')
    expect(md).toContain('消息 ID**：42')
    expect(md).toContain('模型 model-b')
    expect(md).toContain('模型 未知模型')
    expect(md).toContain('## 问题差异')
    expect(md).toContain('已检查保险丝怎么办')
    expect(md).toContain('## 回答差异（- 删除 / + 新增）')
    expect(md).toMatch(/^\+ .*测量供电电压/m)
    expect(md).toContain('维修手册B')
    expect(md).not.toContain('绝不应导出的内部推理')
    expect(md).toContain('对比范围**：左侧 v2 → 右侧 v3')
    expect(md).toContain('**左侧 v2**：模型 model-b')
    expect(md).toContain('**右侧 v3**：模型 未知模型')
    expect(md).toContain('右侧新增约')
    // 反向选择导出时范围保持所选方向；缺时间如实标注
    const reversed = compareMessageVersions(msg, 2, 1, userMsg)
    const reversedMd = buildVersionDiffMarkdown(msg, reversed)
    expect(reversedMd).toContain('对比范围**：左侧 v3 → 右侧 v2')
    expect(reversedMd).toContain('**左侧 v3**：模型 未知模型 · 2026-03-01 08:10')
    const legacy = compareMessageVersions({ versions: [{ content: '甲' }, { content: '乙' }] }, 0, 1)
    expect(buildVersionDiffMarkdown({ id: 'x' }, legacy)).toContain('版本记录未包含时间')
  })
})

describe('TU-M3 导出交付纯逻辑', () => {
  const messages = [
    { id: 'pending', role: 'assistant', content: '', createdAt: 1 },
    { id: 'u1', _dbId: 11, role: 'user', content: '设备型号：DT-100，故障码 P0A1F，无法上电', createdAt: 10, files: [{ name: 'power.log', type: 'text/plain', size: 2048 }] },
    { id: 'a1', _dbId: 12, role: 'assistant', content: '先检查 24V 保险丝。\n工具调用: read_file(/app/data/x.log)\n详见 /app/backend/logs/run.log 与 C:\\secret\\dump.txt。\n[工具日志] 私有\n保留关键结论。', model: 'deepseek-chat', createdAt: 20, sources: [{ title: '维修手册' }], thinking: { text: '内部推理不可导出' } },
    { id: 'u2', _dbId: 13, role: 'user', content: '还是无法上电', createdAt: 30 },
    { id: 'a2', _dbId: 14, role: 'assistant', content: '请测量电压并检查线路。', createdAt: 40, versions: [{ content: '旧版', model: 'model-old' }, { content: '请测量电压并检查线路。', model: 'mock-demo' }], activeVersion: 1, sources: ['现场照片'] },
  ]
  const meta = { sessionId: 7, title: 'DT-100 无法上电', deviceModel: 'DT-100', faultTitle: '无法上电', faultCode: 'P0A1F', now: new Date('2026-03-02T03:04:05Z') }

  it('默认选项保守：会话范围、Markdown、仅摘要、隐藏内部信息、不附加设备故障', () => {
    const opts = defaultExportOptions()
    expect(opts).toEqual({
      scope: 'session', format: 'markdown', attachmentMode: 'summary', deliveryMode: 'reference',
      hideInternal: true, includeDeviceFault: false, selectedIds: [],
    })
    const last = defaultExportOptions('last', 'pdf')
    expect(last.scope).toBe('last')
    expect(last.format).toBe('pdf')
    expect(last.deliveryMode).toBe('reference')
  })

  it('按整段/最近回答/勾选消息筛选，始终时间升序且排除空回答', () => {
    expect(exportableMessages(messages).map(m => m.id)).toEqual(['u1', 'a1', 'u2', 'a2'])
    const opts = defaultExportOptions()
    expect(selectExportMessages(messages, opts).map(m => m.id)).toEqual(['u1', 'a1', 'u2', 'a2'])
    expect(selectExportMessages(messages, { ...opts, scope: 'last' }).map(m => m.id)).toEqual(['u2', 'a2'])
    expect(selectExportMessages(messages, { ...opts, scope: 'selected', selectedIds: ['14', '11', 'missing'] }).map(m => m.id)).toEqual(['u1', 'a2'])
    expect(selectExportMessages([{ role: 'user', content: '没有回答', createdAt: 1 }], { ...opts, scope: 'last' })).toEqual([])
  })

  it('隐藏内部路径和工具日志：剔除整行并遮蔽行内路径，关闭选项时保留原文', () => {
    const raw = messages[2].content
    const sanitized = sanitizeAnswerForExport(raw, true)
    expect(sanitized).toContain('先检查 24V 保险丝。')
    expect(sanitized).toContain('保留关键结论。')
    expect(sanitized).not.toContain('工具调用')
    expect(sanitized).not.toContain('/app/')
    expect(sanitized).not.toContain('C:\\secret')
    expect(sanitized).not.toContain('[工具日志]')
    expect(sanitized).toContain('[内部路径已隐藏]')
    expect(sanitizeAnswerForExport(raw, false)).toBe(raw)
    expect(sanitizeAnswerForExport('  thinking: secret\n正常', true)).toBe('正常')
  })

  it('整段会话导出保留时间、实际模型、版本、引用与 mock 声明，默认不泄漏 thinking/内部路径', () => {
    const md = buildTargetMarkdown(messages, defaultExportOptions(), meta)
    expect(md).toContain('# DT-100 无法上电')
    expect(md).toContain('- 导出时间：')
    expect(md).toContain('- 会话 ID：7')
    expect(md).toContain('## 问题')
    expect(md).toContain('## 回答 1')
    expect(md).toContain('- 模型：deepseek-chat')
    expect(md).toContain('- 时间：')
    expect(md).toContain('- 版本：v1/1')
    expect(md).toContain('维修手册')
    expect(md).toContain('- 模型：mock-demo（演示模型）')
    expect(md).toContain('演示模式')
    expect(md).toContain('- 版本：v2/2')
    expect(md).not.toContain('旧版')
    expect(md).not.toContain('内部推理不可导出')
    expect(md).not.toContain('工具调用')
    expect(md).not.toContain('/app/')
    expect(md).not.toContain('- 设备型号：DT-100')
    expect(md).toContain('附件引用摘要：1 个文件（power.log）')
  })

  it('可选项：包含设备/故障、完整附件清单、最近回答与勾选消息范围', () => {
    const opts: ExportOptions = { ...defaultExportOptions('last'), includeDeviceFault: true, attachmentMode: 'full' }
    const md = buildTargetMarkdown(messages, opts, meta)
    expect(md).toContain('- 设备型号：DT-100')
    expect(md).toContain('- 故障标题：无法上电')
    expect(md).toContain('- 故障码：P0A1F')
    expect(md).not.toContain('附件引用摘要') // 最近回答不包含早先提问的附件
    expect(md).toContain('范围：最近一条回答')
    expect(md).not.toContain('先检查 24V 保险丝')
    expect(md).toContain('请测量电压并检查线路。')

    const full = buildTargetMarkdown(messages, { ...defaultExportOptions('session'), attachmentMode: 'full', includeDeviceFault: true }, meta)
    expect(full).toContain('### 附件清单')
    expect(full).toContain('- power.log（text/plain，2 KB）')
    const selected = buildTargetMarkdown(messages, { ...defaultExportOptions('selected'), selectedIds: ['12'] }, meta)
    expect(selected).toContain('范围：勾选消息')
    expect(selected).toContain('包含回答数：1')
    expect(selected).not.toContain('请测量电压并检查线路。')
    expect(selected).toContain('- 模型：deepseek-chat')
  })

  it('从用户问题启发式提取设备/故障；无数据时显示保守未知', () => {
    const derived = deriveSessionMeta(messages)
    expect(derived.deviceModel).toBe('DT-100')
    expect(derived.faultTitle).toContain('无法上电')
    const empty = deriveSessionMeta([{ role: 'user', content: '你好', createdAt: 1 }], { title: null })
    expect(empty.deviceModel).toBe('未注明')
    expect(empty.faultTitle).toBe('未注明')
    expect(empty.model).toBe('未知模型')
  })

  it('导出预览给出文件名、范围后缀、格式、包含回答数、篇幅与估算页数', () => {
    const preview = previewExport(messages, defaultExportOptions(), { ...meta, sessionId: 7 })
    expect(preview.filename).toMatch(/^DT-100[_ ]无法上电-\d{8}\.md$/)
    expect(preview.includedCount).toBe(2)
    expect(preview.characters).toBeGreaterThan(100)
    expect(preview.lines).toBeGreaterThan(10)
    expect(preview.estimatedPages).toBe(Math.max(1, Math.ceil(preview.characters / 700)))
    const lastPdf = previewExport(messages, defaultExportOptions('last', 'pdf'), meta)
    expect(lastPdf.filename).toMatch(/-最近回答-\d{8}\.pdf$/)
    expect(lastPdf.includedCount).toBe(1)
    const selected = previewExport(messages, { ...defaultExportOptions('selected'), selectedIds: ['11', '12', '13', '14'] }, meta)
    expect(selected.filename).toContain('-已选2条-')
    expect(selected.includedCount).toBe(2)
    const none = previewExport(messages, { ...defaultExportOptions('selected'), selectedIds: [] }, meta)
    expect(none.includedCount).toBe(0)
    expect(buildTargetMarkdown(messages, { ...defaultExportOptions('selected'), selectedIds: [] }, meta)).toBe('')
  })

  it('打印用 HTML 转义所有动态内容', () => {
    const html = buildExportPrintableHtml('# <script>alert(1)</script>\n## a & "b"\n> <img src=x onerror=1>', '<b>标题</b>')
    expect(html).toContain('&lt;script&gt;alert(1)&lt;/script&gt;')
    expect(html).toContain('&lt;img src=x onerror=1&gt;')
    expect(html).not.toContain('<script>alert(1)</script>')
    expect(html).toContain('&lt;b&gt;标题&lt;/b&gt;')
    expect(html).toContain('&amp; &quot;b&quot;')
  })

  it('预览给出真实开头/结尾片段和包含清单；默认仅引用摘要不附交付包', () => {
    const preview = previewExport(messages, defaultExportOptions(), { ...meta, sessionId: 7 })
    const md = buildTargetMarkdown(messages, defaultExportOptions(), meta)
    expect(preview.excerptStart.startsWith('# DT-100 无法上电')).toBe(true)
    expect(preview.excerptStart).toBe(md.slice(0, 260) + '…')
    expect(preview.excerptEnd.endsWith(md.slice(-260))).toBe(true)
    expect(preview.excerptEnd).toContain('导出自 AI Diagnostic Platform')
    expect(preview.included.some(item => item.includes('回答正文'))).toBe(true)
    expect(preview.included.some(item => item.includes('交付包'))).toBe(false)
    expect(preview.notIncluded.some(item => item.includes('交付包证据附录'))).toBe(true)
    expect(preview.notIncluded.some(item => item.includes('思维过程'))).toBe(true)
    expect(preview.notIncluded.some(item => item.includes('工具调用日志与内部路径'))).toBe(true)
    expect(md).not.toContain('## 交付包证据清单')
  })

  it('交付包附当前版本引用证据、已校对截图/引用编号和日志摘录/清单，缺失项如实标注', () => {
    const rich = [
      {
        id: 'u1', _dbId: 21, role: 'user', createdAt: 1,
        content: '电源异常\n[截图校对文本：图1：保险丝已熔断；图2：输入电压为 12V]',
        files: [{ name: 'power.log', type: 'text/plain', size: 2048 }],
        screenshots: [
          { id: 'img-1', name: '电源板.png', proofreadSaved: true, correctedText: '电压读数 12V', region: '电源板', caption: '现场照片' },
          { id: 'img-2', name: '未校对.png', correctedText: '未保存的 OCR 文本' },
        ],
        imageIds: [88],
      },
      {
        id: 'a1', _dbId: 22, role: 'assistant', createdAt: 2,
        content: '检测电压并检查保险丝。\n工具调用: secret_tool()\n详见 /app/secret/manual.pdf',
        model: 'deepseek-chat',
        sources: [
          { doc_id: 'KB-9', title: '维修手册', section: '电源章节', excerpt: '若电压异常检查保险丝。', path: '/app/secret/manual.pdf' },
          { doc_id: 'LOG-1', title: '现场日志', kind: 'log', excerpt: 'LOG 原始摘录：ERR 0x12' },
        ],
        logExcerpts: [{ name: 'power.log', excerpt: 'ERR 0x12 at line 8\ncheck fuse' }],
        thinking: { text: '不应导出的内部推理' },
      },
    ]
    const opts: ExportOptions = { ...defaultExportOptions('selected'), selectedIds: ['21', '22'], deliveryMode: 'package' }
    const md = buildTargetMarkdown(rich, opts, meta)
    expect(md).toContain('## 交付包证据清单')
    expect(md).toContain('#### 回答 1（v1/1，deepseek-chat）')
    expect(md).toContain('- 引用 1：维修手册（ID：KB-9；位置：电源章节）')
    expect(md).toContain('说明：若电压异常检查保险丝。')
    expect(md).toContain('- 引用 2：现场日志（ID：LOG-1；类型：log）')
    expect(md).toContain('- 图1：已校对文本（随提问发送）')
    expect(md).toContain('校对文本：保险丝已熔断')
    expect(md).toContain('- 电源板.png：区域：电源板；说明：现场照片')
    expect(md).toContain('校对文本：电压读数 12V')
    expect(md).toContain('- 未校对.png：仅引用截图编号/名称，未提供已校对文本')
    expect(md).toContain('- 截图 ID 88：仅引用编号，未提供已校对文本')
    expect(md).toContain('#### 日志附件清单（仅名称，不含原始文件）')
    expect(md).toContain('- power.log')
    expect(md).toContain('> ERR 0x12 at line 8')
    expect(md).toContain('> check fuse')
    expect(md).toContain('> 原始日志文件与附件原始内容不在导出范围内。')
    expect(md).not.toContain('未保存的 OCR 文本')
    expect(md).not.toContain('不应导出的内部推理')
    expect(md).not.toContain('工具调用')
    expect(md).not.toContain('/app/secret')
    const preview = previewExport(rich, opts, meta)
    expect(preview.included.some(item => item.includes('交付包证据附录'))).toBe(true)
    expect(preview.included.some(item => item.includes('已校对截图'))).toBe(true)
    expect(preview.included.some(item => item.includes('关键日志摘录'))).toBe(true)
    expect(preview.notIncluded.some(item => item.includes('原始日志文件'))).toBe(true)
    expect(preview.excerptEnd).toContain('导出自 AI Diagnostic Platform')
  })

  it('交付包没有截图/日志时明确标未包含，不编造证据', () => {
    const opts: ExportOptions = { ...defaultExportOptions('selected'), selectedIds: ['12'], deliveryMode: 'package' }
    const md = buildTargetMarkdown(messages, opts, meta)
    expect(md).toContain('## 交付包证据清单')
    expect(md).toContain('- 未包含：本次范围内未提供已校对截图或截图引用编号/说明。')
    expect(md).toContain('- 未包含：本次范围内未提供关键日志摘录或日志附件清单。')
    const evidence = collectDeliveryEvidence([messages[2]], 'deepseek-chat')
    expect(evidence.screenshots).toEqual([])
    expect(evidence.logExcerpts).toEqual([])
    expect(evidence.logFiles).toEqual([])
    expect(buildDeliveryAppendix([messages[2]], 'deepseek-chat').join('\n')).toContain('未包含')
  })
})

describe('TU-M1 会话级模型纯逻辑', () => {
  it('当前会话绑定模型优先，缺失时回退当前选择；新会话沿用选择', () => {
    expect(boundModelFor({ id: 1, model: 'model-old' }, 'model-global')).toBe('model-old')
    expect(boundModelFor({ id: 1, model: '' }, 'model-global')).toBe('model-global')
    expect(boundModelFor(null, 'model-global')).toBe('model-global')
    expect(modelForSelectedChat({ id: 1, model: 'model-old' }, 'model-global')).toBe('model-old')
    expect(modelForSelectedChat({ id: 2 }, 'model-global')).toBe('model-global')
    expect(modelForSelectedChat(null, 'model-global')).toBe('model-global')
  })

  it('已有消息的会话切换模型只影响当前会话，并返回非破坏提示', () => {
    const changed = decideModelChange(true, 'model-a', 'model-b')
    expect(changed).toEqual({ sessionOnly: true, shouldPersist: true, notice: '仅影响当前会话，历史回答保留原模型' })
    expect(decideModelChange(false, 'model-a', 'model-b')).toEqual({ sessionOnly: false, shouldPersist: false, notice: null })
    expect(decideModelChange(true, 'model-a', 'model-a')).toEqual({ sessionOnly: true, shouldPersist: false, notice: null })
  })

  it('消息模型展示优先级：版本 model → 消息 model → 会话 model → 未知；识别演示模型', () => {
    const versions = [{ content: 'a', model: 'version-model' }, { content: 'b' }]
    expect(displayMessageModel({ content: 'b', versions, activeVersion: 1, model: 'message-model' }, 'session-model')).toBe('message-model')
    expect(displayMessageModel({ content: 'a', versions, activeVersion: 0, model: 'message-model' }, 'session-model')).toBe('version-model')
    expect(displayMessageModel({ content: 'b', versions, activeVersion: 1 }, 'session-model')).toBe('session-model')
    expect(displayMessageModel({ content: '历史消息' }, '')).toBe('未知模型')
    expect(isDemoModel('mock-provider')).toBe(true)
    expect(isDemoModel('演示模型')).toBe(true)
    expect(isDemoModel('deepseek-chat')).toBe(false)
    expect(isDemoModel(null)).toBe(false)
  })
})
