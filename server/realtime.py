"""WebSocket connection hub for real-time state push."""
from __future__ import annotations

import asyncio
from typing import Any

from fastapi import WebSocket


class Hub:
    def __init__(self) -> None:
        self._conns: dict[WebSocket, dict] = {}
        self._send_lock = asyncio.Lock()

    @property
    def count(self) -> int:
        return len(self._conns)

    def connection_names(self) -> list[str]:
        return [meta.get("label", "?") for meta in self._conns.values()]

    async def connect(self, ws: WebSocket, meta: dict) -> None:
        await ws.accept()
        self._conns[ws] = meta

    def disconnect(self, ws: WebSocket) -> None:
        self._conns.pop(ws, None)

    def update_meta(self, ws: WebSocket, **changes: Any) -> None:
        if ws in self._conns:
            self._conns[ws].update(changes)

    async def broadcast(self, message: dict) -> None:
        async with self._send_lock:
            dead: list[WebSocket] = []
            for ws in list(self._conns.keys()):
                try:
                    await asyncio.wait_for(ws.send_json(message), timeout=3.0)
                except Exception:  # noqa: BLE001 - any send failure means the socket is gone
                    dead.append(ws)
            for ws in dead:
                self._conns.pop(ws, None)

    async def send_to(self, ws: WebSocket, message: dict) -> None:
        await ws.send_json(message)

    async def close_device(self, device_id: int) -> None:
        dead: list[WebSocket] = []
        for ws, meta in list(self._conns.items()):
            if meta.get("device_id") == device_id:
                try:
                    await ws.close(code=4403)
                except Exception:  # noqa: BLE001
                    pass
                dead.append(ws)
        for ws in dead:
            self._conns.pop(ws, None)
