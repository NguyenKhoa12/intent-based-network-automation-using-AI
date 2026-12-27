import { useState } from 'react'
import { Link } from 'react-router-dom'
import Avatar from '../../../components/ui/Avatar'
import Modal from '../../../components/ui/Modal'
import { ALERT_SEVERITY } from '../../../api/nms'
import { fmtAgo, fmtDuration, fmtTime } from '../../../utils/format'
import { alertState, handlerOf, incidentState, ownerAlert } from './status'

// Giây -> chuỗi thời gian
const ts = (sec) => fmtTime(sec * 1000)
// Giây -> giờ:phút:giây
const clock = (sec) => new Date(sec * 1000).toLocaleTimeString('vi-VN')
// Giây -> ngày
const day = (sec) => new Date(sec * 1000).toLocaleDateString('vi-VN')
// Thông tin mức độ của cảnh báo
const sevOf = (a) => ALERT_SEVERITY[a.severity] ?? ALERT_SEVERITY.warning
const SEV_ORDER = ['critical', 'warning', 'info']
const MAX_IDS = 20

// Giá trị trong phần dữ liệu kỹ thuật của cảnh báo, đối tượng / mảng in dạng JSON
function detailValue(v) {
  if (v === null || v === undefined || v === '') return '—'
  if (typeof v === 'object') return JSON.stringify(v)
  return String(v)
}

// Đếm cảnh báo theo nhãn, giữ thứ tự xuất hiện: [[nhãn, số], ...]
function countBy(list, key) {
  const m = new Map()
  list.forEach((a) => m.set(key(a), (m.get(key(a)) ?? 0) + 1))
  return [...m]
}

// Một dòng của bảng diễn biến: thời điểm, mã, mức độ, loại, nội dung, lúc hết
function TimelineRow({ a, start, isRoot }) {
  const sev = sevOf(a)
  const where = a.device ?? (a.link ? a.link.replace('|', '–') : null)
  const otherDay = day(a.time) !== day(start)
  return (
    <tr className={isRoot ? 'is-root' : undefined}>
      <td className="nowrap" title={ts(a.time)}>
        <div>{clock(a.time)}</div>
        <div className="small muted">
          {otherDay ? `${day(a.time)} · ` : ''}{a.time > start ? `+${fmtDuration((a.time - start) * 1000)}` : 'mở đầu'}
        </div>
      </td>
      <td className="nowrap">
        <div className="mono">#{a.id}</div>
        {isRoot ? <span className="badge badge-primary">Gốc</span> : <span className="small muted">Hệ quả</span>}
      </td>
      <td className="nowrap"><span className={'badge ' + sev.badge}>{sev.label}</span></td>
      <td className="nowrap"><span className="badge">{a.kind_label}</span></td>
      <td className="incident-msg">
        <div style={{ fontWeight: isRoot ? 600 : 400 }}>{a.message}</div>
        <div className="small muted">
          nguồn <span className="mono">{a.source}</span>
          {where && <> · <span className="mono">{where}</span></>}
        </div>
      </td>
      <td className="nowrap" title={a.resolved_at ? ts(a.resolved_at) : undefined}>
        {a.resolved_at ? (
          <>
            <div>{clock(a.resolved_at)}</div>
            <div className="small muted">kéo dài {fmtDuration((a.resolved_at - a.time) * 1000)}</div>
          </>
        ) : (
          <>
            <span className={'badge ' + alertState(a).badge}>{alertState(a).label}</span>
            {handlerOf(a) && <div className="small muted">{handlerOf(a)}</div>}
          </>
        )}
      </td>
    </tr>
  )
}

// Hộp chi tiết một sự cố đã gom: tổng quan theo từng mục, bảng diễn biến từng cảnh báo, dữ liệu kỹ thuật của cảnh báo gốc
export default function IncidentModal({ incident: i, onClose }) {
  const root = i.root
  const all = [root, ...i.children].sort((a, b) => a.time - b.time || a.id - b.id)
  const bySev = SEV_ORDER.map((s) => [ALERT_SEVERITY[s].label, all.filter((a) => (a.severity ?? 'warning') === s).length]).filter(([, n]) => n > 0)
  const byKind = countBy(all, (a) => a.kind_label)
  const open = i.status === 'open'
  const [now] = useState(() => Date.now() / 1000)
  const detail = root.detail && typeof root.detail === 'object' ? Object.entries(root.detail) : []
  const sev = sevOf(root)
  const state = incidentState(i)
  const owner = ownerAlert(i)
  const devLink = (d) => `/network/devices?${i.network ? `network=${encodeURIComponent(i.network)}&` : ''}device=${encodeURIComponent(d)}`

  return (
    <Modal title={`Sự cố #${i.id}`} onClose={onClose} wide="xl">
      <div className="modal-body">
        <h3 className="incident-sec">Tổng quan</h3>
        <dl className="kv small">
          <dt>Tình trạng</dt>
          <dd><span className={'badge ' + state.badge}>{state.label}</span></dd>
          <dt>Loại cảnh báo</dt>
          <dd><span className="badge">{root.kind_label}</span></dd>
          <dt>Mức độ</dt>
          <dd><span className={'badge ' + sev.badge}>{sev.label}</span></dd>
          <dt>Nội dung</dt>
          <dd style={{ fontWeight: 600 }}>{root.message}</dd>
          <dt>Cảnh báo gốc</dt>
          <dd><span className="mono">#{root.id}</span> · nguồn <span className="mono">{root.source}</span></dd>
          <dt>Bắt đầu</dt>
          <dd>{ts(i.start)} ({fmtAgo(i.start * 1000)})</dd>
          <dt>{open ? 'Đã kéo dài' : 'Kết thúc'}</dt>
          <dd>{open ? `${fmtDuration((now - i.start) * 1000)}, vẫn còn cảnh báo chưa xử lý xong` : `${ts(i.end)} — kéo dài ${fmtDuration((i.end - i.start) * 1000)}`}</dd>
          <dt>Số cảnh báo</dt>
          <dd>
            {all.length} cảnh báo:{' '}
            {all.slice(0, MAX_IDS).map((a, k) => (
              <span key={a.id}>{k > 0 && ', '}<span className="mono">#{a.id}</span>{a.id === root.id && ' (gốc)'}</span>
            ))}
            {all.length > MAX_IDS && ` … và ${all.length - MAX_IDS} cảnh báo khác`}
          </dd>
          {all.length > 1 && (
            <>
              <dt>Theo mức độ</dt>
              <dd>{bySev.map(([l, n]) => `${l} ×${n}`).join(', ')}</dd>
              <dt>Theo loại</dt>
              <dd>{byKind.map(([l, n]) => `${l} ×${n}`).join(', ')}</dd>
            </>
          )}
          <dt>Thiết bị liên quan</dt>
          <dd>
            {i.devices.length ? i.devices.map((d, k) => (
              <span key={d}>{k > 0 && ', '}<Link className="mono" to={devLink(d)}>{d}</Link></span>
            )) : <span className="muted">Không xác định được (cảnh báo không gắn thiết bị)</span>}
          </dd>
          {root.site && <><dt>Chi nhánh</dt><dd>{root.site}</dd></>}
          <dt>Người xử lý</dt>
          <dd>
            {owner ? (
              <span className="user-chip">
                <Avatar username={handlerOf(owner)} size="xs" /> {handlerOf(owner)}
                {!owner.assignee && owner.ack_at && <span className="muted"> (xác nhận lúc {ts(owner.ack_at)})</span>}
                {owner.id !== root.id && <span className="muted"> · ở cảnh báo #{owner.id}</span>}
              </span>
            ) : <span className="muted">Chưa ai được giao hoặc xác nhận</span>}
          </dd>
          {root.notes?.length > 0 && <><dt>Ghi chú</dt><dd>{root.notes.length} ghi chú ở cảnh báo gốc</dd></>}
        </dl>

        <h3 className="incident-sec">Diễn biến <span className="muted">({all.length} cảnh báo theo thời gian)</span></h3>
        <div className="table-wrap incident-table">
          <table className="table">
            <thead>
              <tr><th>Thời điểm</th><th>Mã</th><th>Mức độ</th><th>Loại cảnh báo</th><th>Nội dung</th><th>Kết thúc</th></tr>
            </thead>
            <tbody>
              {all.map((a) => <TimelineRow key={a.id} a={a} start={i.start} isRoot={a.id === root.id} />)}
            </tbody>
          </table>
        </div>
        <p className="small muted" style={{ margin: '8px 0 0' }}>
          Cảnh báo gốc được chọn theo tầng sự cố (mất liên kết / thiết bị trước, rồi lệch cấu hình, SD-WAN, kiểm chứng, lưu lượng...)
          và luật kết hợp học từ các sự cố cũ; các cảnh báo còn lại xảy ra gần đó về thời gian và vị trí nên được coi là hệ quả.
        </p>

        {detail.length > 0 && (
          <details className="mt small">
            <summary>Dữ liệu kỹ thuật của cảnh báo gốc</summary>
            <dl className="kv" style={{ marginTop: 8 }}>
              {detail.map(([k, v]) => (
                <div key={k} style={{ display: 'contents' }}><dt className="mono">{k}</dt><dd className="mono">{detailValue(v)}</dd></div>
              ))}
            </dl>
          </details>
        )}
      </div>
      <div className="modal-foot">
        <Link className="btn btn-ghost" to="/monitor/alerts" state={{ alert: root }}>Xử lý cảnh báo gốc #{root.id}</Link>
        <button type="button" className="btn" onClick={onClose}>Đóng</button>
      </div>
    </Modal>
  )
}
