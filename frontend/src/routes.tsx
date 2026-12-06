import { Navigate, useLocation, useParams, type RouteObject } from 'react-router-dom'
import Layout from './components/Layout'
import ForYou from './views/ForYou'
import KnowledgePage from './views/knowledge/KnowledgePage'
import Passage from './views/records/Passage'
import Records from './views/records/Records'
import RecordsTimeline from './views/records/RecordsTimeline'
import Research from './views/research/Research'
import NotFound from './views/NotFound'
import Settings from './views/Settings'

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
      { index: true, element: <ForYou /> },
      { path: 'research', element: <Research /> },
      { path: 'research/:id', element: <Research /> },
      { path: 'knowledge', element: <KnowledgePage /> },
      { path: 'knowledge/:id', element: <KnowledgePage /> },
      { path: 'records', element: <Records /> },
      { path: 'records/timeline', element: <RecordsTimeline /> },
      { path: 'records/source/:versionId', element: <Passage /> },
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
