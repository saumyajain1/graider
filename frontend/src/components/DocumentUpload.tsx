import { providerNotice } from '../lib/providerNotice'
import { keys } from '../api/queries'
import { useQuery } from '@tanstack/react-query'
import { useState } from 'react'

import { getUploadLimits } from '../api/assignments'

export function DocumentUpload({
  kind,
  onSelect,
  className,
}: {
  kind: 'assignment' | 'submission'
  onSelect: (file: File | null) => void
  className: string
}) {
  const [error, setError] = useState('')
  const { data, isError } = useQuery({
    queryKey: keys.limits,
    queryFn: getUploadLimits,
  })
  const limit = data?.[kind === 'assignment' ? 'assignment_bytes' : 'submission_bytes']
  const size =
    limit && limit % 1048576 === 0 ? `${limit / 1048576} MiB` : `${limit?.toLocaleString()} bytes`

  return (
    <>
      <input
        type="file"
        accept=".txt,.pdf,text/plain,application/pdf"
        disabled={!limit && !isError}
        className={className}
        onChange={(event) => {
          const file = event.currentTarget.files?.[0] ?? null
          if (file && limit && file.size > limit) {
            event.currentTarget.value = ''
            onSelect(null)
            setError(`This file exceeds the ${size} limit. Choose a smaller file.`)
            return
          }
          setError('')
          onSelect(file)
        }}
      />
      <span className="mt-1 block text-sm text-slate-600">
        TXT or PDF ·{' '}
        {limit ? `Maximum ${size}` : isError ? 'Size limit unavailable' : 'Loading limit…'}
      </span>
      <span className="mt-1 block text-sm text-slate-600">
        {providerNotice(kind, data?.ai_providers)}
      </span>
      {error && (
        <span role="alert" className="block text-sm text-rose-700">
          {error}
        </span>
      )}
    </>
  )
}
