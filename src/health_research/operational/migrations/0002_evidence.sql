-- Evidence vault + source catalog (spec §5.1-5.4)
CREATE TABLE blobs (
  sha256 TEXT PRIMARY KEY CHECK (length(sha256) = 64),
  size INTEGER NOT NULL CHECK (size >= 0),
  media_type TEXT NOT NULL,
  created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now'))
);

CREATE TABLE sources (
  id TEXT PRIMARY KEY,
  workspace_id TEXT NOT NULL REFERENCES workspaces(id),
  kind TEXT NOT NULL CHECK (kind IN ('fhir','clinical_document','publication','user_observation','analysis_result','manual_import')),
  origin_namespace TEXT NOT NULL,
  external_key TEXT NOT NULL,
  external_identifiers_json TEXT NOT NULL DEFAULT '{}',
  created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
  UNIQUE (workspace_id, kind, origin_namespace, external_key)
);

CREATE INDEX idx_sources_lookup ON sources (kind, origin_namespace, external_key);

CREATE TABLE source_versions (
  id TEXT PRIMARY KEY,
  workspace_id TEXT NOT NULL REFERENCES workspaces(id),
  source_id TEXT NOT NULL REFERENCES sources(id),
  kind TEXT NOT NULL CHECK (kind IN ('fhir','clinical_document','publication','user_observation','analysis_result','manual_import')),
  raw_blob_sha256 TEXT NOT NULL REFERENCES blobs(sha256),
  media_type TEXT NOT NULL,
  content_hash TEXT,
  provider_version TEXT,
  source_effective_time TEXT,
  parent_source_version_ids_json TEXT NOT NULL DEFAULT '[]',
  acquisition_execution_id TEXT,
  access_level TEXT NOT NULL CHECK (access_level IN ('metadata_only','abstract','full_text','record','derived')),
  acquired_at TEXT NOT NULL,
  created_at TEXT NOT NULL
);

-- Identity lookup for reimport: (source_id, provider_version, content_hash) per spec §5.2.
CREATE INDEX idx_source_versions_identity ON source_versions (source_id, provider_version, content_hash);
CREATE INDEX idx_source_versions_workspace ON source_versions (workspace_id, kind, id);
CREATE INDEX idx_source_versions_blob ON source_versions (raw_blob_sha256);

CREATE TABLE source_status_events (
  id TEXT PRIMARY KEY,
  source_version_id TEXT NOT NULL REFERENCES source_versions(id),
  status TEXT NOT NULL CHECK (status IN ('active','corrected','superseded','entered_in_error','retracted','partial_concern','unavailable','unknown')),
  reported_by TEXT NOT NULL,
  supporting_source_version_id TEXT REFERENCES source_versions(id),
  scope TEXT,
  note TEXT,
  created_at TEXT NOT NULL
);

CREATE INDEX idx_status_events_version ON source_status_events (source_version_id, created_at, id);

CREATE TABLE acquisitions (
  id TEXT PRIMARY KEY,
  source_version_id TEXT NOT NULL REFERENCES source_versions(id),
  acquired_at TEXT NOT NULL,
  acquisition_uri TEXT,
  execution_id TEXT,
  outcome TEXT NOT NULL CHECK (outcome IN ('new_version','reused','anomaly')),
  note TEXT
);

CREATE INDEX idx_acquisitions_version ON acquisitions (source_version_id, acquired_at);
CREATE INDEX idx_acquisitions_execution ON acquisitions (execution_id);
