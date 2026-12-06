// The "Workspaces" settings section: the workspace switcher plus a plain list
// of workspaces with their kind ("Personal" / "Synthetic data").
import WorkspaceSwitcher from '../../components/WorkspaceSwitcher'
import { useWorkspaceContext } from '../../api/workspaceContext'

function kindLabel(kind: string): string {
  return kind === 'personal' ? 'Personal' : 'Synthetic data'
}

export default function WorkspacesSection() {
  const context = useWorkspaceContext()

  return (
    <section id="workspaces" className="card settings-section" aria-labelledby="workspaces-heading">
      <h2 id="workspaces-heading">Workspaces</h2>
      <p className="settings-lead">
        You rarely need this. Synthetic workspaces hold made-up data for trying things out.
      </p>
      <WorkspaceSwitcher />
      {context && context.workspaces.length > 0 ? (
        <ul className="settings-workspaces">
          {context.workspaces.map((item) => (
            <li key={item.id}>
              <span className="settings-workspaces__name">{item.name}</span>{' '}
              <span className="settings-kind">{kindLabel(item.kind)}</span>
            </li>
          ))}
        </ul>
      ) : null}
    </section>
  )
}