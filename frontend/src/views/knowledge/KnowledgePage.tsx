import { useParams, useSearchParams } from 'react-router-dom'
import AboutYou from './AboutYou'
import ClaimPage from './ClaimPage'
import KnowledgeMap from './KnowledgeMap'
import '../../styles/knowledge-aide.css'

/** `/knowledge` (Read | Map toggle in the URL) and `/knowledge/:id` (claim page). */
export default function KnowledgePage() {
  const { id } = useParams()
  const [params, setParams] = useSearchParams()

  if (id !== undefined) return <ClaimPage />

  const view = params.get('view') === 'map' ? 'map' : 'read'
  const setView = (next: 'read' | 'map') => {
    const updated = new URLSearchParams(params)
    if (next === 'map') updated.set('view', 'map')
    else updated.delete('view')
    setParams(updated)
  }

  return (
    <main className="page-wide knowledge-index">
      <h1 className="knowledge-h1">Knowledge</h1>
      <p className="knowledge-lead">What I think is true about you, and where each piece comes from.</p>
      <div className="knowledge-seg" role="group" aria-label="View">
        <button
          type="button"
          aria-pressed={view === 'read'}
          className={view === 'read' ? 'is-active' : undefined}
          onClick={() => setView('read')}
        >
          Read
        </button>
        <button
          type="button"
          aria-pressed={view === 'map'}
          className={view === 'map' ? 'is-active' : undefined}
          onClick={() => setView('map')}
        >
          Map
        </button>
      </div>
      {view === 'map' ? <KnowledgeMap /> : <AboutYou />}
    </main>
  )
}