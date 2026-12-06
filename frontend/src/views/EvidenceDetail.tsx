import { useEffect, useState } from 'react'
import { Link, useParams } from 'react-router-dom'
import { accessLabel, accessTone, evidenceDetail, kinds, statusTone, words, type EvidenceDetailItem } from '../api/evidence'
import { useCurrentWorkspace } from '../api/investigations'
import KeyValue from '../components/KeyValue'
import PageHeader from '../components/PageHeader'
import SourceViewer from '../components/SourceViewer'
import StatusHistory from '../components/StatusHistory'
import StatusPill from '../components/StatusPill'
import '../styles/library.css'
export default function EvidenceDetail() { const {versionId = ''} = useParams(); const {workspaceId, error: workspaceError} = useCurrentWorkspace(); const [data, setData] = useState<EvidenceDetailItem>(); const [error, setError] = useState('')
 useEffect(() => {let active = true; if(workspaceId && versionId) evidenceDetail(versionId, workspaceId).then(d => {if(active) setData(d)}, e => {if(active) setError(String(e))}); return () => {active = false}}, [workspaceId, versionId])
 return <><PageHeader title={data?.title ?? 'Evidence detail'} description={data && <><StatusPill>{kinds[data.kind] ?? words(data.kind)}</StatusPill>{' '}<StatusPill tone={accessTone(data.access_level)}>{accessLabel(data.access_level)}</StatusPill>{' '}<StatusPill tone={statusTone(data.status)}>{words(data.status)}</StatusPill></>}/>{(error || workspaceError) && <p role="alert" className="error-box">{error || workspaceError?.message}</p>}{data && workspaceId && <div className="stack"><section className="panel"><h2>Metadata</h2><KeyValue rows={[['Source id',data.source_id],['Media type',data.media_type],['Provider version',data.provider_version],['Effective time',data.source_effective_time],['Acquired',data.acquired_at],['Access level',accessLabel(data.access_level)]].map(([label,value]) => ({key: label!, label, value: value || '—'}))}/></section><StatusHistory events={data.status_history}/><section className="panel"><h2>Lineage</h2>{(['parents','children'] as const).map(key => <div key={key}><h3>{words(key)}</h3>{data[key].length ? <ul>{data[key].map(item => <li key={item.id}><Link to={`/records/source/${encodeURIComponent(item.id)}`}>{item.title}</Link></li>)}</ul> : <p>None</p>}</div>)}</section><SourceViewer key={versionId} id={versionId} workspace={workspaceId}/></div>}</> }
