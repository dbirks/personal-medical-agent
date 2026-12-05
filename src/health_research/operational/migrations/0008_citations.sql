CREATE TABLE citation_handles (
  handle TEXT PRIMARY KEY,
  workspace_id TEXT NOT NULL REFERENCES workspaces(id),
  investigation_id TEXT NOT NULL,
  execution_id TEXT NOT NULL,
  source_version_id TEXT NOT NULL REFERENCES source_versions(id),
  artifact_hash TEXT NOT NULL REFERENCES blobs(sha256),
  locator_json TEXT NOT NULL,
  excerpt_sha256 TEXT NOT NULL,
  excerpt TEXT NOT NULL,
  access_level TEXT NOT NULL,
  issued_at TEXT NOT NULL
);
CREATE INDEX idx_citation_handles_investigation ON citation_handles (investigation_id);
