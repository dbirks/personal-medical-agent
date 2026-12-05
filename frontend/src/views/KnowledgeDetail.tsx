import { useParams } from 'react-router-dom'
import EmptyState from '../components/EmptyState'
import PageHeader from '../components/PageHeader'

export default function KnowledgeDetail() {
  const { id: ident } = useParams()
  return (
    <>
      <PageHeader
        title={
          <>
            Knowledge object {ident ? <span className="mono">{ident}</span> : null}
          </>
        }
      />
      <EmptyState title="Knowledge detail arrives with the knowledge API" />
    </>
  )
}
