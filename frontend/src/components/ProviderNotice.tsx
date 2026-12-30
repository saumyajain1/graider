import { useQuery } from '@tanstack/react-query'
import { getUploadLimits } from '../api/assignments'
import { keys } from '../api/queries'
import { providerNotice, type AIAction } from '../lib/providerNotice'

export function ProviderNotice({ action }: { action: AIAction }) {
  const { data } = useQuery({ queryKey: keys.limits, queryFn: getUploadLimits })
  return <>{providerNotice(action, data?.ai_providers)}</>
}
