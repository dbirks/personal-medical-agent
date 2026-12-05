export type WorkspaceKind = 'synthetic' | 'real'

export default function SyntheticBanner({ kind }: { kind: WorkspaceKind }) {
  if (kind !== 'synthetic') return null
  return (
    <div className="synthetic-banner" role="status">
      SYNTHETIC WORKSPACE — fictional data for development and demonstration
    </div>
  )
}
