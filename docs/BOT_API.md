# Bot API, version 1

This is the HTTP contract Story Bot Studio serves under `/api/v1`. Another bot
can implement the same endpoints and status codes, and the two bots can then
read and manage each other.

## Base URL and transport

- Base: `http(s)://<host>:<port>/api/v1`. The dashboard listens on
  `127.0.0.1:8000` by default. Two settings change that: `DASHBOARD_HOST`
  (for example `0.0.0.0`) and `DASHBOARD_PORT`. When the server is reachable
  from other machines, it answers them only on `/api/v1`. Every dashboard page
  stays local-only.
- Request and response bodies are JSON (`Content-Type: application/json`).
- Put this on every endpoint except `GET /api/v1`:
  `Authorization: Bearer <key>`.

## Keys

The owner creates keys in the dashboard's **Bot API** tab. Each key has:

| field | meaning |
|---|---|
| name | who the key is for |
| permissions | `read`, or `read` + `write` |
| channels | a list of channel ids, or "all channels, new ones too" |

The server stores the key's SHA-256 hash and checks requests against it. It
never returns a key, token or password of any platform in a response.

## Errors

Every error has the same shape: `{"error": "<message>", "status": <code>}`.

| code | when |
|---|---|
| 400 | bad body or parameter, or a YouTube limit is broken |
| 401 | the key is missing, unknown or revoked |
| 403 | a read-only key called a write endpoint |
| 404 | the key was not given that channel, or the channel, video or job does not exist. These cases look the same, so a caller learns nothing about channels it may not use |
| 502 | YouTube refused a change |

## Endpoints

### `GET /api/v1` (no key)
```json
{"name": "Story Bot Studio", "version": "1.0", "api": "bot-api/1",
 "auth": "Authorization: Bearer <key>",
 "endpoints": [{"method": "GET", "path": "/api/v1/status", "auth": "read", "about": "..."}]}
```

### `GET /api/v1/status` (read)
```json
{"name": "Story Bot Studio", "version": "1.0", "time": "2026-12-01T10:00:00+00:00",
 "key": "Shorts helper", "permissions": ["read"], "automation_on": true,
 "channels": 2, "videos_by_status": {"uploaded": 40, "qa_review": 1}, "jobs_running": 0}
```
`channels` and `videos_by_status` count only the key's channels.

### `GET /api/v1/channels` (read)
Lists only the channels this key may use.
```json
{"channels": [{"id": "quasorynth_space", "name": "Quasorynth", "genre": "space documentaries",
  "language": "en", "verified_facts": true, "youtube_connected": true,
  "uploads_today": 1, "upload_limit": 6}]}
```

### `GET /api/v1/channels/<channel>` (read)
Returns one channel object in the same shape.

### `GET /api/v1/channels/<channel>/videos?limit=20&status=uploaded` (read)
`limit` is 1-100.
```json
{"videos": [{"id": 12, "job_id": "20261105_075700_698206", "topic": "...", "title": "...",
  "status": "uploaded", "content_type": "short", "video_url": "https://youtube.com/watch?v=...",
  "publish_at": null, "created_at": "...", "upload_date": "...", "views": 0,
  "qa_verdict": "pass", "qa_decision": null}]}
```
`qa_verdict` is `pass`, `review`, `blocked`, or `null` for a video made before
the QA gate. `qa_decision` is `approved`, `rejected` or `null`.

### `GET /api/v1/channels/<channel>/topics` (read)
```json
{"scripts": [{"key": "where_is_everybody_in_the_fermi_paradox", "title": "...", "source_url": "..."}],
 "ideas": [{"id": "a1b2c3d4e5f6", "title": "...", "subject": "...", "hook": "...", "kind": "any",
            "source": "api:Shorts helper", "status": "waiting", "added_at": "..."}]}
```

### `POST /api/v1/channels/<channel>/topics` (write)
```json
{"topics": ["Voyager 1", {"title": "The Wow! signal", "subject": "Wow! signal",
                          "hook": "...", "kind": "short"}],
 "build": false, "content_type": "short", "upload": true}
```
- `topics` holds 1-20 items. Each item is a string, or an object with a `title`.
- Ideas go into the channel's topic bank. The daily run uses them before it
  picks a subject itself.
- With `"build": true`, each idea is also made into a video right away.

Reply `201`:
```json
{"added": [{"id": "...", "title": "..."}], "jobs": ["job_3_ab12cd"]}
```

### `POST /api/v1/channels/<channel>/generate` (write)
```json
{"content_type": "short", "count": 1, "topic": "optional subject", "upload": true}
```
- `count` is 1-3.
- Without a `topic`, the bot picks subjects the way its daily run does.
- Every video still passes the Video QA gate.

Reply `202`: `{"jobs": ["job_4_ef56ab"]}`

### `POST /api/v1/channels/<channel>/videos/<id>` (write)
```json
{"title": "...", "description": "...", "tags": ["...", "..."]}
```
- Send any of the three fields.
- The video must belong to that channel. Otherwise the reply is `404`.
- YouTube's limits are checked first:
  - title: 1-100 characters, no `<` or `>`
  - description: at most 5000 bytes
  - tags: 500 characters in total, where a tag with a space counts 2 extra
- An uploaded video is changed on YouTube. A video that is not uploaded yet
  has its saved metadata changed, and that metadata is what will be uploaded.

Reply: `{"video": 12, "updated": ["title"], "on_youtube": true}`

### `GET /api/v1/jobs/<job>` (read)
Works only for jobs this API started, on a channel the key may use.
```json
{"job": "job_4_ef56ab", "channel": "quasorynth_space", "label": "generate 1 short",
 "status": "queued|running|done|error", "detail": "...", "created_at": "..."}
```

## Calling another bot

The dashboard's **Connected bots** list stores each bot's name, URL and key on
this computer only, in `credentials/bot_api.json`, which is never committed.
**Test** calls the other bot's `GET /api/v1` and `GET /api/v1/status`. From
code:

```python
from src.bot_api import call
status, reply = call("Other bot", "GET", "/channels")       # /api/v1 is added
status, reply = call("Other bot", "POST", "/channels/x/topics", {"topics": ["Voyager 1"]})
```
