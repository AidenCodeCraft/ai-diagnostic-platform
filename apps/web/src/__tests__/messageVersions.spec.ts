import { describe, expect, it } from 'vitest'

import { appendVersion, applyVersion, snapshotVersion } from '@/utils/messageVersions'

describe('messageVersions 编辑重发版本历史', () => {
  it('appendVersion 保留旧内容并写透到新版本', () => {
    const msg: any = { content: '原始提问' }
    const idx = appendVersion(msg, '修改后的提问')
    expect(idx).toBe(1)
    expect(msg.content).toBe('修改后的提问')
    expect(msg.activeVersion).toBe(1)
    expect(msg.versions.map((v: any) => v.content)).toEqual(['原始提问', '修改后的提问'])
  })

  it('appendVersion 在已有版本上继续追加', () => {
    const msg: any = {
      content: 'v2',
      versions: [{ content: 'v1' }, { content: 'v2' }],
      activeVersion: 1,
    }
    const idx = appendVersion(msg, 'v3')
    expect(idx).toBe(2)
    expect(msg.versions.map((v: any) => v.content)).toEqual(['v1', 'v2', 'v3'])
    expect(msg.activeVersion).toBe(2)
  })

  it('snapshotVersion 归档当前内容（含 sources/thinking）到指定下标', () => {
    const msg: any = {
      content: '旧回答',
      sources: [{ id: 1 }],
      thinking: { text: 't', elapsed: 3, active: false },
    }
    const idx = snapshotVersion(msg, 0)
    expect(idx).toBe(0)
    expect(msg.versions[0].content).toBe('旧回答')
    expect(msg.versions[0].sources).toEqual([{ id: 1 }])
    expect(msg.versions[0].thinking.elapsed).toBe(3)
    // 快照是拷贝，不随后续修改而变化
    msg.content = '新回答'
    expect(msg.versions[0].content).toBe('旧回答')
  })

  it('applyVersion 切换版本并写回 content/sources/thinking', () => {
    const msg: any = {
      content: 'v2',
      sources: [{ id: 2 }],
      versions: [
        { content: 'v1', sources: [{ id: 1 }], thinking: { text: 'old', elapsed: 1 } },
        { content: 'v2', sources: [{ id: 2 }] },
      ],
      activeVersion: 1,
    }
    expect(applyVersion(msg, 0)).toBe(true)
    expect(msg.content).toBe('v1')
    expect(msg.sources).toEqual([{ id: 1 }])
    expect(msg.thinking.elapsed).toBe(1)
    expect(msg.activeVersion).toBe(0)

    expect(applyVersion(msg, 5)).toBe(false)
    expect(msg.content).toBe('v1')
    expect(msg.activeVersion).toBe(0)
  })

  it('新归档版本写入真实 createdAt/updatedAt，快照保留已有版本的模型与原始创建时间', () => {
    const before = Date.now()
    const msg: any = { content: '原始提问' }
    const idx = appendVersion(msg, '新提问')
    const appended = msg.versions[idx]
    // 新版本的时间是本机真实生成时刻（毫秒），不早于调用前、updatedAt 不早于 createdAt
    expect(typeof appended.createdAt).toBe('number')
    expect(appended.createdAt).toBeGreaterThanOrEqual(before)
    expect(appended.createdAt).toBeLessThanOrEqual(Date.now())
    expect(appended.updatedAt).toBeGreaterThanOrEqual(appended.createdAt)

    // 已带真实元数据的旧版本被快照重写时：模型与原始 createdAt 不被抹掉，updatedAt 刷新为本次归档时刻
    const existing = { content: '旧回答', model: 'm1', createdAt: 1600000000000, updatedAt: 1600000000000 }
    msg.versions[0] = existing
    expect(snapshotVersion(msg, 0)).toBe(0)
    expect(msg.versions[0].model).toBe('m1')
    expect(msg.versions[0].createdAt).toBe(1600000000000)
    expect(msg.versions[0].updatedAt).toBeGreaterThanOrEqual(before)

    // 消息自带真实创建时间且该版本尚无时间记录：沿用消息时间，不把“现在”冒充成更早的创建时间
    const legacy: any = { content: '更早的回答', createdAt: 1500000000000 }
    snapshotVersion(legacy)
    expect(legacy.versions[0].createdAt).toBe(1500000000000)
    expect(legacy.versions[0].updatedAt).toBeGreaterThanOrEqual(before)
  })
})
