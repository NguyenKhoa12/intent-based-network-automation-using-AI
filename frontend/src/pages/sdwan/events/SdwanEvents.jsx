import Icon from '../../../components/ui/Icon'
import { toast } from '../../../components/ui/toast'
import { listWanEvents } from '../../../api/sdwan'
import { downloadCsv, fmtTime } from '../../../utils/format'
import { APP_LABELS as APP, linkLabel, pathLabel } from '../../../utils/sdwan'
import { sec } from '../sdwanFormat'
import { Table } from '../SdwanTable'

// Lịch sử chuyển đường SD-WAN
export default function SdwanEvents({ data, linkIn }) {
  const events = (data.events ?? []).filter((e) => linkIn(e.site))

  const exportEvents = async () => {
    try {
      const { events } = await listWanEvents(5000)
      downloadCsv(
        'chuyen-duong-sdwan.csv',
        ['Thời gian', 'Cặp site', 'Ứng dụng', 'Từ', 'Sang', 'Lý do', 'Phát hiện lúc', 'Phát hiện → chuyển xong (giây)', 'Áp dụng (ms)', 'Kết quả', 'Quyết định bởi'],
        events.filter((e) => linkIn(e.site)).map((e) => [fmtTime(sec(e.time)), e.label ?? linkLabel(e.site, data.hub), APP[e.app] ?? e.app, pathLabel(e.from_wan), pathLabel(e.to_wan), e.reason,
          fmtTime(sec(e.detected_at)), e.outage_s ?? '', e.apply_ms ?? '', e.result === 'ok' ? 'Thành công' : `Lỗi: ${e.detail}`, e.chooser === 'ml' ? 'Học máy (SW01)' : 'Luật']),
      )
    } catch (e) {
      toast(e.message, 'error')
    }
  }

  return (
    <div className="card">
      <div className="card-head">
        <div>
          <h2>Sự kiện chuyển đường</h2>
          <p>Mỗi lần vòng SD-WAN đổi đường (hoặc rút / thêm đường của nhóm chia tải) cho một chính sách ở một cặp site. "Phát hiện → chuyển xong": từ lần đo đầu tiên thấy sự cố tới lúc luật mới đã lên router.</p>
        </div>
        <button type="button" className="btn btn-ghost btn-sm" disabled={!events.length} onClick={exportEvents}><Icon name="download" size={14} /> Xuất CSV</button>
      </div>
      <Table columns={['Thời gian', 'Cặp site', 'Ứng dụng', 'Từ → sang', 'Lý do', 'Phát hiện → chuyển xong', 'Áp dụng', 'Kết quả', 'Quyết định bởi']} empty="Chưa có lần chuyển đường nào — thử giả lập MPLS kém ở SD-WAN › Đường WAN">
        {events.map((e) => (
          <tr key={e.id}>
            <td className="nowrap small">{fmtTime(sec(e.time))}</td>
            <td className="nowrap">{e.label ?? linkLabel(e.site, data.hub)}</td>
            <td>{APP[e.app] ?? e.app}</td>
            <td className="nowrap">{pathLabel(e.from_wan)} → <b>{pathLabel(e.to_wan)}</b></td>
            <td className="small muted">{e.reason}</td>
            <td className="nowrap">{e.outage_s == null ? <span className="muted small">quay về</span> : `${e.outage_s} giây`}</td>
            <td className="nowrap">{e.apply_ms == null ? '—' : `${e.apply_ms} ms`}</td>
            <td><span className={'badge ' + (e.result === 'ok' ? 'badge-success' : 'badge-danger')} title={e.detail ?? ''}>{e.result === 'ok' ? 'Thành công' : 'Lỗi'}</span></td>
            <td className="small">{e.chooser === 'ml' ? <span className="ai-tag" style={{ marginLeft: 0 }}>Học máy · SW01</span> : 'Luật'}</td>
          </tr>
        ))}
      </Table>
    </div>
  )
}
