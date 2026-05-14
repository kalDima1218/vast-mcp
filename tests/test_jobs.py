from __future__ import annotations

from pathlib import Path
from typing import Callable

import pytest
from freezegun import freeze_time

from vast_mcp.jobs import JobManager, JobNotFound, NoActiveInstanceError
from vast_mcp.ssh import SSHEndpoint, SSHResult
from vast_mcp.state import State


class FakeRunner:
    def __init__(self) -> None:
        self.commands: list[str] = []
        self.uploads: list[tuple[str, str]] = []
        self.downloads: list[tuple[str, str]] = []
        self._next: list[SSHResult] = []
        self.endpoint = SSHEndpoint(
            host="h", port=22, user="root", key_path=Path("/tmp/k")
        )

    def queue(self, *results: SSHResult) -> None:
        self._next.extend(results)

    async def run(self, command: str, timeout: float = 120.0) -> SSHResult:
        self.commands.append(command)
        return self._next.pop(0) if self._next else SSHResult("", "", 0)

    async def upload(self, local: str, remote: str, timeout: float = 600.0) -> SSHResult:
        self.uploads.append((local, remote))
        return SSHResult("", "", 0)

    async def download(self, remote: str, local: str, timeout: float = 600.0) -> SSHResult:
        self.downloads.append((remote, local))
        return SSHResult("", "", 0)


@pytest.fixture
def state(tmp_db: Path) -> State:
    return State.connect(tmp_db)


@pytest.fixture
def runner() -> FakeRunner:
    return FakeRunner()


@pytest.fixture
def make_jobs(state: State, runner: FakeRunner) -> Callable[[int | None], JobManager]:
    def _make(active_id: int | None = 42) -> JobManager:
        if active_id is not None:
            state.set_active_instance(active_id)

        async def factory(_instance_id: int) -> FakeRunner:
            return runner

        return JobManager(state=state, runner_factory=factory)
    return _make


@freeze_time("2026-05-14 12:00:00")
async def test_run_background_creates_tmux_and_writes_state(make_jobs, runner) -> None:
    mgr = make_jobs(42)
    result = await mgr.run_background("python train.py", label="train")
    assert "job_id" in result
    job = mgr._state.get_job(result["job_id"])
    assert job is not None
    assert job.status == "running"
    assert job.label == "train"
    assert job.instance_id == 42
    cmd = runner.commands[0]
    assert "mkdir -p" in cmd
    assert "tmux new-session -d -s" in cmd
    assert "python train.py" in cmd
    assert "stdout.log" in cmd
    assert "echo $? > exit_code" in cmd


async def test_run_background_without_active_raises(make_jobs) -> None:
    mgr = make_jobs(None)
    with pytest.raises(NoActiveInstanceError):
        await mgr.run_background("echo hi")


async def test_run_notebook_uploads_and_invokes_papermill(
    make_jobs, runner, tmp_path
) -> None:
    nb = tmp_path / "train.ipynb"
    nb.write_text("{}")
    mgr = make_jobs(42)
    result = await mgr.run_notebook(str(nb), params={"lr": 0.01})
    assert runner.uploads, "notebook must be uploaded"
    local, remote = runner.uploads[0]
    assert local == str(nb)
    assert remote.endswith("/in.ipynb")
    cmd = runner.commands[0]
    assert "papermill" in cmd
    assert "in.ipynb out.ipynb" in cmd
    assert "-p lr 0.01" in cmd
    job = mgr._state.get_job(result["job_id"])
    assert job is not None
    assert job.kind == "notebook"
    assert job.remote_input and job.remote_input.endswith("in.ipynb")
    assert job.remote_output and job.remote_output.endswith("out.ipynb")


async def test_get_job_status_still_running(make_jobs, runner) -> None:
    mgr = make_jobs(42)
    r = await mgr.run_background("sleep 100")
    runner.queue(SSHResult("", "", 0))  # tmux has-session => 0 (alive)
    status = await mgr.get_job_status(r["job_id"])
    assert status["status"] == "running"
    assert status["exit_code"] is None
    assert "started_at" in status


async def test_get_job_status_completed_zero_exit(make_jobs, runner) -> None:
    mgr = make_jobs(42)
    r = await mgr.run_background("true")
    runner.queue(
        SSHResult("", "", 1),         # tmux has-session => 1 (gone)
        SSHResult("0\n", "", 0),       # cat exit_code => "0"
    )
    status = await mgr.get_job_status(r["job_id"])
    assert status["status"] == "completed"
    assert status["exit_code"] == 0
    assert status["finished_at"] is not None


async def test_get_job_status_failed_nonzero_exit(make_jobs, runner) -> None:
    mgr = make_jobs(42)
    r = await mgr.run_background("false")
    runner.queue(
        SSHResult("", "", 1),         # tmux gone
        SSHResult("3\n", "", 0),       # exit code 3
    )
    status = await mgr.get_job_status(r["job_id"])
    assert status["status"] == "failed"
    assert status["exit_code"] == 3


async def test_get_job_status_unknown_when_no_exit_code(make_jobs, runner) -> None:
    mgr = make_jobs(42)
    r = await mgr.run_background("sleep 1")
    runner.queue(
        SSHResult("", "", 1),                                # tmux gone
        SSHResult("", "cat: exit_code: No such file", 1),    # no exit_code
    )
    status = await mgr.get_job_status(r["job_id"])
    assert status["status"] == "unknown"
    assert status["exit_code"] is None


async def test_get_job_status_unknown_job_raises(make_jobs) -> None:
    mgr = make_jobs(42)
    with pytest.raises(JobNotFound):
        await mgr.get_job_status("nope")


async def test_get_job_output_tails_log(make_jobs, runner) -> None:
    mgr = make_jobs(42)
    r = await mgr.run_background("noisy")
    runner.queue(SSHResult("line99\nline100\n", "", 0))
    out = await mgr.get_job_output(r["job_id"], tail_lines=2)
    assert "line99" in out["output"]
    assert "line100" in out["output"]
    tail_cmd = runner.commands[-1]
    assert "tail -n 2" in tail_cmd
    assert "stdout.log" in tail_cmd


async def test_fetch_job_artifacts_downloads_output(make_jobs, runner, tmp_path) -> None:
    mgr = make_jobs(42)
    nb = tmp_path / "n.ipynb"
    nb.write_text("{}")
    r = await mgr.run_notebook(str(nb))
    job = mgr._state.get_job(r["job_id"])
    assert job is not None
    artifacts = await mgr.fetch_job_artifacts(r["job_id"], dest_dir=tmp_path / "out")
    assert runner.downloads, "must download output notebook"
    remote, local = runner.downloads[0]
    assert remote == job.remote_output
    assert local.startswith(str(tmp_path / "out"))
    assert artifacts["local_paths"]


async def test_kill_job_kills_tmux_session(make_jobs, runner) -> None:
    mgr = make_jobs(42)
    r = await mgr.run_background("sleep 100")
    runner.commands.clear()
    await mgr.kill_job(r["job_id"])
    assert any("tmux kill-session" in c for c in runner.commands)
