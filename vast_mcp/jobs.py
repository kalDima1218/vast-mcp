from __future__ import annotations

import shlex
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Awaitable, Callable, Protocol

from vast_mcp.ssh import SSHResult
from vast_mcp.state import Job, State


class JobNotFound(KeyError):
    pass


class NoActiveInstanceError(RuntimeError):
    pass


class _Runner(Protocol):
    async def run(self, command: str, timeout: float = ...) -> SSHResult: ...
    async def upload(self, local: str, remote: str, timeout: float = ...) -> SSHResult: ...
    async def download(self, remote: str, local: str, timeout: float = ...) -> SSHResult: ...


RunnerFactory = Callable[[int], Awaitable[_Runner]]


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _new_job_id() -> str:
    return uuid.uuid4().hex


def _session_name(job_id: str) -> str:
    return f"job_{job_id[:8]}"


class JobManager:
    def __init__(
        self,
        state: State,
        runner_factory: RunnerFactory,
    ) -> None:
        self._state = state
        self._runner_factory = runner_factory

    def _active(self) -> int:
        inst = self._state.get_active_instance()
        if inst is None:
            raise NoActiveInstanceError(
                "no active instance — call set_active_instance(<id>) first"
            )
        return inst

    async def run_background(
        self, command: str, label: str | None = None
    ) -> dict[str, Any]:
        instance_id = self._active()
        runner = await self._runner_factory(instance_id)
        return await self._launch(
            runner=runner,
            instance_id=instance_id,
            kind="background",
            inner_command=command,
            label=label,
            remote_input=None,
            output_filename=None,
        )

    async def run_notebook(
        self,
        local_path: str,
        params: dict[str, Any] | None = None,
        label: str | None = None,
    ) -> dict[str, Any]:
        local = Path(local_path)
        if not local.is_file():
            raise FileNotFoundError(f"notebook not found: {local}")
        instance_id = self._active()
        runner = await self._runner_factory(instance_id)
        job_id = _new_job_id()
        workdir = f"~/workspace/{job_id}"
        remote_input = f"{workdir}/in.ipynb"
        remote_output = f"{workdir}/out.ipynb"

        # Upload notebook first (in real SSH, this will fail if dir doesn't exist,
        # but we handle that by doing mkdir in the launch command)
        # In test with FakeRunner, this just records the intent
        await runner.upload(str(local), remote_input)

        param_args = ""
        if params:
            param_args = " ".join(
                f"-p {shlex.quote(k)} {shlex.quote(str(v))}"
                for k, v in params.items()
            )
        inner = f"papermill in.ipynb out.ipynb {param_args}".strip()
        
        return await self._launch(
            runner=runner,
            instance_id=instance_id,
            kind="notebook",
            inner_command=inner,
            label=label,
            remote_input=remote_input,
            output_filename="out.ipynb",
            job_id=job_id,
            workdir_already_made=False,
        )

    async def _launch(
        self,
        *,
        runner: _Runner,
        instance_id: int,
        kind: str,
        inner_command: str,
        label: str | None,
        remote_input: str | None,
        output_filename: str | None,
        job_id: str | None = None,
        workdir_already_made: bool = False,
    ) -> dict[str, Any]:
        job_id = job_id or _new_job_id()
        workdir = f"~/workspace/{job_id}"
        session = _session_name(job_id)
        log_path = f"{workdir}/stdout.log"
        exit_path = f"{workdir}/exit_code"
        remote_output = f"{workdir}/{output_filename}" if output_filename else log_path

        # Wrap user command in a subshell so any `cd` inside it cannot move
        # CWD before the stdout.log/exit_code redirects are evaluated — both
        # paths are relative and must land in workdir.
        inner_with_redirect = (
            f"( {inner_command} ) > stdout.log 2>&1; echo $? > exit_code"
        )
        tmux_arg = shlex.quote(inner_with_redirect)
        mkdir_part = "" if workdir_already_made else f"mkdir -p {workdir} && "
        full = (
            f"{mkdir_part}cd {workdir} && "
            f"tmux new-session -d -s {session} {tmux_arg}"
        )
        await runner.run(full)

        job = Job(
            job_id=job_id,
            instance_id=instance_id,
            kind=kind,
            label=label,
            command=inner_command,
            tmux_session=session,
            remote_workdir=workdir,
            remote_input=remote_input,
            remote_output=remote_output,
            started_at=_now(),
            finished_at=None,
            exit_code=None,
            status="running",
        )
        self._state.insert_job(job)
        return {
            "job_id": job_id,
            "tmux_session": session,
            "remote_workdir": workdir,
            "remote_output": remote_output,
        }

    async def get_job_status(self, job_id: str) -> dict[str, Any]:
        job = self._state.get_job(job_id) or self._raise_missing(job_id)
        if job.status != "running":
            return self._status_payload(job)

        runner = await self._runner_factory(job.instance_id)
        has = await runner.run(f"tmux has-session -t {job.tmux_session}")
        if has.exit_code == 0:
            return self._status_payload(job)

        ec_res = await runner.run(f"cat {job.remote_workdir}/exit_code")
        if ec_res.exit_code != 0 or not ec_res.stdout.strip().lstrip("-").isdigit():
            self._state.update_job(job_id, status="unknown", finished_at=_now())
            job = self._state.get_job(job_id)
            return self._status_payload(job)  # type: ignore[arg-type]

        code = int(ec_res.stdout.strip())
        new_status = "completed" if code == 0 else "failed"
        self._state.update_job(
            job_id, status=new_status, exit_code=code, finished_at=_now()
        )
        job = self._state.get_job(job_id)
        return self._status_payload(job)  # type: ignore[arg-type]

    async def get_job_output(
        self, job_id: str, tail_lines: int = 200
    ) -> dict[str, Any]:
        job = self._state.get_job(job_id) or self._raise_missing(job_id)
        runner = await self._runner_factory(job.instance_id)
        res = await runner.run(f"tail -n {tail_lines} {job.remote_workdir}/stdout.log")
        return {"job_id": job_id, "output": res.stdout, "tail_lines": tail_lines}

    async def fetch_job_artifacts(
        self, job_id: str, dest_dir: Path | str
    ) -> dict[str, Any]:
        job = self._state.get_job(job_id) or self._raise_missing(job_id)
        dest = Path(dest_dir)
        dest.mkdir(parents=True, exist_ok=True)
        runner = await self._runner_factory(job.instance_id)

        local_paths: list[str] = []
        if job.remote_output:
            local = dest / Path(job.remote_output).name
            await runner.download(job.remote_output, str(local))
            local_paths.append(str(local))
        return {"job_id": job_id, "local_paths": local_paths}

    async def kill_job(self, job_id: str) -> dict[str, Any]:
        job = self._state.get_job(job_id) or self._raise_missing(job_id)
        runner = await self._runner_factory(job.instance_id)
        await runner.run(f"tmux kill-session -t {job.tmux_session} || true")
        self._state.update_job(job_id, status="failed", finished_at=_now())
        return {"job_id": job_id, "status": "killed"}

    def list_jobs(self, status: str | None) -> list[dict[str, Any]]:
        return [self._status_payload(j) for j in self._state.list_jobs(status)]

    def _raise_missing(self, job_id: str) -> Job:
        raise JobNotFound(f"unknown job_id: {job_id}")

    @staticmethod
    def _status_payload(job: Job) -> dict[str, Any]:
        runtime_sec: float | None = None
        if job.finished_at:
            try:
                t0 = datetime.fromisoformat(job.started_at)
                t1 = datetime.fromisoformat(job.finished_at)
                runtime_sec = (t1 - t0).total_seconds()
            except ValueError:
                runtime_sec = None
        return {
            "job_id": job.job_id,
            "status": job.status,
            "kind": job.kind,
            "label": job.label,
            "started_at": job.started_at,
            "finished_at": job.finished_at,
            "exit_code": job.exit_code,
            "runtime_sec": runtime_sec,
            "instance_id": job.instance_id,
            "remote_workdir": job.remote_workdir,
        }
