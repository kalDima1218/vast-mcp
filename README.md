# vast_mcp

MCP server for managing Vast.ai instances from an LLM agent (Claude, etc).

## Install

```bash
git clone <repo>
cd vast_mcp
python -m venv .venv
source .venv/bin/activate
pip install -e .
```

## Configure

Create `.env` (copy from `.env.example`):

```
VAST_API_KEY=your-vast-key
VAST_SSH_KEY_PATH=/path/to/private/key
# Optional:
# VAST_DEFAULT_INSTANCE_ID=12345678
```

The SSH key must be `chmod 600`.

## Register with Claude Code / Claude Desktop

Add to MCP client config (e.g. `~/Library/Application Support/Claude/claude_desktop_config.json`):

```json
{
  "mcpServers": {
    "vast": {
      "command": "/abs/path/to/.venv/bin/vast-mcp",
      "env": {
        "VAST_API_KEY": "your-vast-key",
        "VAST_SSH_KEY_PATH": "/path/to/key"
      }
    }
  }
}
```

## Tools

- **Instances**: `list_instances`, `get_active_instance`, `set_active_instance`,
  `start_instance`, `stop_instance`, `destroy_instance`
- **Files**: `upload_file`, `download_file`, `list_remote`
- **Commands**: `exec`
- **Jobs (fire-and-forget via tmux)**: `run_background`, `run_notebook`,
  `list_jobs`, `get_job_status`, `get_job_output`, `fetch_job_artifacts`, `kill_job`

## State

- `state.db` (SQLite, WAL) keeps the active instance and the jobs journal.
- Job stdout lives on the remote instance at `~/workspace/<job_id>/stdout.log`.

## Run tests

```bash
pip install -e ".[dev]"
pytest
```

## Integration tests (manual)

```bash
export VAST_TEST_INSTANCE_ID=12345678
pytest -m integration
```
