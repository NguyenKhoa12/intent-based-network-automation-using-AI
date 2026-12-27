let asker = null

// Đăng ký hộp xác nhận đang gắn trong khung ứng dụng
export function registerAsker(fn) {
  asker = fn
  return () => {
    if (asker === fn) asker = null
  }
}

// Hỏi người dùng các điểm phải đọc kỹ trước khi lưu; true nếu đã tick và đồng ý
export const askConfirm = (items) => (asker ? asker(items) : Promise.resolve(false))
