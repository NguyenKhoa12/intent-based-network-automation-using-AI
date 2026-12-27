import IntentResult from '../../../components/intent/IntentResult'
import { useCan } from '../../../auth/useCan'
import { useIntentView } from '../../../data/useIntentView'
import SegmentsView from '../SegmentsView'

// Trang Chặn truy cập
export default function AccessPage() {
  const { data, netParam, last, setLast } = useIntentView()
  const canWrite = useCan('config.write')
  return (
    <SegmentsView section="access" top={<IntentResult result={last} onClose={() => setLast(null)} />} data={data} canWrite={canWrite}
      onResult={setLast} netParam={netParam} />
  )
}
