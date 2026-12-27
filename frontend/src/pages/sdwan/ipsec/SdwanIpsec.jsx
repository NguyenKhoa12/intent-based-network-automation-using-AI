import { useState } from 'react'
import { Link } from 'react-router-dom'
import ConfirmModal from '../../../components/ui/ConfirmModal'
import EmptyState from '../../../components/ui/EmptyState'
import Icon from '../../../components/ui/Icon'
import { toast } from '../../../components/ui/toast'
import { ErrorList, StatGrid, StateBadge } from '../../../components/network/LabFrame'
import { getIpsec, rekeyIpsec, restoreCert, revokeCert, usePoll } from '../../../api/lab'
import { fmtBytes, fmtTime } from '../../../utils/format'
import { WAN_LABELS } from '../../../utils/sdwan'
import { Table } from '../SdwanTable'

// Trạng thái một cặp đường hầm: mã hóa / bị chặn vì thu hồi chứng thư / chưa mã hóa
function pairState(p) {
  if (p.encrypted) return { ok: true, text: 'Đang mã hóa' }
  if (p.blocked_by?.length) return { ok: false, text: `Bị chặn (thu hồi ${p.blocked_by.join(', ')})` }
  return { ok: false, warn: true, text: 'Chưa mã hóa' }
}

// SD-WAN › Mã hóa IPsec: chứng thư router do CA nội bộ cấp, SA từng cặp đường hầm, thu hồi / đổi khóa
export default function SdwanIpsec({ canControl, siteIn }) {
  const [{ data, error }, reload] = usePoll(getIpsec, true, 10000)
  const [busy, setBusy] = useState('')
  const [confirm, setConfirm] = useState(null)

  const run = async (key, fn, msg) => {
    setBusy(key)
    try {
      const r = await fn()
      toast(msg(r))
      reload()
    } catch (e) {
      toast(e.message, 'error')
    } finally {
      setBusy('')
    }
  }

  if (!data) return <div className="card">{error ? <EmptyState title="Không đọc được trạng thái IPsec" hint={error} /> : <EmptyState title="Đang tải..." />}</div>
  if (!data.enabled && !data.pairs) {
    return (
      <div className="card">
        <ErrorList errors={data.info?.errors} />
        <EmptyState title="Overlay chưa được mã hóa" hint="Xem lỗi ở trên." />
      </div>
    )
  }
  const pairs = data.pairs.filter((p) => siteIn(p.a_site) || siteIn(p.b_site))
  const certs = data.certs
  const enc = pairs.filter((p) => p.encrypted).length
  const packets = pairs.reduce((a, p) => a + (p.packets_ab ?? 0) + (p.packets_ba ?? 0), 0)
  return (
    <>
      {error && <p className="small" style={{ color: 'var(--danger)' }}>Lần đọc gần nhất lỗi: {error}</p>}
      <ErrorList errors={data.errors} />
      <StatGrid stats={[
        ['Cặp đường hầm mã hóa', `${enc}/${pairs.length}`, data.algorithm],
        ['Chứng thư bị thu hồi', certs.filter((c) => c.revoked).length, `trên ${certs.length} router`],
        ['Gói đã mã hóa', packets.toLocaleString('vi-VN'), 'cộng hai chiều mọi cặp, từ lần đổi khóa gần nhất'],
        ['Đổi khóa định kỳ', `${Math.round(data.rekey_s / 60)} phút`, `MTU đường hầm ${data.mtu}`],
      ]} />
      <div className="card">
        <div className="card-head">
          <div>
            <h2>Chứng thư router</h2>
            <p>CA nội bộ ({data.ca?.cn}) cấp chứng thư cho từng router biên; bộ điều khiển chỉ phát khóa cho router có chứng thư hợp lệ, chưa bị thu hồi. Thu hồi thì mọi đường hầm tới router đó bị chặn ngay (chính sách bắt buộc ESP vẫn giữ). Thu hồi và khôi phục qua bước phê duyệt như thay đổi intent.</p>
          </div>
          {canControl && (
            <button type="button" className="btn btn-sm" disabled={!!busy} onClick={() => run('rekey', rekeyIpsec, (r) => `Đã đổi khóa ${r.rekeyed} cặp đường hầm`)}>
              <Icon name="key" size={14} /> {busy === 'rekey' ? 'Đang đổi khóa...' : 'Đổi khóa ngay'}
            </button>
          )}
        </div>
        <Table columns={['Router', 'Chủ thể', 'Số sê-ri', 'Hết hạn', 'Xác minh', 'Trạng thái', '']} empty="Chưa cấp chứng thư">
          {certs.map((c) => (
            <tr key={c.router}>
              <td><b>{c.router}</b></td>
              <td className="mono small">{c.subject}</td>
              <td className="mono small">{c.serial}</td>
              <td className="small nowrap">{c.not_after}</td>
              <td><StateBadge ok={c.valid}>{c.valid ? 'Đúng CA' : 'Sai'}</StateBadge></td>
              <td><StateBadge ok={!c.revoked}>{c.revoked ? 'Đã thu hồi' : 'Còn hiệu lực'}</StateBadge></td>
              <td className="row-actions">
                {c.request ? (
                  <Link className="small nowrap" to="/changes/requests">Chờ duyệt {c.revoked ? 'khôi phục' : 'thu hồi'} #{c.request}</Link>
                ) : c.revoked ? (
                  <button type="button" className="btn btn-ghost btn-sm" disabled={!canControl || !!busy}
                    onClick={() => run(`c:${c.router}`, () => restoreCert(c.router), (r) => (r.pending
                      ? `Đã gửi yêu cầu #${r.request.id} khôi phục chứng thư ${c.router}, chờ duyệt; mạng chưa thay đổi`
                      : `Đã khôi phục ${c.router}: mã hóa lại ${r.restored?.length ?? 0} cặp`))}>
                    {busy === `c:${c.router}` ? '...' : 'Khôi phục'}
                  </button>
                ) : (
                  <button type="button" className="btn btn-ghost btn-sm" disabled={!canControl || !!busy} onClick={() => setConfirm(c.router)}>Thu hồi</button>
                )}
              </td>
            </tr>
          ))}
        </Table>
      </div>
      <div className="card">
        <div className="card-head">
          <div>
            <h2>Đường hầm mã hóa</h2>
            <p>ESP chế độ transport bọc gói GRE giữa hai IP WAN; mỗi chiều một SA riêng (SPI), chống phát lại. Số gói và dữ liệu tính từ lần đổi khóa gần nhất, lấy thẳng từ SA trong kernel router.</p>
          </div>
        </div>
        <Table columns={['Đường', 'Hai đầu', 'Trạng thái', 'SPI (A→B / B→A)', 'Đổi khóa', 'Gói A→B', 'Gói B→A', 'Dữ liệu']} empty="Không có cặp đường hầm">
          {pairs.map((p) => {
            const st = pairState(p)
            return (
              <tr key={`${p.wan}-${p.a}-${p.b}`}>
                <td>{WAN_LABELS[p.wan] ?? p.wan}</td>
                <td className="nowrap"><b>{p.a}</b> <span className="muted small">({p.a_site})</span> ↔ <b>{p.b}</b> <span className="muted small">({p.b_site})</span></td>
                <td><StateBadge ok={st.ok} warn={st.warn}>{st.text}</StateBadge></td>
                <td className="mono small">{p.spi_ab ? `${p.spi_ab} / ${p.spi_ba}` : '—'}</td>
                <td className="small nowrap">{p.encrypted ? `${p.rekeys} lần${p.rekeyed ? ` · ${fmtTime(p.rekeyed * 1000)}` : ''}` : '—'}</td>
                <td className="num">{p.packets_ab ?? '—'}</td>
                <td className="num">{p.packets_ba ?? '—'}</td>
                <td className="num">{p.encrypted ? fmtBytes((p.bytes_ab ?? 0) + (p.bytes_ba ?? 0)) : '—'}</td>
              </tr>
            )
          })}
        </Table>
      </div>
      {confirm && (
        <ConfirmModal
          title="Thu hồi chứng thư"
          message={`Thu hồi chứng thư của ${confirm}: mọi đường hầm SD-WAN tới ${confirm} bị chặn đến khi khôi phục. Lưu lượng giữa ${confirm} và các site khác sẽ mất. Khi bước phê duyệt đang bật, yêu cầu chờ người có quyền duyệt rồi mới thu hồi (Super Admin thu hồi ngay).`}
          confirmLabel="Thu hồi"
          onConfirm={() => run(`c:${confirm}`, () => revokeCert(confirm), (r) => (r.pending
            ? `Đã gửi yêu cầu #${r.request.id} thu hồi chứng thư ${confirm}, chờ duyệt; mạng chưa thay đổi`
            : `Đã thu hồi ${confirm}: chặn ${r.blocked?.length ?? 0} cặp đường hầm`))}
          onClose={() => setConfirm(null)}
        />
      )}
    </>
  )
}
