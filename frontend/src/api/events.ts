import { useCallback, useEffect, useRef } from 'react'

export interface StreamEvent {
  seq: number
  id: string
  workspace_id: string | null
  topic: string
  subject_id: string | null
  payload: Record<string, unknown>
  created_at: string
}

export interface SubscribeOptions {
  workspaceId?: string
  topics: readonly string[]
  onEvent: (event: StreamEvent) => void
  onError?: (err: Event) => void
}

function parseEventData(raw: string, fallbackTopic: string): StreamEvent | null {
  try {
    const parsed = JSON.parse(raw) as Partial<StreamEvent>
    if (!parsed || typeof parsed !== 'object') return null
    return {
      seq: typeof parsed.seq === 'number' ? parsed.seq : 0,
      id: typeof parsed.id === 'string' ? parsed.id : '',
      workspace_id: typeof parsed.workspace_id === 'string' ? parsed.workspace_id : null,
      topic: typeof parsed.topic === 'string' ? parsed.topic : fallbackTopic,
      subject_id: typeof parsed.subject_id === 'string' ? parsed.subject_id : null,
      payload: parsed.payload && typeof parsed.payload === 'object' ? parsed.payload : {},
      created_at: typeof parsed.created_at === 'string' ? parsed.created_at : '',
    }
  } catch {
    return null
  }
}

/** Subscribe to `/api/v1/events` via SSE; returns an unsubscribe cleanup function. */
export function subscribeEvents({ workspaceId, topics, onEvent, onError }: SubscribeOptions): () => void {
  if (typeof EventSource === 'undefined') {
    return () => {}
  }

  const query = workspaceId ? `?workspace_id=${encodeURIComponent(workspaceId)}` : ''
  const source = new EventSource(`/api/v1/events${query}`)

  const handleTopic = (topic: string) => (ev: MessageEvent) => {
    const parsed = parseEventData(String(ev.data ?? ''), topic)
    if (parsed) onEvent(parsed)
  }

  const listeners = topics.map((topic) => {
    const listener = handleTopic(topic)
    source.addEventListener(topic, listener as EventListener)
    return { topic, listener }
  })

  source.onmessage = (ev: MessageEvent) => {
    const parsed = parseEventData(String(ev.data ?? ''), 'message')
    if (parsed && (topics.length === 0 || topics.includes(parsed.topic))) {
      onEvent(parsed)
    }
  }

  if (onError) {
    source.onerror = onError
  }

  return () => {
    for (const { topic, listener } of listeners) {
      source.removeEventListener(topic, listener as EventListener)
    }
    source.close()
  }
}

/**
 * Debounce `fn`: calls made within `delayMs` of each other collapse into one
 * invocation `delayMs` after the last. The returned callback keeps the latest
 * `fn` and has a stable identity; the pending timer is cleared on unmount.
 */
export function useDebouncedCallback(fn: () => void, delayMs: number): () => void {
  const fnRef = useRef(fn)
  const delayRef = useRef(delayMs)
  const timer = useRef<number | undefined>(undefined)

  useEffect(() => {
    fnRef.current = fn
    delayRef.current = delayMs
  })

  useEffect(
    () => () => {
      if (timer.current !== undefined) window.clearTimeout(timer.current)
    },
    [],
  )

  return useCallback(() => {
    if (timer.current !== undefined) window.clearTimeout(timer.current)
    timer.current = window.setTimeout(() => {
      timer.current = undefined
      fnRef.current()
    }, delayRef.current)
  }, [])
}

/** React hook wrapping `subscribeEvents` with a stable callback ref. */
export function useEventStream(
  workspaceId: string | undefined,
  topics: readonly string[],
  onEvent: (event: StreamEvent) => void,
  enabled = true,
): void {
  const onEventRef = useRef(onEvent)
  const topicsKey = topics.join(',')

  useEffect(() => {
    onEventRef.current = onEvent
  }, [onEvent])

  useEffect(() => {
    if (!enabled) return
    const topicList = topicsKey ? topicsKey.split(',') : []
    return subscribeEvents({
      workspaceId,
      topics: topicList,
      onEvent: (ev) => onEventRef.current(ev),
    })
  }, [workspaceId, topicsKey, enabled])
}
