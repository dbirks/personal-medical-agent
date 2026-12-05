-- Investigations, persistent jobs, dependencies, research notes, and information requests (spec §9, §10.1)

CREATE TABLE investigations (
  id TEXT PRIMARY KEY,
  workspace_id TEXT NOT NULL REFERENCES workspaces(id),
  parent_id TEXT REFERENCES investigations(id),
  objective_json TEXT NOT NULL,
  origin TEXT NOT NULL CHECK (origin IN ('user', 'system_event', 'parent_job')),
  priority INTEGER NOT NULL,
  generation INTEGER NOT NULL,
  dedupe_key TEXT,
  status TEXT NOT NULL CHECK (status IN ('queued', 'running', 'waiting', 'paused', 'completed', 'failed', 'cancelled')),
  outcome_json TEXT,
  termination_reason TEXT,
  reopened_from_id TEXT REFERENCES investigations(id),
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);

CREATE UNIQUE INDEX idx_investigations_dedupe
  ON investigations(workspace_id, dedupe_key)
  WHERE dedupe_key IS NOT NULL;

CREATE INDEX idx_investigations_workspace_status
  ON investigations(workspace_id, status, created_at);

CREATE INDEX idx_investigations_parent
  ON investigations(parent_id);

CREATE TABLE investigation_events (
  id TEXT PRIMARY KEY,
  investigation_id TEXT NOT NULL REFERENCES investigations(id),
  from_status TEXT,
  to_status TEXT NOT NULL,
  reason TEXT,
  created_at TEXT NOT NULL
);

CREATE INDEX idx_investigation_events_inv
  ON investigation_events(investigation_id, created_at);

CREATE TABLE jobs (
  id TEXT PRIMARY KEY,
  workspace_id TEXT NOT NULL REFERENCES workspaces(id),
  investigation_id TEXT REFERENCES investigations(id),
  kind TEXT NOT NULL,
  status TEXT NOT NULL CHECK (status IN ('queued', 'running', 'waiting', 'paused', 'succeeded', 'failed', 'cancelled')),
  priority INTEGER NOT NULL,
  available_at TEXT NOT NULL,
  attempt INTEGER NOT NULL DEFAULT 0,
  max_attempts INTEGER NOT NULL DEFAULT 5,
  lease_owner TEXT,
  lease_token TEXT,
  lease_until TEXT,
  heartbeat_at TEXT,
  cancel_requested INTEGER NOT NULL DEFAULT 0,
  generation INTEGER NOT NULL,
  dedupe_key TEXT,
  payload_json TEXT NOT NULL DEFAULT '{}',
  result_json TEXT,
  error TEXT,
  wait_reason TEXT,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);

CREATE UNIQUE INDEX idx_jobs_dedupe
  ON jobs(dedupe_key)
  WHERE dedupe_key IS NOT NULL;

CREATE INDEX idx_jobs_schedule
  ON jobs(status, priority, available_at);

CREATE INDEX idx_jobs_investigation
  ON jobs(investigation_id);

CREATE INDEX idx_jobs_workspace_gen
  ON jobs(workspace_id, generation, status);

CREATE TABLE job_dependencies (
  waiter_id TEXT NOT NULL REFERENCES jobs(id),
  dependency_id TEXT NOT NULL REFERENCES jobs(id),
  required INTEGER NOT NULL DEFAULT 1,
  result_status TEXT,
  PRIMARY KEY (waiter_id, dependency_id)
);

CREATE INDEX idx_job_dependencies_dep
  ON job_dependencies(dependency_id);

CREATE TABLE research_notes (
  id TEXT PRIMARY KEY,
  investigation_id TEXT NOT NULL REFERENCES investigations(id),
  version INTEGER NOT NULL,
  author TEXT NOT NULL,
  content_json TEXT NOT NULL,
  source_refs_json TEXT NOT NULL DEFAULT '[]',
  created_at TEXT NOT NULL
);

CREATE UNIQUE INDEX idx_research_notes_inv_ver
  ON research_notes(investigation_id, version);

CREATE TABLE information_requests (
  id TEXT PRIMARY KEY,
  workspace_id TEXT NOT NULL REFERENCES workspaces(id),
  question TEXT NOT NULL,
  motivation TEXT NOT NULL,
  gap_refs_json TEXT NOT NULL DEFAULT '[]',
  status TEXT NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'answered', 'skipped', 'deferred')),
  answer_source_version_id TEXT,
  created_at TEXT NOT NULL,
  answered_at TEXT
);

CREATE INDEX idx_information_requests_ws_status
  ON information_requests(workspace_id, status);

CREATE TABLE information_request_waiters (
  request_id TEXT NOT NULL REFERENCES information_requests(id),
  job_id TEXT NOT NULL REFERENCES jobs(id),
  PRIMARY KEY (request_id, job_id)
);
