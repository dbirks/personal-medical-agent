import { useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { challenge } from '../api/knowledge'
export default function ChallengeForm({ id, workspace }: { id: string; workspace: string }) {
  const [objection, setObjection] = useState(''); const [error, setError] = useState(''); const [busy, setBusy] = useState(false); const navigate = useNavigate()
  return <form onSubmit={e => { e.preventDefault(); setBusy(true); challenge(id, workspace, objection).then(result => navigate(`/investigations/${result.investigation_id}`), (err: Error) => { setError(err.message); setBusy(false) }) }}><p>Your objection is stored as your attributed statement and starts a falsification investigation. The claim is not changed until research completes.</p><label>Your objection <textarea required maxLength={2000} value={objection} onChange={e => setObjection(e.target.value)} /></label>{error && <p role="alert">{error}</p>}<button disabled={busy || !objection.trim()} type="submit">Start challenge investigation</button></form>
}
