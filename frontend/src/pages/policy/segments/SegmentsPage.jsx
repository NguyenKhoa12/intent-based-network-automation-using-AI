import IntentResult from '../../../components/intent/IntentResult'
import { useCan } from '../../../auth/useCan'
import { useIntentView } from '../../../data/useIntentView'
import SegmentsView from '../SegmentsView'

// Trang Phân đoạn
export default function SegmentsPage() {
  const { data, netParam, last, setLast } = useIntentView()
  const canWrite = useCan('config.write')
  return (
    <SegmentsView section="segments" top={<IntentResult result={last} onClose={() => setLast(null)} />} data={data} canWrite={canWrite}
      onResult={setLast} netParam={netParam} />
  )
}
