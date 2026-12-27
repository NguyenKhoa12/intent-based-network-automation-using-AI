import { useState } from 'react'
import { RateHint } from '../../../components/intent/IntentAi'
import { LanForm } from '../../../components/intent/LanForm'
import { SdwanForm } from '../../../components/intent/SdwanForm'
import { emptyLan, hostSort, lanSentence } from '../../../utils/lan'
import { emptySdwan, sdwanSentence } from '../../../utils/sdwan'
import { ALLOW_ACTS, allowSide, askInitial, qosSentence, segText, SERVICES, ZONES } from './formText'

// Biểu mẫu tạo intent: điền ô thành một câu rồi gửi vào phiên trò chuyện
export default function IntentForm({ ask, network, hosts, switches, sites, segments, disabled, onSubmit, onClose }) {
  const [initial] = useState(() => (ask ? askInitial(ask) : null))
  const [type, setType] = useState(initial?.type ?? (sites.length ? 'sdwan' : 'lan'))
  const [sd, setSd] = useState(emptySdwan)
  const [f, setF] = useState({
    vlanId: '10', name: '', members: [], src: '', dst: '', rate: '10', min: '', priority: '', lans: [], aclSrc: '', aclDst: '', service: '',
    alSrc: '', alDst: '', alSite: '', act: 'allow', ...initial?.f,
  })
  const [lan, setLan] = useState(() => initial?.lan ?? emptyLan())
  const set = (k) => (e) => setF({ ...f, [k]: e.target.value })
  const toggle = (h) => setF({ ...f, members: f.members.includes(h) ? f.members.filter((x) => x !== h) : [...f.members, h] })
  const toggleLan = (n) => setF({
    ...f,
    lans: f.lans.includes(n) ? f.lans.filter((x) => x !== n) : [...f.lans.filter((x) => x.split(':')[0] === n.split(':')[0]), n],
  })
  const routeKind = f.lans[0]?.split(':')[0]
  const svc = SERVICES.find(([k]) => k === f.service) ?? SERVICES[0]
  const list = hosts.length ? hosts : ['h1', 'h2', 'h3', 'h4']

  const sentence =
    type === 'sdwan'
      ? sdwanSentence(sd)
      : type === 'lan'
        ? lanSentence(lan)
        : type === 'vlan'
          ? `Tạo VLAN ${f.vlanId}${f.name.trim() ? ` tên ${f.name.trim()}` : ''} cho ${[...f.members].sort(hostSort).join(', ')}`
          : type === 'qos'
            ? qosSentence(f, [...f.members].sort(hostSort).join(', '))
            : type === 'route'
              ? `Định tuyến giữa ${f.lans.map(segText).join(' và ')}`
              : type === 'acl'
                ? `Chặn ${segText(f.aclSrc || 'lan:?')} truy cập ${f.service ? `${svc[1]} của ` : ''}${segText(f.aclDst || 'lan:?')}`
                : type === 'allow'
                  ? `${ALLOW_ACTS.find(([k]) => k === f.act)[1]} ${allowSide(f.alSrc || 'zone:?')} truy cập ${f.service ? `${svc[1]} của ` : ''}${allowSide(f.alDst || 'zone:?')}${f.alSite ? ` tại ${f.alSite}` : ''}`
                  : `Chặn ${f.src} truy cập ${f.dst}`
  const ready =
    type === 'sdwan' || type === 'lan'
      ? !!sentence
      : type === 'vlan'
        ? f.vlanId && f.members.length > 0
        : type === 'qos'
          ? (f.rate || f.min || f.priority) && f.members.length > 0
          : type === 'route'
            ? f.lans.length >= 2
            : type === 'acl'
              ? f.aclSrc && f.aclDst && f.aclSrc !== f.aclDst
              : type === 'allow'
                ? f.alSrc && f.alDst && f.alSrc !== f.alDst && !(f.alSrc.startsWith('host:') && f.alDst.startsWith('host:'))
                : f.src && f.dst && f.src !== f.dst

  return (
    <form onSubmit={(e) => { e.preventDefault(); if (ready && !disabled) onSubmit(sentence) }}>
      <div className="modal-body">
        {ask?.message && <div className="msg msg-info" style={{ marginBottom: 12 }}>{ask.message}</div>}
        <div className="form-grid">
          <div className="field full">
            <label htmlFor="it-type">Loại intent</label>
            <select id="it-type" className="input" value={type} onChange={(e) => setType(e.target.value)}>
              <option value="lan">LAN riêng — dải IP riêng, có thể tạo thêm switch/host mới</option>
              <option value="vlan">VLAN — phân đoạn mạng (gán host vào VLAN)</option>
              <option value="block">Chặn truy cập giữa 2 host trong LAN</option>
              <option value="route">Định tuyến giữa các LAN / VLAN (router gateway)</option>
              <option value="acl">ACL — chặn LAN / VLAN truy cập LAN / VLAN khác (trên router gateway)</option>
              <option value="allow">Cho phép / chặn giữa phòng ban / vùng — tường lửa vùng (VLAN dựng sẵn, Server Farm, DMZ)</option>
              <option value="qos">QoS — băng thông tối đa, bảo đảm, ưu tiên của host</option>
              {sites.length > 0 && <option value="sdwan">SD-WAN — chọn đường WAN theo ứng dụng</option>}
            </select>
          </div>
          {type === 'sdwan' ? (
            <div className="full">
              <SdwanForm value={sd} onChange={setSd} sites={sites} network={network} idPrefix="it-sd" />
            </div>
          ) : type === 'lan' ? (
            <div className="full">
              <LanForm value={lan} onChange={setLan} hosts={hosts} switches={switches} idPrefix="it-lan" />
            </div>
          ) : type === 'qos' ? (
            <>
              <div className="field"><label htmlFor="it-rate">Băng thông tối đa (Mbps, mỗi chiều; để trống = không giới hạn)</label><input id="it-rate" className="input" type="number" min="1" max="10000" value={f.rate} onChange={set('rate')} /></div>
              <div className="field"><label htmlFor="it-min">Bảo đảm tối thiểu (Mbps, lưu lượng host gửi đi)</label><input id="it-min" className="input" type="number" min="1" max="100" value={f.min} onChange={set('min')} placeholder="Không bảo đảm" /></div>
              <div className="field">
                <label htmlFor="it-prio">Mức ưu tiên</label>
                <select id="it-prio" className="input" value={f.priority} onChange={set('priority')}>
                  <option value="">Bình thường</option>
                  <option value="high">Ưu tiên cao</option>
                  <option value="low">Ưu tiên thấp</option>
                </select>
              </div>
              <p className="small muted full" style={{ margin: 0 }}>Bảo đảm / ưu tiên có tác dụng khi đường lên của switch biên bị tranh chấp (hệ thống giả định đường lên 100 Mbps).</p>
              <RateHint network={network} hosts={[...f.members].sort(hostSort)} onUse={(rate) => setF((cur) => ({ ...cur, rate }))} />
              <div className="field full">
                <label>Host áp QoS</label>
                <div className="chips">
                  {list.map((h) => (
                    <button type="button" key={h} className={'chip' + (f.members.includes(h) ? ' on' : '')} aria-pressed={f.members.includes(h)} onClick={() => toggle(h)}>{h}</button>
                  ))}
                </div>
              </div>
            </>
          ) : type === 'route' ? (
            <div className="field full">
              <label>Phân đoạn được định tuyến với nhau (chọn từ 2 — LAN với LAN qua gateway, hoặc VLAN với VLAN bằng proxy ARP)</label>
              {segments.length ? (
                <div className="chips">
                  {segments.map((s) => {
                    const on = f.lans.includes(s.value)
                    const other = routeKind && routeKind !== s.value.split(':')[0]
                    return (
                      <button type="button" key={s.value} className={'chip' + (on ? ' on' : '')} aria-pressed={on} title={other ? 'Bấm để chuyển sang định tuyến loại này' : undefined} style={other ? { opacity: 0.6 } : undefined} onClick={() => toggleLan(s.value)}>{s.label}</button>
                    )
                  })}
                </div>
              ) : (
                <p className="small muted">Mạng này chưa có LAN / VLAN nào: tạo phân đoạn trước rồi mới định tuyến giữa chúng.</p>
              )}
            </div>
          ) : type === 'acl' ? (
            segments.length >= 2 ? (
              <>
                <div className="field">
                  <label htmlFor="it-acl-src">Chặn (nguồn)</label>
                  <select id="it-acl-src" className="input" value={f.aclSrc} onChange={set('aclSrc')} required>
                    <option value="">Chọn LAN / VLAN</option>
                    {segments.map((s) => <option key={s.value} value={s.value}>{s.label}</option>)}
                  </select>
                </div>
                <div className="field">
                  <label htmlFor="it-acl-dst">Không được mở kết nối tới (đích)</label>
                  <select id="it-acl-dst" className="input" value={f.aclDst} onChange={set('aclDst')} required>
                    <option value="">Chọn LAN / VLAN</option>
                    {segments.filter((s) => s.value !== f.aclSrc).map((s) => <option key={s.value} value={s.value}>{s.label}</option>)}
                  </select>
                </div>
                <div className="field">
                  <label htmlFor="it-acl-svc">Dịch vụ</label>
                  <select id="it-acl-svc" className="input" value={f.service} onChange={set('service')}>
                    {SERVICES.map(([k, , label]) => <option key={k} value={k}>{label}</option>)}
                  </select>
                </div>
                <p className="small muted full" style={{ margin: 0 }}>Chặn một chiều: đích vẫn mở kết nối sang nguồn được, gói trả lời vẫn về. Luật nằm trên router gateway nên chỉ có tác dụng khi hai bên được định tuyến với nhau.</p>
              </>
            ) : (
              <p className="small muted full">Cần ít nhất hai LAN / VLAN để đặt ACL giữa chúng.</p>
            )
          ) : type === 'allow' ? (
            <>
              <div className="field">
                <label htmlFor="it-al-src">Nguồn (phòng ban / vùng hoặc host)</label>
                <select id="it-al-src" className="input" value={f.alSrc} onChange={set('alSrc')} required>
                  <option value="">Chọn nguồn</option>
                  <optgroup label="Phòng ban / vùng">{ZONES.map(([k, label]) => <option key={k} value={`zone:${k}`}>{label}</option>)}</optgroup>
                  <optgroup label="Host">{list.map((h) => <option key={h} value={`host:${h}`}>{h}</option>)}</optgroup>
                </select>
              </div>
              <div className="field">
                <label htmlFor="it-al-dst">Mở kết nối tới (đích)</label>
                <select id="it-al-dst" className="input" value={f.alDst} onChange={set('alDst')} required>
                  <option value="">Chọn đích</option>
                  <optgroup label="Phòng ban / vùng">{ZONES.filter(([k]) => `zone:${k}` !== f.alSrc).map(([k, label]) => <option key={k} value={`zone:${k}`}>{label}</option>)}</optgroup>
                  <optgroup label="Host">{list.filter((h) => `host:${h}` !== f.alSrc).map((h) => <option key={h} value={`host:${h}`}>{h}</option>)}</optgroup>
                </select>
              </div>
              <div className="field">
                <label htmlFor="it-al-site">Ở đâu</label>
                <select id="it-al-site" className="input" value={f.alSite} onChange={set('alSite')}>
                  <option value="">Mọi site có cả hai vùng</option>
                  <option value="trụ sở">Trụ sở</option>
                  {sites.map((s) => <option key={s} value={s}>{s}</option>)}
                </select>
              </div>
              <div className="field">
                <label htmlFor="it-al-svc">Dịch vụ</label>
                <select id="it-al-svc" className="input" value={f.service} onChange={set('service')}>
                  {SERVICES.map(([k, , label]) => <option key={k} value={k}>{label}</option>)}
                </select>
              </div>
              <div className="field full">
                <label htmlFor="it-al-act">Việc cần làm</label>
                <select id="it-al-act" className="input" value={f.act} onChange={set('act')}>
                  {ALLOW_ACTS.map(([k, , label]) => <option key={k} value={k}>{label}</option>)}
                </select>
              </div>
              <p className="small muted full" style={{ margin: 0 }}>Luật đặt ở chuỗi IBN_FW trên router tường lửa vùng (router chính và router dự phòng), chạy trước các chính sách mặc định; gói trả lời của kết nối đã mở vẫn đi. Hai máy cùng VLAN vốn liên lạc trực tiếp, không qua tường lửa.</p>
            </>
          ) : type === 'vlan' ? (
            <>
              <div className="field"><label htmlFor="it-vid">VLAN ID</label><input id="it-vid" className="input" type="number" min="2" max="4094" value={f.vlanId} onChange={set('vlanId')} required /></div>
              <div className="field"><label htmlFor="it-vname">Tên VLAN</label><input id="it-vname" className="input" value={f.name} onChange={set('name')} placeholder="KeToan" /></div>
              <div className="field full">
                <label>Host thuộc VLAN</label>
                <div className="chips">
                  {list.map((h) => (
                    <button type="button" key={h} className={'chip' + (f.members.includes(h) ? ' on' : '')} aria-pressed={f.members.includes(h)} onClick={() => toggle(h)}>{h}</button>
                  ))}
                </div>
              </div>
            </>
          ) : (
            <>
              <div className="field">
                <label htmlFor="it-src">Host nguồn</label>
                <select id="it-src" className="input" value={f.src} onChange={set('src')} required>
                  <option value="">Chọn host</option>
                  {list.map((h) => <option key={h}>{h}</option>)}
                </select>
              </div>
              <div className="field">
                <label htmlFor="it-dst">Không được truy cập</label>
                <select id="it-dst" className="input" value={f.dst} onChange={set('dst')} required>
                  <option value="">Chọn host</option>
                  {list.map((h) => <option key={h}>{h}</option>)}
                </select>
              </div>
            </>
          )}
        </div>
        <p className="small mt">{ready ? <>Câu sẽ gửi: <b>{sentence}</b></> : <span className="muted">Điền đủ các ô để tạo thành câu.</span>}</p>
      </div>
      <div className="modal-foot">
        <button type="button" className="btn btn-ghost" onClick={onClose}>Hủy</button>
        <button type="submit" className="btn" disabled={!ready || disabled}>Gửi vào trò chuyện</button>
      </div>
    </form>
  )
}
