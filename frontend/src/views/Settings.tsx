import EmptyState from '../components/EmptyState'
import PageHeader from '../components/PageHeader'

export default function Settings() {
  return (
    <>
      <PageHeader title="Settings" description="Connections, model readiness, privacy and backups" />
      <EmptyState title="Settings arrive with the settings API" />
    </>
  )
}
