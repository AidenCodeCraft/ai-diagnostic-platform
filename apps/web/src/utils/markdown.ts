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

// 增强代码块渲染 - 语法高亮 + 语言标签 + 复制按钮
renderer.code = function ({ text, lang }: { text: string; lang?: string }) {
  const { html, language } = highlightCode(text, lang)
  const langLabel = (lang || language || 'text').toUpperCase()

  return `
    <div class="code-block-wrapper">
      <div class="code-block-header">
        <span class="code-block-lang">${langLabel}</span>
        <button class="code-block-copy" onclick="copyCode(this)" title="复制代码">
          <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
            <rect x="9" y="9" width="13" height="13" rx="2"/>
            <path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1"/>
          </svg>
        </button>
      </div>
      <pre><code class="hljs language-${language}">${html}</code></pre>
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
    return `<${tag}${align[i] ? ` align="${align[i]}"` : ''}>${inline}</${tag}>`
  }
  const headerHtml = token.header.map((cell, i) => renderCell(cell, 'th', i)).join('')
  const bodyHtml = token.rows
    .map(row => `<tr>${row.map((cell, i) => renderCell(cell, 'td', i)).join('')}</tr>`)
    .join('')
  return `<div class="table-wrapper"><table><thead><tr>${headerHtml}</tr></thead><tbody>${bodyHtml}</tbody></table></div>`
}

// 增强链接渲染 - 外部链接新窗口打开
renderer.link = function ({ href, title, text }: { href: string; title?: string | null; text: string }) {
  const isExternal = href.startsWith('http://') || href.startsWith('https://')
  const titleAttr = title ? ` title="${title}"` : ''
  const targetAttr = isExternal ? ' target="_blank" rel="noopener noreferrer"' : ''
  return `<a href="${href}"${titleAttr}${targetAttr}>${text}</a>`
}

// 增强图片渲染 - 解析 ref://img/<id> 与平台相对路径，懒加载 + 失败降级
renderer.image = function ({ href, title, text }: { href: string; title?: string | null; text: string }) {
  const alt = (text || title || '图片').replace(/"/g, '&quot;')
  const titleAttr = title ? ` title="${escapeHtml(title)}"` : ''
  const src = resolveImageUrl(href)
  return `<img class="kb-image" src="${src}" alt="${alt}"${titleAttr} loading="lazy" decoding="async" data-original-src="${escapeHtml(href)}" />`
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
}

marked.use({ renderer })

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
    return marked.parse(normalized) as string
  } catch (error) {
    console.error('Markdown render error:', error)
    return text.replace(/\n/g, '<br>')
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
}

export default renderMarkdown
