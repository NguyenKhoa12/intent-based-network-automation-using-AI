import NetworkGate from '../../../components/network/NetworkGate'
import { useNetworkView } from '../../../data/useNetworkView'
import IpamView from '../IpamView'

// Trang IPAM
export default function IpamPage() {
  const v = useNetworkView()
  if (!v.ready) return <NetworkGate view={v} />
  return <IpamView key={v.key} view="subnets" networkKey={v.key} isRunning={v.isRunning} nodeIn={v.nodeIn} />
}
