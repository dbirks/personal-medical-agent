import { Link } from 'react-router-dom'
import EmptyState from '../components/EmptyState'
import PageHeader from '../components/PageHeader'

export default function NotFound() {
  return (
    <>
      <PageHeader title="Not found" description="This route does not exist." />
      <EmptyState title="Page not found" hint={<Link to="/">Back to Home</Link>} />
    </>
  )
}
