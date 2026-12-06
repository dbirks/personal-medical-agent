export type WorkspaceKind = 'synthetic' | 'personal'

export default function SyntheticBanner({ kind }: { kind: WorkspaceKind | undefined }) {
  if (kind !== 'synthetic') return null
  return (
    <div className="synthetic-banner" role="status">
      SYNTHETIC WORKSPACE — fictional data for development and demonstration
    </div>
  )
}
