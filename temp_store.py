"""Ephemeral storage for the public API.

Tracks uploaded through the open API live on disk only for a short while
(config.PUBLIC_TRACK_TTL). A background sweeper thread removes expired files,
so nothing is ever stored long-term.
"""
import logging
import os
import threading
import time
import uuid

import config

logger = logging.getLogger(__name__)

_lock = threading.Lock()
_index = {}   # token -> {'path': str, 'created': float}


def _ensure_folder():
    os.makedirs(config.PUBLIC_API_TEMP_FOLDER, exist_ok=True)


def create_token(extension='.mp3'):
    """Register a new temp track and return (token, file_path)."""
    token = uuid.uuid4().hex
    _ensure_folder()
    path = os.path.join(config.PUBLIC_API_TEMP_FOLDER, f'{token}{extension}')
    with _lock:
        _index[token] = {'path': path, 'created': time.time()}
    return token, path


def get(token):
    """Return the on-disk path for a live token, or None."""
    with _lock:
        entry = _index.get(token)
        if not entry:
            return None
        if time.time() - entry['created'] > config.PUBLIC_TRACK_TTL:
            _purge_locked(token)
            return None
        return entry['path']


def refresh(token):
    """Reset the TTL clock for a token so it survives a bit longer."""
    with _lock:
        entry = _index.get(token)
        if entry:
            entry['created'] = time.time()


def repoint(token, new_path):
    """Point a token at a different file on disk (e.g. WAV -> MP3)."""
    with _lock:
        entry = _index.get(token)
        if entry:
            entry['path'] = new_path
            entry['created'] = time.time()


def delete(token):
    """Remove a token and delete its file immediately."""
    with _lock:
        _purge_locked(token)


def _purge_locked(token):
    entry = _index.pop(token, None)
    if entry and entry.get('path') and os.path.exists(entry['path']):
        try:
            os.remove(entry['path'])
        except OSError:
            pass


def count():
    with _lock:
        return len(_index)


def sweep():
    """Delete every temp file that exceeded its TTL (or is orphaned)."""
    _ensure_folder()
    now = time.time()
    with _lock:
        expired = [
            token for token, entry in _index.items()
            if now - entry['created'] > config.PUBLIC_TRACK_TTL
        ]
        for token in expired:
            _purge_locked(token)

    # Orphaned files (created but never indexed, e.g. after a crash)
    try:
        for name in os.listdir(config.PUBLIC_API_TEMP_FOLDER):
            path = os.path.join(config.PUBLIC_API_TEMP_FOLDER, name)
            if not os.path.isfile(path):
                continue
            if now - os.path.getmtime(path) > config.PUBLIC_TRACK_TTL:
                try:
                    os.remove(path)
                except OSError:
                    pass
    except OSError:
        pass


def start_sweeper():
    """Background daemon that keeps the temp folder clean."""
    def loop():
        while True:
            time.sleep(config.PUBLIC_TRACK_CLEANUP_INTERVAL)
            try:
                sweep()
            except Exception as exc:
                logger.warning('Public track sweep error: %s', exc)

    thread = threading.Thread(target=loop, name='public-api-sweeper', daemon=True)
    thread.start()