"""Minimal client for the OpenThread Border Router REST API (JSON:API task queue)."""

import asyncio
import logging
import time
from typing import Any

import aiohttp

_LOGGER = logging.getLogger(__name__)
JSONAPI = "application/vnd.api+json"
DONE = ("completed", "stopped", "failed")


class OtbrError(Exception):
    """The border router could not be reached or answered unexpectedly."""


class UnsupportedActions(OtbrError):
    """The server does not expose an OTBR action collection."""


def _resource_id(item: Any) -> str | None:
    value = item.get("id") if isinstance(item, dict) else None
    return str(value) if type(value) in (str, int) and value != "" else None


def _attributes(doc: Any) -> dict:
    data = doc.get("data") if isinstance(doc, dict) else None
    if not isinstance(data, dict) or not isinstance(data.get("attributes"), dict):
        raise OtbrError("Invalid JSON:API resource")
    return data["attributes"]


class OtbrClient:
    """Run diagnostic tasks and clean up after itself."""

    def __init__(self, session: aiohttp.ClientSession, url: str) -> None:
        self._session = session
        self._url = url.rstrip("/")

    async def _request(self, method: str, path: str, body: Any = None) -> Any:
        headers = {"Accept": "application/json" if path == "/node" else JSONAPI}
        kwargs: dict[str, Any] = {"headers": headers, "timeout": aiohttp.ClientTimeout(total=10)}
        if body is not None:
            headers["Content-Type"] = JSONAPI
            kwargs["json"] = body
        try:
            async with self._session.request(method, self._url + path, **kwargs) as resp:
                if resp.status == 204:
                    return None
                collection = method == "GET" and path == "/api/actions"
                if collection and resp.status in (404, 405, 501):
                    raise UnsupportedActions(f"HTTP {resp.status}")
                if resp.status >= 400:
                    raise OtbrError(f"{method} {path}: HTTP {resp.status}")
                try:
                    return await resp.json(content_type=None)
                except ValueError as err:
                    if collection:
                        raise UnsupportedActions("Invalid action collection") from err
                    raise
        except (aiohttp.ClientError, TimeoutError, ValueError) as err:
            raise OtbrError(f"{method} {path}: {err}") from err

    async def node(self) -> dict:
        """Prefer live state: /api/node can retain the RLOC from before attachment."""
        try:
            live = await self._request("GET", "/node")
        except OtbrError:
            pass  # Some deployments expose only the JSON:API endpoints.
        else:
            if isinstance(live, dict) and live.get("extAddress") and live.get("rloc16") is not None:
                return live
        return _attributes(await self._request("GET", "/api/node"))

    async def check_actions(self) -> None:
        """Check for JSON:API task support without starting any radio traffic."""
        doc = await self._request("GET", "/api/actions")
        data = doc.get("data") if isinstance(doc, dict) else None
        if not isinstance(data, list) or not all(
            _resource_id(item) and isinstance(item.get("type"), str) for item in data
        ):
            raise UnsupportedActions("Expected a JSON:API action collection")

    async def devices(self) -> list[dict]:
        """The cached device collection."""
        return [d["attributes"] for d in (await self._request("GET", "/api/devices"))["data"]]

    async def run(self, tasks: list[dict], deadline: float) -> list[dict | None]:
        """Queue tasks, wait until each finishes or the deadline passes, return results.

        A result is the diagnostic's attributes, ``{}`` for a task without a result
        document, or ``None`` when the task did not complete.
        """
        results: list[dict | None] = [None] * len(tasks)
        if not tasks or time.monotonic() >= deadline:
            return results
        posted = await self._request("POST", "/api/actions", {"data": tasks})
        data = posted.get("data") if isinstance(posted, dict) else None
        if not isinstance(data, list):
            raise OtbrError("Invalid action response")
        ids = [_resource_id(item) for item in data]
        try:
            if len(ids) != len(tasks) or not all(ids):
                raise OtbrError("Unexpected action IDs")
            pending = dict(enumerate(ids))
            while pending and time.monotonic() < deadline:
                for index, action_id in list(pending.items()):
                    if time.monotonic() >= deadline:
                        return results
                    try:
                        doc = await self._request("GET", f"/api/actions/{action_id}")
                        status = _attributes(doc).get("status")
                        if status and status not in DONE:
                            continue
                        if status == "completed":
                            results[index] = await self._result(doc["data"])
                    except OtbrError as err:
                        _LOGGER.debug("Action %s failed: %s", action_id, err)
                    del pending[index]
                if pending:
                    await asyncio.sleep(min(1, max(0, deadline - time.monotonic())))
            return results
        finally:
            for action_id in ids:
                if action_id:
                    await self._delete(f"/api/actions/{action_id}")

    async def _result(self, action: dict) -> dict:
        ref = action
        for key in ("relationships", "result", "data"):
            ref = ref.get(key)
            if not isinstance(ref, dict):
                return {}
        diagnostic_id = _resource_id(ref)
        if not diagnostic_id:
            return {}
        path = f"/api/diagnostics/{diagnostic_id}"
        try:
            return _attributes(await self._request("GET", path))
        finally:
            await self._delete(path)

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
