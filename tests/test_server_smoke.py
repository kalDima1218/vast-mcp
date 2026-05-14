from __future__ import annotations

import asyncio
import json
import os
import sys
from pathlib import Path

import pytest


EXPECTED_TOOLS = {
    "list_instances", "get_active_instance", "set_active_instance",
    "start_instance", "stop_instance", "destroy_instance",
    "upload_file", "download_file", "list_remote",
    "exec",
    "run_background", "run_notebook", "list_jobs",
    "get_job_status", "get_job_output", "fetch_job_artifacts", "kill_job",
}


@pytest.mark.asyncio
async def test_tools_list_exposes_all_17(tmp_path: Path) -> None:
    key = tmp_path / "k"
    key.write_text("k")
    key.chmod(0o600)

    env = {
        **os.environ,
        "VAST_API_KEY": "x",
        "VAST_SSH_KEY_PATH": str(key),
        # Run server with CWD=tmp_path so state.db lands there
    }
    proc = await asyncio.create_subprocess_exec(
        sys.executable, "-m", "vast_mcp.server",
        cwd=str(tmp_path),
        env=env,
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    try:
        async def send(payload: dict) -> dict:
            assert proc.stdin and proc.stdout
            line = (json.dumps(payload) + "\n").encode()
            proc.stdin.write(line)
            await proc.stdin.drain()
            resp = await asyncio.wait_for(proc.stdout.readline(), timeout=10)
            return json.loads(resp)

        async def send_notification(payload: dict) -> None:
            """Send a notification (no id, doesn't expect response)."""
            assert proc.stdin
            line = (json.dumps(payload) + "\n").encode()
            proc.stdin.write(line)
            await proc.stdin.drain()

        await send({
            "jsonrpc": "2.0", "id": 1, "method": "initialize",
            "params": {"protocolVersion": "2024-11-05",
                       "capabilities": {}, "clientInfo": {"name": "t", "version": "0"}},
        })
        await send_notification({"jsonrpc": "2.0", "method": "notifications/initialized"})
        resp = await send({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}})

        names = {t["name"] for t in resp["result"]["tools"]}
        assert names == EXPECTED_TOOLS, f"diff: {names ^ EXPECTED_TOOLS}"
        for t in resp["result"]["tools"]:
            assert t.get("description"), f"tool {t['name']} has empty description"
    finally:
        proc.kill()
        await proc.wait()
