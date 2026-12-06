// The Research focus pane: one branch — breadcrumb, header, the two source columns,
// what sits under it, and what would change it (docs/design/aide-brief.md §5.3).
import { useCallback, useEffect, useState, type FormEvent, type ReactNode } from 'react'
import { Link, useNavigate, useParams } from 'react-router-dom'
import { getBranch, type BranchSource, type BranchStep, type BranchView } from '../../api/branch'
import { ApiError, api } from '../../api/client'
import { useDebouncedCallback, useEventStream } from '../../api/events'
import { useWorkspaceContext } from '../../api/workspaceContext'
import {
  cancelInvestigation,
  type ExecutionListOut,
  type ExecutionRecord,
  getInvestigation,
  type InvestigationDetailOut,
  listInvestigationExecutions,
  pauseInvestigation,
  reopenInvestigation,
  resumeInvestigation,
} from '../../api/investigations'
import RelativeTime from '../../components/RelativeTime'
import ResearchTree from '../../components/ResearchTree'
import AppraisalChips from '../../components/aide/AppraisalChips'
import { Button } from '../../components/aide/Button'
import KindChip from '../../components/aide/KindChip'
import SourceBox from '../../components/aide/SourceBox'
import StepList from '../../components/aide/StepList'
import BranchActions from './BranchActions'
import FindingCard, { findingOutcomeLabel } from './FindingCard'

const BRANCH_TOPICS = ['investigation.status', 'job.status']
const CANCEL_CONFIRM = 'Cancel this investigation and its owned child investigations?'
const OBSERVATION_SAVED = 'Saved as your own observation, not as fact.'

const STEP_GLYPH: Record<BranchStep['state'], string> = {
  done: '✓',
  now: '●',
  queued: '○',
  dead_end: '✕',
}
const STEP_WORD: Record<BranchStep['state'], string> = {
  done: 'done',
  now: 'now',
  queued: 'queued',
  dead_end: 'dead end',
}

const STATE_WORDS: Partial<Record<BranchView['state'], string>> = {
  running: 'Running',
  waiting: 'Waiting',
  paused: 'Paused',
  queued: 'Queued',
  failed: 'Stopped with an error',
  cancelled: 'Cancelled',
}

function message(cause: unknown): string {
  return cause instanceof ApiError ? cause.detail : String(cause)
}

function sourceHref(sourceVersionId: string, highlight?: string | null): string {
  const base = `/records/source/${encodeURIComponent(sourceVersionId)}`
  return highlight ? `${base}?q=${encodeURIComponent(highlight)}` : base
}

function Breadcrumb({ branch }: { branch: BranchView }) {
  return (
    <nav aria-label="Breadcrumb" className="research-breadcrumb">
      {branch.breadcrumb.map((crumb) => (
        <span key={crumb.id}>
          <Link to={`/research/${crumb.id}`}>{crumb.title}</Link>
          <span aria-hidden="true"> {'›'} </span>
        </span>
      ))}
      <span className="research-breadcrumb__current">{branch.title}</span>
    </nav>
  )
}

function SourceColumn({
  title,
  tone,
  sources,
}: {
  title: string
  tone: 'toward' | 'away'
  sources: BranchSource[]
}) {
  const personal = sources.filter((source) => !source.general)
  const general = sources.filter((source) => source.general)
  const renderSource = (source: BranchSource) => (
    <li key={`${source.source_version_id}:${source.claim_id ?? ''}`}>
      <SourceBox
        meta={source.meta}
        quote={source.quote}
        to={sourceHref(source.source_version_id, source.highlight)}
      />
      {source.note ? <p className="source-note">{`Limits: ${source.note}`}</p> : null}
    </li>
  )
  return (
    <section className={`evidence-col evidence-col--${tone}`}>
      <h2 className="evidence-col__title">{title}</h2>
      {sources.length === 0 ? <p className="evidence-empty">Nothing yet.</p> : null}
      {personal.length > 0 ? <ul className="source-list">{personal.map(renderSource)}</ul> : null}
      {general.length > 0 ? (
        <>
          <h3 className="evidence-general">
            {`Literature · ${general.length} source${general.length === 1 ? '' : 's'} · general knowledge, says nothing yet about you`}
          </h3>
          <ul className="source-list">{general.map(renderSource)}</ul>
        </>
      ) : null}
    </section>
  )
}

/**
 * Steps as StepList renders them, except that a step with its own investigation links
 * out to that branch (StepList only takes plain string labels).
 */
function Steps({ steps }: { steps: BranchStep[] }) {
  if (steps.every((step) => step.investigation_id === null))
    return <StepList steps={steps.map((step) => ({ ...step, reopen: step.reopen ?? undefined }))} />
  return (
    <ol className="steps">
      {steps.map((step) => (
        <li key={step.id} className={`steps__row steps__row--${step.state}`}>
          <span aria-hidden="true" className={`steps__glyph steps__glyph--${step.state}`}>
            {STEP_GLYPH[step.state]}
          </span>
          <span className="visually-hidden">{STEP_WORD[step.state]}</span>
          <span className="steps__body">
            <span className="steps__label">
              {step.investigation_id ? (
                <Link to={`/research/${step.investigation_id}`}>{step.label}</Link>
              ) : (
                step.label
              )}
            </span>
            {step.reopen ? <span className="steps__reopen">{`Reopen if: ${step.reopen}`}</span> : null}
          </span>
          {step.meta ? <span className="steps__meta">{step.meta}</span> : null}
        </li>
      ))}
    </ol>
  )
}

/** The execution trace, fetched the first time the disclosure is opened. */
function FullTrace({ id, investigations }: { id: string; investigations: InvestigationDetailOut['children'] }) {
  const [executions, setExecutions] = useState<ExecutionRecord[] | null>(null)
  const [error, setError] = useState('')

  useEffect(() => {
    let active = true
    listInvestigationExecutions(id, { parent: 'root' }).then(
      (page: ExecutionListOut) => {
        if (active) setExecutions(page.items)
      },
      (cause: unknown) => {
        if (active) {
          setExecutions(null)
          setError(message(cause))
        }
      },
    )
    return () => {
      active = false
    }
  }, [id])

  if (error) {
    return (
      <div className="error-box" role="alert">
        {error}
      </div>
    )
  }
  if (executions === null) return <p className="muted">Loading executions…</p>
  return <ResearchTree executions={executions} investigations={investigations} investigationId={id} />
}

export default function BranchFocus() {
  const { id } = useParams()
  const navigate = useNavigate()
  const [revision, setRevision] = useState(0)
  const [branch, setBranch] = useState<BranchView | undefined>(undefined)
  const workspaceContext = useWorkspaceContext()
  const branchWorkspace = branch?.workspace_id
  // A deep link can open a branch from another workspace: follow it so the outline and sources match.
  useEffect(() => {
    if (!workspaceContext || workspaceContext.loading || !branchWorkspace) return
    if (branchWorkspace === workspaceContext.workspaceId) return
    if (workspaceContext.workspaces.some((item) => item.id === branchWorkspace)) workspaceContext.select(branchWorkspace)
  }, [branchWorkspace, workspaceContext])
  const [detail, setDetail] = useState<InvestigationDetailOut | undefined>(undefined)
  const [loadError, setLoadError] = useState('')
  const [actionError, setActionError] = useState('')
  const [acting, setActing] = useState(false)
  const [traceOpen, setTraceOpen] = useState(false)
  const [askOpen, setAskOpen] = useState(false)
  const [askText, setAskText] = useState('')
  const [askBusy, setAskBusy] = useState(false)
  const [askSaved, setAskSaved] = useState(false)

  const reload = useCallback(() => setRevision((value) => value + 1), [])
  const debouncedReload = useDebouncedCallback(reload, 800)

  // Clear only when the branch changes; event-driven reloads keep showing the current data.
  useEffect(() => {
    setBranch(undefined)
    setDetail(undefined)
  }, [id])

  useEffect(() => {
    if (!id) return
    let active = true
    setLoadError('')
    Promise.all([getBranch(id), getInvestigation(id)]).then(
      ([nextBranch, nextDetail]) => {
        if (!active) return
        setBranch(nextBranch)
        setDetail(nextDetail)
      },
      (cause: unknown) => {
        if (active) setLoadError(message(cause))
      },
    )
    return () => {
      active = false
    }
  }, [id, revision])

  useEventStream(
    detail?.workspace_id,
    BRANCH_TOPICS,
    (event) => {
      if (!id || event.subject_id === id || event.payload.investigation_id === id) debouncedReload()
    },
    Boolean(detail?.workspace_id),
  )

  async function runAction(fn: () => Promise<unknown>, onSuccess?: (result: unknown) => void) {
    setActing(true)
    setActionError('')
    try {
      const result = await fn()
      if (onSuccess) onSuccess(result)
      else reload()
    } catch (cause: unknown) {
      setActionError(message(cause))
    } finally {
      setActing(false)
    }
  }

  const pause = () => {
    if (id) void runAction(() => pauseInvestigation(id))
  }

  if (!id) return null

  if (loadError) {
    return (
      <div className="error-box" role="alert">
        {loadError}
      </div>
    )
  }

  if (!branch) return <p className="muted">Loading branch…</p>

  const waitingReason = detail?.jobs.find((job) => job.status === 'waiting')?.wait_reason
  const stateWord = STATE_WORDS[branch.state]
  const kindChip: ReactNode =
    branch.kind === 'hypothesis' ? (
      <>
        <KindChip kind="hypothesis" />
        <span className="branch-not-finding">Not a finding.</span>
      </>
    ) : branch.kind === 'finding' ? (
      <KindChip kind="finding">{`Finding · ${findingOutcomeLabel(branch.outcome)}`}</KindChip>
    ) : (
      <KindChip kind={branch.origin} />
    )

  async function saveObservation(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const text = askText.trim()
    const workspaceId = detail?.workspace_id
    if (!text || !workspaceId) return
    setAskBusy(true)
    setActionError('')
    try {
      await api.post<{ source_version_id: string }>(`/workspaces/${workspaceId}/observations`, { text })
      setAskSaved(true)
      setAskOpen(false)
      setAskText('')
      reload()
    } catch (cause: unknown) {
      setActionError(message(cause))
    } finally {
      setAskBusy(false)
    }
  }

  return (
    <>
      <Breadcrumb branch={branch} />

      {detail?.care_notice ? (
        <div className="card research-care" role="alert" data-testid="care-notice">
          {detail.care_notice}
        </div>
      ) : null}

      <header className="card branch-head">
        <div className="branch-head__main">
          <div className="branch-chipline">
            {kindChip}
            {stateWord ? (
              <span className="branch-state">
                {branch.state === 'running' ? <span className="branch-dot" aria-hidden="true" /> : null}
                {stateWord}
              </span>
            ) : null}
            <span className="branch-state">
              {'started '}
              <RelativeTime value={branch.created_at} />
            </span>
          </div>
          <h1 className="branch-title">{branch.title}</h1>
          {branch.why?.trim() ? <p className="branch-why">{`Why I'm looking: ${branch.why}`}</p> : null}
          {branch.state === 'waiting' ? (
            <p className="branch-waiting">
              {waitingReason ? `Waiting: ${waitingReason}` : 'Waiting for dependencies'}
            </p>
          ) : null}
          {branch.summary ? <p className="branch-summary">{branch.summary}</p> : null}
          <AppraisalChips
            items={branch.appraisal.map((item) => ({ label: item.label, value: item.value, missing: item.missing }))}
          />
        </div>
        {detail ? (
          <BranchActions
            status={detail.status}
            busy={acting}
            onPause={pause}
            onResume={() => void runAction(() => resumeInvestigation(id))}
            onCancel={() => {
              if (!window.confirm(CANCEL_CONFIRM)) return
              void runAction(() => cancelInvestigation(id))
            }}
            onReopen={() =>
              void runAction(
                () => reopenInvestigation(id),
                (created) => {
                  const next = created as { id: string }
                  navigate(`/research/${next.id}`)
                },
              )
            }
          />
        ) : null}
      </header>

      {actionError ? (
        <div className="error-box" role="alert">
          {actionError}
        </div>
      ) : null}

      {detail?.reconciliation_id ? (
        <p className="research-links">
          {'Followed by reconciliation '}
          <Link to={`/research/${detail.reconciliation_id}`}>{detail.reconciliation_id}</Link>
        </p>
      ) : null}
      {detail?.reconciles_review_id ? (
        <p className="research-links">
          {'Reconciles review '}
          <Link to={`/research/${detail.reconciles_review_id}`}>{detail.reconciles_review_id}</Link>
        </p>
      ) : null}

      <div className="evidence-cols">
        <SourceColumn title="Pointing toward it" tone="toward" sources={branch.toward} />
        <SourceColumn title="Pointing away" tone="away" sources={branch.away} />
      </div>

      <section>
        <h2 className="research-h2">Under this branch</h2>
        <Steps steps={branch.steps} />
        <details
          className="research-trace"
          onToggle={(event) => {
            if (event.currentTarget.open) setTraceOpen(true)
          }}
        >
          <summary>Full trace</summary>
          {traceOpen ? <FullTrace id={id} investigations={detail?.children ?? []} /> : null}
        </details>
      </section>

      {branch.would_change.length > 0 ? (
        <div className="would-change">
          <h2 className="would-change__title">Would change this</h2>
          <ul className="would-change__list">
            {branch.would_change.map((item, index) => (
              <li key={`${index}:${item}`}>{item}</li>
            ))}
          </ul>
          <div className="would-change__actions">
            <Button variant="secondary" size="sm" onClick={() => setAskOpen((value) => !value)} aria-expanded={askOpen}>
              I have this
            </Button>
            {['running', 'waiting', 'queued'].includes(branch.state) ? (
              <Button variant="quiet" size="sm" disabled={acting} onClick={pause}>
                Pause branch
              </Button>
            ) : null}
          </div>
          {askOpen ? (
            <form className="would-change__form" onSubmit={saveObservation}>
              <label htmlFor={`observation-${id}`}>What do you have?</label>
              <textarea
                id={`observation-${id}`}
                rows={3}
                maxLength={2000}
                required
                disabled={askBusy}
                value={askText}
                onChange={(event) => setAskText(event.target.value)}
              />
              <div>
                <Button type="submit" size="sm" disabled={askBusy}>
                  Save
                </Button>
              </div>
            </form>
          ) : null}
          {askSaved ? (
            <p className="would-change__saved" role="status">
              {OBSERVATION_SAVED}
            </p>
          ) : null}
        </div>
      ) : null}

      {branch.kind === 'finding' ? <FindingCard branch={branch} detail={detail} /> : null}
    </>
  )
}
