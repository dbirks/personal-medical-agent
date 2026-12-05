import EmptyState from '../components/EmptyState'
import PageHeader from '../components/PageHeader'

export default function Investigations() {
  return (
    <>
      <PageHeader title="Investigations" description="Research questions and their status" />
      <EmptyState title="No investigations yet" />
    </>
  )
}
