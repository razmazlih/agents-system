CREATE TABLE local_learning_settings (
    project TEXT PRIMARY KEY REFERENCES projects(id) ON DELETE CASCADE,
    enabled INTEGER NOT NULL CHECK(enabled IN (0,1)),
    daily_tokens INTEGER NOT NULL CHECK(daily_tokens BETWEEN 1 AND 10000000),
    reserved_tokens INTEGER NOT NULL DEFAULT 0,
    budget_day TEXT NOT NULL DEFAULT '',
    last_served TEXT NOT NULL DEFAULT ''
);
CREATE TABLE local_experiments (
    id TEXT PRIMARY KEY, project TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    fingerprint TEXT NOT NULL, plan TEXT NOT NULL, baseline TEXT NOT NULL, candidate TEXT NOT NULL,
    area TEXT NOT NULL, hypothesis TEXT NOT NULL, model TEXT NOT NULL, model_digest TEXT NOT NULL,
    revision TEXT NOT NULL, state TEXT NOT NULL DEFAULT 'running', reason TEXT, metrics TEXT,
    updated_at TEXT NOT NULL, UNIQUE(project,fingerprint)
);
CREATE TABLE local_learning_steps (
    experiment TEXT NOT NULL REFERENCES local_experiments(id) ON DELETE CASCADE, step INTEGER NOT NULL,
    attempts INTEGER NOT NULL, receipt TEXT, PRIMARY KEY(experiment,step)
);
CREATE TABLE local_runtime_policies (
    id TEXT PRIMARY KEY, project TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    experiment TEXT NOT NULL REFERENCES local_experiments(id) ON DELETE CASCADE,
    scope_key TEXT NOT NULL, scope TEXT NOT NULL, baseline TEXT NOT NULL, candidate TEXT NOT NULL,
    evidence TEXT NOT NULL, candidate_digest TEXT NOT NULL, review_digest TEXT NOT NULL,
    previous TEXT REFERENCES local_runtime_policies(id), state TEXT NOT NULL DEFAULT 'pending',
    created_at TEXT NOT NULL, UNIQUE(project,candidate_digest)
);
CREATE UNIQUE INDEX local_runtime_active ON local_runtime_policies(project,scope_key) WHERE state='active';
CREATE TABLE local_case_proposals (
    project TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    id TEXT NOT NULL, version INTEGER NOT NULL, descriptor TEXT NOT NULL,
    source TEXT NOT NULL, state TEXT NOT NULL DEFAULT 'proposed',
    validation TEXT, reason TEXT, created_at TEXT NOT NULL,
    PRIMARY KEY(project,id)
);
