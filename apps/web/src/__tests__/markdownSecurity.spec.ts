import { describe, expect, it } from 'vitest'

import { renderMarkdown } from '@/utils/markdown'

function parse(html: string): HTMLElement {
  const root = document.createElement('div')
  root.innerHTML = html
  return root
}

describe('renderMarkdown security boundaries', () => {
  it.each(['javascript:alert(1)', 'JaVaScRiPt:alert(1)', 'data:text/html,<script>alert(1)</script>', 'vbscript:msgbox(1)'])(
    'drops dangerous link protocol %s while keeping the label',
    (url) => {
      const root = parse(renderMarkdown(`[危险链接](${url})`))
      expect(root.textContent).toContain('危险链接')
      expect(root.querySelector('a')).toBeNull()
    },
  )

  it('keeps allowlisted links and escapes attribute/title injection', () => {
    const html = renderMarkdown('[ok](https://example.com/a?x=1&y=2 "a\\" onmouseover=alert(1)")')
    const link = parse(html).querySelector('a')!
    expect(link.getAttribute('href')).toBe('https://example.com/a?x=1&y=2')
    expect(link.getAttribute('target')).toBe('_blank')
    expect(link.getAttribute('rel')).toBe('noopener noreferrer')
    expect(link.getAttributeNames().some((name) => name.toLowerCase().startsWith('on'))).toBe(false)
  })

  it('blocks event-handler and active-content images but keeps documented ref images', () => {
    const unsafe = renderMarkdown('![x](javascript:alert(1)) ![](data:text/html,boom)')
    expect(parse(unsafe).querySelector('img')).toBeNull()
    expect(parse(unsafe).querySelector('[onerror]')).toBeNull()

    const safe = parse(renderMarkdown('![图](ref://img/12) ![logo](data:image/png;base64,iVBORw0KGgo=)'))
    const images = Array.from(safe.querySelectorAll('img'))
    expect(images.map((img) => img.getAttribute('src'))).toEqual([
      '/api/v1/knowledge/images/12',
      'data:image/png;base64,iVBORw0KGgo=',
    ])
  })

  it('renders raw HTML as text instead of injecting elements', () => {
    const html = renderMarkdown('<img src=x onerror=alert(1)><script>alert(2)</script>')
    const root = parse(html)
    expect(root.querySelector('img,script')).toBeNull()
    expect(root.textContent).toContain('<img src=x onerror=alert(1)>')
    expect(root.textContent).toContain('<script>alert(2)</script>')
  })

  it('escapes fenced-code info strings and code content', () => {
    const html = renderMarkdown('```"><img src=x onerror=alert(1)>\n<script>alert(2)</script>\n```')
    const root = parse(html)
    expect(root.querySelector('img,script')).toBeNull()
    expect(root.querySelector('.code-block-lang')?.textContent).not.toContain('<')
    expect(root.querySelector('.code-block-copy')?.hasAttribute('onclick')).toBe(false)
    expect(root.querySelector('code')?.textContent).toContain('<script>alert(2)</script>')
  })
})
