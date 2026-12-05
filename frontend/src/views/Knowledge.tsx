import EmptyState from '../components/EmptyState'
import PageHeader from '../components/PageHeader'

export default function Knowledge() {
  return (
    <>
      <PageHeader title="Knowledge" description="Claims, arguments and provenance" />
      <EmptyState title="No published knowledge yet" />
    </>
  )
}
