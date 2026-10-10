# Chat Async Runtime

The chat HTTP and WebSocket contracts do not change after the async backend migration.
Existing frontend request paths, payloads, response bodies, and WebSocket event bodies remain valid.

## Database I/O

- Chat routes use SQLAlchemy `AsyncSession` with the `asyncpg` PostgreSQL driver.
- Existing synchronous CRUD functions run through SQLAlchemy's `run_sync()` bridge so transaction behavior and API responses remain unchanged.
- WebSocket authentication, participant checks, message reads, and read updates open short-lived async sessions per operation. A WebSocket connection does not hold a database connection for its lifetime.
- Database commits complete before message and read events are published.

## Event Delivery

When `REDIS_URL` is empty, events are delivered through the in-process connection manager. This mode is suitable for one backend process only.

When the backend runs with multiple processes or instances, every instance must use the same Redis service and channel:

```env
REDIS_URL=rediss://default:<password>@<redis-host>:<port>
CHAT_REDIS_CHANNEL=softwareclub:chat-events
```

Redis Pub/Sub distributes chat events to WebSocket clients connected to other backend instances. The originating instance delivers locally first and ignores its echoed Redis event, preventing duplicate delivery.

Redis is an application runtime dependency, not a Supabase database setting. Use a managed Redis provider or a separately deployed Redis server. Prefer `rediss://` for a remote service.

If Redis publishing is temporarily unavailable, the committed REST request remains successful and clients connected to the current backend instance still receive the event. Other instances recover event delivery after the Redis subscriber reconnects; clients should keep their existing reconnect and REST resynchronization behavior.

## E2EE

The broker forwards the same event payload the API already produced. For E2EE rooms, message content and files remain ciphertext; the backend does not decrypt them. Redis access must still be restricted to backend infrastructure because event metadata is present.

## Deployment Checklist

1. Install dependencies from `requirements.txt`, including `asyncpg` and `redis`.
2. Keep the existing Supabase PostgreSQL URL in `DATABASE_URL`; the application converts it to the async driver internally.
3. Leave `REDIS_URL` empty for a single backend process.
4. Set the same `REDIS_URL` and `CHAT_REDIS_CHANNEL` on every backend instance when scaling beyond one process.
5. Restart every backend instance after changing these values.
6. Verify REST message delivery, WebSocket `NEW_MESSAGE`, `READ_UPDATE`, reconnect, and E2EE file upload/download in the deployed environment.
