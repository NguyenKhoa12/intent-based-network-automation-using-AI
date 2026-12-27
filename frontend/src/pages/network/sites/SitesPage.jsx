import { useState } from 'react'
import { useSearchParams } from 'react-router-dom'
import EmptyState from '../../../components/ui/EmptyState'
import Icon from '../../../components/ui/Icon'
import Modal from '../../../components/ui/Modal'
import { toast } from '../../../components/ui/toast'
import { refreshSites, updateEnterprise, useSites } from '../../../api/sites'
import { useLive } from '../../../api/useLive'
import { useCan } from '../../../auth/useCan'
import SiteOverview from '../../../components/sites/SiteOverview'
import SiteTable from '../../../components/sites/SiteTable'
import BranchRequests from './BranchRequests'
import '../../../styles/sites.css'

// Hộp đổi tên doanh nghiệp
function OrgModal({ name, onClose }) {
  const [v, setV] = useState(name)
  const [error, setError] = useState('')
  const submit = async (e) => {
    e.preventDefault()
    try {
      await updateEnterprise(v)
      toast('Đã lưu tên doanh nghiệp')
      refreshSites()
      onClose()
    } catch (err) {
      setError(err.message)
    }
  }
  return (
    <Modal title="Tên doanh nghiệp" onClose={onClose}>
      <form onSubmit={submit}>
        <div className="modal-body">
          <div className="field">
            <label htmlFor="org-name">Tên hiển thị trên Tổng quan và trang Chi nhánh</label>
            <input id="org-name" className="input" maxLength={80} value={v} onChange={(e) => setV(e.target.value)} required autoFocus />
          </div>
          {error && <p className="field-error">{error}</p>}
        </div>
        <div className="modal-foot">
          <button type="button" className="btn btn-ghost" onClick={onClose}>Hủy</button>
          <button type="submit" className="btn">Lưu</button>
        </div>
      </form>
    </Modal>
  )
}

// Trang Chi nhánh (danh sách hoặc một chi nhánh)
export default function SitesPage() {
  const [params, setParams] = useSearchParams()
  const code = params.get('code')
  const data = useSites()
  const live = useLive()
  const canSystem = useCan('settings.system')
  const [editingOrg, setEditingOrg] = useState(false)

  if (code) {
    return (
      <div className="page">
        <button type="button" className="link-btn site-back" onClick={() => setParams({})}>
          <Icon name="chevronsLeft" size={14} /> Mọi chi nhánh
        </button>
        <SiteOverview code={code} />
      </div>
    )
  }
  if (!data) return <div className="page"><div className="card"><EmptyState title="Đang tải..." /></div></div>
  const running = data.running && live?.running !== false
  const sites = data.sites ?? []
  const t = data.total
  const countries = [...new Set(sites.map((s) => s.country).filter(Boolean))]

  return (
    <div className="page">
      <div className="card" style={{ marginBottom: 16 }}>
        <div className="card-head">
          <div>
            <h2>
              {data.org?.name ?? 'Mạng doanh nghiệp'}{' '}
              {running ? <span className="badge badge-success">Mạng đang chạy</span> : <span className="badge">Chưa chạy mạng</span>}
            </h2>
            <p>
              {sites.length} chi nhánh{countries.length ? ` · ${countries.length} quốc gia` : ''}
              {t ? ` · ${t.devices} thiết bị · ${t.wan} đường WAN` : ''}
              {data.scope && ` · tài khoản của bạn quản lý ${data.scope.join(', ')}`}
            </p>
          </div>
          {canSystem && !data.scope && (
            <button type="button" className="btn btn-ghost btn-sm" onClick={() => setEditingOrg(true)}>
              <Icon name="edit" size={14} /> Đổi tên doanh nghiệp
            </button>
          )}
        </div>
        {data.reason && <div className="card-body"><div className="msg msg-warning">{data.reason}</div></div>}
        <SiteTable sites={sites} running={running} onOpen={(c) => setParams({ code: c })} />
        <div className="table-note">
          <p>
            Mỗi chi nhánh là một site SD-WAN (router biên khai báo site trong file topo). Thiết bị tự gán vào chi nhánh theo sơ đồ: các thiết bị nối
            tới router biên mà không đi qua mạng nhà cung cấp. Trạng thái tính từ thiết bị, liên kết, đường WAN, cảnh báo và điểm sức khỏe của riêng
            chi nhánh; bấm một dòng để xem chi tiết.
          </p>
        </div>
      </div>
      {!data.scope && <BranchRequests network={data.network_key} onOpenSite={(c) => setParams({ code: c })} />}
      {editingOrg && <OrgModal name={data.org?.name ?? ''} onClose={() => setEditingOrg(false)} />}
    </div>
  )
}
