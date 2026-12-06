// The "For you" view: one of four states, picked from the server's summary
// (docs/design/aide-brief.md §1, §3, §5.1, §5.2, §6).
import { useCallback, useEffect, useRef, useState } from 'react'
import type { ReactNode } from 'react'
import { Link, useLocation, useNavigate } from 'react-router-dom'
import { useDebouncedCallback, useEventStream } from '../api/events'
import { createInvestigation, useCurrentWorkspace } from '../api/investigations'
import { answerQuestion, changeQuestion } from '../api/questions'
import type { HomeAction, HomeQuestion, HomeSummary, IdleFacts, RunningThread } from '../api/home'
import { getHome, markHomeSeen } from '../api/home'
import RelativeTime from '../components/RelativeTime'
import ActivityStrip from '../components/aide/ActivityStrip'
import AskBox from '../components/aide/AskBox'
import { Button, ButtonLink } from '../components/aide/Button'
import FyiStrip from '../components/aide/FyiStrip'
import HeroCard from '../components/aide/HeroCard'
import KindChip from '../components/aide/KindChip'
import Mascot from '../components/aide/Mascot'
import QuestionRow from '../components/aide/QuestionRow'
import StatusLine from '../components/aide/StatusLine'
import '../styles/foryou.css'

const UNDO_DELAY_MS = 5000
const RELOAD_DEBOUNCE_MS = 800
const FYI_MAX = 2
// The inbox topics the backend actually declares (EVENT_TOPICS in
// src/health_research/operational/events.py).
const HOME_EVENT_TOPICS = ['investigation.created', 'investigation.status', 'question.created', 'job.status']

const DISCOVERY_QUESTION = 'Look through my records for anything worth investigating'

const UNDO_MESSAGE = { answer: 'Saved as your observation.', skip: 'Skipped.' } as const

const IDLE_OUTCOMES: Record<string, string> = {
  answered: 'Answered',
  partially_answered: 'Partly answered',
  inconclusive: 'Inconclusive',
  blocked: 'Blocked',
  not_investigable: "Couldn't be investigated",
  reframed: 'Reframed',
}

/** Outcome wording for the idle facts card (brief §5.1, idle layout). */
function idleOutcomeLabel(outcome: string): string {
  return IDLE_OUTCOMES[outcome] ?? outcome.replace(/_/g, ' ')
}

function errorMessage(cause: unknown): string {
  if (cause instanceof Error && cause.message) return cause.message
  if (typeof cause === 'string' && cause) return cause
  return 'Something went wrong.'
}

function branchHref(investigationId: string): string {
  return `/research/${encodeURIComponent(investigationId)}`
}

function askFromSearch(search: string): string {
  const value = new URLSearchParams(search).get('ask')
  return typeof value === 'string' ? value : ''
}

/** Answering or skipping an item: hidden at once, sent after the undo window. */
interface PendingUndo {
  id: string
  kind: keyof typeof UNDO_MESSAGE
  text: string
}

interface Toast {
  message: string
  error: boolean
  undoable: boolean
}

function ActionRow({ action }: { action: HomeAction }) {
  return (
    <div className="card foryou-action">
      <KindChip kind="needs_you" />
      <h2 className="foryou-action__title">{action.title}</h2>
      <p className="foryou-action__reason">{action.reason}</p>
      <ButtonLink to="/settings#connections">Reconnect</ButtonLink>
    </div>
  )
}

function ThreadCard({ thread }: { thread: RunningThread }) {
  const waiting = thread.status === 'waiting'
  const queued = thread.status === 'queued'
  return (
    <Link className="card thread-card" to={branchHref(thread.investigation_id)}>
      <div className="thread-card__top">
        <KindChip kind={thread.origin} />
        {thread.breadcrumb.length > 0 ? (
          <span className="thread-card__crumb">{thread.breadcrumb.join(' › ')}</span>
        ) : null}
      </div>
      <h2 className="thread-card__title">
        {thread.title}{' '}
        {queued ? null : (
          <span aria-hidden="true" className={waiting ? 'thread-dot thread-dot--waiting' : 'thread-dot'} />
        )}
        {waiting || queued ? <span className="thread-card__state">{waiting ? 'waiting' : 'queued'}</span> : null}
      </h2>
      {thread.right_now ? <p className="thread-card__right">{`Right now: ${thread.right_now}`}</p> : null}
    </Link>
  )
}

function FactsCard({ facts }: { facts: IdleFacts }) {
  const rows: { label: string; value: ReactNode }[] = []
  const last = facts.last_finished
  if (last) {
    rows.push({
      label: 'Last finished',
      value: (
        <Link to={branchHref(last.investigation_id)}>
          <span className="facts__title">{last.title}</span>
          {' · '}
          <span className="facts__outcome">{idleOutcomeLabel(last.outcome)}</span>
          {' · '}
          <RelativeTime value={last.completed_at} />
        </Link>
      ),
    })
  }

  const { last_sync_at: lastSync, source_count: sources } = facts.records
  rows.push({
    label: 'Records',
    value: (
      <>
        {lastSync ? (
          <>
            {'Last sync '}
            <RelativeTime value={lastSync} />
          </>
        ) : (
          'Not connected yet'
        )}
        {sources > 0 ? (
          <span className="facts__sources">{`${lastSync ? ' · ' : ''}${sources} ${sources === 1 ? 'source' : 'sources'}`}</span>
        ) : null}
      </>
    ),
  })

  if (facts.dead_ends_waiting > 0) {
    rows.push({ label: 'Dead ends waiting to reopen', value: String(facts.dead_ends_waiting) })
  }

  return (
    <dl className="card facts">
      {rows.map((row) => (
        <div className="facts__row" key={row.label}>
          <dt>{row.label}</dt>
          <dd>{row.value}</dd>
        </div>
      ))}
    </dl>
  )
}

function Skeleton() {
  return (
    <>
      <div className="card foryou-skeleton" aria-busy="true">
        <span className="visually-hidden">Loading…</span>
      </div>
      <div className="card foryou-skeleton foryou-skeleton--short" aria-busy="true">
        <span className="visually-hidden">Loading…</span>
      </div>
    </>
  )
}

export default function ForYou() {
  const { workspaceId, missing, error: workspaceError, reload: reloadWorkspace } = useCurrentWorkspace()
  const navigate = useNavigate()
  const location = useLocation()

  const [summary, setSummary] = useState<HomeSummary | undefined>(undefined)
  const [revision, setRevision] = useState(0)
  const [loadError, setLoadError] = useState('')
  const [toast, setToast] = useState<Toast | null>(null)
  const [hiddenIds, setHiddenIds] = useState<string[]>([])
  const [askBusy, setAskBusy] = useState(false)
  const [discoveryBusy, setDiscoveryBusy] = useState(false)
  const [askInitial] = useState(() => askFromSearch(location.search))

  const pendingRef = useRef<PendingUndo | null>(null)
  const timerRef = useRef<number | undefined>(undefined)
  const seenForRef = useRef<string | undefined>(undefined)
  const askRef = useRef<HTMLDivElement | null>(null)

  const reload = useCallback(() => setRevision((value) => value + 1), [])
  const reloadSoon = useDebouncedCallback(reload, RELOAD_DEBOUNCE_MS)

  useEffect(() => {
    if (!workspaceId) return
    let active = true
    getHome(workspaceId).then(
      (data) => {
        if (active) {
          setSummary(data)
          setLoadError('')
        }
      },
      (cause: unknown) => {
        if (active) setLoadError(errorMessage(cause))
      },
    )
    return () => {
      active = false
    }
  }, [workspaceId, revision])

  // One visit stamp per mount, after the first summary so FYI is read against the previous visit.
  useEffect(() => {
    if (!workspaceId || !summary || seenForRef.current === workspaceId) return
    seenForRef.current = workspaceId
    markHomeSeen(workspaceId).catch(() => {
      /* the visit stamp is best-effort */
    })
  }, [workspaceId, summary])

  useEventStream(workspaceId, HOME_EVENT_TOPICS, reloadSoon, Boolean(workspaceId))

  const commit = useCallback(
    async (pending: PendingUndo) => {
      if (timerRef.current !== undefined) {
        window.clearTimeout(timerRef.current)
        timerRef.current = undefined
      }
      if (pendingRef.current === pending) pendingRef.current = null
      try {
        if (pending.kind === 'answer') {
          await answerQuestion(pending.id, pending.text)
        } else {
          await changeQuestion(pending.id, 'skip')
        }
        setHiddenIds((ids) => ids.filter((id) => id !== pending.id))
        setToast(null)
        reload()
      } catch (cause) {
        setHiddenIds((ids) => ids.filter((id) => id !== pending.id))
        setToast({ message: errorMessage(cause), error: true, undoable: false })
      }
    },
    [reload],
  )

  const flush = useCallback(() => {
    const pending = pendingRef.current
    if (!pending) return
    pendingRef.current = null
    if (timerRef.current !== undefined) {
      window.clearTimeout(timerRef.current)
      timerRef.current = undefined
    }
    void commit(pending)
  }, [commit])

  const flushRef = useRef(flush)
  useEffect(() => {
    flushRef.current = flush
  })
  useEffect(() => () => flushRef.current(), [])

  const focusAsk = useCallback(() => {
    const wrap = askRef.current
    if (!wrap) return
    wrap.querySelector('input')?.focus()
    if (typeof wrap.scrollIntoView === 'function') wrap.scrollIntoView({ block: 'nearest' })
  }, [])

  function requestUndo(pending: PendingUndo) {
    flushRef.current()
    pendingRef.current = pending
    setHiddenIds((ids) => (ids.includes(pending.id) ? ids : [...ids, pending.id]))
    setToast({ message: UNDO_MESSAGE[pending.kind], error: false, undoable: true })
    timerRef.current = window.setTimeout(() => {
      timerRef.current = undefined
      void commit(pending)
    }, UNDO_DELAY_MS)
  }

  function undoPending() {
    const pending = pendingRef.current
    if (!pending) return
    pendingRef.current = null
    if (timerRef.current !== undefined) {
      window.clearTimeout(timerRef.current)
      timerRef.current = undefined
    }
    setHiddenIds((ids) => ids.filter((id) => id !== pending.id))
    setToast(null)
  }

  function onAnswer(question: HomeQuestion) {
    return async (text: string) => {
      requestUndo({ id: question.id, kind: 'answer', text })
    }
  }

  function onSkip(question: HomeQuestion) {
    return async () => {
      requestUndo({ id: question.id, kind: 'skip', text: '' })
    }
  }

  function questionRows(questions: HomeQuestion[], key: string) {
    if (questions.length === 0) return null
    return (
      <ul className="question-rows card" key={key}>
        {questions.map((question) => (
          <QuestionRow key={question.id} question={question} onAnswer={onAnswer(question)} onSkip={onSkip(question)} />
        ))}
      </ul>
    )
  }

  function fyiStrips(fyi: HomeSummary['fyi']) {
    return fyi.slice(0, FYI_MAX).map((item) => (
      <FyiStrip key={item.investigation_id} text={item.text} to={branchHref(item.investigation_id)} />
    ))
  }

  async function handleAsk(text: string) {
    if (!workspaceId) return
    setAskBusy(true)
    try {
      const created = await createInvestigation(workspaceId, {
        question: text,
        mode: 'directed',
        priority: 'interactive',
      })
      navigate(branchHref(created.investigation.id))
    } catch (cause) {
      setToast({ message: errorMessage(cause), error: true, undoable: false })
    } finally {
      setAskBusy(false)
    }
  }

  async function handleDiscovery() {
    if (!workspaceId) return
    setDiscoveryBusy(true)
    try {
      const created = await createInvestigation(workspaceId, {
        question: DISCOVERY_QUESTION,
        mode: 'discovery',
        priority: 'normal',
      })
      navigate(branchHref(created.investigation.id))
    } catch (cause) {
      setToast({ message: errorMessage(cause), error: true, undoable: false })
    } finally {
      setDiscoveryBusy(false)
    }
  }

  function stateParts(data: HomeSummary): ReactNode[] {
    const visible = data.questions.filter((question) => !hiddenIds.includes(question.id))
    const running = data.running
    const out: ReactNode[] = []

    if (data.state === 'needed') {
      out.push(
        <StatusLine key="status" tone="needed">
          {data.needed_count === 1
            ? 'Yes, I need you for one thing.'
            : `Yes, I need you for ${data.needed_count} things.`}
        </StatusLine>,
      )
      for (const action of data.actions) {
        out.push(<ActionRow key={`action-${action.connection_id}`} action={action} />)
      }
      const hero = visible.find((question) => question.blocking)
      if (hero) {
        const whyId = hero.blocking_investigation_ids[0]
        out.push(
          <HeroCard
            key={hero.id}
            question={hero}
            onAnswer={onAnswer(hero)}
            onSkip={onSkip(hero)}
            whyTo={whyId ? branchHref(whyId) : undefined}
          />,
        )
      }
      const later = visible.filter((question) => question !== hero)
      if (later.length > 0) {
        out.push(
          <div className="foryou-group" key="later">
            <h2 className="foryou-h2">Not urgent, if you have a minute</h2>
            {questionRows(later, 'later-rows')}
          </div>,
        )
      }
      out.push(...fyiStrips(data.fyi))
    } else if (data.state === 'not_pressing') {
      out.push(
        <StatusLine
          key="status"
          tone="pressing"
          lead="A few questions if you're free. None of them are blocking me, and skipping is fine."
        >
          Nothing pressing.
        </StatusLine>,
      )
      out.push(questionRows(visible, 'rows'))
      out.push(...fyiStrips(data.fyi))
    } else if (data.state === 'nothing_needed') {
      out.push(
        <div className="foryou-center" key="status">
          <Mascot mood="content" size={88} />
          <StatusLine
            tone="none"
            centered
            lead="I'll put anything that needs you right here. Meanwhile, here's what I'm working on."
          >
            Nothing needed from you.
          </StatusLine>
        </div>,
      )
      for (const thread of running) {
        out.push(<ThreadCard key={thread.investigation_id} thread={thread} />)
      }
      out.push(
        <div className="foryou-actions" key="actions">
          <Button onClick={focusAsk}>Ask me something</Button>
          <ButtonLink variant="secondary" to="/research?filter=finished">
            What did I find lately?
          </ButtonLink>
        </div>,
      )
      out.push(...fyiStrips(data.fyi))
    } else {
      out.push(
        <div className="foryou-center" key="status">
          <Mascot mood="asleep" size={88} />
          <StatusLine
            tone="none"
            centered
            lead="Everything open is either settled or waiting on new records. I'll start again when something changes, or when you ask."
          >
            Nothing needed. I&apos;m not researching anything right now.
          </StatusLine>
        </div>,
      )
      out.push(
        <div className="foryou-actions" key="actions">
          <Button onClick={focusAsk}>Ask me something</Button>
          <Button variant="secondary" disabled={discoveryBusy} onClick={() => void handleDiscovery()}>
            Look for something new
          </Button>
        </div>,
      )
      out.push(<FactsCard key="facts" facts={data.idle_facts} />)
      out.push(...fyiStrips(data.fyi))
    }

    out.push(
      <div className="foryou-ask" ref={askRef} key="ask">
        <AskBox
          onAsk={async (text) => {
            await handleAsk(text)
          }}
          busy={askBusy}
          initial={askInitial}
        />
      </div>,
    )
    if (data.state !== 'nothing_needed') {
      out.push(<ActivityStrip key="activity" titles={running.map((thread) => thread.title)} to="/research" />)
    }
    return out
  }

  const askStripped = useRef(false)
  useEffect(() => {
    if (!askInitial || askStripped.current) return
    askStripped.current = true
    navigate({ search: '' }, { replace: true })
  }, [askInitial, navigate])

  useEffect(() => {
    if (!askInitial || !summary) return
    focusAsk()
  }, [askInitial, summary, focusAsk])

  let body: ReactNode[]
  if (workspaceId && loadError) {
    body = [
      <div className="card foryou-error" role="alert" key="error">
        <p>{loadError}</p>
        <Button variant="secondary" onClick={reload}>
          Try again
        </Button>
      </div>,
    ]
  } else if (!workspaceId && workspaceError) {
    body = [
      <div className="card foryou-error" role="alert" key="error">
        <p>{workspaceError.message}</p>
        <Button variant="secondary" onClick={reloadWorkspace}>
          Try again
        </Button>
      </div>,
    ]
  } else if (!workspaceId) {
    body = missing ? (
      [
        <div className="foryou-center foryou-welcome" key="welcome">
          <Mascot mood="awake" size={88} />
          <h1>Hi, I&apos;m Aide.</h1>
          <p>
            Connect your records in Settings, or run <code>health-research demo</code> to explore with synthetic data.
          </p>
          <ButtonLink to="/settings#connections">Connect records</ButtonLink>
        </div>,
      ]
    ) : (
      [<Skeleton key="skeleton" />]
    )
  } else if (!summary) {
    body = [<Skeleton key="skeleton" />]
  } else {
    body = stateParts(summary)
  }

  return (
    <div className="foryou page-narrow">
      {body}
      {toast ? (
        <div className="undo-toast" role={toast.error ? 'alert' : 'status'}>
          <span>{toast.message}</span>
          {toast.undoable ? (
            <Button variant="quiet" size="sm" onClick={undoPending}>
              Undo
            </Button>
          ) : null}
        </div>
      ) : null}
      <p className="foryou-footer">Aide researches your records. It is not medical advice.</p>
    </div>
  )
}
