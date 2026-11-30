"""WebSocket Event Hub for broadcasting real-time updates to UI dashboard clients."""
from __future__ import annotations

import asyncio
import json
from typing import Any, Dict, List, Set
from fastapi import WebSocket
from backend.logger import logger


class WebSocketHub:
    """Manages active browser WebSocket connections and broadcasts structured events."""

    def __init__(self) -> None:
        self._active_connections: Set[WebSocket] = set()
        self._lock = asyncio.Lock()

    async def connect(self, websocket: WebSocket) -> None:
        await websocket.accept()
        async with self._lock:
            self._active_connections.add(websocket)
        logger.debug(f"UI WebSocket client connected (total: {len(self._active_connections)})")

    async def disconnect(self, websocket: WebSocket) -> None:
        async with self._lock:
            self._active_connections.discard(websocket)
        logger.debug(f"UI WebSocket client disconnected (remaining: {len(self._active_connections)})")

    async def broadcast(self, event_type: str, data: Dict[str, Any]) -> None:
        """Broadcast a JSON message to all connected clients."""
        if not self._active_connections:
            return

        message = json.dumps({"type": event_type, "payload": data, "timestamp": asyncio.get_event_loop().time()})
        stale: List[WebSocket] = []

        async with self._lock:
            for ws in self._active_connections:
                try:
                    await ws.send_text(message)
                except Exception:
                    stale.append(ws)

            for s in stale:
                self._active_connections.discard(s)

    def broadcast_threadsafe(self, event_type: str, data: Dict[str, Any], loop: asyncio.AbstractEventLoop) -> None:
        """Thread-safe event broadcast from background threads."""
        if loop.is_running():
            asyncio.run_coroutine_threadsafe(self.broadcast(event_type, data), loop)
