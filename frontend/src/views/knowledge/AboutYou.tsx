import { useEffect, useState, type ReactNode } from 'react'
import { Link, useNavigate } from 'react-router-dom'
import { getProfile, type Profile, type ProfileItem } from '../../api/profile'
import { createInvestigation, useCurrentWorkspace } from '../../api/investigations'
import KindChip from '../../components/aide/KindChip'
import { Button, ButtonLink } from '../../components/aide/Button'
import Mascot from '../../components/aide/Mascot'
import RelativeTime from '../../components/RelativeTime'
import ChallengeForm from '../../components/ChallengeForm'
import '../../styles/knowledge-aide.css'

/** The profile wire carries `kind` and `updated_at`; api/profile.ts narrows the item type. */
type Item = ProfileItem & { kind: string; updated_at: string }

function flagsFor(item: Item): ReactNode[] {
  const chips: ReactNode[] = []
  if (item.assessment === 'contested') chips.push(<KindChip key="contested" kind="contested" />)
  if (item.staleness === 'stale') chips.push(<KindChip key="stale" kind="stale" />)
  else if (item.staleness === 'under_review') chips.push(<KindChip key="under_review" kind="stale">Under review</KindChip>)
  if (item.assessment === 'unsupported' || item.assessment === 'unexamined') {
    chips.push(<KindChip key="gap" kind="gap">Not yet supported</KindChip>)
  }
  return chips
}

function sourcesLabel(count: number): string {
  return count > 0 ? `${count} source${count === 1 ? '' : 's'}` : 'no sources yet'
}

export default function AboutYou() {
  const { workspaceId, error: workspaceError, loading: workspaceLoading, missing } = useCurrentWorkspace()
  const [profile, setProfile] = useState<Profile | undefined>(undefined)
  const [error, setError] = useState('')
  const [openChallenge, setOpenChallenge] = useState<string | null>(null)
  const navigate = useNavigate()

  useEffect(() => {
    if (!workspaceId) return
    let active = true
    getProfile(workspaceId).then(
      (data) => {
        if (active) {
          setProfile(data)
          setError('')
        }
      },
      (cause: Error) => {
        if (active) setError(cause.message)
      },
    )
    return () => {
      active = false
    }
  }, [workspaceId])

  async function tellMeMore(item: Item) {
    if (!workspaceId) return
    try {
      const created = await createInvestigation(workspaceId, {
        question: `Tell me more about: ${item.statement}`,
        mode: 'directed',
        priority: 'interactive',
      })
      navigate(`/research/${created.investigation.id}`)
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : String(cause))
    }
  }

  function renderRow(item: Item) {
    const challengeOpen = openChallenge === item.claim_id && workspaceId !== undefined
    return (
      <li className="about-item" key={item.claim_id}>
        <div className="about-item-main">
          <Link className="about-statement" to={`/knowledge/${item.claim_id}`}>
            {item.statement}
          </Link>
          <span className="about-flags">{flagsFor(item)}</span>
          <span className="about-sources">{sourcesLabel(item.evidence_count)}</span>
        </div>
        {workspaceId !== undefined && (
          <div className="about-actions">
            <Button
              variant="quiet"
              size="sm"
              onClick={() => setOpenChallenge(challengeOpen ? null : item.claim_id)}
            >
              That's wrong
            </Button>
            <Button variant="quiet" size="sm" onClick={() => tellMeMore(item)}>
              Tell me more
            </Button>
          </div>
        )}
        {challengeOpen && workspaceId !== undefined && (
          <div className="about-challenge">
            <p>
              I'll record what you say as your own statement and check it. I won't overwrite the original record.
            </p>
            <ChallengeForm id={item.claim_id} workspace={workspaceId} />
          </div>
        )}
      </li>
    )
  }

  if (workspaceError) return <p role="alert" className="error-box">{workspaceError.message}</p>
  if (workspaceLoading) return <p>Loading…</p>
  if (missing) return <p>No workspace available.</p>
  if (error) return <p role="alert" className="error-box">{error}</p>
  if (!profile) return <p>Loading…</p>

  const isEmpty =
    Object.values(profile.sections).every((items) => items.length === 0) &&
    profile.general_knowledge.length === 0

  if (isEmpty) {
    return (
      <section className="about-empty">
        <Mascot mood="asleep" size={64} title="The Knowledge Aide is asleep" />
        <p>I don't know anything about you yet. Connect records or ask me something.</p>
        <div className="about-empty-links">
          <ButtonLink to="/records" variant="secondary">Connect records</ButtonLink>
          <ButtonLink to="/" variant="quiet">Ask me something</ButtonLink>
        </div>
      </section>
    )
  }

  return (
    <div className="about">
      <div className="about-head">
        <h2>About you</h2>
        <p className="about-generated">
          Generated <RelativeTime value={profile.generated_at} />
        </p>
      </div>
      {Object.entries(profile.sections).map(([section, items]) =>
        items.length === 0 ? null : (
          <section className="card about-section" key={section}>
            <h2>{section}</h2>
            <ul className="about-list">{items.map((item) => renderRow(item as Item))}</ul>
          </section>
        ),
      )}
      {profile.general_knowledge_count > 0 && (
        <details className="card about-general">
          <summary>General medical knowledge I used ({profile.general_knowledge_count})</summary>
          <ul>
            {profile.general_knowledge.map((item) => (
              <li key={item.claim_id}>
                <Link to={`/knowledge/${item.claim_id}`}>{item.statement}</Link>
              </li>
            ))}
          </ul>
        </details>
      )}
      {profile.limitations.length > 0 && (
        <section className="card card--quiet about-limitations">
          <h2>What this doesn't cover</h2>
          <ul>
            {profile.limitations.map((limitation) => (
              <li key={limitation}>{limitation}</li>
            ))}
          </ul>
        </section>
      )}
      {profile.provisional_count > 0 && (
        <p className="about-provisional">
          {profile.provisional_count} provisional items (hypotheses, assumptions, predictions) live in{' '}
          <Link to="/research">Research</Link>, not here.
        </p>
      )}
    </div>
  )
}