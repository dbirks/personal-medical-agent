import { useParams } from 'react-router-dom'
import EmptyState from '../components/EmptyState'
import PageHeader from '../components/PageHeader'

export default function EvidenceDetail() {
  const { versionId: ident } = useParams()
  return (
    <>
      <PageHeader
        title={
          <>
            Source version {ident ? <span className="mono">{ident}</span> : null}
          </>
        }
      />
      <EmptyState title="Source version detail arrives with the evidence API" />
    </>
  )
}
