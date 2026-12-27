import { Link } from 'react-router-dom'
import EmptyState from '../ui/EmptyState'
import Icon from '../ui/Icon'
import { netLink } from '../../config/site'

// Trạng thái chờ / lỗi khi chưa có dữ liệu mạng (dùng với useNetworkView)
export default function NetworkGate({ view }) {
  if (!view.data) return <div className="page"><EmptyState title="Đang tải..." /></div>
  return (
    <div className="page">
      <EmptyState title={view.data.error ?? 'Không tìm thấy mạng nào'} hint={view.files && `Thư mục topo: ${view.files.directory}`} />
    </div>
  )
}

// Nút mở Hệ thống › Mạng mô phỏng (giữ mạng đang xem)
export function LabLink({ netParam }) {
  return <Link className="btn btn-sm" to={netLink('/system/lab', netParam)}><Icon name="servers" size={14} /> Xem Mạng mô phỏng</Link>
}
