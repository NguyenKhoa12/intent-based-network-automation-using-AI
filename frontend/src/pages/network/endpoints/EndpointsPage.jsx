import NetworkGate from '../../../components/network/NetworkGate'
import { useNetworkView } from '../../../data/useNetworkView'
import IpamView from '../IpamView'

// Trang Thiết bị đầu cuối
export default function EndpointsPage() {
  const v = useNetworkView()
  if (!v.ready) return <NetworkGate view={v} />
  return <IpamView key={v.key} view="endpoints" networkKey={v.key} isRunning={v.isRunning} nodeIn={v.nodeIn} />
}
