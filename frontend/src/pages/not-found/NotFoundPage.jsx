import { Link } from 'react-router-dom'

// Trang không tìm thấy
export default function NotFoundPage() {
  return (
    <div className="notfound">
      <h1>Không tìm thấy trang</h1>
      <p>Đường dẫn này không tồn tại hoặc đã bị chuyển đi.</p>
      <Link className="btn" to="/">Về trang tổng quan</Link>
    </div>
  )
}
