// Lifecycle controls for one branch (same calls and availability rules the old
// investigation detail used; docs/design/aide-brief.md §5.3).
import type { InvestigationStatus } from '../../api/investigations'
import { isPausableStatus, isTerminalStatus } from '../../api/investigations'
import { Button } from '../../components/aide/Button'

export interface BranchActionsProps {
  status: InvestigationStatus
  busy?: boolean
  onPause: () => void
  onResume: () => void
  onCancel: () => void
  onReopen: () => void
}

/** Pause / Resume / Cancel while the thread is live, Reopen once it has stopped. */
export default function BranchActions({ status, busy = false, onPause, onResume, onCancel, onReopen }: BranchActionsProps) {
  const settled = isTerminalStatus(status)
  return (
    <div className="branch-actions">
      {isPausableStatus(status) ? (
        <Button variant="secondary" size="sm" disabled={busy} onClick={onPause}>
          Pause
        </Button>
      ) : null}
      {status === 'paused' ? (
        <Button variant="secondary" size="sm" disabled={busy} onClick={onResume}>
          Resume
        </Button>
      ) : null}
      {!settled ? (
        <Button variant="quiet" size="sm" disabled={busy} onClick={onCancel}>
          Cancel
        </Button>
      ) : null}
      {settled ? (
        <Button variant="secondary" size="sm" disabled={busy} onClick={onReopen}>
          Reopen
        </Button>
      ) : null}
    </div>
  )
}
