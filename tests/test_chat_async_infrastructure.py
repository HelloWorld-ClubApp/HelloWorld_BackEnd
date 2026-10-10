import asyncio
import json
import unittest
from typing import Any, cast

from sqlalchemy.engine import make_url

from app.core.database import build_async_database_url
from app.services.chat_event_broker import ChatEventBroker
from app.utils.ws_manager import ConnectionManager


class FakeConnectionManager:
    def __init__(self):
        self.broadcasts: list[tuple[int, str]] = []
        self.disconnects: list[tuple[int, int, int]] = []

    async def broadcast(self, message: str, room_id: int):
        self.broadcasts.append((room_id, message))

    async def disconnect_user(self, room_id: int, user_id: int, code: int = 4403):
        self.disconnects.append((room_id, user_id, code))


class FakeRedis:
    def __init__(self):
        self.messages: list[tuple[str, str]] = []

    async def publish(self, channel: str, message: str):
        self.messages.append((channel, message))


class FakePubSub:
    def __init__(self, items: list[dict[str, Any]]):
        self.items = items

    async def listen(self):
        for item in self.items:
            yield item
        await asyncio.Future()


class AsyncDatabaseUrlTests(unittest.TestCase):
    def test_psycopg2_url_is_converted_for_asyncpg(self):
        result = build_async_database_url(
            "postgresql+psycopg2://user:password@db.example.test:5432/app?sslmode=require"
        )
        url = make_url(result)

        self.assertEqual(url.drivername, "postgresql+asyncpg")
        self.assertEqual(url.username, "user")
        self.assertEqual(url.password, "password")
        self.assertEqual(url.query["ssl"], "require")
        self.assertNotIn("sslmode", url.query)

    def test_non_postgresql_url_is_rejected(self):
        with self.assertRaises(ValueError):
            build_async_database_url("sqlite:///test.db")


class LocalChatEventBrokerTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.manager = FakeConnectionManager()
        self.broker = ChatEventBroker(
            redis_url=None,
            channel="test:chat-events",
            connection_manager=cast(ConnectionManager, self.manager),
        )

    async def test_publish_uses_local_connection_manager_without_redis(self):
        await self.broker.publish(12, '{"type":"NEW_MESSAGE"}')

        self.assertEqual(
            self.manager.broadcasts,
            [(12, '{"type":"NEW_MESSAGE"}')],
        )

    async def test_disconnect_uses_local_connection_manager_without_redis(self):
        await self.broker.disconnect_user(12, 7, code=1000)

        self.assertEqual(self.manager.disconnects, [(12, 7, 1000)])

    async def test_distributed_publish_delivers_locally_and_publishes_to_redis(self):
        fake_redis = FakeRedis()
        self.broker._redis = cast(Any, fake_redis)

        await self.broker.publish(12, '{"type":"NEW_MESSAGE"}')

        self.assertEqual(
            self.manager.broadcasts,
            [(12, '{"type":"NEW_MESSAGE"}')],
        )
        self.assertEqual(fake_redis.messages[0][0], "test:chat-events")
        published = json.loads(fake_redis.messages[0][1])
        self.assertEqual(published["kind"], "broadcast")
        self.assertEqual(published["room_id"], 12)
        self.assertEqual(published["source_id"], self.broker.instance_id)

    async def test_listener_ignores_local_echo_and_dispatches_remote_event(self):
        local_event = json.dumps(
            {
                "kind": "broadcast",
                "room_id": 12,
                "message": '{"type":"LOCAL"}',
                "source_id": self.broker.instance_id,
            }
        )
        remote_event = json.dumps(
            {
                "kind": "broadcast",
                "room_id": 12,
                "message": '{"type":"REMOTE"}',
                "source_id": "another-instance",
            }
        )
        self.broker._pubsub = cast(
            Any,
            FakePubSub(
                [
                    {"type": "message", "data": local_event},
                    {"type": "message", "data": remote_event},
                ]
            ),
        )

        listener = asyncio.create_task(self.broker._listen())
        for _ in range(10):
            await asyncio.sleep(0)
            if self.manager.broadcasts:
                break
        listener.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await listener

        self.assertEqual(
            self.manager.broadcasts,
            [(12, '{"type":"REMOTE"}')],
        )


if __name__ == "__main__":
    unittest.main()
