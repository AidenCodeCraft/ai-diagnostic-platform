/**
 * Markdown 渲染增强配置
 * 支持：代码高亮、表格、数学公式（当依赖安装后）
 */

import { marked } from 'marked'
import hljs from 'highlight.js/lib/common'

// 配置 marked 选项
marked.setOptions({
  breaks: true, // 支持 GFM 换行
  gfm: true, // 启用 GitHub Flavored Markdown（已内置表格支持）
  pedantic: false,
})

const HLJS_LANGUAGE_ALIASES: Record<string, string> = {
  js: 'javascript',
  ts: 'typescript',
  py: 'python',
  sh: 'bash',
  shell: 'bash',
  yml: 'yaml',
  text: '',
  plaintext: '',
  txt: '',
}

/**
 * 代码块高亮。
 *
 * 优先按围栏语言高亮；未标语言时用 hljs 自动识别（auto）。识别失败或
 * 语言不在 common 子集内时退化为纯文本转义，绝不让高亮异常影响渲染。
 * 返回值已是可直接插入的 HTML。
 */
function highlightCode(text: string, lang?: string): { html: string; language: string } {
  const raw = (lang || '').trim().toLowerCase()
  const alias = raw in HLJS_LANGUAGE_ALIASES ? HLJS_LANGUAGE_ALIASES[raw] : raw
  const language = alias || raw || 'text'
  const candidates = [alias, raw].filter(Boolean)
  for (const name of candidates) {
    if (hljs.getLanguage(name)) {
      try {
        return {
          html: hljs.highlight(text, { language: name, ignoreIllegals: true }).value,
          language,
        }
      } catch {
        break
      }
    }
  }
  if (!raw) {
    try {
      return { html: hljs.highlightAuto(text).value, language: 'text' }
    } catch {
      /* 落到纯文本 */
    }
  }
  return { html: escapeHtml(text), language }
}

// 自定义渲染器
const renderer = new marked.Renderer()

/**
 * 协议白名单是 Markdown 的最后一道安全边界：模型输出属于不可信内容，
 * 不能依赖 marked 对链接/图片 URL 的任何默认处理。
 */
function decodeEntitiesForCheck(value: string): string {
  let current = value
  for (let i = 0; i < 3; i += 1) {
    const next = current
      .replace(/&#(x[0-9a-f]+|\d+);?/gi, (_m, raw: string) => {
        const code = raw.toLowerCase().startsWith('x') ? parseInt(raw.slice(1), 16) : parseInt(raw, 10)
        return Number.isFinite(code) && code > 0 && code <= 0x10ffff ? String.fromCodePoint(code) : ''
      })
      .replace(/&(colon|tab|newline);/gi, (_m, name: string) => {
        const lower = name.toLowerCase()
        return lower === 'colon' ? ':' : lower === 'tab' ? '\t' : '\n'
      })
      .replace(/&amp;/gi, '&')
    if (next === current) break
    current = next
  }
  return current
}

function safeMarkdownUrl(raw: string, kind: 'link' | 'image'): string | null {
  const value = (raw || '').trim()
  if (!value) return null
  const decoded = decodeEntitiesForCheck(value)
  const compact = decoded.replace(/[\u0000-\u0020\u007f-\u009f]/g, '')
  const scheme = /^([a-z][a-z0-9+.-]*):/i.exec(compact)?.[1]?.toLowerCase()
  if (scheme) {
    if (kind === 'link' && ['http', 'https', 'mailto', 'ref'].includes(scheme)) return value
    if (kind === 'image' && ['http', 'https', 'ref'].includes(scheme)) return value
    if (
      kind === 'image' &&
      /^data:image\/(?:png|jpe?g|gif|webp);base64,[a-z0-9+/=\s]+$/i.test(decoded)
    ) {
      return value
    }
    return null
  }
  if (compact.startsWith('//') || compact.startsWith('\\\\') || compact.includes('\\')) return null
  return value
}

// 增强代码块渲染 - 语法高亮 + 语言标签 + 复制按钮
renderer.code = function ({ text, lang }: { text: string; lang?: string }) {
  const { html, language } = highlightCode(text, lang)
  const langLabel = (lang || language || 'text').replace(/[^\w+#.-]/g, '').slice(0, 32).toUpperCase() || 'TEXT'
  const languageClass = language.replace(/[^a-z0-9_+-]/gi, '').slice(0, 32) || 'text'

  return `
    <div class="code-block-wrapper">
      <div class="code-block-header">
        <span class="code-block-lang">${escapeHtml(langLabel)}</span>
        <button type="button" class="code-block-copy" title="复制代码">
          <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
            <rect x="9" y="9" width="13" height="13" rx="2"/>
            <path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1"/>
          </svg>
        </button>
      </div>
      <pre><code class="hljs language-${languageClass}">${html}</code></pre>
    </div>
  `
}

// 增强表格渲染 - 添加滚动容器
// marked v18+ renderer.table 接收 Table token，手动构建 HTML 以包裹 wrapper
// ⚠️ 单元格文本必须再次做内联解析（marked.parseInline）：
//    否则粗体、行内代码、链接、图片（如 ![](ref://img/12)）都会以原始 Markdown 文本显示
renderer.table = function (token) {
  const align = token.align || []
  const renderCell = (cell: { text: string }, tag: string, i: number) => {
    let inline = ''
    try {
      inline = marked.parseInline(cell.text || '') as string
    } catch {
      inline = cell.text || ''
    }
    const candidate = align[i] || ''
    const alignment = ['left', 'center', 'right'].includes(candidate) ? candidate : ''
    return `<${tag}${alignment ? ` align="${alignment}"` : ''}>${inline}</${tag}>`
  }
  const headerHtml = token.header.map((cell, i) => renderCell(cell, 'th', i)).join('')
  const bodyHtml = token.rows
    .map(row => `<tr>${row.map((cell, i) => renderCell(cell, 'td', i)).join('')}</tr>`)
    .join('')
  return `<div class="table-wrapper"><table><thead><tr>${headerHtml}</tr></thead><tbody>${bodyHtml}</tbody></table></div>`
}

// 增强链接渲染 - 外部链接新窗口打开
renderer.link = function (
  this: { parser?: { parseInline(tokens: unknown[]): string } },
  { href, title, text, tokens }: { href: string; title?: string | null; text: string; tokens?: unknown[] },
) {
  const label =
    this?.parser && Array.isArray(tokens)
      ? this.parser.parseInline(tokens)
      : escapeHtml(text || '')
  const hrefValue = safeMarkdownUrl(href, 'link')
  if (!hrefValue) return label
  const isExternal = /^https?:\/\//i.test(hrefValue)
  const titleAttr = title ? ` title="${escapeHtml(title)}"` : ''
  const targetAttr = isExternal ? ' target="_blank" rel="noopener noreferrer"' : ''
  return `<a href="${escapeHtml(hrefValue)}"${titleAttr}${targetAttr}>${label}</a>`
}

// 增强图片渲染 - 解析 ref://img/<id> 与平台相对路径，懒加载 + 失败降级
renderer.image = function ({ href, title, text }: { href: string; title?: string | null; text: string }) {
  const label = text || title || '图片'
  const src = safeMarkdownUrl(resolveImageUrl(href), 'image')
  if (!src) return `<span class="kb-image-blocked">[图片已阻止：${escapeHtml(label)}]</span>`
  const titleAttr = title ? ` title="${escapeHtml(title)}"` : ''
  return `<img class="kb-image" src="${escapeHtml(src)}" alt="${escapeHtml(label)}"${titleAttr} loading="lazy" decoding="async" data-original-src="${escapeHtml(href)}">`
}

// 原始 HTML 一律按文本展示，禁止模型输出直接注入 DOM。
renderer.html = function (token: { text?: string }) {
  return escapeHtml(token.text || '')
}

/**
 * 把图片 href 解析为浏览器可直接访问的 URL：
 *  - ref://img/<id>   → /api/v1/knowledge/images/<id>
 *  - http(s)/data/绝对路径 → 原样
 *  - 其它相对路径      → 原样（通常由后端在入库时已重写为平台 URL）
 */
function resolveImageUrl(href: string): string {
  if (!href) return ''
  const refImg = href.match(/^ref:\/\/img\/(\d+)$/)
  if (refImg) return `/api/v1/knowledge/images/${refImg[1]}`
  return href
}

function escapeHtml(value: string): string {
  return value
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#39;')
}

marked.use({ renderer })

const ALLOWED_TAGS = new Set([
  'a', 'p', 'br', 'strong', 'em', 'del', 'code', 'pre', 'span', 'div', 'button', 'input',
  'svg', 'rect', 'path', 'polyline', 'table', 'thead', 'tbody', 'tr', 'th', 'td',
  'ul', 'ol', 'li', 'blockquote', 'h1', 'h2', 'h3', 'h4', 'h5', 'h6', 'hr', 'img',
])
const ALLOWED_ATTRIBUTES = new Set([
  'class', 'title', 'href', 'target', 'rel', 'src', 'alt', 'loading', 'decoding',
  'data-original-src', 'align', 'type', 'disabled', 'checked', 'width', 'height',
  'viewbox', 'fill', 'stroke', 'stroke-width', 'x', 'y', 'rx', 'ry', 'd', 'points',
])
const DROP_WITH_CONTENT = new Set([
  'script', 'style', 'iframe', 'object', 'embed', 'form', 'textarea', 'select',
  'meta', 'link', 'base', 'noscript', 'template',
])

/**
 * 最终输出再做一次 DOM 白名单清洗：即使未来某个 renderer 回归，也只允许
 * 内容展示所需的标签/属性，所有 on* 事件属性和危险协议都会被移除。
 * 无 DOM（SSR/单测 Node）时 renderer 已逐项转义，可直接返回。
 */
function sanitizeHtml(html: string): string {
  if (typeof document === 'undefined') return html
  const template = document.createElement('template')
  template.innerHTML = html
  const walk = (parent: ParentNode) => {
    for (const node of Array.from(parent.childNodes)) {
      if (node.nodeType === Node.COMMENT_NODE) {
        node.remove()
        continue
      }
      if (node.nodeType !== Node.ELEMENT_NODE) continue
      const el = node as Element
      const tag = el.tagName.toLowerCase()
      if (DROP_WITH_CONTENT.has(tag)) {
        el.remove()
        continue
      }
      walk(el)
      if (!ALLOWED_TAGS.has(tag)) {
        el.replaceWith(...Array.from(el.childNodes))
        continue
      }
      if (tag === 'input') {
        const inputType = el.getAttribute('type')?.toLowerCase()
        if (inputType !== 'checkbox') {
          el.remove()
          continue
        }
      }
      for (const attr of Array.from(el.attributes)) {
        const name = attr.name.toLowerCase()
        if (!ALLOWED_ATTRIBUTES.has(name)) {
          el.removeAttribute(attr.name)
          continue
        }
        if (name === 'href' && !safeMarkdownUrl(attr.value, 'link')) {
          el.removeAttribute(attr.name)
        }
        if (name === 'src' && !safeMarkdownUrl(attr.value, 'image')) {
          el.removeAttribute(attr.name)
        }
      }
      if (tag === 'img' && !el.getAttribute('src')) el.remove()
    }
  }
  walk(template.content)
  return template.innerHTML
}

/**
 * 将 ref:// 链接 URL 中的空格编码为 %20。
 *
 * 背景：LLM 生成的引用链接锚点可能含空格（如
 * `ref://1#1. 实际运行方向与当前线路运行方向相反`），
 * 而 CommonMark 规范规定链接 URL 不能含未转义空格，
 * 导致 marked 解析失败、链接退化为原始文本。
 *
 * 此处仅编码空格（保留其余字符），跳转时 scrollToDocAnchor
 * 通过 decodeURIComponent 可正确还原。
 */
function encodeRefUrlSpaces(text: string): string {
  return text.replace(
    /\]\((ref:\/\/[^)\n]+)\)/g,
    (_match, url: string) => `](${url.replace(/ /g, '%20')})`,
  )
}

/**
 * 渲染 Markdown 文本
 */
export function renderMarkdown(text: string): string {
  try {
    const normalized = encodeRefUrlSpaces(text)
    return sanitizeHtml(marked.parse(normalized) as string)
  } catch (error) {
    console.error('Markdown render error:', error)
    return escapeHtml(text).replace(/\n/g, '<br>')
  }
}

/**
 * 全局复制代码函数（供内联 onclick 调用）
 */
declare global {
  interface Window {
    copyCode: (btn: HTMLButtonElement) => void
  }
}

if (typeof window !== 'undefined') {
  window.copyCode = async function (btn: HTMLButtonElement) {
    const wrapper = btn.closest('.code-block-wrapper')
    const code = wrapper?.querySelector('code')?.textContent || ''
    
    try {
      await navigator.clipboard.writeText(code)
      btn.classList.add('copied')
      btn.innerHTML = `
        <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
          <polyline points="20 6 9 17 4 12"/>
        </svg>
      `
      setTimeout(() => {
        btn.classList.remove('copied')
        btn.innerHTML = `
          <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
            <rect x="9" y="9" width="13" height="13" rx="2"/>
            <path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1"/>
          </svg>
        `
      }, 2000)
    } catch (error) {
      console.error('Copy failed:', error)
    }
  }

  // 使用事件委托绑定复制按钮，替代可被 HTML 注入伪造的内联 onclick。
  if (!(window as Window & { __dshMarkdownCopyBound?: boolean }).__dshMarkdownCopyBound) {
    ;(window as Window & { __dshMarkdownCopyBound?: boolean }).__dshMarkdownCopyBound = true
    document.addEventListener('click', (event) => {
      const target = event.target as Element | null
      const button = target?.closest?.('.code-block-copy') as HTMLButtonElement | null
      if (button) void window.copyCode(button)
    })
  }
}

export default renderMarkdown
