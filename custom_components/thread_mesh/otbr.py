"""Minimal client for the OpenThread Border Router REST API (JSON:API task queue)."""

import asyncio
import time
from typing import Any

import aiohttp

JSONAPI = "application/vnd.api+json"
DONE = ("completed", "stopped", "failed")


class OtbrError(Exception):
    """The border router could not be reached or answered unexpectedly."""


class OtbrClient:
    """Run diagnostic tasks and clean up after itself."""

    def __init__(self, session: aiohttp.ClientSession, url: str) -> None:
        self._session = session
        self._url = url.rstrip("/")

    async def _request(self, method: str, path: str, body: Any = None) -> Any:
        headers = {"Accept": JSONAPI}
        kwargs: dict[str, Any] = {"headers": headers, "timeout": aiohttp.ClientTimeout(total=10)}
        if body is not None:
            headers["Content-Type"] = JSONAPI
            kwargs["json"] = body
        try:
            async with self._session.request(method, self._url + path, **kwargs) as resp:
                if resp.status == 204:
                    return None
                if resp.status >= 400:
                    raise OtbrError(f"{method} {path}: HTTP {resp.status}")
                return await resp.json(content_type=None)
        except (aiohttp.ClientError, TimeoutError, ValueError) as err:
            raise OtbrError(f"{method} {path}: {err}") from err

    async def node(self) -> dict:
        """This border router's own state."""
        return (await self._request("GET", "/api/node"))["data"]["attributes"]

    async def devices(self) -> list[dict]:
        """The cached device collection."""
        return [d["attributes"] for d in (await self._request("GET", "/api/devices"))["data"]]

    async def run(self, tasks: list[dict], deadline: float) -> list[dict | None]:
        """Queue tasks, wait until each finishes or the deadline passes, return results.

        A result is the diagnostic's attributes, ``{}`` for a task without a result
        document, or ``None`` when the task did not complete.
        """
        posted = await self._request("POST", "/api/actions", {"data": tasks})
        ids = [item["id"] for item in posted["data"]]
        actions: dict[str, dict] = {}
        try:
            while True:
                for action_id in ids:
                    if actions.get(action_id, {}).get("attributes", {}).get("status") in DONE:
                        continue
                    doc = await self._request("GET", f"/api/actions/{action_id}")
                    actions[action_id] = doc["data"]
                if all(actions[i]["attributes"].get("status") in DONE for i in ids):
                    break
                if time.monotonic() >= deadline:
                    break
                await asyncio.sleep(1)
            results: list[dict | None] = []
            for action_id in ids:
                action = actions[action_id]
                if action["attributes"].get("status") != "completed":
                    results.append(None)
                    continue
                ref = action.get("relationships", {}).get("result", {}).get("data")
                if not isinstance(ref, dict):
                    results.append({})
                    continue
                doc = await self._request("GET", f"/api/diagnostics/{ref['id']}")
                results.append(doc["data"]["attributes"])
                await self._delete(f"/api/diagnostics/{ref['id']}")
            return results
        finally:
            for action_id in ids:
                await self._delete(f"/api/actions/{action_id}")

    async def _delete(self, path: str) -> None:
        try:
            await self._request("DELETE", path)
        except OtbrError:
            pass


def diagnostic_task(destination: str, types: list[str], timeout: int) -> dict:
    return {
        "type": "getNetworkDiagnosticTask",
        "attributes": {"destination": destination, "types": types, "timeout": timeout},
    }


def device_collection_task(count: int, timeout: int) -> dict:
    return {
        "type": "updateDeviceCollectionTask",
        "attributes": {"maxAge": 30, "maxRetries": 3, "deviceCount": count, "timeout": timeout},
    }
