// Stub: the knowledge-view slice replaces this file.
import { useParams } from 'react-router-dom'
import Knowledge from '../Knowledge'
import KnowledgeDetail from '../KnowledgeDetail'

export default function KnowledgePage() {
  const { id } = useParams()
  return id ? <KnowledgeDetail /> : <Knowledge />
}
