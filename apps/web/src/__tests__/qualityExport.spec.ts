import { beforeEach, describe, expect, it, vi } from 'vitest'

const get = vi.hoisted(() => vi.fn())
vi.mock('@/api/client', () => ({ default: { get } }))

import { exportGoldenSamples } from '@/api/quality'

describe('exportGoldenSamples', () => {
  beforeEach(() => get.mockReset())

  it('requests the authenticated export endpoint as a Blob', async () => {
    const blob = new Blob(['question\n'], { type: 'text/markdown' })
    get.mockResolvedValue({ data: blob })

    await expect(exportGoldenSamples('md')).resolves.toBe(blob)
    expect(get).toHaveBeenCalledWith('/quality/golden-samples/export', {
      params: { format: 'md', include_answer: true },
      responseType: 'blob',
    })
  })

  it('supports explicit includeAnswer=false for CI-safe metadata exports', async () => {
    get.mockResolvedValue({ data: new Blob(['{}']) })
    await exportGoldenSamples('jsonl', false)
    expect(get).toHaveBeenCalledWith('/quality/golden-samples/export', {
      params: { format: 'jsonl', include_answer: false },
      responseType: 'blob',
    })
  })
})
