"""Central configuration for the MP3 Tag Editor.

All settings live here so the rest of the app can be imported without side effects
(no environment mutation, no Telegram connections).
"""
import os

BASE_DIR = os.path.dirname(os.path.abspath(__file__))

# ---------------------------------------------------------------------------
# Telegram
# ---------------------------------------------------------------------------
# Self-hosted Telegram Bot API server. Works from RU without VPN/proxy and lets
# files up to 2 GB through. Fully compatible with the official Bot API.
# Docs: https://telegram.ebalo.lol/docs
TELEGRAM_API_BASE = os.environ.get('TELEGRAM_API_BASE', 'https://telegram.ebalo.lol')
# Set the TELEGRAM_BOT_TOKEN environment variable — never commit real tokens.
TELEGRAM_BOT_TOKEN = os.environ.get('TELEGRAM_BOT_TOKEN', '')
TELEGRAM_BOT_API_URL = f'{TELEGRAM_API_BASE}/bot{{0}}/{{1}}'
TELEGRAM_BOT_FILE_URL = f'{TELEGRAM_API_BASE}/file/bot{{0}}/{{1}}'

# Polling / send robustness
BOT_POLLING_TIMEOUT = 20
BOT_SEND_MAX_RETRIES = 5
BOT_SEND_RETRY_DELAY = 2          # base delay, backoff doubles each attempt
BOT_SEND_TIMEOUT = 300            # seconds, generous for 2 GB files

# ---------------------------------------------------------------------------
# Web app / reverse proxy
# ---------------------------------------------------------------------------
SITE_BASE_URL = os.environ.get('SITE_BASE_URL', 'https://mp3.dreampartners.online')
BASE_PATH = os.environ.get('BASE_PATH', '')

# ---------------------------------------------------------------------------
# Storage
# ---------------------------------------------------------------------------
UPLOAD_FOLDER = os.path.join(BASE_DIR, 'uploads')
DATABASE_PATH = os.path.join(BASE_DIR, 'mp3_editor.db')
MAX_CONTENT_LENGTH = 100 * 1024 * 1024   # 100 MB per request
MAX_COVER_SIZE = 10 * 1024 * 1024        # 10 MB per cover image

# ---------------------------------------------------------------------------
# Public (open) API — ephemeral tracks
# ---------------------------------------------------------------------------
# Files uploaded through the public API are short-lived: they are stored in a
# temp folder and wiped after TTL seconds. No auth, open to everyone.
PUBLIC_API_TEMP_FOLDER = os.path.join(BASE_DIR, 'temp_api')
PUBLIC_TRACK_TTL = 3600                  # 1 hour lifetime for a temp track
PUBLIC_TRACK_CLEANUP_INTERVAL = 300      # background sweep every 5 minutes
PUBLIC_TRACK_MAX_FILES = 2000            # hard cap on concurrent temp tracks

# ---------------------------------------------------------------------------
# Audio quality
# ---------------------------------------------------------------------------
# Best possible MP3: lameness in LAME terms is 320 kbps (the "insane" preset).
# Best possible MP3: 320 kbps CBR is the MP3 spec maximum ("insane" preset).
# Uploaded MP3s are never re-encoded; only WAV->MP3 uses this encoder pipeline.
MP3_BITRATE = os.environ.get('MP3_BITRATE', '320k')
FFMPEG_SAMPLE_FMT = os.environ.get('FFMPEG_SAMPLE_FMT', 'fltp')  # 32-bit float PCM pipeline
FFMPEG_BINARY = os.environ.get('FFMPEG_BINARY', 'ffmpeg')

# ---------------------------------------------------------------------------
# Cover art
# ---------------------------------------------------------------------------
# Square crop then resize to the "cover standard" resolution. Big enough for
# any modern device, not oversized for the filesystem/database.
COVER_SIZE = 1024
COVER_JPEG_QUALITY = 95
COVER_THUMBNAIL_SIZE = 320        # Telegram thumbnail cap
COVER_THUMBNAIL_QUALITY = 92
HISTORY_COVER_SIZE = 240          # cached square thumb used in the file list
HISTORY_COVER_QUALITY = 86

# ---------------------------------------------------------------------------
# Misc
# ---------------------------------------------------------------------------
APP_HOST = os.environ.get('APP_HOST', '0.0.0.0')
APP_PORT = int(os.environ.get('APP_PORT', '5023'))