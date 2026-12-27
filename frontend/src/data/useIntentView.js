import { useState } from 'react'
import { useSearchParams } from 'react-router-dom'
import { useIntents } from '../api/intents'

// Dữ liệu intent của mạng đang xem (?network=)
export function useIntentView() {
  const [params] = useSearchParams()
  const wanted = params.get('network') || ''
  const data = useIntents(wanted)
  const key = data?.network_key
  const [last, setLast] = useState(null)
  return { data, key, wanted, netParam: wanted ? key : null, last, setLast }
}
