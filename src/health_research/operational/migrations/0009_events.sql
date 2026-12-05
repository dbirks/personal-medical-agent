-- Durable, resumable event stream (spec §16.4, §18.1)

CREATE TABLE events (
  seq INTEGER PRIMARY KEY AUTOINCREMENT,
  id TEXT UNIQUE NOT NULL,
  workspace_id TEXT,
  topic TEXT NOT NULL,
  subject_id TEXT,
  payload_json TEXT NOT NULL,
  created_at TEXT NOT NULL
);

CREATE INDEX idx_events_workspace_seq
  ON events(workspace_id, seq);
