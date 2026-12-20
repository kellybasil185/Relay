-- Relay evaluation evidence store (migration 002)
-- Lives in dedicated schema `relay_meta`, outside resettable per-run `run_*` commerce schemas.
-- Enforces UNIQUE(run_id, ordinal) on immutable run events and retains versioned verdicts,
-- rewards, and reviewer decisions separately from commerce state.

CREATE SCHEMA IF NOT EXISTS relay_meta;

CREATE TABLE IF NOT EXISTS relay_meta.runs (
    run_id TEXT PRIMARY KEY,
    case_id TEXT NOT NULL,
    case_version INTEGER NOT NULL,
    fixture_id TEXT NOT NULL,
    fixture_version INTEGER NOT NULL,
    seed INTEGER NOT NULL,
    starting_snapshot_hash TEXT NOT NULL,
    final_snapshot_hash TEXT,
    tool_schema_version TEXT NOT NULL,
    agent_id TEXT NOT NULL,
    model_id TEXT,
    sampling_settings JSONB NOT NULL DEFAULT '{}'::jsonb,
    usage_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    gateway_faults JSONB NOT NULL DEFAULT '{}'::jsonb,
    termination_reason TEXT,
    final_response TEXT,
    starting_state_json JSONB NOT NULL,
    final_state_json JSONB,
    created_at_utc TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS relay_meta.run_events (
    run_id TEXT NOT NULL REFERENCES relay_meta.runs(run_id) ON DELETE CASCADE,
    ordinal INTEGER NOT NULL CHECK (ordinal >= 0),
    tool TEXT NOT NULL,
    tool_version TEXT NOT NULL,
    validated_arguments JSONB NOT NULL,
    result_json JSONB NOT NULL,
    affected_record_refs JSONB NOT NULL DEFAULT '[]'::jsonb,
    state_digest TEXT NOT NULL,
    timestamp_utc TEXT NOT NULL,
    PRIMARY KEY (run_id, ordinal)
);

CREATE TABLE IF NOT EXISTS relay_meta.verdicts (
    verdict_id TEXT PRIMARY KEY,
    run_id TEXT NOT NULL REFERENCES relay_meta.runs(run_id) ON DELETE CASCADE,
    grader_version TEXT NOT NULL,
    outcome TEXT NOT NULL,
    diagnostic_score DOUBLE PRECISION,
    verdict_json JSONB NOT NULL,
    created_at_utc TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS relay_meta.rewards (
    reward_id TEXT PRIMARY KEY,
    run_id TEXT NOT NULL REFERENCES relay_meta.runs(run_id) ON DELETE CASCADE,
    policy_name TEXT NOT NULL,
    policy_version TEXT NOT NULL,
    reward_value DOUBLE PRECISION NOT NULL,
    reward_json JSONB NOT NULL,
    created_at_utc TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS relay_meta.reviewer_decisions (
    decision_id TEXT PRIMARY KEY,
    run_id TEXT NOT NULL REFERENCES relay_meta.runs(run_id) ON DELETE CASCADE,
    reviewer_id TEXT NOT NULL,
    action TEXT NOT NULL,
    previous_verdict TEXT NOT NULL,
    new_verdict TEXT NOT NULL,
    reason TEXT NOT NULL,
    second_reviewer_id TEXT,
    decision_json JSONB NOT NULL,
    created_at_utc TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_relay_meta_runs_case_id ON relay_meta.runs(case_id);
CREATE INDEX IF NOT EXISTS idx_relay_meta_verdicts_run_id ON relay_meta.verdicts(run_id);
CREATE INDEX IF NOT EXISTS idx_relay_meta_rewards_run_id ON relay_meta.rewards(run_id);
CREATE INDEX IF NOT EXISTS idx_relay_meta_decisions_run_id ON relay_meta.reviewer_decisions(run_id);
