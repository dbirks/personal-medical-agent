import type { ReactNode } from 'react'

export type Kind =
  | 'question'
  | 'changed'
  | 'finding'
  | 'hypothesis'
  | 'noticed'
  | 'needs_you'
  | 'waiting'
  | 'dead_end'
  | 'contested'
  | 'stale'
  | 'observation'
  | 'gap'
  | 'supported'
  | 'you_asked'

const KIND_LABELS: Record<Kind, string> = {
  question: 'Question',
  changed: 'Changed',
  finding: 'Finding',
  hypothesis: 'Hypothesis · exploring',
  noticed: 'I noticed this',
  needs_you: 'Needs you',
  waiting: 'Waiting',
  dead_end: 'Dead end',
  contested: 'Contested',
  stale: 'Stale',
  observation: 'Your observation',
  gap: 'Gap',
  supported: 'Supported',
  you_asked: 'You asked',
}

export default function KindChip({ kind, children }: { kind: Kind; children?: ReactNode }) {
  return <span className={`chip chip--${kind}`}>{children ?? KIND_LABELS[kind]}</span>
}
