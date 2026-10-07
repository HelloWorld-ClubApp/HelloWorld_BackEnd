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

## E2EE backend contract

The backend storage and lifecycle contract for E2EE protocol version `1` is
available. A room is not end-to-end encrypted until the frontend implements
the cryptographic operations below. The backend never accepts a private key or
an unencrypted room key.

### Cryptographic profile

- Encoding: standard padded Base64 (RFC 4648), not Base64URL
- Device public key: raw 32-byte X25519 public key
- Room key: 32 random bytes generated on a client
- Room-key envelope: HPKE base mode with
  `DHKEM(X25519, HKDF-SHA256)`, `HKDF-SHA256`, and `AES-256-GCM`
- HPKE `info`: UTF-8 bytes of `softwareclub-chat-room-key-v1`
- HPKE AAD:
  `room_id={room_id};key_version={key_version};recipient_device_key_id={id}`
- Derive a 32-byte message key from the room key with HKDF-SHA256 and
  `info=softwareclub-chat-message-v1`
- Derive a separate 32-byte file key with HKDF-SHA256 and
  `info=softwareclub-chat-file-v1`
- Message and file encryption: AES-256-GCM with a unique random 12-byte nonce
- Message AAD:
  `room_id={room_id};user_id={sender_user_id};client_message_id={uuid};key_version={key_version};file_id={file_id_or_0}`
- File AAD:
  `room_id={room_id};uploader_user_id={user_id};client_file_id={uuid};key_version={key_version}`
- `ciphertext` includes the 16-byte GCM authentication tag
- The backend rejects nonce reuse within the same room, key version, and data
  domain. The frontend must still generate nonces with a cryptographically
  secure random generator.

Use a maintained cryptographic library. Do not implement X25519, HPKE,
HKDF, or AES-GCM primitives manually.

### Device key APIs

```http
PUT    /api/v1/chats/e2ee/devices/{device_id}
GET    /api/v1/chats/e2ee/devices
DELETE /api/v1/chats/e2ee/devices/{device_id}
```

Register an X25519 public key:

```json
{
  "algorithm": "HPKE_X25519_HKDF_SHA256_AES256GCM",
  "public_key": "<Base64 32-byte public key>"
}
```

The private key must remain in platform secure storage. Registering a changed
key for the same `device_id` creates a new device-key version and marks every
active E2EE room containing that user as `ROTATION_REQUIRED`.

### Room initialization

Create a pending E2EE room:

```json
{
  "title": "Project chat",
  "user_ids": [20],
  "encryption_mode": "E2EE"
}
```

An existing plaintext room can be prepared by its owner:

```http
POST /api/v1/chats/{room_id}/e2ee/prepare
```

The frontend then performs this sequence:

1. `GET /api/v1/chats/{room_id}/e2ee/device-keys`
2. Generate a 32-byte room key on the client.
3. HPKE-encrypt the room key once for every returned device key.
4. `PUT /api/v1/chats/{room_id}/e2ee/keys` with all envelopes.
5. Start sending only after the response state is `ACTIVE`.

Key commit example:

```json
{
  "protocol_version": 1,
  "algorithm": "HPKE_X25519_HKDF_SHA256_AES256GCM",
  "key_version": 1,
  "envelopes": [
    {
      "recipient_device_key_id": 31,
      "encapsulated_key": "<Base64 HPKE enc>",
      "encrypted_room_key": "<Base64 HPKE ciphertext>"
    }
  ]
}
```

Every active device of every current participant must have exactly one
envelope. The room owner performs the key commit. A participant retrieves only
their own envelopes:

```http
GET /api/v1/chats/{room_id}/e2ee/key-envelopes?device_id={device_id}
GET /api/v1/chats/{room_id}/e2ee/status
```

Retrying an identical key commit is idempotent. Reusing an already committed
`key_version` with different envelope data returns
`409 ROOM_KEY_COMMIT_CONFLICT`.

An uninitialized room can return to plaintext mode with
`DELETE /api/v1/chats/{room_id}/e2ee/prepare`. This is rejected after an E2EE
key has been activated.

### Encrypted messages

Use the existing REST or WebSocket message endpoint with this payload:

```json
{
  "content": null,
  "encryption_version": 1,
  "ciphertext": "<Base64 ciphertext and GCM tag>",
  "nonce": "<Base64 12-byte nonce>",
  "key_version": 1,
  "client_message_id": "9e68b981-54e3-4f0e-8fb7-2b2a6e746bc4",
  "file_id": null
}
```

Use `client_message_id` as the local optimistic-message key. Retrying the exact
payload returns the existing server message. Reusing the UUID with a different
payload returns `409 CLIENT_MESSAGE_ID_CONFLICT`.

Recommended encrypted plaintext is UTF-8 JSON so message types can evolve:

```json
{"type":"TEXT","text":"Hello"}
```

For attachments, put the original filename, MIME type, caption, and other
sensitive metadata inside the encrypted JSON. The outer `file_id` remains
visible to the server so it can enforce room ownership.

### Encrypted files

Encrypt file bytes on the client, then upload the ciphertext and GCM tag:

```http
POST /api/v1/chats/{room_id}/e2ee/files
Content-Type: multipart/form-data

key_version: 1
nonce: <Base64 12-byte nonce>
client_file_id: <UUID>
file: <encrypted bytes>
```

The server stores the object as `application/octet-stream` with a generated
name. It does not receive the original filename or MIME type. The returned URL
contains ciphertext and must be downloaded as bytes and decrypted before UI
rendering. Directly assigning it to an image widget will not work.

Use the authenticated `download_url` with a Bearer token. Only current room
participants can download a chat file. The endpoint returns `401` when no valid
login is present, `403` for a non-participant, and `410` after 30 days from the
file's `created_at`. The download response is still ciphertext; the backend
never decrypts E2EE files.

### Rotation and errors

Inviting or removing a participant, or registering/revoking a device key,
changes the room state to `ROTATION_REQUIRED`. New messages and files are
rejected until the owner submits `current_key_version + 1` with envelopes for
the new active device set. Only the room owner may invite participants to an
E2EE room; plaintext rooms retain the existing participant-invite behavior.

Important `409` codes:

- `KEY_PENDING`: initial room key has not been committed
- `ROTATION_REQUIRED`: membership or device keys changed
- `MISSING_DEVICE_KEYS`: at least one participant has no active device key
- `DEVICE_KEY_SET_MISMATCH`: envelopes do not exactly cover active devices
- `ROOM_KEY_COMMIT_CONFLICT`: a committed key version was reused with changed envelopes
- `STALE_KEY_VERSION`: payload used an old room key
- `ENCRYPTION_NONCE_CONFLICT`: nonce was already used with that room key
- `E2EE_REQUIRED`: plaintext was sent to an E2EE room
- `E2EE_CLIENT_ENCRYPTION_REQUIRED`: a server-side share operation cannot encrypt

WebSocket state events are `E2EE_STATE_UPDATED` and `E2EE_KEY_UPDATED`.

### Security boundary

The server still sees room membership, sender IDs, timestamps, read receipts,
attachment sizes, room titles, and notices. Existing messages remain plaintext
when a room is upgraded. Device verification, private-key backup/recovery, and
multi-device private-key transfer are frontend product decisions.

Version `1` does not yet provide a key-transparency log or out-of-band safety
number verification. A compromised server could substitute a registered public
key. The frontend must not claim verified identities until a device-key
verification UX and policy are added.

Protocol version `1` uses versioned room keys. It does not claim Signal-style
per-message forward secrecy or post-compromise security. Do not display an E2EE
badge until the frontend encryption/decryption flow and cross-device test
vectors have passed.
