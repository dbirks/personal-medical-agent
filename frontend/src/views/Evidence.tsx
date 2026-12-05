import EmptyState from '../components/EmptyState'
import PageHeader from '../components/PageHeader'

export default function Evidence() {
  return (
    <>
      <PageHeader title="Evidence" description="Source library with versions and status" />
      <EmptyState title="No sources yet" />
    </>
  )
}
