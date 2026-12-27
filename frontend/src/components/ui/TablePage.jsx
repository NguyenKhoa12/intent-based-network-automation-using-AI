import { Children, isValidElement, useState } from 'react'
import Icon from './Icon'
import EmptyState from './EmptyState'

// Lấy chữ trong một ô (kể cả ô là badge, link...) để tìm kiếm
function textOf(node) {
  if (node == null || typeof node === 'boolean') return ''
  if (typeof node === 'string' || typeof node === 'number') return String(node)
  if (Array.isArray(node)) return node.map(textOf).join(' ')
  if (isValidElement(node)) return Children.toArray(node.props.children).map(textOf).join(' ') + ' ' + (node.props.title ?? '')
  return ''
}

// Khung trang dạng danh sách: thanh công cụ (ô tìm kiếm, bộ lọc, nút thêm) và bảng.
export default function TablePage({
  bare = false,
  columns,
  rows = [],
  actionLabel,
  onAction,
  emptyTitle,
  emptyHint,
  note,
  filters,
  top,
  extraActions,
}) {
  const [query, setQuery] = useState('')
  const q = query.trim().toLowerCase()
  const shown = q ? rows.filter((row) => row.some((cell) => textOf(cell).toLowerCase().includes(q))) : rows

  return (
    <div className={bare ? undefined : 'page'}>
      {top}
      <div className="card">
        <div className="toolbar">
          <label className="search">
            <Icon name="search" size={16} />
            <input
              type="search"
              placeholder="Tìm kiếm..."
              aria-label="Tìm kiếm"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
            />
          </label>
          {filters}
          {q && <span className="toolbar-count">{shown.length}/{rows.length} dòng</span>}
          <div className="page-actions toolbar-action">
            {extraActions}
            {actionLabel && (
              <button type="button" className="btn" onClick={onAction}>
                <Icon name="plus" size={16} /> {actionLabel}
              </button>
            )}
          </div>
        </div>

        <div className="table-wrap">
          <table className="table">
            <thead>
              <tr>
                {columns.map((c, i) => <th key={i}>{c}</th>)}
              </tr>
            </thead>
            <tbody>
              {shown.length === 0 ? (
                <tr>
                  <td colSpan={columns.length}>
                    {q && rows.length > 0 ? (
                      <EmptyState title="Không có dòng nào khớp" hint={`Không tìm thấy "${query}".`} />
                    ) : (
                      <EmptyState title={emptyTitle} hint={emptyHint} />
                    )}
                  </td>
                </tr>
              ) : (
                shown.map((row, i) => (
                  <tr key={i}>
                    {row.map((cell, j) => <td key={j}>{cell}</td>)}
                  </tr>
                ))
              )}
            </tbody>
          </table>
        </div>

        {note && <div className="table-note">{note}</div>}
      </div>
    </div>
  )
}
