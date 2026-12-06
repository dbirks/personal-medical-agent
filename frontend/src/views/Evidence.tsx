import { useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import { accessLabel, accessTone, kinds, listEvidence, statusTone, words, type EvidencePage } from '../api/evidence'
import { useCurrentWorkspace } from '../api/investigations'
import EmptyState from '../components/EmptyState'
import PageHeader from '../components/PageHeader'
import RelativeTime from '../components/RelativeTime'
import StatusPill from '../components/StatusPill'
import '../styles/library.css'
export default function Evidence() {
 const {workspaceId, loading, error: workspaceError} = useCurrentWorkspace(); const [kind, setKind] = useState(''); const [status, setStatus] = useState(''); const [page, setPage] = useState<EvidencePage>(); const [error, setError] = useState('')
 useEffect(() => {let active = true; if(workspaceId) listEvidence(workspaceId, kind, status).then(data => {if(active) {setPage(data); setError('')}}, e => {if(active) setError(String(e))}); return () => {active = false}}, [workspaceId, kind, status])
 async function more() {if(!workspaceId || !page?.next_cursor) return; try {const next = await listEvidence(workspaceId, kind, status, page.next_cursor); setPage({...next, items: [...page.items, ...next.items]})} catch(e) {setError(String(e))}}
 return <><PageHeader title="Evidence" description="Source library with versions and status"/><div className="stack"><div className="btn-group"><label>Kind <select value={kind} onChange={e => setKind(e.target.value)}><option value="">All</option>{Object.entries(kinds).map(([id,label]) => <option key={id} value={id}>{label}</option>)}</select></label><label>Status <select value={status} onChange={e => setStatus(e.target.value)}><option value="">All</option>{['active','corrected','superseded','retracted','entered_in_error','partial_concern','unavailable','unknown'].map(s => <option key={s} value={s}>{words(s)}</option>)}</select></label></div>{(error || workspaceError) && <p role="alert" className="error-box">{error || workspaceError?.message}</p>}{loading && <p>Loading…</p>}{page?.items.length ? <div className="library-scroll"><table className="library-table"><thead><tr><th>Title</th><th>Kind</th><th>Access</th><th>Status</th><th>Acquired</th></tr></thead><tbody>{page.items.map(item => <tr key={item.id}><td><Link to={`/records/source/${encodeURIComponent(item.id)}`}>{item.title}</Link></td><td><StatusPill>{kinds[item.kind] ?? words(item.kind)}</StatusPill></td><td><StatusPill tone={accessTone(item.access_level)}>{accessLabel(item.access_level)}</StatusPill></td><td><StatusPill tone={statusTone(item.status)}>{words(item.status)}</StatusPill></td><td><RelativeTime value={item.acquired_at}/></td></tr>)}</tbody></table></div> : !loading && !error && <EmptyState title="No sources yet"/>}{page?.next_cursor && <div><button className="btn" onClick={() => void more()}>Load more</button></div>}</div></>
}
