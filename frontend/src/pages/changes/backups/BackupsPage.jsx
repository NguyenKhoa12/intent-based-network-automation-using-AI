import { useCallback, useEffect, useState } from 'react'
import TablePage from '../../../components/ui/TablePage'
import Modal from '../../../components/ui/Modal'
import Icon from '../../../components/ui/Icon'
import { toast } from '../../../components/ui/toast'
import { BACKUP_CAUSE_BADGE, backupVersions, diffBackups, downloadFile, getBackup, listBackups, runBackup } from '../../../api/nms'
import { fmtAgo, fmtTime } from '../../../utils/format'
import NetworkGate from '../../../components/network/NetworkGate'
import { useNetworkView } from '../../../data/useNetworkView'

const KIND = { switch: 'Switch', router: 'Router', host: 'Host' }
const TRIGGER = { periodic: 'Định kỳ', manual: 'Bấm tay', deploy: 'Sau triển khai', assurance: 'Sau tự khắc phục', sdwan: 'Sau chuyển đường' }
// Giây -> chuỗi thời gian
const ts = (sec) => fmtTime(sec * 1000)

// Hiện phần khác nhau giữa hai bản cấu hình (dòng thêm xanh, bỏ đỏ)
function DiffView({ lines }) {
  return (
    <pre className="mono small" style={{ maxHeight: 420, overflow: 'auto', margin: 0, padding: 10, background: 'var(--surface-2)', borderRadius: 8 }}>
      {lines.map((l, k) => {
        const color = l.startsWith('+') && !l.startsWith('+++') ? 'var(--success)' : l.startsWith('-') && !l.startsWith('---') ? 'var(--danger)' : l.startsWith('@@') ? 'var(--primary-text)' : undefined
        return <div key={k} style={{ color, whiteSpace: 'pre-wrap' }}>{l || ' '}</div>
      })}
    </pre>
  )
}

// Hộp các phiên bản sao lưu của thiết bị, chọn hai bản để so sánh
function VersionsModal({ networkKey, device, onClose }) {
  const [items, setItems] = useState(null)
  const [picked, setPicked] = useState([])
  const [shown, setShown] = useState(null)
  useEffect(() => {
    backupVersions(networkKey, device).then((d) => {
      setItems(d.items)
      if (d.items.length >= 2) setPicked([d.items[1].id, d.items[0].id])
      else if (d.items.length) setPicked([d.items[0].id])
    }, (e) => toast(e.message, 'error'))
  }, [networkKey, device])
  const toggle = (id) => setPicked((p) => (p.includes(id) ? p.filter((x) => x !== id) : [...p.slice(-1), id]))
  const compare = () => diffBackups(picked[0], picked[1]).then((d) => setShown({ kind: 'diff', data: d }), (e) => toast(e.message, 'error'))
  const view = (id) => getBackup(id).then((d) => setShown({ kind: 'config', data: d }), (e) => toast(e.message, 'error'))
  return (
    <Modal title={`Cấu hình ${device}`} onClose={onClose} wide>
      <div className="modal-body">
        {!items ? <p className="muted">Đang tải...</p> : (
          <div className="table-wrap" style={{ maxHeight: 240, overflow: 'auto' }}>
            <table className="table">
              <thead><tr><th>So</th><th>Lúc</th><th>Nguồn gốc</th><th>Thay đổi</th><th>Lần chụp</th><th /></tr></thead>
              <tbody>
                {items.map((v) => (
                  <tr key={v.id}>
                    <td><input type="checkbox" aria-label={`Chọn bản #${v.id}`} checked={picked.includes(v.id)} onChange={() => toggle(v.id)} /></td>
                    <td className="small nowrap">{ts(v.time)}<div className="muted">#{v.id}</div></td>
                    <td><span className={'badge ' + (BACKUP_CAUSE_BADGE[v.cause] ?? '')}>{v.cause_label}</span>{v.note && <div className="muted small">{v.note}</div>}</td>
                    <td className="small">{v.cause === 'first' ? `${v.added} dòng` : <><span style={{ color: 'var(--success)' }}>+{v.added}</span> / <span style={{ color: 'var(--danger)' }}>−{v.removed}</span></>}</td>
                    <td className="small">{TRIGGER[v.trigger] ?? v.trigger}{v.username ? ` (${v.username})` : ''}</td>
                    <td className="row-actions">
                      <button type="button" className="btn btn-ghost btn-sm" onClick={() => view(v.id)}>Xem</button>
                      <button type="button" className="icon-btn" title="Tải .txt" aria-label={`Tải bản #${v.id}`} onClick={() => downloadFile(`/api/backups/${v.id}/download`, `${device}.txt`).catch((e) => toast(e.message, 'error'))}><Icon name="download" size={16} /></button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
        {shown?.kind === 'diff' && (
          <div style={{ marginTop: 12 }}>
            <p className="small">So #{shown.data.a.id} ({ts(shown.data.a.time)}) → #{shown.data.b.id} ({ts(shown.data.b.time)}): <b style={{ color: 'var(--success)' }}>+{shown.data.added}</b> / <b style={{ color: 'var(--danger)' }}>−{shown.data.removed}</b> dòng</p>
            {shown.data.lines.length ? <DiffView lines={shown.data.lines} /> : <p className="muted small">Hai bản giống nhau.</p>}
          </div>
        )}
        {shown?.kind === 'config' && (
          <div style={{ marginTop: 12 }}>
            <p className="small">Bản #{shown.data.id} lúc {ts(shown.data.time)} — {shown.data.cause_label}</p>
            <DiffView lines={shown.data.config.split('\n')} />
          </div>
        )}
      </div>
      <div className="modal-foot">
        <button type="button" className="btn btn-ghost" disabled={picked.length !== 2} onClick={compare}>So sánh 2 bản đã chọn</button>
        <button type="button" className="btn" onClick={onClose}>Đóng</button>
      </div>
    </Modal>
  )
}

// Danh sách thiết bị có sao lưu cấu hình, lọc theo loại và thay đổi lạ
function Backups({ top, networkKey, isRunning, canControl, nodeIn, nodeSites = {} }) {
  const [data, setData] = useState(null)
  const [error, setError] = useState('')
  const [kind, setKind] = useState('')
  const [onlyUnknown, setOnlyUnknown] = useState(false)
  const [busy, setBusy] = useState(false)
  const [viewing, setViewing] = useState(null)

  const load = useCallback(() => listBackups(networkKey).then((d) => { setData(d); setError('') }, (e) => setError(e.message)), [networkKey])
  useEffect(() => {
    load()
    const t = setInterval(load, 30000)
    return () => clearInterval(t)
  }, [load])

  const runNow = async () => {
    setBusy(true)
    try {
      const r = await runBackup()
      toast(`Đã đọc ${r.devices} thiết bị: ${r.new} bản đầu, ${r.changed} thay đổi${r.unknown ? `, ${r.unknown} ngoài hệ thống` : ''} (${r.duration_ms} ms)`, r.unknown ? 'warning' : 'success')
      load()
    } catch (e) {
      toast(e.message, 'error')
    }
    setBusy(false)
  }
  const items = (data?.items ?? [])
    .filter((d) => (!kind || d.kind === kind) && (!onlyUnknown || d.unknown > 0) && (!nodeIn || nodeIn(d.device)))
    .sort((a, b) => (b.last.cause === 'unknown') - (a.last.cause === 'unknown') || b.last.time - a.last.time || a.device.localeCompare(b.device))
  const rows = items.map((d) => [
    <span key="d">
      <button type="button" className="link-btn" onClick={() => setViewing(d.device)}><b>{d.device}</b></button>
      {nodeSites[d.device] && <div className="muted small">{nodeSites[d.device]}</div>}
    </span>,
    KIND[d.kind] ?? d.kind,
    d.versions,
    <span key="t" className="small nowrap" title={ts(d.last.time)}>{fmtAgo(d.last.time * 1000)}</span>,
    <span key="c"><span className={'badge ' + (BACKUP_CAUSE_BADGE[d.last.cause] ?? '')}>{d.last.cause_label}</span>{d.unknown > 0 && d.last.cause !== 'unknown' && <div className="small text-warn">{d.unknown} lần ngoài hệ thống</div>}</span>,
    <span key="x" className="small">{d.last.cause === 'first' ? '—' : <><span style={{ color: 'var(--success)' }}>+{d.last.added}</span> / <span style={{ color: 'var(--danger)' }}>−{d.last.removed}</span></>}</span>,
    <span key="s" className="small muted">{(d.last.size / 1024).toFixed(1).replace('.', ',')} KB</span>,
    <div key="a" className="row-actions">
      <button type="button" className="btn btn-ghost btn-sm" onClick={() => setViewing(d.device)}>Phiên bản</button>
      <button type="button" className="icon-btn" title="Tải bản mới nhất" aria-label={`Tải cấu hình ${d.device}`} onClick={() => downloadFile(`/api/backups/${d.last.id}/download`, `${d.device}.txt`).catch((e) => toast(e.message, 'error'))}><Icon name="download" size={16} /></button>
    </div>,
  ])
  const lr = data?.last_result
  return (
    <>
      <TablePage
        top={top}
        columns={['Thiết bị', 'Loại', 'Số phiên bản', 'Đổi lần cuối', 'Nguồn gốc', 'Dòng đổi', 'Cỡ', '']}
        rows={rows}
        filters={
          <>
            <select className="input" aria-label="Lọc loại" value={kind} onChange={(e) => setKind(e.target.value)}>
              <option value="">Mọi loại</option>
              {Object.entries(KIND).map(([k, l]) => <option key={k} value={k}>{l}</option>)}
            </select>
            <label className="check"><input type="checkbox" checked={onlyUnknown} onChange={(e) => setOnlyUnknown(e.target.checked)} /> Chỉ thiết bị bị đổi ngoài hệ thống</label>
          </>
        }
        extraActions={
          <>
            <button type="button" className="btn btn-ghost" disabled={!data?.items?.length} onClick={() => downloadFile(`/api/backups/download?network=${encodeURIComponent(networkKey)}`, 'cau-hinh.zip').catch((e) => toast(e.message, 'error'))}>
              <Icon name="download" size={16} /> Tải tất cả (.zip)
            </button>
            <button type="button" className="btn" disabled={!canControl || !isRunning || busy} title={isRunning ? undefined : 'Chỉ sao lưu được mạng đang chạy'} onClick={runNow}>
              <Icon name="database" size={16} /> {busy ? 'Đang đọc...' : 'Sao lưu ngay'}
            </button>
          </>
        }
        emptyTitle={error || (data ? 'Chưa có bản sao lưu nào' : 'Đang tải...')}
        emptyHint={isRunning ? 'Backend tự sao lưu mỗi 5 phút và ngay sau mỗi lần triển khai; bấm Sao lưu ngay để chụp liền.' : 'Mạng chưa chạy: backend sao lưu cấu hình thiết bị khi netlab-agent dựng xong mạng.'}
        note={
          <p>
            Vòng Assurance chỉ đối chiếu phần cấu hình do intent tạo; bản sao lưu chụp TOÀN BỘ cấu hình chạy thật (cổng, VLAN, trunk, QoS, STP,
            flow; địa chỉ, tuyến mọi bảng, ip rule, iptables, VXLAN), chỉ lưu khi khác bản trước và giữ {data?.keep ?? 50} phiên bản mỗi thiết bị.
            {data && ` Chu kỳ ${Math.round((data.interval || 0) / 60)} phút`}{lr ? ` · lần gần nhất ${fmtAgo(lr.time * 1000)}: ${lr.devices} thiết bị, ${lr.changed} thay đổi` : ''}.
            Thay đổi không có thao tác nào ghi nhật ký được đánh dấu "Ngoài hệ thống" và mở cảnh báo;
            chỉ có tuyến do BIRD học lại hoặc rút đi thì ghi "Định tuyến động", không mở cảnh báo. Đưa mạng về đúng ý định là việc của intent
            (quay lại phiên bản cấu hình intent), bản sao lưu dùng để truy vết và so sánh.
          </p>
        }
      />
      {viewing && <VersionsModal networkKey={networkKey} device={viewing} onClose={() => setViewing(null)} />}
    </>
  )
}

// Trang Sao lưu cấu hình
export default function BackupsPage() {
  const v = useNetworkView()
  if (!v.ready) return <NetworkGate view={v} />
  return <Backups key={v.key} networkKey={v.key} isRunning={v.isRunning} canControl={v.canControl} nodeIn={v.nodeIn} nodeSites={v.nodeSites} />
}
