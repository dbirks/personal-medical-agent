import { useCurrentWorkspace } from '../../api/investigations'

/** Fixed "Synthetic data" pill; renders nothing at all for a personal workspace. */
export default function SyntheticTag() {
  const { workspace } = useCurrentWorkspace()
  if (workspace?.kind !== 'synthetic') return null
  return (
    <div className="synthetic-tag" role="status">
      Synthetic data
    </div>
  )
}
