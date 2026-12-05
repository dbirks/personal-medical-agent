import type { EvidenceDetailItem } from '../api/evidence'
import { words } from '../api/evidence'
import RelativeTime from './RelativeTime'
export default function StatusHistory({events}: {events: EvidenceDetailItem['status_history']}) { return <section className="panel"><h2>Status history</h2>{events.length ? <ul>{events.map(event => <li key={event.id}>{words(event.status)} · {event.reported_by}{event.note && ` · ${event.note}`} · <RelativeTime value={event.created_at}/></li>)}</ul> : <p>No status events</p>}</section> }
