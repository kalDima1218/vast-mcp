from __future__ import annotations

import asyncio
import shlex
from dataclasses import dataclass
from pathlib import Path
from typing import Literal


@dataclass(frozen=True)
class SSHEndpoint:
    host: str
    port: int
    user: str
    key_path: Path


@dataclass(frozen=True)
class SSHResult:
    stdout: str
    stderr: str
    exit_code: int


_COMMON_OPTS = [
    "-o", "StrictHostKeyChecking=no",
    "-o", "UserKnownHostsFile=/dev/null",
    "-o", "LogLevel=ERROR",
    "-o", "ConnectTimeout=10",
]


def build_ssh_argv(endpoint: SSHEndpoint, remote_command: str) -> list[str]:
    wrapped = "bash -c " + shlex.quote(remote_command)
    return [
        "ssh",
        "-i", str(endpoint.key_path),
        "-p", str(endpoint.port),
        *_COMMON_OPTS,
        f"{endpoint.user}@{endpoint.host}",
        wrapped,
    ]


def build_scp_argv(
    endpoint: SSHEndpoint,
    local: str,
    remote: str,
    direction: Literal["upload", "download"],
) -> list[str]:
    target = f"{endpoint.user}@{endpoint.host}:{remote}"
    src, dst = (local, target) if direction == "upload" else (target, local)
    return [
        "scp",
        "-i", str(endpoint.key_path),
        "-P", str(endpoint.port),
        *_COMMON_OPTS,
        src,
        dst,
    ]


class SSHRunner:
    def __init__(self, endpoint: SSHEndpoint) -> None:
        self.endpoint = endpoint

    async def run(self, command: str, timeout: float = 120.0) -> SSHResult:
        argv = build_ssh_argv(self.endpoint, command)
        return await _run_argv(argv, timeout=timeout)

    async def upload(self, local: str, remote: str, timeout: float = 600.0) -> SSHResult:
        argv = build_scp_argv(self.endpoint, local, remote, direction="upload")
        return await _run_argv(argv, timeout=timeout)

    async def download(self, remote: str, local: str, timeout: float = 600.0) -> SSHResult:
        argv = build_scp_argv(self.endpoint, local, remote, direction="download")
        return await _run_argv(argv, timeout=timeout)


async def _run_argv(argv: list[str], timeout: float) -> SSHResult:
    proc = await asyncio.create_subprocess_exec(
        *argv,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    try:
        stdout_b, stderr_b = await asyncio.wait_for(proc.communicate(), timeout=timeout)
    except asyncio.TimeoutError as e:
        proc.kill()
        await proc.wait()
        raise TimeoutError(f"command exceeded {timeout}s: {argv[0]}") from e
    return SSHResult(
        stdout=stdout_b.decode(errors="replace"),
        stderr=stderr_b.decode(errors="replace"),
        exit_code=proc.returncode if proc.returncode is not None else -1,
    )
