-- SMART on FHIR connections (spec §6.1, §16.4)

CREATE TABLE connections (
  id TEXT PRIMARY KEY,
  workspace_id TEXT NOT NULL REFERENCES workspaces(id),
  provider_base TEXT NOT NULL,
  patient_id TEXT,
  scopes_json TEXT NOT NULL DEFAULT '[]',
  status TEXT NOT NULL CHECK (status IN ('connected', 'needs_reauth', 'disconnected')),
  created_at TEXT NOT NULL,
  last_sync_at TEXT,
  last_error TEXT
);

CREATE INDEX idx_connections_workspace
  ON connections(workspace_id, created_at);
