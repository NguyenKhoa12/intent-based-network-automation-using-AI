import { useState } from 'react'
import EmptyState from '../../../components/ui/EmptyState'
import { toast } from '../../../components/ui/toast'
import { scanUnmanaged } from '../../../api/ai'
import { fmtNum, fmtTime } from '../../../utils/format'

const SEV = { high: ['badge-danger', 'Cao'], medium: ['badge-warning', 'Trung bình'], low: ['', 'Thấp'] }

// Phần AI của trang sức khỏe: bất thường, tăng tần suất, dự báo, flow lạ
export default function HealthAi({ cur, ai, canScan, onScanned }) {
  const [busy, setBusy] = useState(false)
  const an = cur?.anomaly
  const flags = an?.flags ?? []
  const vec = an?.vector
  const ad = ai?.adaptive
  const fc = ai?.forecast
  const um = ai?.unmanaged

  const scan = async () => {
    setBusy(true)
    try {
      const r = await scanUnmanaged()
      toast(r.done ? `Đã quét: ${r.items.length} mục lạ (${r.flows} flow, ${r.ports} cổng)` : r.reason, r.done ? 'success' : 'error')
      onScanned?.()
    } catch (e) {
      toast(e.message, 'error')
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="grid-2">
      <div className="card">
        <div className="card-head">
          <div>
            <h2>Bất thường so với bình thường <span className="ai-tag">GS01</span> <span className="ai-tag">GS02</span></h2>
            <p>Học mức bình thường của từng tiêu chí, cặp host, liên kết (EWMA); lệch quá {an?.z ?? 4} độ lệch chuẩn nhiều lần liên tiếp thì báo</p>
          </div>
          {ad?.boosted ? <span className="badge badge-warning" title={ad.reason}>Đang đo dày ({ad.fast_interval} giây)</span> : <span className="badge">Đo thường</span>}
        </div>
        <div className="card-body">
          {!an ? (
            <p className="muted small">Chưa có số đo (GS01 tắt hoặc chưa đo lần nào trên lần chạy mạng này).</p>
          ) : (
            <>
              <p className="small muted">
                Đã học {an.learned} lần đo.
                {vec && (vec.ready
                  ? ` Tổ hợp 8 tiêu chí cơ bản (Isolation Forest): ${vec.anomalous ? 'LẠ' : 'bình thường'} (điểm ${vec.score}, ngưỡng ${vec.cut}).`
                  : ` Tổ hợp 8 tiêu chí cơ bản: cần thêm lần đo (${vec.samples} lần).`)}
              </p>
              {flags.length ? (
                <ul className="small" style={{ margin: '6px 0 0', paddingLeft: 18 }}>
                  {flags.map((f) => (
                    <li key={f.key}>
                      <b>{f.label}</b>: {fmtNum(f.value)} (bình thường ≈ {fmtNum(f.mean)}, lệch {f.z}σ, {f.streak} lần liên tiếp)
                      {f.persistent && <span className="badge badge-warning" style={{ marginLeft: 6 }}>Đã báo</span>}
                    </li>
                  ))}
                </ul>
              ) : (
                <div className="msg msg-success">Không có số đo nào lệch khỏi mức bình thường đã học.</div>
              )}
            </>
          )}
          {ad?.boosted && <p className="small mt">Đo dày tới {fmtTime(ad.until * 1000)} — lý do: {ad.reason}.</p>}
          {ad?.coverage?.total > 0 && (
            <p className="small muted">Cặp đo được chọn phủ {ad.coverage.covered}/{ad.coverage.total} liên kết ({ad.coverage.pairs} cặp).</p>
          )}
        </div>
      </div>

      <div className="card">
        <div className="card-head">
          <div>
            <h2>Dự báo tải liên kết <span className="ai-tag">GS03</span></h2>
            <p>{fc ? `Mức dùng ${fc.horizon_min} phút tới (Holt xu hướng tắt dần, tham số tự chọn theo từng liên kết), báo trước khi vượt ${fc.threshold}% hai lần liên tiếp` : 'Dự báo mức dùng các đường WAN vài phút tới'}</p>
          </div>
          {fc?.warnings > 0 && <span className="badge badge-warning">{fc.warnings} liên kết sắp quá tải</span>}
        </div>
        {fc?.items?.length ? (
          <div className="table-wrap">
            <table className="table">
              <thead><tr><th>Liên kết</th><th className="num">Hiện tại</th><th className="num">Dự báo</th><th className="num">Khoảng 95%</th><th>Vượt ngưỡng</th></tr></thead>
              <tbody>
                {fc.items.slice(0, 8).map((i) => (
                  <tr key={i.link}>
                    <td>{i.link}</td>
                    <td className="num">{fmtNum(i.now)} %</td>
                    <td className="num">{fmtNum(i.pred)} %</td>
                    <td className="num">{fmtNum(i.lo)}–{fmtNum(i.hi)} %</td>
                    <td>{i.warn ? <span className="badge badge-warning">sau ~{fmtNum(i.eta_min)} phút</span> : i.now >= fc.threshold ? <span className="badge badge-danger">đang vượt</span> : '—'}</td>
                  </tr>
                ))}
              </tbody>
            </table>
            {fc.mape != null && <p className="small muted" style={{ padding: '8px 20px' }}>Sai số trung bình (MAPE) khi so dự báo {fc.horizon_min} phút với số đo thật: {fmtNum(fc.mape)} %{fc.mape_naive != null && ` · dự báo ngây thơ (giữ nguyên mức hiện tại): ${fmtNum(fc.mape_naive)} %`}</p>}
          </div>
        ) : (
          <EmptyState title="Chưa đủ dữ liệu dự báo" hint="Cần khoảng 20 lần lấy mẫu lưu lượng (mỗi 30 giây, ~10 phút) khi mạng đang chạy." />
        )}
      </div>

      <div className="card" style={{ gridColumn: '1 / -1' }}>
        <div className="card-head">
          <div>
            <h2>Cấu hình lạ trên switch <span className="ai-tag">GS04</span></h2>
            <p>Flow / cổng không do intent nào tạo (ngoài phần đối chiếu theo intent) — xếp theo độ hiếm so với các lần quét trước</p>
          </div>
          {canScan && <button type="button" className="btn btn-ghost btn-sm" onClick={scan} disabled={busy}>{busy ? 'Đang quét...' : 'Quét ngay'}</button>}
        </div>
        {!um ? (
          <EmptyState title="Chưa quét" hint="Hệ thống tự quét định kỳ; bấm Quét ngay để quét luôn (cần netlab-agent bản mới có lệnh flow_dump)." />
        ) : um.items?.length ? (
          <div className="table-wrap">
            <table className="table">
              <thead><tr><th>Mức</th><th>Mục lạ</th><th>Thiết bị</th><th className="num">Độ hiếm</th></tr></thead>
              <tbody>
                {um.items.slice(0, 15).map((i) => (
                  <tr key={i.sig}>
                    <td><span className={'badge ' + (SEV[i.severity]?.[0] ?? '')}>{SEV[i.severity]?.[1] ?? i.severity}</span></td>
                    <td className="small">{i.text}</td>
                    <td className="mono small">{i.switch}</td>
                    <td className="num">{fmtNum(i.rarity)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
            <p className="small muted" style={{ padding: '8px 20px' }}>
              Quét lúc {fmtTime(um.time * 1000)} · {um.flows} flow, {um.ports} cổng · {um.snapshots} lần quét
              {um.learning ? ' · đang học (chưa đủ lần quét để chấm độ hiếm chắc chắn)' : ''}
            </p>
          </div>
        ) : (
          <EmptyState title="Không thấy cấu hình lạ" hint={um.time ? `Quét lúc ${fmtTime(um.time * 1000)} · ${um.flows} flow, ${um.ports} cổng` : undefined} />
        )}
      </div>
    </div>
  )
}
