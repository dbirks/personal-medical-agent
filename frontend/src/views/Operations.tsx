import EmptyState from '../components/EmptyState'
import PageHeader from '../components/PageHeader'

export default function Operations() {
  return (
    <>
      <PageHeader title="Operations" description="Job and inference queues" />
      <EmptyState title="Queue is empty" />
    </>
  )
}
