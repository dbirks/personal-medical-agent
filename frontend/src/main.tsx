import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import App from './App'
import { WorkspaceProvider } from './api/workspaceContext'
import { ThemeProvider } from './theme/ThemeProvider'
import './styles/fonts'
import './styles/tokens.css'
import './styles/base.css'
import './styles/layout.css'
import './styles/workspace.css'
import './styles/aide.css'
import './styles/shell.css'

createRoot(document.getElementById('root')!).render(
  <StrictMode>
    <ThemeProvider>
      <WorkspaceProvider>
        <App />
      </WorkspaceProvider>
    </ThemeProvider>
  </StrictMode>,
)
