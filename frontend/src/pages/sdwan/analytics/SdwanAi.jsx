import EmptyState from '../../../components/ui/EmptyState'
import { fmtTime } from '../../../utils/format'
import { APP_LABELS, pathLabel, WAN_LABELS } from '../../../utils/sdwan'

const WHEN = {
  flex: 'Linh hoạt: xác suất từ 95 % thì chuyển ngay, thấp hơn thì chờ thêm một lần đo và chỉ chuyển khi trễ còn tăng',
  now: 'Chuyển ngay khi xác suất tới ngưỡng',
}

// Phần AI của SD-WAN: mô hình dự đoán, chạy bóng
export default function SdwanAi({ ml }) {
  const sh = ml?.shadow
  const m = ml?.model
  const sw = ml?.switches
  const day = (t) => fmtTime(t * 1000)

  return (
    <>
      <div className="card">
        <div className="card-head big-head">
          <h2>Dự đoán vi phạm SLA <span className="ai-tag">SW01</span></h2>
        </div>
        <div className="card-body">
          {!ml ? (
            <EmptyState title="SW01 đang tắt" hint="Bật ở Hệ thống › Chức năng hệ thống" />
          ) : (
            <dl className="kv">
              <dt>Mô hình</dt>
              <dd>
                {m?.state === 'ready' || m?.state === 'saved'
                  ? `${m.samples ?? '—'} mẫu (${m.positive ?? '—'} mẫu sắp vi phạm) · huấn luyện ${m.trained_at ? fmtTime(m.trained_at * 1000) : '—'}`
                  : m?.state === 'training' ? 'Đang huấn luyện...' : m?.state === 'error' ? `Lỗi: ${m.error}` : 'Chưa huấn luyện (cần lịch sử số đo WAN)'}
              </dd>
              {m?.onset && (
                <>
                  <dt>Thử trên 20 % thời gian mới nhất</dt>
                  <dd>
                    {m.onset.onsets} lần đường bắt đầu vi phạm SLA · đoán trước được {m.onset.detected} lần
                    {m.onset.lead_rule_s != null && <> — sớm hơn luật trung bình <b>{m.onset.lead_rule_s} giây</b></>}
                    {m.onset.by_cause?.delay && <span className="muted"> · do trễ / jitter: {m.onset.by_cause.delay.detected}/{m.onset.by_cause.delay.onsets}</span>}
                    <span className="muted"> · báo nhầm {m.onset.false_alarms} lần{m.onset.false_per_h != null && ` (${m.onset.false_per_h} lần/giờ)`}</span>
                  </dd>
                </>
              )}
              {sh && (
                <>
                  <dt>Giai đoạn chạy bóng</dt>
                  <dd>
                    {sh.decisions ? <>{sh.decisions} lần mô hình định chuyển đường · {sh.matched} lần luật cũng chuyển sau đó</> : 'Không có bản ghi'}
                    {sh.unmatched > 0 && <span className="muted"> · {sh.unmatched} lần luật không chuyển</span>}
                    {sh.from != null && <span className="muted"> · {day(sh.from)} – {day(sh.to)}</span>}
                  </dd>
                </>
              )}
              {sw && (
                <>
                  <dt>SW01 thật sự chuyển đường</dt>
                  <dd>
                    {sw.total ? <><b>{sw.total} lần</b> từ {day(sw.since)}{sw.ok < sw.total && <span className="muted"> · {sw.total - sw.ok} lần lỗi khi áp dụng</span>}</> : 'Chưa có lần nào'}
                  </dd>
                </>
              )}
              {ml.when && (
                <>
                  <dt>Cách chuyển đường</dt>
                  <dd>{WHEN[ml.when] ?? ml.when}</dd>
                </>
              )}
              {ml.locked != null && (
                <>
                  <dt>Tự học lại</dt>
                  <dd>{ml.locked ? 'Đang khóa: giữ nguyên mô hình ở trên' : 'Đang bật: tự học lại khi có thêm số đo WAN'}</dd>
                </>
              )}
            </dl>
          )}
        </div>
      </div>
      {ml && (
        <div className="card">
          <div className="card-head big-head">
            <h2>Các lần SW01 thật sự chuyển đường</h2>
          </div>
          <div className="card-body">
            {sw?.recent?.length > 0 ? (
              <div className="table-wrap">
                <table className="table">
                  <thead><tr><th>Thời gian</th><th>Cặp site</th><th>Ứng dụng</th><th>Từ → sang</th><th>Lý do</th><th>Kết quả</th></tr></thead>
                  <tbody>
                    {sw.recent.map((e) => (
                      <tr key={e.id}>
                        <td className="small nowrap">{day(e.time)}</td>
                        <td className="nowrap">{e.label ?? e.site}</td>
                        <td>{APP_LABELS[e.app] ?? e.app}</td>
                        <td className="nowrap">{pathLabel(e.from_wan)} → <b>{pathLabel(e.to_wan)}</b></td>
                        <td className="small muted">{e.reason}</td>
                        <td><span className={'badge ' + (e.result === 'ok' ? 'badge-success' : 'badge-danger')} title={e.detail ?? ''}>{e.result === 'ok' ? 'Thành công' : 'Lỗi'}</span></td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            ) : <EmptyState title="Chưa có lần nào" />}
            {sh?.recent?.length > 0 && (
              <>
                <h3 className="mt" style={{ marginBottom: 0 }}>Giai đoạn chạy bóng (cũ)</h3>
                <p className="small muted">Lúc này mô hình chỉ ghi lại đường nó muốn chọn để so với luật, chưa đổi đường nào.</p>
                <div className="table-wrap">
                  <table className="table">
                    <thead><tr><th>Thời gian</th><th>Chi nhánh</th><th>Đang dùng</th><th>Mô hình chọn</th><th className="num">Xác suất vi phạm</th><th>Luật chuyển sau</th></tr></thead>
                    <tbody>
                      {sh.recent.map((r) => (
                        <tr key={r.id}>
                          <td className="small nowrap">{fmtTime(r.time * 1000)}</td>
                          <td className="nowrap">{String(r.site).replace('~', ' ↔ ')}</td>
                          <td>{WAN_LABELS[r.current] ?? r.current}</td>
                          <td><b>{WAN_LABELS[r.ml_wan] ?? r.ml_wan}</b></td>
                          <td className="num">{r.prob != null ? `${Math.round(r.prob * 100)}%` : '—'}</td>
                          <td className="small">{r.rule_switched_after_s != null ? `${r.rule_switched_after_s} giây` : <span className="muted">không chuyển</span>}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </>
            )}
          </div>
        </div>
      )}
    </>
  )
}
