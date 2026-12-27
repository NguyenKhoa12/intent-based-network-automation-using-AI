import { useEffect } from 'react'
import { refreshIntents } from '../../../api/intents'
import { refreshSites } from '../../../api/sites'

const PHASE = { loading: 'đang đọc file topo', onos: 'đang chờ ONOS sẵn sàng', building: 'đang dựng mạng' }
const RESTART = 'sudo systemctl restart netlab-agent'

// Giờ trên máy ảo (giây) -> chữ hiển thị
const clock = (seconds) => new Date(seconds * 1000).toLocaleString('vi-VN')

// Trạng thái mạng chạy sẵn; chỉ hiện thêm hướng dẫn khi có sự cố
export default function RunPanel({ net, ctl, refreshCtl, org }) {
  const agentOn = ctl?.available === true
  const agentRunning = agentOn && !!ctl.running
  const running = !!net?.running
  const booting = agentOn && !ctl.running ? ctl.booting ?? null : null
  const failed = booting?.phase === 'error'
  const oldAgent = agentOn && !(ctl.features ?? []).includes('always_on')
  const here = running && agentRunning && ctl.network_id === net?.key
  const fallback = here && ctl.fallback ? ctl.fallback : null

  useEffect(() => {
    if (agentRunning) return undefined
    const t = setInterval(refreshCtl, 5000)
    return () => clearInterval(t)
  }, [agentRunning, refreshCtl])

  useEffect(() => {
    if (agentRunning && !running) {
      refreshIntents()
      refreshSites()
    }
  }, [agentRunning, running])

  const trouble = (ctl && !agentOn) || oldAgent || booting || fallback

  if (!net) return null
  let badge = <span className="badge">Chưa chạy</span>
  if (running) badge = <span className="badge badge-success">Đang chạy</span>
  else if (failed) badge = <span className="badge badge-danger">Dựng mạng lỗi</span>
  else if (booting) badge = <span className="badge badge-warning">Đang khởi động · {PHASE[booting.phase] ?? booting.phase}</span>

  return (
    <>
      <div className="card-head run-head">
        <div style={{ minWidth: 0 }}>
          <h2>
            {org ?? net.label} {badge}
            {fallback && <span className="badge badge-danger" title={ctl.fallback}>Mất kết nối ONOS · switch SDN chạy dự phòng</span>}
          </h2>
        </div>
      </div>
      {trouble && <div className="run-foot small">
        {ctl && !agentOn && (
          <div className="demo-note" role="note" style={{ margin: '0 0 8px' }}>
            <b>Dịch vụ netlab-agent chưa chạy</b> nên mạng chưa được dựng ({ctl.reason || 'không kết nối được'}). Mạng chạy sẵn do
            dịch vụ này dựng mỗi khi máy ảo khởi động: cài theo mục &quot;Cài đặt và chạy&quot; trong README.md, hoặc
            xem lỗi bằng <span className="mono">systemctl status netlab-agent</span>.
          </div>
        )}
        {oldAgent && (
          <div className="demo-note" role="note" style={{ margin: '0 0 8px' }}>
            <b>netlab-agent đang chạy code cũ</b> (chưa tự dựng mạng khi khởi động): <span className="mono">{RESTART}</span>
          </div>
        )}
        {booting && !failed && (
          <div className="demo-note" role="status" style={{ margin: '0 0 8px' }}>
            <b>Mạng đang khởi động:</b> netlab-agent {PHASE[booting.phase] ?? booting.phase}
            {booting.phase === 'onos' && booting.wait ? ` (chờ tối đa ${Math.round(booting.wait / 60)} phút, quá giờ thì switch SDN chạy dự phòng)` : ''}
            {booting.since ? `, bắt đầu lúc ${clock(booting.since)}` : ''}. Trang tự cập nhật; hệ thống áp dụng lại intent ngay khi mạng chạy.
          </div>
        )}
        {failed && (
          <div className="demo-note" role="alert" style={{ margin: '0 0 8px' }}>
            <b>Không dựng được mạng:</b> {booting.error}. Sửa nguyên nhân rồi khởi động lại mạng: <span className="mono">{RESTART}</span>
          </div>
        )}
        {fallback && (
          <div className="demo-note" role="alert" style={{ margin: '0 0 8px' }}>
            <b>Không kết nối được SDN controller ONOS lúc dựng mạng:</b> các switch SDN đang chạy chế độ dự phòng như switch thường
            (luật của intent cài thẳng lên switch, Hạ tầng › SDN Controller không có dữ liệu). Bật ONOS trong máy ảo
            (<span className="mono">sudo docker start onos</span>) rồi khởi động lại mạng: <span className="mono">{RESTART}</span>. Chi tiết: {fallback}
          </div>
        )}
      </div>}
    </>
  )
}
