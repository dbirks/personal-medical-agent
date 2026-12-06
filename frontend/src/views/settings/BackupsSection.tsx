// The "Backups" settings section: static copy, no API calls.
export default function BackupsSection() {
  return (
    <section id="backups" className="card settings-section" aria-labelledby="backups-heading">
      <h2 id="backups-heading">Backups</h2>
      <p className="settings-lead">I keep a nightly copy of everything.</p>
      <ul className="settings-backups">
        <li>A nightly job calls the online backup endpoint when BACKUP_TOKEN is set (14 kept by default).</li>
        <li>
          Offline backup:{' '}
          <code>uv run health-research backup</code>.
        </li>
        <li>
          Restore and troubleshooting: see <code>docs/runbooks/backup-restore.md</code>.
        </li>
      </ul>
    </section>
  )
}