/**
 * 移动现场入口的图片处理：本地压缩（最大边 1600 / JPEG 质量 0.78）、
 * 圈选错误区域（高亮或裁切）以及标注结果导出。全部在浏览器本地完成。
 */

export const MAX_IMAGE_EDGE = 1600
export const IMAGE_QUALITY = 0.78

export interface ImageDimension {
  width: number
  height: number
}

export interface NormalizedRect {
  /** 0-1 归一化坐标，相对原图 */
  x: number
  y: number
  w: number
  h: number
}

export type AnnotationMode = 'highlight' | 'crop'

export interface ProcessedImage {
  blob: Blob
  width: number
  height: number
  originalWidth: number
  originalHeight: number
  originalSize: number
}

/** 等比缩放到最大边不超过 maxEdge（不放大）。 */
export function capDimension(width: number, height: number, maxEdge = MAX_IMAGE_EDGE): ImageDimension {
  const w = Math.max(1, Math.round(Number.isFinite(width) && width > 0 ? width : 1))
  const h = Math.max(1, Math.round(Number.isFinite(height) && height > 0 ? height : 1))
  const edge = Number.isFinite(maxEdge) && maxEdge > 0 ? maxEdge : MAX_IMAGE_EDGE
  if (w <= edge && h <= edge) return { width: w, height: h }
  const scale = Math.min(edge / w, edge / h)
  return {
    width: Math.max(1, Math.round(w * scale)),
    height: Math.max(1, Math.round(h * scale)),
  }
}

export function clampNormalizedRect(rect: NormalizedRect): NormalizedRect {
  const x = Math.min(1, Math.max(0, Number(rect.x) || 0))
  const y = Math.min(1, Math.max(0, Number(rect.y) || 0))
  const w = Math.min(1 - x, Math.max(0, Number(rect.w) || 0))
  const h = Math.min(1 - y, Math.max(0, Number(rect.h) || 0))
  return { x, y, w, h }
}

/** 拖拽起止像素坐标 -> 归一化矩形；过小（<4px）视为误触返回 null。 */
export function normalizeDragRect(
  x0: number, y0: number, x1: number, y1: number, width: number, height: number,
): NormalizedRect | null {
  if (!(width > 0) || !(height > 0)) return null
  const left = Math.max(0, Math.min(width, Math.min(x0, x1)))
  const right = Math.max(0, Math.min(width, Math.max(x0, x1)))
  const top = Math.max(0, Math.min(height, Math.min(y0, y1)))
  const bottom = Math.max(0, Math.min(height, Math.max(y0, y1)))
  if (right - left < 4 || bottom - top < 4) return null
  return clampNormalizedRect({
    x: left / width,
    y: top / height,
    w: (right - left) / width,
    h: (bottom - top) / height,
  })
}

/** 多个矩形的外接矩形（裁切模式取所有框选范围的并集）。 */
export function unionNormalizedRects(rects: NormalizedRect[]): NormalizedRect | null {
  const valid = rects.map(clampNormalizedRect).filter((r) => r.w > 0 && r.h > 0)
  if (!valid.length) return null
  const left = Math.min(...valid.map((r) => r.x))
  const top = Math.min(...valid.map((r) => r.y))
  const right = Math.max(...valid.map((r) => r.x + r.w))
  const bottom = Math.max(...valid.map((r) => r.y + r.h))
  return clampNormalizedRect({ x: left, y: top, w: right - left, h: bottom - top })
}

export function isSupportedImageFile(file: { type?: string; name?: string }): boolean {
  if (file.type && file.type.startsWith('image/')) return true
  return /\.(png|jpe?g|webp|gif|bmp)$/i.test(file.name || '')
}

export function loadImageElement(source: Blob): Promise<HTMLImageElement> {
  if (typeof Image === 'undefined' || typeof URL === 'undefined' || typeof URL.createObjectURL !== 'function') {
    return Promise.reject(new Error('当前浏览器不支持本地图片预览'))
  }
  return new Promise<HTMLImageElement>((resolve, reject) => {
    const url = URL.createObjectURL(source)
    const image = new Image()
    image.onload = () => {
      URL.revokeObjectURL(url)
      resolve(image)
    }
    image.onerror = () => {
      URL.revokeObjectURL(url)
      reject(new Error('图片加载失败，请更换图片后重试'))
    }
    image.src = url
  })
}

function getCanvasContext(canvas: HTMLCanvasElement): CanvasRenderingContext2D {
  let ctx: CanvasRenderingContext2D | null = null
  try {
    ctx = canvas.getContext('2d')
  } catch {
    ctx = null
  }
  if (!ctx) throw new Error('当前浏览器不支持图片处理（Canvas 2D 不可用），请更换浏览器后重试')
  return ctx
}

function canvasToJpegBlob(canvas: HTMLCanvasElement, quality: number): Promise<Blob> {
  if (typeof canvas.toBlob !== 'function') {
    return Promise.reject(new Error('当前浏览器不支持图片导出（Canvas.toBlob 不可用），请更换浏览器后重试'))
  }
  return new Promise<Blob>((resolve, reject) => {
    try {
      canvas.toBlob((blob) => {
        if (blob) resolve(blob)
        else reject(new Error('图片压缩失败，请重试'))
      }, 'image/jpeg', quality)
    } catch (error) {
      reject(error instanceof Error ? error : new Error('图片压缩失败，请重试'))
    }
  })
}

/** 本地压缩到最大边 1600、JPEG 质量 0.78，转白底避免透明 PNG 变黑。 */
export async function compressImage(source: Blob, maxEdge = MAX_IMAGE_EDGE, quality = IMAGE_QUALITY): Promise<ProcessedImage> {
  if (typeof document === 'undefined') {
    throw new Error('当前环境不支持图片压缩（缺少 Canvas）')
  }
  const image = await loadImageElement(source)
  const originalWidth = image.naturalWidth || image.width
  const originalHeight = image.naturalHeight || image.height
  if (!originalWidth || !originalHeight) throw new Error('无法读取图片尺寸，请更换图片后重试')
  const target = capDimension(originalWidth, originalHeight, maxEdge)
  const canvas = document.createElement('canvas')
  canvas.width = target.width
  canvas.height = target.height
  const ctx = getCanvasContext(canvas)
  ctx.fillStyle = '#ffffff'
  ctx.fillRect(0, 0, target.width, target.height)
  ctx.drawImage(image, 0, 0, target.width, target.height)
  const blob = await canvasToJpegBlob(canvas, quality)
  return {
    blob,
    width: target.width,
    height: target.height,
    originalWidth,
    originalHeight,
    originalSize: source.size,
  }
}

/**
 * 把圈选区域固化到压缩图上：
 * - highlight：保留整张截图并在错误区域叠加半透明黄色高亮 + 红框；
 * - crop：按所有框选范围的外接矩形裁切并重新压缩。
 */
export async function renderAnnotatedImage(
  source: Blob,
  rects: NormalizedRect[],
  mode: AnnotationMode = 'highlight',
): Promise<ProcessedImage> {
  if (typeof document === 'undefined') {
    throw new Error('当前环境不支持图片标注（缺少 Canvas）')
  }
  const clipped = rects.map(clampNormalizedRect).filter((r) => r.w > 0 && r.h > 0)
  if (!clipped.length) throw new Error('请先在图片上拖动框选错误区域')
  const image = await loadImageElement(source)
  const originalWidth = image.naturalWidth || image.width
  const originalHeight = image.naturalHeight || image.height
  if (!originalWidth || !originalHeight) throw new Error('无法读取图片尺寸，请更换图片后重试')

  const canvas = document.createElement('canvas')
  if (mode === 'crop') {
    const union = unionNormalizedRects(clipped)
    if (!union) throw new Error('请先在图片上拖动框选错误区域')
    const sx = Math.round(union.x * originalWidth)
    const sy = Math.round(union.y * originalHeight)
    const sw = Math.max(1, Math.min(originalWidth - sx, Math.round(union.w * originalWidth)))
    const sh = Math.max(1, Math.min(originalHeight - sy, Math.round(union.h * originalHeight)))
    const target = capDimension(sw, sh)
    canvas.width = target.width
    canvas.height = target.height
    const ctx = getCanvasContext(canvas)
    ctx.fillStyle = '#ffffff'
    ctx.fillRect(0, 0, target.width, target.height)
    ctx.drawImage(image, sx, sy, sw, sh, 0, 0, target.width, target.height)
  } else {
    canvas.width = originalWidth
    canvas.height = originalHeight
    const ctx = getCanvasContext(canvas)
    ctx.drawImage(image, 0, 0, originalWidth, originalHeight)
    const lineWidth = Math.max(3, Math.round(Math.min(originalWidth, originalHeight) / 160))
    for (const rect of clipped) {
      const x = rect.x * originalWidth
      const y = rect.y * originalHeight
      const w = rect.w * originalWidth
      const h = rect.h * originalHeight
      ctx.fillStyle = 'rgba(250, 204, 21, 0.28)'
      ctx.fillRect(x, y, w, h)
      ctx.strokeStyle = '#ef4444'
      ctx.lineWidth = lineWidth
      ctx.strokeRect(x + lineWidth / 2, y + lineWidth / 2, Math.max(1, w - lineWidth), Math.max(1, h - lineWidth))
    }
  }
  const blob = await canvasToJpegBlob(canvas, IMAGE_QUALITY)
  return {
    blob,
    width: canvas.width,
    height: canvas.height,
    originalWidth,
    originalHeight,
    originalSize: source.size,
  }
}
