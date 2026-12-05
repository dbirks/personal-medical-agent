CREATE INDEX IF NOT EXISTS idx_obs_workspace_active_id ON normalized_observations(workspace_id, superseded, id);
CREATE INDEX IF NOT EXISTS idx_events_workspace_active_id ON clinical_events(workspace_id, superseded, id);
CREATE INDEX IF NOT EXISTS idx_events_workspace_kind_active_id ON clinical_events(workspace_id, kind, superseded, id);
CREATE INDEX IF NOT EXISTS idx_import_runs_workspace_ns ON import_runs(workspace_id, namespace);
