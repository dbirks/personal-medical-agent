import { type RouteObject } from 'react-router-dom'
import Layout from './components/Layout'
import Evidence from './views/Evidence'
import EvidenceDetail from './views/EvidenceDetail'
import Home from './views/Home'
import InvestigationDetail from './views/InvestigationDetail'
import Investigations from './views/Investigations'
import Knowledge from './views/Knowledge'
import KnowledgeDetail from './views/KnowledgeDetail'
import NotFound from './views/NotFound'
import Operations from './views/Operations'
import Questions from './views/Questions'
import Settings from './views/Settings'
import Timeline from './views/Timeline'

export const routes: RouteObject[] = [
  {
    element: <Layout kind="synthetic" />,
    children: [
      { index: true, element: <Home /> },
      { path: 'investigations', element: <Investigations /> },
      { path: 'investigations/:id', element: <InvestigationDetail /> },
      { path: 'timeline', element: <Timeline /> },
      { path: 'knowledge', element: <Knowledge /> },
      { path: 'knowledge/:id', element: <KnowledgeDetail /> },
      { path: 'evidence', element: <Evidence /> },
      { path: 'evidence/:versionId', element: <EvidenceDetail /> },
      { path: 'questions', element: <Questions /> },
      { path: 'operations', element: <Operations /> },
      { path: 'settings', element: <Settings /> },
      { path: '*', element: <NotFound /> },
    ],
  },
]
