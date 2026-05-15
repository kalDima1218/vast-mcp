from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import Any

import httpx


class VastAPIError(RuntimeError):
    pass


@dataclass(frozen=True)
class Instance:
    id: int
    label: str | None
    status: str           # "running" | "stopped" | "loading" | ...
    gpu_name: str | None
    ssh_host: str | None
    ssh_port: int | None
    hourly_cost: float | None


def _to_instance(d: dict[str, Any]) -> Instance:
    # Prefer direct SSH (public_ipaddr + ports[22/tcp]) so the user's own key
    # works; fall back to Vast's SSH proxy when direct is unavailable.
    host: str | None = d.get("ssh_host")
    port: int | None = int(d["ssh_port"]) if d.get("ssh_port") else None
    ip = d.get("public_ipaddr")
    ports = d.get("ports") or {}
    mapping = ports.get("22/tcp") or []
    if ip and mapping:
        try:
            host = ip
            port = int(mapping[0]["HostPort"])
        except (KeyError, ValueError, TypeError, IndexError):
            pass
    return Instance(
        id=int(d["id"]),
        label=d.get("label"),
        status=d.get("actual_status") or d.get("intended_status") or "unknown",
        gpu_name=d.get("gpu_name"),
        ssh_host=host,
        ssh_port=port,
        hourly_cost=float(d["dph_total"]) if d.get("dph_total") is not None else None,
    )


class VastClient:
    def __init__(
        self,
        api_key: str,
        base_url: str = "https://console.vast.ai/api/v0",
        timeout: float = 30.0,
    ) -> None:
        self._client = httpx.AsyncClient(
            base_url=base_url,
            headers={
                "Authorization": f"Bearer {api_key}",
                "Accept": "application/json",
            },
            timeout=timeout,
            follow_redirects=True,
        )

    async def close(self) -> None:
        await self._client.aclose()

    async def _request(self, method: str, path: str, **kwargs) -> dict:
        last_exc: Exception | None = None
        for attempt in range(2):  # 1 retry on 5xx / network
            try:
                resp = await self._client.request(method, path, **kwargs)
            except httpx.HTTPError as e:
                last_exc = e
                if attempt == 0:
                    await asyncio.sleep(1)
                    continue
                raise VastAPIError(f"network error: {e}") from e

            if resp.status_code in (401, 403):
                raise VastAPIError(
                    f"{resp.status_code} from Vast — check VAST_API_KEY"
                )
            if 500 <= resp.status_code < 600:
                last_exc = VastAPIError(f"{resp.status_code}: {resp.text[:200]}")
                if attempt == 0:
                    await asyncio.sleep(1)
                    continue
                raise last_exc
            if resp.status_code >= 400:
                raise VastAPIError(f"{resp.status_code}: {resp.text[:200]}")
            return resp.json()
        raise VastAPIError(f"unreachable: {last_exc}")

    async def list_instances(self) -> list[Instance]:
        data = await self._request("GET", "/instances")
        return [_to_instance(d) for d in data.get("instances", [])]

    async def get_instance(self, instance_id: int) -> Instance:
        data = await self._request("GET", f"/instances/{instance_id}")
        body = data.get("instances", data)
        return _to_instance(body)

    async def start_instance(self, instance_id: int) -> None:
        await self._request(
            "PUT", f"/instances/{instance_id}", json={"state": "running"}
        )

    async def stop_instance(self, instance_id: int) -> None:
        await self._request(
            "PUT", f"/instances/{instance_id}", json={"state": "stopped"}
        )

    async def destroy_instance(self, instance_id: int) -> None:
        await self._request("DELETE", f"/instances/{instance_id}")
