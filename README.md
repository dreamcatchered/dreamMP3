# dreamMP3

MP3 metadata tag editor web app. Upload tracks, edit tags (title, artist, album, year, genre, cover art) and download back — right in the browser. Telegram bot for quick access. Now with an open REST API.

## Features

- Batch MP3 upload (WAV is auto-converted to 320 kbps MP3)
- Edit ID3 tags: title, artist, album, year, genre
- Cover art upload, square crop and embed
- Download edited files
- Telegram bot interface
- **Public REST API v1** for one-shot tag editing

## Stack

![Python](https://img.shields.io/badge/Python-3776AB?style=flat&logo=python&logoColor=white)
![Flask](https://img.shields.io/badge/Flask-000000?style=flat&logo=flask&logoColor=white)
![JavaScript](https://img.shields.io/badge/JavaScript-F7DF1E?style=flat&logo=javascript&logoColor=black)
![SQLite](https://img.shields.io/badge/SQLite-003B57?style=flat&logo=sqlite&logoColor=white)

## Setup

```bash
pip install -r requirements.txt
```

Set environment variables:
```env
TELEGRAM_BOT_TOKEN=your_bot_token
# Optional overrides:
TELEGRAM_API_BASE=https://api.telegram.org
SITE_BASE_URL=https://your-domain.example
APP_PORT=5023
MP3_BITRATE=320k
FFMPEG_BINARY=ffmpeg
```

```bash
python app.py
```

Requires `ffmpeg` on PATH for WAV conversion. The app needs a self-hosted or official Telegram Bot API endpoint; if the token/base URL are not configured, the web UI and API still work — only Telegram delivery is unavailable at startup.

## Architecture

The app was refactored from a monolith into blueprints:

| Module | Purpose |
|---|---|
| `app.py` | Flask app factory: CORS, ProxyFix, blueprint wiring, restart guard |
| `routes/pages.py` | Web UI page, anonymous user bootstrap (`/api/get-user-id`), health check |
| `routes/files.py` | Per-user file listing / load / delete / play |
| `routes/uploads.py` | Upload, save (tags + cover), send-to-Telegram |
| `routes/public_api.py` | **Open API v1** — ephemeral tracks |
| `temp_store.py` | In-memory token index + TTL sweeper for temp API files |
| `telegram_service.py` | Bot API client with retry/backoff, polling thread |
| `bot_handlers.py` | Telegram message handlers |

---

# Public API v1

Base URL: the deployment root (e.g. `https://mp3.example.com`). All endpoints are under `/api/v1`.

An interactive documentation page is served at **`GET /api/v1/docs`**.

## Concepts

- **No authentication.** The API is open; abuse protection is delegated to the reverse proxy.
- **Ephemeral storage.** Uploaded tracks live in a temp folder for a limited time (`PUBLIC_TRACK_TTL`, default **1 hour**, refreshed on every successful operation). A background sweeper deletes expired files. Nothing is stored long-term.
- **Capacity cap.** At most `PUBLIC_TRACK_MAX_FILES` (default 2000) concurrent temp tracks; new uploads return `503` when full.
- **Formats.** MP3 uploads pass through untouched; WAV uploads are converted to 320 kbps MP3 automatically.
- **CORS** is enabled for all origins; all errors are returned as JSON `{"error": "..."}`.

## Endpoints

### `POST /api/v1/tracks` — create a temp track

Multipart form:

| Field | Type | Required | Description |
|---|---|---|---|
| `file` | file | yes | MP3 or WAV audio file (max 100 MB request body) |
| `title`, `artist`, `album`, `year`, `genre` | form fields | no | Tags applied immediately after upload |
| `cover` | file | no | Cover image (max 10 MB), square-cropped and embedded |

```bash
curl -X POST https://mp3.example.com/api/v1/tracks \
  -F "file=@song.mp3" \
  -F "title=My Song" -F "artist=Me"
```

Response `201 Created`:

```json
{
  "token": "9f8e7d6c5b4a3f2e1d0c9b8a7f6e5d4c",
  "filename": "song.mp3",
  "metadata": { "title": "My Song", "artist": "Me", "album": "", "year": "", "genre": "" },
  "cover": null,
  "download_url": "/api/v1/tracks/9f8e.../download",
  "ttl_seconds": 3600
}
```

Errors: `400` missing/invalid file type, `503` temp storage full, `500` internal error.

### `GET /api/v1/tracks/<token>` — read track metadata

Returns the same payload as above with current tags. `cover` is a base64 JPEG data URI when present. `404` if unknown/expired.

### `PUT /api/v1/tracks/<token>` — update tags / cover

Same form fields as create (`title`, `artist`, `album`, `year`, `genre`, optional `cover` file). Overwrites the stored tags; resets the TTL clock. Returns the updated payload.

```bash
curl -X PUT https://mp3.example.com/api/v1/tracks/<token> \
  -F "title=New Title" -F "year=2026" -F "cover=@art.jpg"
```

### `GET /api/v1/tracks/<token>/download` — download the edited file

Streams the MP3 as `audio/mpeg` attachment. `404` if unknown/expired.

### `DELETE /api/v1/tracks/<token>` — delete immediately

Removes the file from disk right away. Returns `{"success": true}` or `404`.

### `GET /api/v1/docs` — human-readable docs page

HTML reference rendered by the app itself.

## Example workflow

```bash
BASE=https://mp3.example.com

# 1. Upload + initial tags
TOKEN=$(curl -s -X POST $BASE/api/v1/tracks -F "file=@song.wav" -F "artist=Dream" | jq -r .token)

# 2. Fix tags, embed cover
curl -s -X PUT $BASE/api/v1/tracks/$TOKEN -F "title=Final" -F "cover=@cover.jpg" > /dev/null

# 3. Download result
curl -sOJ $BASE/api/v1/tracks/$TOKEN/download

# 4. Clean up (optional — TTL does it anyway)
curl -s -X DELETE $BASE/api/v1/tracks/$TOKEN
```

## App-facing endpoints (web UI / bot)

These back the browser UI and Telegram mini-app; they identify users via a `userid` parameter (anonymous cookie-based id from `GET /api/get-user-id`, or a Telegram chat id):

| Endpoint | Method | Description |
|---|---|---|
| `/upload` | POST | Multipart upload to a user's library (form: `userid`, `file`) |
| `/save` | POST | Apply tags/rename/cover, returns edited MP3 |
| `/api/files` | GET | List user's files (`?userid=`) |
| `/api/load-file` | GET | Read tags of one file (`?userid=&filename=`) |
| `/api/delete-file` | DELETE | Remove a file from the library |
| `/api/play-file` | GET | Stream a file (range requests supported) |
| `/api/file-exists` | GET | Existence probe |
| `/api/send-to-telegram` | GET/POST | Deliver a saved file to the user's chat |
| `/api/get-user-id` | GET | Issue/read anonymous user id cookie |
| `/api/health` | GET | Health check (verifies DB connectivity) |

## Contact

Telegram: [@dreamcatch_r](https://t.me/dreamcatch_r)
