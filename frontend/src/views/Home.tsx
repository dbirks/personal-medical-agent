import EmptyState from '../components/EmptyState'
import PageHeader from '../components/PageHeader'

export default function Home() {
  return (
    <>
      <PageHeader title="Home" description="Profile, coverage, recent changes and active research" />
      <EmptyState
        title="No workspace data yet"
        hint={
          <>
            Import the synthetic fixtures with <code>health-research demo</code>.
          </>
        }
      />
    </>
  )
}
