import { Link } from 'react-router-dom'
import EmptyState from '../../../components/ui/EmptyState'
import { liveHostPorts } from '../../../api/useLive'
import { netLink } from '../../../config/site'
import { nameWithTech } from '../../../utils/devices'
import { fmtBytes, fmtNum } from '../../../utils/format'
import { Table } from '../../sdwan/SdwanTable'
import { PRIORITY } from './priority'

const COLUMNS = ['Mức ưu tiên', 'Dành cho', 'Đang gửi (Mbps)', 'Đã gửi', 'Gói bị bỏ', 'Bỏ thêm từ lúc mở trang']
const ORDER = ['high', null, 'low']

// Một hàng đợi trong một lần đọc
const find = (snap, port, queue) => snap?.ports.find((p) => p.port === port)?.queues.find((q) => q.queue === queue)

// Tab Hàng đợi ưu tiên: byte đã gửi và gói bị bỏ của từng mức trên cổng đường lên
export default function QueueRates({ v, queues }) {
  const { first, prev, now, error } = queues
  if (!now) return <div className="card"><EmptyState title={error ? 'Không đọc được hàng đợi' : 'Đang tải...'} hint={error} /></div>
  const at = liveHostPorts(v.liveData)
  const ports = now.ports.filter((p) => !v.nodeIn || v.nodeIn(p.switch))
  const rate = (port, q) => {
    const old = find(prev, port, q.queue)
    return old && q.bytes >= old.bytes && now.time > prev.time ? ((q.bytes - old.bytes) * 8) / 1e6 / (now.time - prev.time) : null
  }
  if (!ports.length) {
    return <div className="card"><EmptyState title="Chưa có hàng đợi ưu tiên nào" hint="Switch chỉ chia hàng đợi khi có intent đặt ưu tiên cao / thấp hoặc bảo đảm băng thông đang bật, ví dụ “Ưu tiên thấp cho h57”." /></div>
  }
  return (
    <>
      {error && <div className="msg msg-error" style={{ marginBottom: 12 }}>Lần đọc gần nhất lỗi: {error}</div>}
      {ports.map((p) => (
        <div className="card" key={p.port}>
          <div className="card-head">
            <div>
              <h2>{nameWithTech(v.names, p.switch)}, cổng {p.port}</h2>
              <p>Chiều từ switch này lên tầng trên, tối đa {now.max_mbps} Mbps. Khi đường đầy, mức cao được gửi trước, mức thấp nhường các mức còn lại.</p>
            </div>
          </div>
          {p.error && <div className="msg msg-error">{p.error}</div>}
          <Table columns={COLUMNS} empty="Không đọc được hàng đợi">
            {[...p.queues].sort((a, b) => ORDER.indexOf(a.priority) - ORDER.indexOf(b.priority)).map((q) => {
              const level = PRIORITY[q.priority ?? 'normal']
              const it = v.intents.find((i) => i.id === q.intent)
              const mine = (it?.params.hosts ?? []).filter((h) => at[h]?.switch === p.switch)
              const old = find(first, p.port, q.queue)
              const more = q.dropped != null && old?.dropped != null ? q.dropped - old.dropped : null
              return (
                <tr key={q.queue}>
                  <td><span className={'badge ' + (level?.badge ?? '')}>{level?.label ?? 'Không rõ'}</span>{q.min ? <span className="small muted"> bảo đảm {q.min} Mbps</span> : null}</td>
                  <td>{q.intent ? <>{mine.map((h) => nameWithTech(v.names, h)).join(', ') || 'Máy của intent'} <Link className="small" to={netLink('/policy/intents', v.netParam)}>#{q.intent}</Link></> : 'Mọi lưu lượng còn lại'}</td>
                  <td className="num">{fmtNum(rate(p.port, q))}</td>
                  <td className="num">{q.bytes == null ? '—' : fmtBytes(q.bytes)}</td>
                  <td className="num">{q.dropped == null ? '—' : q.dropped.toLocaleString('vi-VN')}</td>
                  <td className="num">{more == null || more < 0 ? '—' : more.toLocaleString('vi-VN')}</td>
                </tr>
              )
            })}
          </Table>
        </div>
      ))}
      <p className="small muted rate-note">Đọc thẳng bộ đếm hàng đợi (tc) của switch mỗi 5 giây. Bộ đếm bắt đầu lại từ 0 mỗi khi thêm, sửa hoặc tắt intent QoS. Gói chỉ bị bỏ khi hàng đợi đầy, lúc đường lên không tắc thì các mức chạy như nhau.</p>
    </>
  )
}
