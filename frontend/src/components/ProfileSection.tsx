import { Link } from 'react-router-dom'
import type { ProfileItem } from '../api/profile'
import { words } from '../api/evidence'
import StatusPill, { type PillTone } from './StatusPill'
const tones: Record<string, PillTone> = { provisionally_supported: 'ok', contested: 'warn', contradicted: 'danger' }
export default function ProfileSection({title, items}: {title: string; items: ProfileItem[]}) { return <section className="panel"><h2>{words(title)}</h2><ul>{items.map(item => <li key={item.claim_id}><Link to={`/knowledge/${encodeURIComponent(item.claim_id)}`}>{item.statement}</Link>{' '}<StatusPill tone={tones[item.assessment] ?? 'neutral'}>{words(item.assessment)}</StatusPill>{' '}{item.staleness === 'stale' && <StatusPill tone="stale">Stale</StatusPill>} <span className="muted">{item.evidence_count} sources</span></li>)}</ul></section> }
