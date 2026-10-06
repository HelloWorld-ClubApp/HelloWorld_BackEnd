import asyncio
from typing import Dict

from fastapi import WebSocket


class ConnectionManager:
    def __init__(self):
        self.active_connections: Dict[int, Dict[WebSocket, int]] = {}

    async def connect(self, websocket: WebSocket, room_id: int, user_id: int):
        await websocket.accept()
        self.active_connections.setdefault(room_id, {})[websocket] = user_id

    def disconnect(self, websocket: WebSocket, room_id: int):
        room_connections = self.active_connections.get(room_id)
        if not room_connections:
            return
        room_connections.pop(websocket, None)
        if not room_connections:
            self.active_connections.pop(room_id, None)

    async def disconnect_user(self, room_id: int, user_id: int, code: int = 4403):
        room_connections = self.active_connections.get(room_id, {})
        targets = [
            websocket
            for websocket, connected_user_id in room_connections.items()
            if connected_user_id == user_id
        ]
        for websocket in targets:
            self.disconnect(websocket, room_id)
            try:
                await websocket.close(code=code)
            except Exception:
                pass

    async def broadcast(self, message: str, room_id: int):
        connections = list(self.active_connections.get(room_id, {}))
        if not connections:
            return

        results = await asyncio.gather(
            *(connection.send_text(message) for connection in connections),
            return_exceptions=True,
        )
        for connection, result in zip(connections, results):
            if isinstance(result, Exception):
                self.disconnect(connection, room_id)


manager = ConnectionManager()
