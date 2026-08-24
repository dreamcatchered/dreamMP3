"""SQLite persistence layer for users and their edited files."""
import os
import sqlite3
from datetime import datetime

import pytz

import config

MOSCOW_TZ = pytz.timezone('Europe/Moscow')


def init_database():
    """Create tables if they don't exist. Safe to call on every start."""
    conn = sqlite3.connect(config.DATABASE_PATH)
    try:
        cursor = conn.cursor()

        cursor.execute('''
            CREATE TABLE IF NOT EXISTS users (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id TEXT UNIQUE NOT NULL,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        ''')

        cursor.execute('''
            CREATE TABLE IF NOT EXISTS files (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id TEXT NOT NULL,
                filename TEXT NOT NULL,
                file_path TEXT NOT NULL,
                file_size INTEGER NOT NULL,
                upload_time TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                cover_data TEXT,
                title TEXT,
                artist TEXT,
                album TEXT,
                year TEXT,
                genre TEXT,
                FOREIGN KEY (user_id) REFERENCES users (user_id),
                UNIQUE(user_id, filename)
            )
        ''')

        conn.commit()
    finally:
        conn.close()


def get_db_connection():
    conn = sqlite3.connect(config.DATABASE_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def now_iso():
    return datetime.now(MOSCOW_TZ).isoformat()


def get_user_folder(userid):
    """Per-user directory for uploaded/edited files."""
    folder = os.path.join(config.UPLOAD_FOLDER, f'user_{userid}')
    os.makedirs(folder, exist_ok=True)
    return folder


def ensure_user_exists(userid):
    conn = get_db_connection()
    try:
        conn.execute('INSERT OR IGNORE INTO users (user_id) VALUES (?)', (str(userid),))
        conn.commit()
    finally:
        conn.close()


def _raw_base64(cover_value):
    """Normalise a stored cover value to raw base64 (no data: prefix)."""
    if not cover_value:
        return ''
    if cover_value.startswith('data:image/'):
        try:
            return cover_value.split('base64,', 1)[1]
        except IndexError:
            return ''
    return cover_value


def get_user_files_list(userid, limit=20):
    """Return the most recent files for a user with their cached metadata."""
    ensure_user_exists(userid)
    conn = get_db_connection()
    try:
        rows = conn.execute('''
            SELECT filename, file_size, upload_time, file_path, cover_data,
                   title, artist, album, year, genre
            FROM files
            WHERE user_id = ?
            ORDER BY upload_time DESC
            LIMIT ?
        ''', (str(userid), limit)).fetchall()

        files = []
        for row in rows:
            files.append({
                'filename': row['filename'],
                'size': row['file_size'],
                'upload_time': row['upload_time'],
                'file_path': row['file_path'],
                'cover': _raw_base64(row['cover_data']),
                'track_info': {
                    'title': row['title'] or '',
                    'artist': row['artist'] or '',
                    'album': row['album'] or '',
                    'year': row['year'] or '',
                    'genre': row['genre'] or ''
                }
            })
        return files
    finally:
        conn.close()


def file_path_for(userid, filename):
    """Resolve the on-disk path for a file, or None if unknown."""
    conn = get_db_connection()
    try:
        row = conn.execute(
            'SELECT file_path FROM files WHERE user_id = ? AND filename = ?',
            (str(userid), filename)
        ).fetchone()
        return row['file_path'] if row else None
    finally:
        conn.close()


def file_exists(userid, filename):
    return file_path_for(userid, filename) is not None


def add_user_file(userid, filename, file_size, upload_time, cover_data=None, track_info=None):
    """Insert (or replace) a file in the user's history."""
    ensure_user_exists(userid)
    conn = get_db_connection()
    try:
        conn.execute('DELETE FROM files WHERE user_id = ? AND filename = ?', (str(userid), filename))
        conn.execute('''
            INSERT INTO files (user_id, filename, file_path, file_size, upload_time,
                               cover_data, title, artist, album, year, genre)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ''', (
            str(userid), filename, os.path.join(get_user_folder(userid), filename),
            file_size, upload_time,
            cover_data if cover_data else '',
            (track_info or {}).get('title', ''),
            (track_info or {}).get('artist', ''),
            (track_info or {}).get('album', ''),
            (track_info or {}).get('year', ''),
            (track_info or {}).get('genre', '')
        ))
        conn.commit()
    finally:
        conn.close()


def update_file_metadata(userid, filename, title, artist, album, year, genre, cover_data=None):
    conn = get_db_connection()
    try:
        cursor = conn.cursor()
        if cover_data is not None:
            cursor.execute('''
                UPDATE files SET title = ?, artist = ?, album = ?, year = ?, genre = ?, cover_data = ?
                WHERE user_id = ? AND filename = ?
            ''', (title, artist, album, year, genre, cover_data, str(userid), filename))
        else:
            cursor.execute('''
                UPDATE files SET title = ?, artist = ?, album = ?, year = ?, genre = ?
                WHERE user_id = ? AND filename = ?
            ''', (title, artist, album, year, genre, str(userid), filename))
        conn.commit()
        return cursor.rowcount > 0
    finally:
        conn.close()


def rename_user_file(userid, old_filename, new_filename, new_path):
    conn = get_db_connection()
    try:
        conn.execute(
            'UPDATE files SET filename = ?, file_path = ? WHERE user_id = ? AND filename = ?',
            (new_filename, new_path, str(userid), old_filename)
        )
        conn.commit()
    finally:
        conn.close()


def remove_user_file(userid, filename):
    """Delete the physical file and its history row. Returns True on success."""
    conn = get_db_connection()
    try:
        row = conn.execute(
            'SELECT file_path FROM files WHERE user_id = ? AND filename = ?',
            (str(userid), filename)
        ).fetchone()
        if not row:
            return False

        file_path = row['file_path']
        if file_path and os.path.exists(file_path):
            try:
                os.remove(file_path)
            except OSError:
                pass

        conn.execute('DELETE FROM files WHERE user_id = ? AND filename = ?', (str(userid), filename))
        conn.commit()
        return True
    finally:
        conn.close()