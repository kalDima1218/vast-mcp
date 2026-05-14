from __future__ import annotations

import asyncio
import time
from pathlib import Path
from typing import Any

from mcp.server.fastmcp import FastMCP

from vast_mcp.config import Config
from vast_mcp.jobs import JobManager, NoActiveInstanceError
from vast_mcp.ssh import SSHEndpoint, SSHRunner
from vast_mcp.state import State
from vast_mcp.vast_api import VastClient


def build_server(db_path: Path | None = None) -> FastMCP:
    cfg = Config.load()
    state = State.connect(db_path or Path.cwd() / "state.db")
    if cfg.default_instance_id is not None and state.get_active_instance() is None:
        state.set_active_instance(cfg.default_instance_id)
    vast = VastClient(api_key=cfg.vast_api_key)

    async def make_runner(instance_id: int) -> SSHRunner:
        inst = await vast.get_instance(instance_id)
        if not inst.ssh_host or not inst.ssh_port:
            raise RuntimeError(
                f"instance {instance_id} has no SSH endpoint "
                f"(status={inst.status}); start it first"
            )
        return SSHRunner(
            SSHEndpoint(
                host=inst.ssh_host,
                port=inst.ssh_port,
                user="root",
                key_path=cfg.ssh_key_path,
            )
        )

    jobs = JobManager(state=state, runner_factory=make_runner)

    mcp = FastMCP("vast-mcp")

    def _resolve_active() -> int:
        """Active instance lookup for tools that don't go through JobManager."""
        inst = state.get_active_instance()
        if inst is None:
            raise NoActiveInstanceError(
                "no active instance — call set_active_instance(<id>) first"
            )
        return inst

    # ---------- Instances ----------

    @mcp.tool()
    async def list_instances() -> list[dict[str, Any]]:
        """List all rented Vast instances with id, status, gpu, ssh endpoint, hourly cost."""
        return [vars(i) for i in await vast.list_instances()]

    @mcp.tool()
    async def get_active_instance() -> dict[str, Any]:
        """Return current active instance and its status (or {} if none set)."""
        active = state.get_active_instance()
        if active is None:
            return {}
        inst = await vast.get_instance(active)
        return vars(inst)

    @mcp.tool()
    async def set_active_instance(instance_id: int) -> dict[str, Any]:
        """Persist instance_id as the active one. Tools without instance_id will use it."""
        state.set_active_instance(instance_id)
        return {"active_instance_id": instance_id}

    @mcp.tool()
    async def start_instance(instance_id: int | None = None) -> dict[str, Any]:
        """Start a stopped instance and poll for running (up to 60s)."""
        iid = instance_id if instance_id is not None else _resolve_active()
        await vast.start_instance(iid)
        deadline = time.monotonic() + 60
        while time.monotonic() < deadline:
            inst = await vast.get_instance(iid)
            if inst.status == "running":
                return {"instance_id": iid, "status": "running", "ssh": {
                    "host": inst.ssh_host, "port": inst.ssh_port,
                }}
            await asyncio.sleep(3)
        return {"instance_id": iid, "status": "starting"}

    @mcp.tool()
    async def stop_instance(instance_id: int | None = None) -> dict[str, Any]:
        """Stop instance (disk preserved, storage billed)."""
        iid = instance_id if instance_id is not None else _resolve_active()
        await vast.stop_instance(iid)
        return {"instance_id": iid, "status": "stopped"}

    @mcp.tool()
    async def destroy_instance(instance_id: int) -> dict[str, Any]:
        """Destroy instance. instance_id is REQUIRED — never destroys by active."""
        await vast.destroy_instance(instance_id)
        return {"instance_id": instance_id, "status": "destroyed"}

    # ---------- Files ----------

    @mcp.tool()
    async def upload_file(local_path: str, remote_path: str | None = None) -> dict[str, Any]:
        """SCP a local file to the active instance. Default remote: ~/workspace/<basename>."""
        iid = _resolve_active()
        runner = await make_runner(iid)
        remote = remote_path or f"~/workspace/{Path(local_path).name}"
        await runner.run("mkdir -p ~/workspace")
        await runner.upload(local_path, remote)
        return {"local": local_path, "remote": remote}

    @mcp.tool()
    async def download_file(remote_path: str, local_path: str | None = None) -> dict[str, Any]:
        """SCP a remote file from active instance to host."""
        iid = _resolve_active()
        runner = await make_runner(iid)
        local = local_path or str(Path.cwd() / Path(remote_path).name)
        await runner.download(remote_path, local)
        return {"remote": remote_path, "local": local}

    @mcp.tool()
    async def list_remote(remote_path: str = "~/workspace") -> dict[str, Any]:
        """Run ls -la on a remote path."""
        iid = _resolve_active()
        runner = await make_runner(iid)
        res = await runner.run(f"ls -la {remote_path}")
        return {"path": remote_path, "listing": res.stdout, "stderr": res.stderr}

    # ---------- Commands ----------

    @mcp.tool()
    async def exec(command: str, timeout: int = 120) -> dict[str, Any]:
        """Run a shell command on the active instance, wait for result."""
        iid = _resolve_active()
        runner = await make_runner(iid)
        res = await runner.run(command, timeout=float(timeout))
        return {
            "stdout": res.stdout,
            "stderr": res.stderr,
            "exit_code": res.exit_code,
        }

    # ---------- Jobs ----------

    @mcp.tool()
    async def run_background(command: str, label: str | None = None) -> dict[str, Any]:
        """Fire-and-forget shell command in tmux. Returns job_id."""
        return await jobs.run_background(command, label=label)

    @mcp.tool()
    async def run_notebook(
        local_path: str,
        params: dict[str, Any] | None = None,
        label: str | None = None,
    ) -> dict[str, Any]:
        """Upload .ipynb and run via papermill in tmux. Returns job_id."""
        return await jobs.run_notebook(local_path, params=params, label=label)

    @mcp.tool()
    async def list_jobs(status: str | None = None) -> list[dict[str, Any]]:
        """List jobs; filter by status (running|completed|failed|unknown) or None for all."""
        return jobs.list_jobs(status)

    @mcp.tool()
    async def get_job_status(job_id: str) -> dict[str, Any]:
        """Cheap status check for a job. Reconciles tmux + exit_code lazily."""
        return await jobs.get_job_status(job_id)

    @mcp.tool()
    async def get_job_output(job_id: str, tail_lines: int = 200) -> dict[str, Any]:
        """Tail stdout.log for a job. Does NOT pull the whole log."""
        return await jobs.get_job_output(job_id, tail_lines=tail_lines)

    @mcp.tool()
    async def fetch_job_artifacts(
        job_id: str, dest_dir: str | None = None
    ) -> dict[str, Any]:
        """Download a job's output file (out.ipynb or stdout.log) to a local dir."""
        target = Path(dest_dir) if dest_dir else Path.cwd() / "artifacts" / job_id
        return await jobs.fetch_job_artifacts(job_id, target)

    @mcp.tool()
    async def kill_job(job_id: str) -> dict[str, Any]:
        """Kill the tmux session for a job."""
        return await jobs.kill_job(job_id)

    return mcp


def main() -> None:
    server = build_server()
    server.run()


if __name__ == "__main__":
    main()
