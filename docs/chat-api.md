# Chat API frontend handoff

## Authentication

All REST chat APIs require:

```http
Authorization: Bearer <access_token>
```

The canonical WebSocket endpoint is:

```text
ws(s)://<api-host>/api/v1/chats/ws/{room_id}?token=<access_token>
```

The legacy `/ws/{room_id}/{user_id}` endpoint remains available, but it also
requires a token and closes with `4403` when the URL user ID differs from the
authenticated user.

- `4401`: token is missing, invalid, or expired
- `4403`: the authenticated user is not a current room participant

## Room list and type

```http
GET /api/v1/chats
GET /api/v1/chats?room_type=PRIVATE
GET /api/v1/chats?room_type=GROUP
```

`PRIVATE` is assigned when the creator and one invited user make two total
participants. Three or more participants produce `GROUP`. Once a room becomes
`GROUP`, it remains a group room even if members later leave.

Each room includes:

```json
{
  "id": 1,
  "title": "Project chat",
  "owner_id": 10,
  "room_type": "GROUP",
  "participant_count": 3,
  "notice": "Meeting at 6 PM",
  "last_message": "See you there",
  "last_message_time": "2026-10-06T12:00:00Z",
  "unread_count": 2,
  "created_at": "2026-10-06T11:00:00Z",
  "updated_at": "2026-10-06T12:00:00Z"
}
```

## Room management

```http
POST   /api/v1/chats
GET    /api/v1/chats/{room_id}/participants
POST   /api/v1/chats/{room_id}/participants
DELETE /api/v1/chats/{room_id}/participants/{user_id}
PATCH  /api/v1/chats/{room_id}
PUT    /api/v1/chats/{room_id}/notice
DELETE /api/v1/chats/{room_id}/participants
```

Create room:

```json
{
  "title": "Project chat",
  "user_ids": [20, 30]
}
```

The authenticated creator is added automatically. A room supports up to 50
participants. Only approved, non-deleted users can be invited.

Invite participants:

```json
{
  "user_ids": [40, 50]
}
```

Any current participant can invite. Only the room owner can kick a participant,
rename the room, or update the notice. Sending `null` or an empty string as the
notice clears it.

## Message REST API

```http
POST /api/v1/chats/{room_id}/messages
GET  /api/v1/chats/{room_id}/messages?limit=50&offset=0
POST /api/v1/chats/{room_id}/read
```

Send message:

```json
{
  "content": "Hello",
  "file_id": null
}
```

Read through a specific message:

```json
{
  "last_read_message_id": 125
}
```

The read operation is idempotent. It marks only this room's messages through
`last_read_message_id` and returns each message's current unread count.

`unread_count` means the number of current room participants who have not read
the message. Users who leave or are kicked are removed from this count.

## WebSocket events

Client to server:

```json
{
  "type": "NEW_MESSAGE",
  "data": {
    "content": "Hello",
    "file_id": null
  }
}
```

```json
{
  "type": "READ_UPDATE",
  "data": {
    "last_read_message_id": 125
  }
}
```

Server `NEW_MESSAGE` event:

```json
{
  "type": "NEW_MESSAGE",
  "data": {
    "id": 125,
    "room_id": 1,
    "user_id": 10,
    "content": "Hello",
    "file_id": null,
    "unread_count": 2,
    "created_at": "2026-10-06T12:00:00Z"
  }
}
```

The `data` object is identical to the REST send response. The sender also
receives the WebSocket event, so the frontend should upsert messages by `id`
instead of appending both the REST response and event.

Server `READ_UPDATE` event:

```json
{
  "type": "READ_UPDATE",
  "data": {
    "room_id": 1,
    "user_id": 20,
    "last_read_message_id": 125,
    "messages": [
      {"message_id": 124, "unread_count": 0},
      {"message_id": 125, "unread_count": 0}
    ]
  }
}
```

Additional server events are `DELETE_MESSAGE`, `PARTICIPANTS_UPDATED`,
`ROOM_UPDATED`, `NOTICE_UPDATED`, and `ERROR`.

## Encryption status

End-to-end encryption is not implemented yet. HTTPS/WSS protects messages in
transit, but `content` and `notice` are currently stored as plaintext in the
database. True E2EE requires coordinated frontend key generation, participant
key envelopes, key rotation after invite/kick, ciphertext and nonce fields, and
recovery policy. The frontend must not label the current chat as end-to-end
encrypted.
