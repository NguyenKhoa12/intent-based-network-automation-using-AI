const PHOTO_MAX = 20 * 1024 * 1024

// Số MB của một dung lượng byte (bỏ phần lẻ .0)
const mb = (bytes) => String(Number((bytes / 1048576).toFixed(1)))

// Ảnh người dùng chọn thành bitmap, xoay theo EXIF nếu trình duyệt hỗ trợ
async function readBitmap(file) {
  const bmp = await createImageBitmap(file, { imageOrientation: 'from-image' })
    .catch(() => createImageBitmap(file))
    .catch(() => null)
  if (!bmp) throw new Error('Không đọc được ảnh này.')
  return bmp
}

// Chuẩn bị ảnh trước khi tải lên: GIF giữ nguyên, ảnh khác thu nhỏ rồi lưu WebP; mode: crop (cắt vuông), contain (khung vuông), fit (giữ tỉ lệ)
export async function prepareImage(file, { mode = 'crop', size = 256, gifMax = 2 * 1024 * 1024 } = {}) {
  if (!/^image\/(png|jpeg|webp|gif)$/.test(file.type)) throw new Error('Chỉ nhận ảnh PNG, JPG, WebP hoặc GIF.')
  if (file.type === 'image/gif') {
    if (file.size > gifMax) throw new Error(`Ảnh GIF tối đa ${mb(gifMax)} MB (ảnh này ${(file.size / 1048576).toFixed(1)} MB).`)
    return file
  }
  if (file.size > PHOTO_MAX) throw new Error('Ảnh quá lớn, chọn ảnh dưới 20 MB.')
  const bmp = await readBitmap(file)
  const canvas = document.createElement('canvas')
  const ctx = canvas.getContext('2d')
  if (mode === 'crop') {
    const side = Math.min(bmp.width, bmp.height)
    const out = Math.min(size, side)
    canvas.width = out
    canvas.height = out
    ctx.drawImage(bmp, (bmp.width - side) / 2, (bmp.height - side) / 2, side, side, 0, 0, out, out)
  } else {
    const scale = Math.min(1, size / Math.max(bmp.width, bmp.height))
    const w = Math.max(1, Math.round(bmp.width * scale))
    const h = Math.max(1, Math.round(bmp.height * scale))
    const box = mode === 'contain' ? Math.max(w, h) : 0
    canvas.width = box || w
    canvas.height = box || h
    ctx.drawImage(bmp, box ? (box - w) / 2 : 0, box ? (box - h) / 2 : 0, w, h)
  }
  bmp.close()
  const blob = await new Promise((resolve) => canvas.toBlob(resolve, 'image/webp', mode === 'fit' ? 0.85 : 0.9))
  if (!blob) throw new Error('Không xử lý được ảnh này.')
  return blob
}
