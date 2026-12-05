import EmptyState from '../components/EmptyState'
import PageHeader from '../components/PageHeader'

export default function Questions() {
  return (
    <>
      <PageHeader title="Questions" description="Information requests from research" />
      <EmptyState title="No open questions" />
    </>
  )
}
