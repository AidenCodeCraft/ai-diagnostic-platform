/** 将已导出的 Markdown 排成真实 PDF（jsPDF 已安装）。中文使用 canvas 以本机字体绘制，再嵌入分页图片。 */
export async function downloadPdfFromText(content: string, filename: string): Promise<void> {
  const { jsPDF } = await import('jspdf')
  const width = 1240
  const height = 1754
  const margin = 90
  const lineHeight = 48
  const fontSize = 30
  const maxWidth = width - margin * 2
  const canvas = document.createElement('canvas')
  canvas.width = width
  canvas.height = height
  const ctx = canvas.getContext('2d')
  if (!ctx) throw new Error('浏览器无法创建 PDF 绘制画布')
  const pdf = new jsPDF({ orientation: 'portrait', unit: 'px', format: [width, height], compress: true })
  const pages: string[] = []
  let y = margin
  ctx.fillStyle = '#ffffff'
  ctx.fillRect(0, 0, width, height)
  ctx.fillStyle = '#111827'
  ctx.textBaseline = 'top'
  const flush = () => {
    pages.push(canvas.toDataURL('image/png'))
    ctx.fillStyle = '#ffffff'
    ctx.fillRect(0, 0, width, height)
    ctx.fillStyle = '#111827'
    y = margin
  }
  const rawLines = content.replace(/\r/g, '').split('\n')
  for (const raw of rawLines) {
    const heading = /^#{1,3} /.test(raw)
    const size = heading ? fontSize + 6 : fontSize
    ctx.font = `${heading ? '700' : '400'} ${size}px "Microsoft YaHei", "Noto Sans CJK SC", sans-serif`
    // 按字符包裹，兼容中英文混排
    let current = ''
    const chunks: string[] = []
    for (const ch of raw) {
      if (ctx.measureText(current + ch).width > maxWidth && current) {
        chunks.push(current)
        current = ch
      } else current += ch
    }
    chunks.push(current)
    for (const line of chunks.length ? chunks : ['']) {
      if (y + lineHeight > height - margin) flush()
      ctx.font = `${heading ? '700' : '400'} ${size}px "Microsoft YaHei", "Noto Sans CJK SC", sans-serif`
      ctx.fillText(line.replace(/^#{1,3} /, ''), margin, y)
      y += heading ? lineHeight + 8 : lineHeight
    }
  }
  flush()
  pages.forEach((dataUrl, i) => {
    if (i > 0) pdf.addPage([width, height], 'portrait')
    pdf.addImage(dataUrl, 'PNG', 0, 0, width, height, undefined, 'FAST')
  })
  pdf.save(filename)
}
