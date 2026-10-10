import asyncio
import json
import logging
from contextlib import suppress
from typing import Any, Optional
from uuid import uuid4

from redis.asyncio import Redis
from redis.asyncio.client import PubSub

from app.core.config import settings
from app.utils.ws_manager import ConnectionManager, manager


logger = logging.getLogger(__name__)


class ChatEventBroker:
    def __init__(
        self,
        redis_url: Optional[str],
        channel: str,
        connection_manager: ConnectionManager,
    ) -> None:
        self.redis_url = redis_url
        self.channel = channel
        self.connection_manager = connection_manager
        self.instance_id = uuid4().hex
        self._redis: Optional[Redis] = None
        self._pubsub: Optional[PubSub] = None
        self._listener: Optional[asyncio.Task[None]] = None

    @property
    def distributed(self) -> bool:
        return bool(self.redis_url)

    async def start(self) -> None:
        if not self.redis_url or self._listener is not None:
            return

        redis = Redis.from_url(self.redis_url, decode_responses=True)
        pubsub = redis.pubsub()
        await pubsub.subscribe(self.channel)
        self._redis = redis
        self._pubsub = pubsub
        self._listener = asyncio.create_task(
            self._listen(),
            name="chat-event-broker-listener",
        )
        logger.info("Chat event broker connected to Redis channel %s", self.channel)

    async def stop(self) -> None:
        listener = self._listener
        self._listener = None
        if listener is not None:
            listener.cancel()
            with suppress(asyncio.CancelledError):
                await listener

        if self._pubsub is not None:
            await self._pubsub.unsubscribe(self.channel)
            await self._pubsub.aclose()
            self._pubsub = None
        if self._redis is not None:
            await self._redis.aclose()
            self._redis = None

    async def publish(self, room_id: int, message: str) -> None:
        await self._emit(
            {
                "kind": "broadcast",
                "room_id": room_id,
                "message": message,
            }
        )

    async def disconnect_user(
        self,
        room_id: int,
        user_id: int,
        code: int = 4403,
    ) -> None:
        await self._emit(
            {
                "kind": "disconnect_user",
                "room_id": room_id,
                "user_id": user_id,
                "code": code,
            }
        )

    async def _emit(self, event: dict[str, Any]) -> None:
        event = {**event, "source_id": self.instance_id}
        if self._redis is None:
            await self._dispatch(event)
            return

        await self._dispatch(event)
        try:
            await self._redis.publish(
                self.channel,
                json.dumps(event, ensure_ascii=False),
            )
        except Exception:
            logger.exception("Redis chat event publish failed; local delivery completed")

    async def _listen(self) -> None:
        assert self._pubsub is not None
        while True:
            try:
                async for item in self._pubsub.listen():
                    if item.get("type") != "message":
                        continue
                    try:
                        event = json.loads(item["data"])
                        if event.get("source_id") == self.instance_id:
                            continue
                        await self._dispatch(event)
                    except (KeyError, TypeError, ValueError, json.JSONDecodeError):
                        logger.warning("Ignored malformed chat broker event", exc_info=True)
                    except Exception:
                        logger.exception("Chat broker event dispatch failed")
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("Redis chat event listener interrupted; retrying")
                await asyncio.sleep(1)

    async def _dispatch(self, event: dict[str, Any]) -> None:
        kind = event.get("kind")
        room_id = event.get("room_id")
        if not isinstance(room_id, int) or room_id <= 0:
            raise ValueError("room_id must be a positive integer")

        if kind == "broadcast":
            message = event.get("message")
            if not isinstance(message, str):
                raise ValueError("broadcast message must be a string")
            await self.connection_manager.broadcast(message, room_id)
            return

        if kind == "disconnect_user":
            user_id = event.get("user_id")
            code = event.get("code", 4403)
            if not isinstance(user_id, int) or not isinstance(code, int):
                raise ValueError("disconnect event is invalid")
            await self.connection_manager.disconnect_user(room_id, user_id, code=code)
            return

        raise ValueError("unsupported chat broker event")


chat_event_broker = ChatEventBroker(
    redis_url=settings.REDIS_URL,
    channel=settings.CHAT_REDIS_CHANNEL,
    connection_manager=manager,
)
