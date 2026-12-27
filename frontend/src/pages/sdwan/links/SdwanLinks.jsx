import { useState } from 'react'
import Icon from '../../../components/ui/Icon'
import { toast } from '../../../components/ui/toast'
import { setLink } from '../../../api/control'
import { refreshIntents } from '../../../api/intents'
import { measureWan } from '../../../api/sdwan'
import { fmtTime } from '../../../utils/format'
import { linkStatus, mosText, ms, sec, shapingText } from '../sdwanFormat'
import { Table } from '../SdwanTable'
import DiaCard from './DiaCard'
import ImpairModal from './ImpairModal'

// Bảng đường WAN và chất lượng
export default function SdwanLinks({ data, reload, allLinks, linkIn, canControl }) {
  const [impair, setImpair] = useState(null)
  const [busy, setBusy] = useState('')
  const pairs = (data.pairs ?? []).filter((x) => linkIn(x.link))

  const measure = async () => {
    setBusy('measure')
    try {
      const r = await measureWan()
      const sw = r.evaluate?.switched
      toast(sw ? `Đã đo (${r.duration_ms} ms) và chuyển đường cho ${sw} chính sách` : `Đã đo SLA ${r.results.length} đường (${r.duration_ms} ms)`)
      reload()
      refreshIntents()
    } catch (e) {
      toast(e.message, 'error')
    }
    setBusy('')
  }
  const toggleLink = async (l) => {
    const up = l.link_up === false
    setBusy(`${l.router}-${l.switch}`)
    try {
      await setLink(l.router, l.switch, up)
      toast(up ? `Đã bật lại ${l.label} của ${l.site}` : `Đã tắt ${l.label} của ${l.site} — vòng SD-WAN sẽ chuyển đường`, up ? 'success' : 'warning')
      reload()
    } catch (e) {
      toast(e.message, 'error')
    }
    setBusy('')
  }

  return (
    <>
      <div className="card">
        <div className="card-head">
          <div>
            <h2>Đường WAN</h2>
            <p>SLA đo bằng ping thật từ router chi nhánh tới router trụ sở trên chính đường đó (RTT, jitter = độ lệch RTT). Giả lập đường kém hoặc tắt liên kết để thử chuyển đường.</p>
          </div>
          {canControl && <button type="button" className="btn btn-sm" disabled={!!busy} onClick={measure}><Icon name="search" size={14} /> {busy === 'measure' ? 'Đang đo...' : 'Đo ngay'}</button>}
        </div>
        <Table columns={['Site', 'Đường', 'Trạng thái', 'Độ trễ (RTT)', 'Jitter', 'Mất gói', 'MOS thoại', 'Đang đặt trên đường', 'Đo lúc', 'Liên kết', '']} empty="Chưa có đường WAN">
          {allLinks.map((l) => {
            const st = linkStatus(l, l.hub)
            return (
              <tr key={`${l.site}-${l.wan}`}>
                <td><b>{l.site}</b>{l.hub && <div className="muted small">trụ sở</div>}</td>
                <td>{l.label}</td>
                <td className="nowrap"><span className={'dot ' + st.dot} />{st.text}</td>
                <td>{l.hub ? <span className="muted small">đo qua chi nhánh</span> : ms(l.last?.latency)}</td>
                <td>{l.hub ? '' : ms(l.last?.jitter)}</td>
                <td>{l.hub || !l.last ? '' : `${l.last.loss}%`}</td>
                <td>{l.hub ? '' : mosText(l.last?.mos)}</td>
                <td className="small">{shapingText(l.last?.shaping)}</td>
                <td className="small nowrap">{l.last ? fmtTime(sec(l.last.time)) : '—'}</td>
                <td>
                  <button
                    type="button"
                    role="switch"
                    aria-checked={l.link_up !== false}
                    aria-label={`Bật/tắt ${l.label} của ${l.site}`}
                    className={'switch sm' + (l.link_up !== false ? ' on' : '')}
                    disabled={!canControl || !l.switch || !!busy}
                    onClick={() => toggleLink(l)}
                  >
                    <span className="switch-thumb" />
                  </button>
                </td>
                <td>
                  <button type="button" className="btn btn-ghost btn-sm" disabled={!canControl} onClick={() => setImpair({ site: l.site, link: l })}>Giả lập</button>
                </td>
              </tr>
            )
          })}
        </Table>
      </div>
      <div className="card">
        <div className="card-head">
          <div>
            <h2>Đường giữa hai chi nhánh</h2>
            <p>Đo khi có chính sách dùng tới (như đường hầm theo nhu cầu giữa hai chi nhánh): ping thật giữa router hai chi nhánh qua nhà mạng chung, RTT gồm cả hai đoạn chi nhánh – nhà mạng.</p>
          </div>
        </div>
        <Table columns={['Cặp site', 'Đường', 'Trạng thái', 'Độ trễ (RTT)', 'Jitter', 'Mất gói', 'MOS thoại', 'Đo lúc']} empty="Chưa có chính sách nào giữa hai chi nhánh">
          {pairs.map((x) => (
            <tr key={`${x.link}-${x.wan}`}>
              <td className="nowrap"><b>{x.label}</b></td>
              <td>{x.wan_label}</td>
              <td className="nowrap"><span className={'dot ' + (x.last.up ? 'dot-up' : 'dot-down')} />{x.last.up ? 'Hoạt động' : 'Mất kết nối'}</td>
              <td>{ms(x.last.latency)}</td>
              <td>{ms(x.last.jitter)}</td>
              <td>{`${x.last.loss}%`}</td>
              <td>{mosText(x.last.mos)}</td>
              <td className="small nowrap">{fmtTime(sec(x.last.time))}</td>
            </tr>
          ))}
        </Table>
      </div>
      {data.internet && <DiaCard internet={data.internet} />}
      {impair && <ImpairModal site={impair.site} link={impair.link} onClose={() => setImpair(null)} onDone={reload} />}
    </>
  )
}
