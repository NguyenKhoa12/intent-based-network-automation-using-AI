import Icon from './Icon'

// Nhãn loại intent
export default function TypePill({ type, params }) {
  if (type === 'lan') return <span className="type-pill badge badge-success"><Icon name="lan" size={13} /> LAN riêng</span>
  if (type === 'vlan') return <span className="type-pill badge badge-primary"><Icon name="vlan" size={13} /> VLAN</span>
  if (type === 'sdwan') return <span className="type-pill badge badge-warning"><Icon name="sdwan" size={13} /> SD-WAN</span>
  if (type === 'qos') return <span className="type-pill badge badge-warning"><Icon name="chart" size={13} /> QoS</span>
  if (type === 'route') return <span className="type-pill badge badge-primary"><Icon name="topology" size={13} /> Định tuyến</span>
  if (type === 'acl') return <span className="type-pill badge badge-danger"><Icon name="shield" size={13} /> ACL gateway</span>
  if (type === 'allow' && params?.deny) return <span className="type-pill badge badge-danger"><Icon name="lock" size={13} /> Chặn (tường lửa)</span>
  if (type === 'allow') return <span className="type-pill badge badge-success"><Icon name="lock" size={13} /> Cho phép (tường lửa)</span>
  return <span className="type-pill badge"><Icon name="shield" size={13} /> Chặn truy cập</span>
}
