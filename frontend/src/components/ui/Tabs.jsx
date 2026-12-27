// Thanh tab nhỏ trong một chức năng.
export default function Tabs({ tabs, active, onChange }) {
  return (
    <div className="tabs" role="tablist">
      {tabs.map(([k, label]) => (
        <button key={k} type="button" role="tab" aria-selected={active === k} className={'tab' + (active === k ? ' active' : '')} onClick={() => onChange(k)}>
          {label}
        </button>
      ))}
    </div>
  )
}
