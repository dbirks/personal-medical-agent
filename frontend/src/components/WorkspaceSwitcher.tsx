import { useState, type FormEvent } from 'react'
import { useNavigate } from 'react-router-dom'
import { ApiError } from '../api/client'
import { useWorkspaceContext } from '../api/workspaceContext'

/** Select option value that opens the create-personal-workspace form. */
export const NEW_WORKSPACE_OPTION = '__new_personal_workspace__'

const DEFAULT_NAME = 'My records'

export default function WorkspaceSwitcher() {
  const context = useWorkspaceContext()
  const navigate = useNavigate()
  const [creating, setCreating] = useState(false)
  const [name, setName] = useState(DEFAULT_NAME)
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)

  if (!context) return null
  const { workspaces, workspace, loading } = context
  const hasWorkspaces = workspaces.length > 0
  const showForm = creating || (!loading && !hasWorkspaces)

  function handleChange(value: string) {
    setError('')
    if (value === NEW_WORKSPACE_OPTION) {
      setCreating(true)
      return
    }
    setCreating(false)
    context!.select(value)
    navigate('/')
  }

  async function submit(event: FormEvent) {
    event.preventDefault()
    if (busy) return
    setError('')
    setBusy(true)
    try {
      await context!.create(name.trim() || DEFAULT_NAME, 'personal')
      setCreating(false)
      setName(DEFAULT_NAME)
      navigate('/')
    } catch (cause) {
      setError(cause instanceof ApiError ? cause.detail : String(cause))
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="workspace-switcher">
      {hasWorkspaces && (
        <select
          className="workspace-select"
          aria-label="Workspace"
          value={workspace?.id ?? NEW_WORKSPACE_OPTION}
          onChange={(event) => handleChange(event.target.value)}
        >
          {workspaces.map((item) => (
            <option key={item.id} value={item.id}>
              {item.name}
              {item.kind === 'synthetic' && !/synthetic/i.test(item.name) ? ' (synthetic)' : ''}
            </option>
          ))}
          <option value={NEW_WORKSPACE_OPTION}>New personal workspace…</option>
        </select>
      )}

      {showForm && (
        <form className="workspace-new" onSubmit={(event) => void submit(event)}>
          <label className="workspace-new-field">
            <span>New personal workspace name</span>
            <input
              type="text"
              aria-label="New workspace name"
              value={name}
              maxLength={120}
              onChange={(event) => setName(event.target.value)}
            />
          </label>
          <div className="btn-group">
            <button type="submit" className="btn btn--primary" disabled={busy}>
              {busy ? 'Creating…' : 'Create'}
            </button>
            {hasWorkspaces && (
              <button type="button" className="btn btn--link" onClick={() => setCreating(false)}>
                Cancel
              </button>
            )}
          </div>
        </form>
      )}

      {error && (
        <p className="error-box" role="alert">
          {error}
        </p>
      )}
    </div>
  )
}
