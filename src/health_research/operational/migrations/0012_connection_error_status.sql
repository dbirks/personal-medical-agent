-- Allow status 'error' on connections (a sync that fails for a non-auth reason, e.g. network) by rebuilding the
-- table: SQLite cannot alter a CHECK constraint in place. No table references connections.

CREATE TABLE connections_new (
  id TEXT PRIMARY KEY,
  workspace_id TEXT NOT NULL REFERENCES workspaces(id),
  provider_base TEXT NOT NULL,
  patient_id TEXT,
  scopes_json TEXT NOT NULL DEFAULT '[]',
  status TEXT NOT NULL CHECK (status IN ('connected', 'needs_reauth', 'error', 'disconnected')),
  created_at TEXT NOT NULL,
  last_sync_at TEXT,
  last_error TEXT
);

INSERT INTO connections_new (id, workspace_id, provider_base, patient_id, scopes_json, status, created_at, last_sync_at, last_error)
  SELECT id, workspace_id, provider_base, patient_id, scopes_json, status, created_at, last_sync_at, last_error FROM connections;

DROP TABLE connections;

ALTER TABLE connections_new RENAME TO connections;

CREATE INDEX idx_connections_workspace
  ON connections(workspace_id, created_at);
