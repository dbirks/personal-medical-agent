-- Aide For you: suggested quick answers on information requests and per-workspace last visit (FYI "since").
ALTER TABLE information_requests ADD COLUMN suggested_answers_json TEXT NOT NULL DEFAULT '[]';

CREATE TABLE workspace_visits (
  workspace_id TEXT PRIMARY KEY REFERENCES workspaces(id),
  last_seen_at TEXT,
  previous_seen_at TEXT
);
