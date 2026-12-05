import EmptyState from '../components/EmptyState'
import PageHeader from '../components/PageHeader'

export default function Timeline() {
  return (
    <>
      <PageHeader title="Timeline" description="Normalized records with original values and dates" />
      <EmptyState title="No records imported" />
    </>
  )
}
