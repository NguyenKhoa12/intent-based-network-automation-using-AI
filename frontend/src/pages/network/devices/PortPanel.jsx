import DeviceIcon from '../../../components/network/DeviceIcon'

// Một cổng trên mặt trước thiết bị
function Port({ p, selected, onSelect }) {
  const state = p.up === true ? 'up' : p.up === false ? 'down' : 'unknown'
  const label = `Cổng ${p.no}: ${p.tip}`
  return (
    <button
      type="button"
      className={`fp-port ${state}` + (selected === p.key ? ' selected' : '')}
      title={label}
      aria-label={label}
      aria-pressed={selected === p.key}
      onClick={() => onSelect?.(selected === p.key ? null : p.key)}
    />
  )
}

// Mặt trước thiết bị với các cổng
export default function PortPanel({ icon, title, model, ports, selected, onSelect, summary }) {
  const cols = []
  for (let i = 0; i < ports.length; i += 2) cols.push([ports[i], ports[i + 1]])
  return (
    <div className="faceplate">
      <div className="faceplate-id">
        <DeviceIcon kind={icon} size={48} />
        <div>
          <div className="faceplate-title">{title}</div>
          {model && <div className="faceplate-model">{model}</div>}
        </div>
      </div>
      <div className="faceplate-ports" role="group" aria-label="Cổng của thiết bị">
        {cols.length === 0 && <span className="muted small">Không có cổng nối dây</span>}
        {cols.map(([a, b]) => (
          <div className="fp-col" key={a.key}>
            <span className="fp-no">{a.no}</span>
            <Port p={a} selected={selected} onSelect={onSelect} />
            {b ? <Port p={b} selected={selected} onSelect={onSelect} /> : <span className="fp-port empty" aria-hidden="true" />}
            <span className="fp-no">{b?.no ?? ''}</span>
          </div>
        ))}
      </div>
      {summary && <div className="faceplate-sum">{summary}</div>}
    </div>
  )
}
