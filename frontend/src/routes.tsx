import { Navigate, useLocation, useParams, type RouteObject } from 'react-router-dom'
import Layout from './components/Layout'
import Evidence from './views/Evidence'
import EvidenceDetail from './views/EvidenceDetail'
import Home from './views/Home'
import InvestigationDetail from './views/InvestigationDetail'
import Investigations from './views/Investigations'
import Knowledge from './views/Knowledge'
import KnowledgeDetail from './views/KnowledgeDetail'
import NotFound from './views/NotFound'
import Settings from './views/Settings'
import Timeline from './views/Timeline'

/** Redirect an old route to its Aide home, keeping the query string. Path params are substituted. */
function Redirect({ to }: { to: string }) {
  const params = useParams()
  const { search, hash } = useLocation()
  const path = to.replace(/:(\w+)/g, (_, name: string) => encodeURIComponent(params[name] ?? ''))
  return <Navigate to={`${path}${search}${hash}`} replace />
}

export const routes: RouteObject[] = [
  {
    element: <Layout />,
    children: [
      { index: true, element: <Home /> },
      { path: 'research', element: <Investigations /> },
      { path: 'research/:id', element: <InvestigationDetail /> },
      { path: 'knowledge', element: <Knowledge /> },
      { path: 'knowledge/:id', element: <KnowledgeDetail /> },
      { path: 'records', element: <Evidence /> },
      { path: 'records/timeline', element: <Timeline /> },
      { path: 'records/source/:versionId', element: <EvidenceDetail /> },
      { path: 'settings', element: <Settings /> },
      // Old routes (pre-Aide) keep working.
      { path: 'questions', element: <Redirect to="/" /> },
      { path: 'investigations', element: <Redirect to="/research" /> },
      { path: 'investigations/:id', element: <Redirect to="/research/:id" /> },
      { path: 'timeline', element: <Redirect to="/records/timeline" /> },
      { path: 'evidence', element: <Redirect to="/records" /> },
      { path: 'evidence/:versionId', element: <Redirect to="/records/source/:versionId" /> },
      { path: 'operations', element: <Navigate to="/settings#engine" replace /> },
      { path: '*', element: <NotFound /> },
    ],
  },
]
