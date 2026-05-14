from __future__ import annotations

import sqlite3
from dataclasses import asdict, dataclass
from importlib.resources import files
from pathlib import Path
from typing import Iterable


@dataclass(frozen=True)
class Job:
    job_id: str
    instance_id: int
    kind: str               # 'notebook' | 'background'
    label: str | None
    command: str
    tmux_session: str
    remote_workdir: str
    remote_input: str | None
    remote_output: str | None
    started_at: str
    finished_at: str | None
    exit_code: int | None
    status: str             # 'running' | 'completed' | 'failed' | 'unknown'


def _migrations_sql() -> str:
    return files("vast_mcp").joinpath("migrations.sql").read_text()


class State:
    def __init__(self, conn: sqlite3.Connection) -> None:
        self._conn = conn

    @classmethod
    def connect(cls, db_path: Path) -> "State":
        conn = sqlite3.connect(db_path)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.executescript(_migrations_sql())
        conn.commit()
        return cls(conn)

    def close(self) -> None:
        self._conn.close()

    def get_active_instance(self) -> int | None:
        row = self._conn.execute(
            "SELECT instance_id FROM active_instance WHERE id = 1"
        ).fetchone()
        return int(row["instance_id"]) if row else None

    def set_active_instance(self, instance_id: int) -> None:
        from datetime import datetime, timezone
        now = datetime.now(timezone.utc).isoformat()
        self._conn.execute(
            "INSERT INTO active_instance (id, instance_id, set_at) VALUES (1, ?, ?) "
            "ON CONFLICT(id) DO UPDATE SET instance_id = excluded.instance_id, "
            "set_at = excluded.set_at",
            (instance_id, now),
        )
        self._conn.commit()

    def insert_job(self, job: Job) -> None:
        self._conn.execute(
            "INSERT INTO jobs (job_id, instance_id, kind, label, command, "
            "tmux_session, remote_workdir, remote_input, remote_output, "
            "started_at, finished_at, exit_code, status) "
            "VALUES (:job_id, :instance_id, :kind, :label, :command, "
            ":tmux_session, :remote_workdir, :remote_input, :remote_output, "
            ":started_at, :finished_at, :exit_code, :status)",
            asdict(job),
        )
        self._conn.commit()

    def get_job(self, job_id: str) -> Job | None:
        row = self._conn.execute(
            "SELECT * FROM jobs WHERE job_id = ?", (job_id,)
        ).fetchone()
        return _row_to_job(row) if row else None

    def update_job(self, job_id: str, **fields) -> None:
        if not fields:
            return
        allowed = {"status", "finished_at", "exit_code", "remote_output"}
        bad = set(fields) - allowed
        if bad:
            raise ValueError(f"cannot update fields: {bad}")
        set_clause = ", ".join(f"{k} = :{k}" for k in fields)
        params = {**fields, "job_id": job_id}
        self._conn.execute(
            f"UPDATE jobs SET {set_clause} WHERE job_id = :job_id", params
        )
        self._conn.commit()

    def list_jobs(self, status: str | None) -> list[Job]:
        if status is None:
            rows = self._conn.execute(
                "SELECT * FROM jobs ORDER BY started_at DESC"
            ).fetchall()
        else:
            rows = self._conn.execute(
                "SELECT * FROM jobs WHERE status = ? ORDER BY started_at DESC",
                (status,),
            ).fetchall()
        return [_row_to_job(r) for r in rows]


def _row_to_job(row: sqlite3.Row) -> Job:
    return Job(
        job_id=row["job_id"],
        instance_id=int(row["instance_id"]),
        kind=row["kind"],
        label=row["label"],
        command=row["command"],
        tmux_session=row["tmux_session"],
        remote_workdir=row["remote_workdir"],
        remote_input=row["remote_input"],
        remote_output=row["remote_output"],
        started_at=row["started_at"],
        finished_at=row["finished_at"],
        exit_code=row["exit_code"] if row["exit_code"] is not None else None,
        status=row["status"],
    )
