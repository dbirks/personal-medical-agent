// Stub: the research-view slice replaces this file.
import { useParams } from 'react-router-dom'
import InvestigationDetail from '../InvestigationDetail'
import Investigations from '../Investigations'

export default function Research() {
  const { id } = useParams()
  return id ? <InvestigationDetail /> : <Investigations />
}
