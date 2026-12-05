-- Cross-store publication intents and outbox (spec §8.6, spike S0-D)
--
-- publication_intents is the durable witness of a knowledge changeset that is
-- being published across the operational SQLite store and the epistemic
-- LadybugDB graph. status transitions: pending -> applied | rejected | quarantined.
-- payload_json carries {"changeset": <KnowledgeChangeset dump>, "affected_jobs": [...]}
-- so a crash before the graph commit can be re-run and a crash after the graph
-- commit can be finalized without the original caller. digest is computed over
-- the changeset payload only (see knowledge/publication.py::_digest).

CREATE TABLE publication_intents (
  operation_id TEXT PRIMARY KEY,
  workspace_id TEXT NOT NULL REFERENCES workspaces(id),
  investigation_id TEXT,
  job_id TEXT,
  digest TEXT NOT NULL,
  expected_generation INTEGER NOT NULL,
  payload_json TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'applied', 'rejected', 'quarantined')),
  result_json TEXT,
  error TEXT,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);

CREATE INDEX idx_publication_intents_workspace_status
  ON publication_intents(workspace_id, status);

CREATE INDEX idx_publication_intents_investigation
  ON publication_intents(investigation_id);

-- Outbox: durable, idempotently-deduplicated downstream events/jobs that a
-- publication owes. dedupe_key is UNIQUE so re-finalization after a crash is a
-- no-op for rows already written.

CREATE TABLE outbox (
  id TEXT PRIMARY KEY,
  operation_id TEXT NOT NULL REFERENCES publication_intents(operation_id),
  kind TEXT NOT NULL,
  payload_json TEXT NOT NULL,
  dedupe_key TEXT UNIQUE,
  created_at TEXT NOT NULL,
  delivered_at TEXT
);

CREATE INDEX idx_outbox_operation
  ON outbox(operation_id);
