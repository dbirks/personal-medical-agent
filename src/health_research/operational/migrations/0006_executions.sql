-- Execution traces, idempotent tool-effect ledger, and agent session persistence (spec §10.1, §10.3, §18.1)

CREATE TABLE executions (
  id TEXT PRIMARY KEY,
  workspace_id TEXT,
  investigation_id TEXT,
  job_id TEXT,
  run_id TEXT,
  parent_execution_id TEXT REFERENCES executions(id),
  type TEXT NOT NULL CHECK (
    type IN ('agent_run', 'model_request', 'tool_call', 'analysis', 'import', 'literature', 'validation', 'publication')
  ),
  name TEXT NOT NULL,
  status TEXT NOT NULL CHECK (status IN ('running', 'succeeded', 'failed', 'cancelled', 'abandoned')),
  started_at TEXT NOT NULL,
  ended_at TEXT,
  duration_ms INTEGER,
  input_refs_json TEXT,
  output_refs_json TEXT,
  error_class TEXT,
  error TEXT,
  metadata_json TEXT,
  usage_json TEXT,
  prompt_version TEXT,
  tool_schema_version TEXT,
  model_alias TEXT
);

CREATE INDEX idx_executions_investigation ON executions (investigation_id, started_at, id);
CREATE INDEX idx_executions_run ON executions (run_id, started_at, id);
CREATE INDEX idx_executions_job ON executions (job_id);
CREATE INDEX idx_executions_workspace ON executions (workspace_id, started_at);
CREATE INDEX idx_executions_parent ON executions (parent_execution_id);

CREATE TABLE tool_effects (
  id TEXT PRIMARY KEY,
  run_id TEXT NOT NULL,
  tool_call_id TEXT NOT NULL,
  tool_name TEXT NOT NULL,
  args_sha256 TEXT NOT NULL,
  state TEXT NOT NULL CHECK (state IN ('started', 'completed', 'failed', 'unknown')),
  effect_ref TEXT,
  result_json TEXT,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  UNIQUE (run_id, tool_call_id)
);

CREATE INDEX idx_tool_effects_state ON tool_effects (state, updated_at);

CREATE TABLE agent_sessions (
  id TEXT PRIMARY KEY,
  investigation_id TEXT,
  job_id TEXT,
  run_id TEXT NOT NULL UNIQUE,
  revision INTEGER NOT NULL DEFAULT 1,
  conversation_json TEXT NOT NULL,
  pending_tool_calls_json TEXT NOT NULL DEFAULT '[]',
  notebook_version INTEGER,
  checkpoint_ref TEXT,
  status TEXT NOT NULL CHECK (status IN ('active', 'suspended', 'completed', 'abandoned')),
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);

CREATE INDEX idx_agent_sessions_status ON agent_sessions (status, updated_at);
CREATE INDEX idx_agent_sessions_investigation ON agent_sessions (investigation_id);

CREATE TABLE agent_session_history (
  session_id TEXT NOT NULL REFERENCES agent_sessions(id),
  revision INTEGER NOT NULL,
  conversation_sha256 TEXT NOT NULL,
  created_at TEXT NOT NULL,
  PRIMARY KEY (session_id, revision)
);
