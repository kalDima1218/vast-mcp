from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv


class ConfigError(RuntimeError):
    pass


@dataclass(frozen=True)
class Config:
    vast_api_key: str
    ssh_key_path: Path
    default_instance_id: int | None

    @classmethod
    def load(cls) -> "Config":
        load_dotenv()

        api_key = os.getenv("VAST_API_KEY", "").strip()
        if not api_key:
            raise ConfigError("VAST_API_KEY is required (set in .env or env)")

        ssh_path_raw = os.getenv("VAST_SSH_KEY_PATH", "").strip()
        if not ssh_path_raw:
            raise ConfigError("VAST_SSH_KEY_PATH is required (set in .env or env)")

        ssh_path = Path(ssh_path_raw).expanduser()
        if not ssh_path.exists():
            raise ConfigError(f"SSH key not found at {ssh_path}")
        if not os.access(ssh_path, os.R_OK):
            raise ConfigError(f"SSH key at {ssh_path} is not readable")

        mode = ssh_path.stat().st_mode & 0o777
        if mode & 0o077:
            raise ConfigError(
                f"SSH key at {ssh_path} has permissions {oct(mode)}; "
                f"run: chmod 600 {ssh_path}"
            )

        default_raw = os.getenv("VAST_DEFAULT_INSTANCE_ID", "").strip()
        if default_raw:
            try:
                default_id: int | None = int(default_raw)
            except ValueError as e:
                raise ConfigError(
                    f"VAST_DEFAULT_INSTANCE_ID must be an integer; got {default_raw!r}"
                ) from e
        else:
            default_id = None

        return cls(
            vast_api_key=api_key,
            ssh_key_path=ssh_path,
            default_instance_id=default_id,
        )
