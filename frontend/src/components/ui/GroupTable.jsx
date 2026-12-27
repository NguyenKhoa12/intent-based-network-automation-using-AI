import { Fragment, useState } from 'react'
import EmptyState from './EmptyState'
import Icon from './Icon'

// So sánh hai giá trị để sắp xếp (null xuống cuối, số, chữ tiếng Việt)
function compare(x, y) {
  if (x == null && y == null) return 0
  if (x == null) return 1
  if (y == null) return -1
  if (typeof x === 'number' && typeof y === 'number') return x - y
  return String(x).localeCompare(String(y), 'vi', { numeric: true })
}

// Bảng có nhóm thu gọn được và sắp xếp theo cột
export default function GroupTable({ columns, groups, rowKey, selected = null, onSelect, emptyTitle = 'Không có dòng nào', emptyHint }) {
  const [closed, setClosed] = useState(() => new Set())
  const [sort, setSort] = useState(null)
  const col = sort && columns.find((c) => c.key === sort.key && c.sort)
  const order = (rows) => {
    if (!col) return rows
    return [...rows].sort((a, b) => {
      const x = col.sort(a)
      const y = col.sort(b)
      if (x == null || y == null) return compare(x, y)
      return compare(x, y) * sort.dir
    })
  }
  const toggleSort = (key) => setSort((s) => (s?.key !== key ? { key, dir: 1 } : s.dir === 1 ? { key, dir: -1 } : null))
  const toggleGroup = (key) =>
    setClosed((c) => {
      const next = new Set(c)
      if (next.has(key)) next.delete(key)
      else next.add(key)
      return next
    })
  const shown = groups.filter((g) => g.rows.length)

  return (
    <div className="table-wrap">
      <table className="table gtable">
        <thead>
          <tr>
            {columns.map((c) => {
              const dir = sort?.key === c.key ? sort.dir : 0
              return (
                <th key={c.key} aria-sort={dir === 1 ? 'ascending' : dir === -1 ? 'descending' : undefined}>
                  {c.sort ? (
                    <button type="button" className="th-sort" onClick={() => toggleSort(c.key)} title="Sắp xếp">
                      {c.label}
                      <span className={'th-sort-mark' + (dir ? ' on' : '')} aria-hidden="true">{dir === -1 ? '▼' : dir === 1 ? '▲' : '↕'}</span>
                    </button>
                  ) : c.label}
                </th>
              )
            })}
          </tr>
        </thead>
        <tbody>
          {shown.length === 0 ? (
            <tr>
              <td colSpan={columns.length}><EmptyState title={emptyTitle} hint={emptyHint} /></td>
            </tr>
          ) : shown.map((g) => {
            const open = !closed.has(g.key)
            return (
              <Fragment key={g.key ?? '_all'}>
                {g.key != null && (
                  <tr className="gtable-group">
                    <td colSpan={columns.length}>
                      <button type="button" aria-expanded={open} onClick={() => toggleGroup(g.key)}>
                        <span className={'gtable-chev' + (open ? ' open' : '')}><Icon name="chevronRight" size={14} /></span>
                        {g.label}
                        <span className="gtable-count">{g.rows.length}</span>
                      </button>
                    </td>
                  </tr>
                )}
                {open && order(g.rows).map((r) => {
                  const k = rowKey(r)
                  const on = selected === k
                  const pick = onSelect ? () => onSelect(on ? null : k) : undefined
                  return (
                    <tr
                      key={k}
                      className={(onSelect ? 'gtable-row' : '') + (on ? ' is-selected' : '')}
                      onClick={pick}
                      tabIndex={onSelect ? 0 : undefined}
                      aria-selected={onSelect ? on : undefined}
                      onKeyDown={onSelect ? (e) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); pick() } } : undefined}
                    >
                      {columns.map((c) => <td key={c.key} className={c.className}>{c.render(r)}</td>)}
                    </tr>
                  )
                })}
              </Fragment>
            )
          })}
        </tbody>
      </table>
    </div>
  )
}
