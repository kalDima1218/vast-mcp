CREATE TABLE IF NOT EXISTS active_instance (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    instance_id INTEGER NOT NULL,
    set_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS jobs (
    job_id         TEXT PRIMARY KEY,
    instance_id    INTEGER NOT NULL,
    kind           TEXT NOT NULL,
    label          TEXT,
    command        TEXT NOT NULL,
    tmux_session   TEXT NOT NULL,
    remote_workdir TEXT NOT NULL,
    remote_input   TEXT,
    remote_output  TEXT,
    started_at     TEXT NOT NULL,
    finished_at    TEXT,
    exit_code      INTEGER,
    status         TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_jobs_status ON jobs(status);
CREATE INDEX IF NOT EXISTS idx_jobs_instance ON jobs(instance_id);
