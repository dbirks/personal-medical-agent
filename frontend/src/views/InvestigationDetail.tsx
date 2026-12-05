import { useParams } from 'react-router-dom'
import EmptyState from '../components/EmptyState'
import PageHeader from '../components/PageHeader'

export default function InvestigationDetail() {
  const { id: ident } = useParams()
  return (
    <>
      <PageHeader
        title={
          <>
            Investigation {ident ? <span className="mono">{ident}</span> : null}
          </>
        }
      />
      <EmptyState title="Investigation detail arrives with the investigations API" />
    </>
  )
}
