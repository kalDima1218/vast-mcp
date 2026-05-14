from __future__ import annotations

from pathlib import Path

import pytest

from vast_mcp.ssh import SSHEndpoint, SSHResult, SSHRunner, build_scp_argv, build_ssh_argv


@pytest.fixture
def endpoint(tmp_path: Path) -> SSHEndpoint:
    key = tmp_path / "k"
    key.write_text("k")
    key.chmod(0o600)
    return SSHEndpoint(host="ssh4.vast.ai", port=12345, user="root", key_path=key)


def test_build_ssh_argv_basic(endpoint: SSHEndpoint) -> None:
    argv = build_ssh_argv(endpoint, "nvidia-smi")
    assert argv[0] == "ssh"
    assert "-i" in argv
    assert str(endpoint.key_path) in argv
    assert "-p" in argv
    assert "12345" in argv
    assert "-o" in argv
    assert "StrictHostKeyChecking=no" in argv
    assert "UserKnownHostsFile=/dev/null" in argv
    assert argv[-2] == "root@ssh4.vast.ai"
    assert argv[-1] == "bash -c nvidia-smi"


def test_build_ssh_argv_quotes_special_chars(endpoint: SSHEndpoint) -> None:
    argv = build_ssh_argv(endpoint, "echo 'hello world' && ls")
    # Inner command must be safely quoted for bash -c
    assert argv[-1].startswith("bash -c ")
    assert "hello world" in argv[-1]
    assert "&&" in argv[-1]


def test_build_scp_argv_upload(endpoint: SSHEndpoint) -> None:
    argv = build_scp_argv(
        endpoint, local="/tmp/a.txt", remote="~/b.txt", direction="upload"
    )
    assert argv[0] == "scp"
    assert "-i" in argv
    assert "-P" in argv
    assert "12345" in argv
    assert argv[-2] == "/tmp/a.txt"
    assert argv[-1] == "root@ssh4.vast.ai:~/b.txt"


def test_build_scp_argv_download(endpoint: SSHEndpoint) -> None:
    argv = build_scp_argv(
        endpoint, local="/tmp/a.txt", remote="~/b.txt", direction="download"
    )
    assert argv[-2] == "root@ssh4.vast.ai:~/b.txt"
    assert argv[-1] == "/tmp/a.txt"


async def test_runner_returns_stdout_and_exit(monkeypatch, endpoint: SSHEndpoint) -> None:
    calls: list[list[str]] = []

    async def fake_exec(*argv, stdin=None, stdout=None, stderr=None):
        calls.append(list(argv))

        class P:
            returncode = 0
            async def communicate(self):
                return (b"hello\n", b"")
        return P()

    monkeypatch.setattr("asyncio.create_subprocess_exec", fake_exec)
    runner = SSHRunner(endpoint)
    result = await runner.run("echo hello")
    assert isinstance(result, SSHResult)
    assert result.stdout == "hello\n"
    assert result.stderr == ""
    assert result.exit_code == 0
    assert calls[0][0] == "ssh"


async def test_runner_run_timeout(monkeypatch, endpoint: SSHEndpoint) -> None:
    import asyncio

    async def fake_exec(*a, **kw):
        class P:
            returncode = None
            async def communicate(self):
                await asyncio.sleep(10)
                return (b"", b"")
            def kill(self):
                self.returncode = -9
            async def wait(self):
                return self.returncode
        return P()

    monkeypatch.setattr("asyncio.create_subprocess_exec", fake_exec)
    runner = SSHRunner(endpoint)
    with pytest.raises(TimeoutError):
        await runner.run("sleep 100", timeout=0.05)
