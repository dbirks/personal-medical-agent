-- Inference broker request log (spec §10.1, §10.2).
-- No foreign keys to jobs: that table lands in 0004_jobs.sql.
CREATE TABLE inference_requests (
  id TEXT PRIMARY KEY, workspace_id TEXT, job_id TEXT, run_id TEXT, generation INTEGER,
  model_alias TEXT NOT NULL, priority INTEGER NOT NULL,
  status TEXT NOT NULL CHECK (status IN ('pending','running','succeeded','failed','cancelled','abandoned')),
  payload_sha256 TEXT NOT NULL, payload_json TEXT NOT NULL,
  response_json TEXT, error TEXT, usage_json TEXT,
  created_at TEXT NOT NULL, started_at TEXT, finished_at TEXT, queued_ms INTEGER, latency_ms INTEGER, attempts INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX ix_inference_status ON inference_requests(status, priority, created_at);
CREATE INDEX ix_inference_job ON inference_requests(job_id);
