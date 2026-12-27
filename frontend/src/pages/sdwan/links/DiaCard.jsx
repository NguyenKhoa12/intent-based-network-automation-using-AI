import { useState } from 'react'
import EmptyState from '../../../components/ui/EmptyState'
import Icon from '../../../components/ui/Icon'
import { toast } from '../../../components/ui/toast'
import { checkDia } from '../../../api/sdwan'
import { WAN_LABELS } from '../../../utils/sdwan'
import { ms } from '../sdwanFormat'
import { Table } from '../SdwanTable'

// Ra Internet trực tiếp (DIA) tại từng site: đường ra theo bảng định tuyến của router biên và ping thật qua NAT
export default function DiaCard({ internet }) {
  const [res, setRes] = useState(null)
  const [busy, setBusy] = useState(false)
  const run = async () => {
    setBusy(true)
    try {
      setRes(await checkDia())
    } catch (e) {
      toast(e.message, 'error')
    }
    setBusy(false)
  }
  return (
    <div className="card">
      <div className="card-head">
        <div>
          <h2>Ra Internet trực tiếp (DIA)</h2>
          <p>
            Router biên của mỗi site ra Internet ngay tại chỗ qua đường Internet (mất cổng Internet thì qua LTE), NAT địa chỉ LAN thành địa chỉ
            của router trên nhà mạng; lưu lượng giữa các site vẫn theo định tuyến nền và chính sách SD-WAN. Đích thử: máy chủ công cộng mô phỏng
            <span className="mono"> {internet.target}</span> trên nút <span className="mono">{internet.node}</span>.
          </p>
        </div>
        <button type="button" className="btn btn-sm" disabled={busy} onClick={run}><Icon name="search" size={14} /> {busy ? 'Đang kiểm tra...' : 'Kiểm tra'}</button>
      </div>
      {res ? (
        <Table columns={['Site', 'Ra Internet qua', 'Cổng ra', 'Độ trễ (RTT)', 'Mất gói', 'Kết quả']} empty="Không có site">
          {res.results.map((r) => (
            <tr key={r.site}>
              <td><b>{r.site}</b> <span className="muted small">{r.router}</span></td>
              <td>{r.wan ? WAN_LABELS[r.wan] ?? r.wan : <span className="muted">không có đường</span>}</td>
              <td className="mono small">{r.via ?? '—'}</td>
              <td>{ms(r.latency)}</td>
              <td>{r.sent ? `${r.loss}%` : '—'}</td>
              <td className="nowrap" title={r.error ?? ''}><span className={'dot ' + (r.ok ? 'dot-up' : 'dot-down')} />{r.ok ? 'Ra Internet được' : 'Không ra được Internet'}</td>
            </tr>
          ))}
        </Table>
      ) : (
        <div className="card-body"><EmptyState title="Chưa kiểm tra" hint="Bấm Kiểm tra để ping thật từ router biên của mọi site tới Internet (qua NAT)." /></div>
      )}
    </div>
  )
}
