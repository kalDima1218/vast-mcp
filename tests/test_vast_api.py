from __future__ import annotations

import pytest
from pytest_httpx import HTTPXMock

from vast_mcp.vast_api import Instance, VastAPIError, VastClient

BASE = "https://console.vast.ai/api/v0"


@pytest.fixture
def client() -> VastClient:
    return VastClient(api_key="test-key", base_url=BASE)


def _instance_payload(instance_id: int = 1, state: str = "running") -> dict:
    return {
        "id": instance_id,
        "label": "my-box",
        "actual_status": state,
        "gpu_name": "RTX 4090",
        "ssh_host": "ssh4.vast.ai",
        "ssh_port": 12345,
        "dph_total": 0.50,
    }


async def test_list_instances(client: VastClient, httpx_mock: HTTPXMock) -> None:
    httpx_mock.add_response(
        url=f"{BASE}/instances",
        json={"instances": [_instance_payload(1), _instance_payload(2, state="stopped")]},
    )
    result = await client.list_instances()
    assert [i.id for i in result] == [1, 2]
    assert result[0].status == "running"
    assert result[0].gpu_name == "RTX 4090"
    assert result[0].ssh_host == "ssh4.vast.ai"
    assert result[0].ssh_port == 12345


async def test_get_instance(client: VastClient, httpx_mock: HTTPXMock) -> None:
    httpx_mock.add_response(
        url=f"{BASE}/instances/1",
        json={"instances": _instance_payload(1)},
    )
    inst = await client.get_instance(1)
    assert inst.id == 1
    assert inst.status == "running"


async def test_start_instance(client: VastClient, httpx_mock: HTTPXMock) -> None:
    httpx_mock.add_response(
        url=f"{BASE}/instances/1",
        method="PUT",
        match_json={"state": "running"},
        json={"success": True},
    )
    await client.start_instance(1)


async def test_stop_instance(client: VastClient, httpx_mock: HTTPXMock) -> None:
    httpx_mock.add_response(
        url=f"{BASE}/instances/1",
        method="PUT",
        match_json={"state": "stopped"},
        json={"success": True},
    )
    await client.stop_instance(1)


async def test_destroy_instance(client: VastClient, httpx_mock: HTTPXMock) -> None:
    httpx_mock.add_response(
        url=f"{BASE}/instances/1",
        method="DELETE",
        json={"success": True},
    )
    await client.destroy_instance(1)


async def test_auth_failure_raises_typed_error(
    client: VastClient, httpx_mock: HTTPXMock
) -> None:
    httpx_mock.add_response(url=f"{BASE}/instances", status_code=401)
    with pytest.raises(VastAPIError, match="check VAST_API_KEY"):
        await client.list_instances()


async def test_5xx_retries_once_then_raises(
    client: VastClient, httpx_mock: HTTPXMock
) -> None:
    httpx_mock.add_response(url=f"{BASE}/instances", status_code=502)
    httpx_mock.add_response(url=f"{BASE}/instances", status_code=502)
    with pytest.raises(VastAPIError):
        await client.list_instances()


async def test_5xx_then_success(client: VastClient, httpx_mock: HTTPXMock) -> None:
    httpx_mock.add_response(url=f"{BASE}/instances", status_code=502)
    httpx_mock.add_response(
        url=f"{BASE}/instances",
        json={"instances": [_instance_payload(1)]},
    )
    result = await client.list_instances()
    assert result[0].id == 1
