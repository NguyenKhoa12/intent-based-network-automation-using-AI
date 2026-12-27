// Giờ:phút ngày/tháng (thêm năm khi khác năm nay) của một mốc thời gian tính bằng giây
export function chatTime(seconds) {
  const d = new Date(seconds * 1000)
  const two = (n) => String(n).padStart(2, '0')
  const year = d.getFullYear() === new Date().getFullYear() ? '' : `/${d.getFullYear()}`
  return `${two(d.getHours())}:${two(d.getMinutes())} ${two(d.getDate())}/${two(d.getMonth() + 1)}${year}`
}

// Kiểm chứng không đạt mà mạng vẫn đang giữ bản mới -> { badge, label, note }; null nếu không phải
function keptBad(r, saved) {
  if (r.rollback && !r.rollback.done) return { badge: 'badge-danger', label: 'Không đạt, chưa quay lại được', note: `${saved} Kiểm chứng không đạt: ${r.rollback.reason}. Không tự quay lại được: ${r.rollback.error}` }
  if (r.apply?.applied && !r.apply.failed?.length && r.verify?.passed < r.verify?.total) return { badge: 'badge-warning', label: 'Đã áp dụng, kiểm chứng chưa đạt', note: `${saved} ${r.verify.passed}/${r.verify.total} phép thử đạt.` }
  return null
}

// Kết quả lưu cả bộ intent con của một phương án -> { badge, label, note }
export function goalState(r) {
  if (r.pending) return { badge: 'badge-warning', label: 'Đã gửi duyệt', note: `Yêu cầu #${r.request.id} chờ phê duyệt; duyệt xong mới lưu và áp dụng.` }
  const saved = `Đã lưu ${r.ids.length} intent (${r.ids.map((i) => '#' + i).join(', ')}), phiên bản cấu hình #${r.revision}.`
  if (r.rollback?.done) return { badge: 'badge-danger', label: 'Đã quay lui cả bộ', note: `Phiên bản #${r.revision} không đạt kiểm chứng nên hệ thống đã quay lại bản trước, không intent con nào còn trên mạng.` }
  const bad = keptBad(r, saved)
  if (bad) return bad
  if (r.apply?.failed?.length) return { badge: 'badge-danger', label: 'Áp dụng lỗi', note: saved }
  if (!r.apply?.applied) return { badge: '', label: 'Đã lưu, chưa áp dụng', note: r.apply?.reason ? `${saved} ${r.apply.reason}` : saved }
  return { badge: 'badge-success', label: 'Đã áp dụng', note: saved }
}

// Kết quả lưu một intent -> { badge, label, note }
export function savedState(r) {
  if (r.pending) return { badge: 'badge-warning', label: 'Đã gửi duyệt', note: `Yêu cầu #${r.request.id} chờ phê duyệt; duyệt xong mới lưu và áp dụng.` }
  const verb = r.op === 'delete' ? 'Đã xóa' : r.op === 'update' ? 'Đã sửa' : 'Đã tạo'
  const saved = `${verb} intent #${r.id}, phiên bản cấu hình #${r.revision}.`
  if (r.rollback?.done) return { badge: 'badge-danger', label: 'Đã tự quay lại', note: `Phiên bản #${r.revision} không đạt kiểm chứng nên hệ thống đã quay lại bản trước.` }
  const bad = keptBad(r, saved)
  if (bad) return bad
  if (r.apply?.failed?.length) return { badge: 'badge-danger', label: 'Áp dụng lỗi', note: saved }
  if (!r.apply?.applied) return { badge: '', label: 'Đã lưu, chưa áp dụng', note: r.apply?.reason ? `${saved} ${r.apply.reason}` : saved }
  return { badge: 'badge-success', label: 'Đã áp dụng', note: saved }
}
