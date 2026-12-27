import EmptyState from '../../../components/ui/EmptyState'
import { ErrorList } from '../../../components/network/LabFrame'
import { getQos, usePoll } from '../../../api/lab'
import { fmtBytes } from '../../../utils/format'
import { WAN_LABELS } from '../../../utils/sdwan'
import { Table } from '../SdwanTable'

// SD-WAN › QoS đường WAN: hàng đợi ưu tiên theo DSCP trên đường hầm, gói / byte / gói bị bỏ của từng lớp
export default function SdwanQos({ routerIn }) {
  const [{ data, error }] = usePoll(getQos, true, 5000)
  if (!data) return <div className="card">{error ? <EmptyState title="Không đọc được QoS" hint={error} /> : <EmptyState title="Đang tải..." />}</div>
  const tunnels = data.tunnels.filter((t) => routerIn(t.router))
  return (
    <>
      {error && <p className="small" style={{ color: 'var(--danger)' }}>Lần đọc gần nhất lỗi: {error}</p>}
      <ErrorList errors={data.errors} />
      <div className="card">
        <div className="card-head">
          <div>
            <h2>Lớp dịch vụ</h2>
            <p>Mỗi đường hầm WAN có băng thông khai báo được chia lớp theo DSCP (HTB, mỗi lớp fq_codel); tổng đặt 95 % băng thông đường để hàng đợi nằm ở router, nơi phân lớp được. Thoại luôn đi trước khi đường nghẽn. Trong mỗi đường hầm, gói tới từng site có lớp riêng với trần bằng băng thông nhỏ hơn của hai đầu, nên hàng đợi không dồn sang nhà mạng; tỉ lệ các lớp dưới đây tính trên lớp của site đó.</p>
          </div>
        </div>
        <Table columns={['Lớp', 'Tên', 'Bảo đảm', 'Tối đa']} empty="—">
          {data.classes.map((c) => (
            <tr key={c.id}>
              <td className="mono">1:{c.id}</td>
              <td>{c.name}</td>
              <td>{c.rate} %</td>
              <td>{c.ceil} %</td>
            </tr>
          ))}
        </Table>
      </div>
      <div className="card">
        <div className="card-head"><div><h2>Đường hầm có QoS</h2><p>Số liệu đọc thẳng từ tc trên router, tự cập nhật mỗi 5 giây.</p></div></div>
        {tunnels.length ? (
          <Table columns={['Router', 'Đường', 'Băng thông', ...data.classes.map((c) => c.name.split(' (')[0]), 'Gói bị bỏ']} empty="—">
            {tunnels.map((t) => {
              const dropped = Object.values(t.classes ?? {}).reduce((a, c) => a + (c.dropped ?? 0), 0)
              return (
                <tr key={`${t.router}-${t.dev}`}>
                  <td><b>{t.router}</b> <span className="mono small muted">{t.dev}</span></td>
                  <td>{WAN_LABELS[t.wan] ?? t.wan}{!t.ok && <span className="badge badge-danger" style={{ marginLeft: 6 }}>lỗi</span>}</td>
                  <td className="nowrap">{t.bw} Mbps <span className="muted small">(đặt {t.rate})</span></td>
                  {data.classes.map((c) => {
                    const s = t.classes?.[c.id]
                    return <td key={c.id} className="small nowrap">{s ? `${(s.packets ?? 0).toLocaleString('vi-VN')} gói · ${fmtBytes(s.bytes)}` : '—'}</td>
                  })}
                  <td className="num">{dropped.toLocaleString('vi-VN')}</td>
                </tr>
              )
            })}
          </Table>
        ) : (
          <EmptyState title="Chưa có đường hầm nào có QoS" hint="QoS chỉ đặt trên đường WAN có khai báo băng thông (bw) trong file sơ đồ." />
        )}
      </div>
      <SiteLimits tunnels={tunnels} />
    </>
  )
}

// Bảng giới hạn theo site đích trên từng đường hầm: bảo đảm, tối đa, gói / byte / gói bị bỏ của lớp site đó
function SiteLimits({ tunnels }) {
  const rows = tunnels.flatMap((t) => (t.sites ?? []).map((s) => ({ ...s, router: t.router, dev: t.dev, wan: t.wan })))
  return (
    <div className="card">
      <div className="card-head">
        <div>
          <h2>Giới hạn theo site đích</h2>
          <p>Tối đa = 95 % băng thông nhỏ hơn của hai đầu đường hầm; bảo đảm chia theo tỉ lệ để tổng không vượt lớp cha, chừa 5 % cho gói không thuộc site nào.</p>
        </div>
      </div>
      {rows.length ? (
        <Table columns={['Router', 'Đường', 'Site đích', 'Bảo đảm', 'Tối đa', 'Đã gửi', 'Gói bị bỏ']} empty="—">
          {rows.map((r) => (
            <tr key={`${r.router}-${r.dev}-${r.site}`}>
              <td><b>{r.router}</b> <span className="mono small muted">{r.dev}</span></td>
              <td>{WAN_LABELS[r.wan] ?? r.wan}</td>
              <td>{r.site}</td>
              <td className="nowrap">{r.rate} Mbps</td>
              <td className="nowrap">{r.ceil} Mbps</td>
              <td className="small nowrap">{(r.packets ?? 0).toLocaleString('vi-VN')} gói · {fmtBytes(r.bytes ?? 0)}</td>
              <td className="num">{(r.dropped ?? 0).toLocaleString('vi-VN')}</td>
            </tr>
          ))}
        </Table>
      ) : (
        <EmptyState title="Chưa có giới hạn theo site" hint="Agent chưa chạy bản có giới hạn theo site, hoặc đường hầm chưa có site đích khai báo băng thông." />
      )}
    </div>
  )
}
