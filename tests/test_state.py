from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

import pytest

from vast_mcp.state import Job, State


@pytest.fixture
def state(tmp_db: Path) -> State:
    return State.connect(tmp_db)


def test_migrations_idempotent(tmp_db: Path) -> None:
    State.connect(tmp_db).close()
    State.connect(tmp_db).close()  # second call must not raise


def test_active_instance_roundtrip(state: State) -> None:
    assert state.get_active_instance() is None
    state.set_active_instance(123)
    assert state.get_active_instance() == 123
    state.set_active_instance(456)
    assert state.get_active_instance() == 456


def test_insert_and_get_job(state: State) -> None:
    job = Job(
        job_id="abc-123",
        instance_id=42,
        kind="background",
        label=None,
        command="echo hi",
        tmux_session="job_abc12345",
        remote_workdir="/root/workspace/abc-123",
        remote_input=None,
        remote_output="/root/workspace/abc-123/stdout.log",
        started_at=datetime(2026, 5, 14, 12, 0, tzinfo=timezone.utc).isoformat(),
        finished_at=None,
        exit_code=None,
        status="running",
    )
    state.insert_job(job)
    got = state.get_job("abc-123")
    assert got == job


def test_get_missing_job_returns_none(state: State) -> None:
    assert state.get_job("nope") is None


def test_update_job_status(state: State) -> None:
    job = _sample_job("j1")
    state.insert_job(job)
    state.update_job(
        "j1",
        status="completed",
        finished_at="2026-05-14T13:00:00+00:00",
        exit_code=0,
    )
    got = state.get_job("j1")
    assert got is not None
    assert got.status == "completed"
    assert got.exit_code == 0
    assert got.finished_at == "2026-05-14T13:00:00+00:00"


def test_list_jobs_filters_by_status(state: State) -> None:
    state.insert_job(_sample_job("a", status="running"))
    state.insert_job(_sample_job("b", status="completed"))
    state.insert_job(_sample_job("c", status="running"))
    running = [j.job_id for j in state.list_jobs(status="running")]
    assert sorted(running) == ["a", "c"]
    all_jobs = [j.job_id for j in state.list_jobs(status=None)]
    assert sorted(all_jobs) == ["a", "b", "c"]


def _sample_job(jid: str, status: str = "running") -> Job:
    return Job(
        job_id=jid,
        instance_id=1,
        kind="background",
        label=None,
        command="x",
        tmux_session=f"job_{jid}",
        remote_workdir=f"/root/workspace/{jid}",
        remote_input=None,
        remote_output=None,
        started_at="2026-05-14T12:00:00+00:00",
        finished_at=None,
        exit_code=None,
        status=status,
    )
