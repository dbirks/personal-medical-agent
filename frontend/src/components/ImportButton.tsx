import { useState } from 'react'
import { useCurrentWorkspace } from '../api/investigations'
import { importBaseFixture } from '../api/records'

export default function ImportButton({ onImported }: { onImported?: () => void }) {
  const { workspaceId } = useCurrentWorkspace()
  const [working, setWorking] = useState(false)
  const [error, setError] = useState('')

  async function handleImport() {
    if (!workspaceId || working) return
    setWorking(true)
    setError('')
    try {
      await importBaseFixture(workspaceId)
      onImported?.()
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : String(cause))
    } finally {
      setWorking(false)
    }
  }

  return (
    <span className="import-button">
      <button
        type="button"
        className="btn btn--secondary"
        disabled={!workspaceId || working}
        onClick={() => void handleImport()}
      >
        {working ? 'Importing…' : 'Import synthetic fixtures'}
      </button>
      {error && (
        <span role="alert" className="import-error">
          {error}
        </span>
      )}
    </span>
  )
}
