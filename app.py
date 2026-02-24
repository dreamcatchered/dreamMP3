from flask import Flask, render_template_string, request, send_file, jsonify, make_response
from flask_cors import CORS
from io import BytesIO
from mutagen.easyid3 import EasyID3
from mutagen.id3 import ID3, APIC, TIT2, TPE1, TALB, TDRC, TCON
from mutagen.mp3 import MP3
from PIL import Image
import os
import base64
import tempfile
import logging
import traceback
import json
import shutil
import sqlite3
from datetime import datetime
import pytz
import telebot
from telebot import types
import re
import uuid

app = Flask(__name__)

# Enable CORS for all routes and origins
CORS(app, resources={
    r"/*": {
        "origins": "*",
        "methods": ["GET", "POST", "PUT", "DELETE", "OPTIONS"],
        "allow_headers": ["Content-Type", "Authorization", "X-Requested-With"],
        "supports_credentials": True
    }
})

# Store files in project directory instead of temp
app.config['UPLOAD_FOLDER'] = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'uploads')
os.makedirs(app.config['UPLOAD_FOLDER'], exist_ok=True)

# Configure Flask for better compatibility
app.config['MAX_CONTENT_LENGTH'] = 100 * 1024 * 1024  # 100MB max file size
app.config['SEND_FILE_MAX_AGE_DEFAULT'] = 0  # Disable caching for development

# Configure for proxy support
from werkzeug.middleware.proxy_fix import ProxyFix
app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1, x_prefix=1)

# Configure logging
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

# Set longer timeouts for file operations
import socket
socket.setdefaulttimeout(300)  # 5 minutes timeout

TELEGRAM_BOT_TOKEN = os.environ.get('BOT_TOKEN', '')
bot = telebot.TeleBot(TELEGRAM_BOT_TOKEN, parse_mode='HTML')

# External base URL and base path for reverse proxy
SITE_BASE_URL = os.environ.get('SITE_BASE_URL', 'https://mp3.dreampartners.online')
BASE_PATH = os.environ.get('BASE_PATH', '')
# Webhook removed - using polling instead

# Add retry mechanism for file operations
import time
def retry_operation(func, max_retries=3, delay=1):
    """Retry an operation with exponential backoff"""
    for attempt in range(max_retries):
        try:
            return func()
        except Exception as e:
            if attempt == max_retries - 1:
                raise e
            logger.warning(f"Operation failed (attempt {attempt + 1}/{max_retries}): {e}")
            time.sleep(delay * (2 ** attempt))

# Database setup - create in project directory
DATABASE_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'mp3_editor.db')

def init_database():
    """Initialize SQLite database with required tables"""
    conn = sqlite3.connect(DATABASE_PATH)
    cursor = conn.cursor()
    
    # Create users table
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id TEXT UNIQUE NOT NULL,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    ''')
    
    # Create files table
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
    conn.close()

def get_db_connection():
    """Get database connection"""
    conn = sqlite3.connect(DATABASE_PATH)
    conn.row_factory = sqlite3.Row
    return conn

def make_cors_response(data, status_code=200, content_type='application/json'):
    """Create response with CORS headers"""
    response = make_response(data, status_code)
    response.headers['Content-Type'] = content_type
    response.headers['Access-Control-Allow-Origin'] = '*'
    response.headers['Access-Control-Allow-Methods'] = 'GET, POST, PUT, DELETE, OPTIONS'
    response.headers['Access-Control-Allow-Headers'] = 'Content-Type, Authorization, X-Requested-With'
    response.headers['Access-Control-Max-Age'] = '86400'
    response.headers['Cache-Control'] = 'no-cache, no-store, must-revalidate'
    response.headers['Pragma'] = 'no-cache'
    response.headers['Expires'] = '0'
    return response

def send_file_with_cors(filepath, **kwargs):
    """Send file with CORS headers"""
    response = send_file(filepath, **kwargs)
    response.headers['Access-Control-Allow-Origin'] = '*'
    response.headers['Access-Control-Allow-Methods'] = 'GET, POST, PUT, DELETE, OPTIONS'
    response.headers['Access-Control-Allow-Headers'] = 'Content-Type, Authorization, X-Requested-With'
    response.headers['Cache-Control'] = 'no-cache, no-store, must-revalidate'
    response.headers['Pragma'] = 'no-cache'
    response.headers['Expires'] = '0'
    return response

def add_cors_headers(response):
    """Add CORS headers to any response"""
    response.headers['Access-Control-Allow-Origin'] = '*'
    response.headers['Access-Control-Allow-Methods'] = 'GET, POST, PUT, DELETE, OPTIONS'
    response.headers['Access-Control-Allow-Headers'] = 'Content-Type, Authorization, X-Requested-With'
    response.headers['Access-Control-Max-Age'] = '86400'
    response.headers['Cache-Control'] = 'no-cache, no-store, must-revalidate'
    response.headers['Pragma'] = 'no-cache'
    response.headers['Expires'] = '0'
    return response

@app.after_request
def after_request(response):
    """Add CORS headers to all responses and log details"""
    try:
        # Log request details
        logger.info(f"REQUEST: {request.method} {request.url}")
        logger.info(f"REQUEST HEADERS: {dict(request.headers)}")
        logger.info(f"RESPONSE STATUS: {response.status_code}")
        logger.info(f"RESPONSE HEADERS: {dict(response.headers)}")
        logger.info(f"RESPONSE CONTENT TYPE: {response.content_type}")
        
        # Log response content for debugging only for API requests
        if request.path.startswith('/api/') or 'application/json' in request.headers.get('Accept', ''):
            if response.content_type and 'application/json' in response.content_type:
                try:
                    content = response.get_data(as_text=True)
                    logger.info(f"JSON RESPONSE: {content[:500]}...")  # First 500 chars
                except:
                    logger.info("Could not log JSON response content")
            elif response.content_type and 'text/html' in response.content_type:
                content = response.get_data(as_text=True)
                if len(content) > 200:
                    logger.warning(f"HTML RESPONSE (should be JSON!): {content[:200]}...")
                else:
                    logger.warning(f"HTML RESPONSE (should be JSON!): {content}")
        
        return add_cors_headers(response)
    except Exception as e:
        logger.error(f"Error in after_request: {e}")
        return add_cors_headers(response)

def get_user_folder(userid):
    """Get user-specific folder for file storage"""
    user_folder = os.path.join(app.config['UPLOAD_FOLDER'], f'user_{userid}')
    os.makedirs(user_folder, exist_ok=True)
    return user_folder

def ensure_user_exists(userid):
    """Ensure user exists in database"""
    conn = get_db_connection()
    try:
        cursor = conn.cursor()
        cursor.execute('INSERT OR IGNORE INTO users (user_id) VALUES (?)', (str(userid),))
        conn.commit()
    finally:
        conn.close()

def get_user_files_list(userid):
    """Get list of files for a user from database"""
    ensure_user_exists(userid)
    conn = get_db_connection()
    try:
        cursor = conn.cursor()
        cursor.execute('''
            SELECT filename, file_size, upload_time, file_path, cover_data, 
                   title, artist, album, year, genre
            FROM files 
            WHERE user_id = ? 
            ORDER BY upload_time DESC 
            LIMIT 20
        ''', (str(userid),))
        
        files = []
        for row in cursor.fetchall():
            file_info = {
                'filename': row['filename'],
                'size': row['file_size'],
                'upload_time': row['upload_time'],
                'file_path': row['file_path'],
                'cover': row['cover_data'],
                'track_info': {
                    'title': row['title'] or '',
                    'artist': row['artist'] or '',
                    'album': row['album'] or '',
                    'year': row['year'] or '',
                    'genre': row['genre'] or ''
                }
            }
            files.append(file_info)
        
        return files
    finally:
        conn.close()

def add_user_file(userid, filename, file_size, upload_time, cover_data=None, track_info=None):
    """Add file to user's history in database"""
    ensure_user_exists(userid)
    conn = get_db_connection()
    try:
        cursor = conn.cursor()
        
        # Remove existing file if it exists
        cursor.execute('DELETE FROM files WHERE user_id = ? AND filename = ?', (str(userid), filename))
        
        # Insert new file
        cursor.execute('''
            INSERT INTO files (user_id, filename, file_path, file_size, upload_time, 
                             cover_data, title, artist, album, year, genre)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ''', (
            str(userid), filename, os.path.join(get_user_folder(userid), filename),
            file_size, upload_time, cover_data,
            track_info.get('title', '') if track_info else '',
            track_info.get('artist', '') if track_info else '',
            track_info.get('album', '') if track_info else '',
            track_info.get('year', '') if track_info else '',
            track_info.get('genre', '') if track_info else ''
        ))
        
        conn.commit()
        
        return {
            'filename': filename,
            'size': file_size,
            'upload_time': upload_time,
            'file_path': os.path.join(get_user_folder(userid), filename),
            'cover': cover_data,
            'track_info': track_info or {}
        }
    finally:
        conn.close()

def remove_user_file(userid, filename):
    """Remove file from user's history and delete file"""
    conn = get_db_connection()
    try:
        cursor = conn.cursor()
        
        # Get file info before deletion
        cursor.execute('SELECT file_path FROM files WHERE user_id = ? AND filename = ?', (str(userid), filename))
        row = cursor.fetchone()
        
        if row:
            # Delete physical file
            file_path = row['file_path']
            if os.path.exists(file_path):
                try:
                    os.remove(file_path)
                    logger.info(f"Deleted file: {file_path}")
                except Exception as e:
                    logger.error(f"Error deleting file {file_path}: {e}")
            
            # Remove from database
            cursor.execute('DELETE FROM files WHERE user_id = ? AND filename = ?', (str(userid), filename))
            conn.commit()
            return True
        
        return False
    finally:
        conn.close()

def update_file_cover(userid, filename, cover_data):
    """Update cover data for a file"""
    conn = get_db_connection()
    try:
        cursor = conn.cursor()
        cursor.execute('''
            UPDATE files SET cover_data = ? 
            WHERE user_id = ? AND filename = ?
        ''', (cover_data, str(userid), filename))
        conn.commit()
        return cursor.rowcount > 0
    finally:
        conn.close()

def update_file_metadata(userid, filename, title, artist, album, year, genre, cover_data=None):
    """Update file metadata in history"""
    conn = get_db_connection()
    try:
        cursor = conn.cursor()
        if cover_data:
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

HTML_TEMPLATE = '''
<!DOCTYPE html>
<html lang="en">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0, maximum-scale=1.0, user-scalable=no">
    <title>MP3 Editor</title>
    <style>
        :root {
            --tg-theme-bg-color: #17212b;
            --tg-theme-text-color: #ffffff;
            --tg-theme-hint-color: #708499;
            --tg-theme-link-color: #6ab3f3;
            --tg-theme-button-color: #5288c1;
            --tg-theme-button-text-color: #ffffff;
            --tg-theme-secondary-bg-color: #232e3c;
            --tg-theme-header-bg-color: #2b5278;
            --tg-theme-accent-text-color: #6ab3f3;
            --tg-theme-section-bg-color: #17212b;
            --tg-theme-section-header-text-color: #6ab3f3;
            --tg-theme-subtitle-text-color: #708499;
            --tg-theme-destructive-text-color: #ff3b30;
        }
        
        * {
            box-sizing: border-box;
        }
        
        body {
            font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", "SF Pro Display", "Helvetica Neue", Helvetica, Arial, sans-serif;
            background: var(--tg-theme-bg-color);
            color: var(--tg-theme-text-color);
            margin: 0;
            padding: 0;
            min-height: 100vh;
            overflow-x: hidden;
            line-height: 1.5;
            font-weight: 400;
            -webkit-font-smoothing: antialiased;
            -moz-osx-font-smoothing: grayscale;
        }
        
        .app-container {
            max-width: 100%;
            margin: 0 auto;
            background: var(--tg-theme-bg-color);
            min-height: 100vh;
            position: relative;
            padding-bottom: 80px; /* Space for mini player */
        }
        
        .header {
            background: var(--tg-theme-header-bg-color);
            padding: 16px 20px;
            display: flex;
            align-items: center;
            justify-content: center;
            position: sticky;
            top: 0;
            z-index: 100;
            box-shadow: 0 2px 8px rgba(0,0,0,0.1);
        }
        
        .header h1 {
            font-size: 18px;
            font-weight: 600;
            margin: 0;
            color: var(--tg-theme-text-color);
            text-align: center;
        }
        
        .content {
            padding: 20px;
        }
        
        .upload-section {
            text-align: center;
            margin-bottom: 30px;
        }
        
        .upload-card {
            background: var(--tg-theme-secondary-bg-color);
            border-radius: 12px;
            padding: 24px;
            border: 1px solid rgba(255,255,255,0.1);
            transition: all 0.3s ease;
        }
        
        .upload-card:hover {
            transform: translateY(-2px);
            box-shadow: 0 8px 25px rgba(0,0,0,0.15);
        }
        
        .upload-icon {
            width: 64px;
            height: 64px;
            margin: 0 auto 16px;
            background: var(--tg-theme-button-color);
            border-radius: 50%;
            display: flex;
            align-items: center;
            justify-content: center;
            font-size: 24px;
            color: white;
        }
        
        .upload-text {
            font-size: 16px;
            color: var(--tg-theme-text-color);
            margin-bottom: 8px;
            font-weight: 500;
        }
        
        .upload-subtext {
            font-size: 14px;
            color: var(--tg-theme-hint-color);
            margin-bottom: 20px;
        }
        
        input[type="file"] {
            display: none;
        }
        
        .upload-btn {
            background: var(--tg-theme-button-color);
            color: var(--tg-theme-button-text-color);
            padding: 14px 28px;
            border: none;
            border-radius: 8px;
            font-size: 16px;
            font-weight: 500;
            cursor: pointer;
            transition: all 0.2s ease;
            box-shadow: 0 2px 8px rgba(82, 136, 193, 0.3);
            display: inline-block;
        }
        
        .upload-btn:hover {
            background: #4a7bb8;
            transform: translateY(-1px);
            box-shadow: 0 4px 12px rgba(82, 136, 193, 0.4);
        }
        
        .upload-btn:active {
            transform: translateY(0);
        }
        
        .editor-section {
            display: none;
            animation: fadeIn 0.3s ease;
        }
        
        @keyframes fadeIn {
            from { opacity: 0; transform: translateY(10px); }
            to { opacity: 1; transform: translateY(0); }
        }
        
        .form-card {
            background: var(--tg-theme-secondary-bg-color);
            border-radius: 12px;
            padding: 20px;
            border: 1px solid rgba(255,255,255,0.1);
        }
        
        .field {
            margin-bottom: 20px;
        }
        
        .field:last-child {
            margin-bottom: 0;
        }
        
        label {
            display: block;
            font-size: 14px;
            font-weight: 500;
            margin-bottom: 8px;
            color: var(--tg-theme-hint-color);
            text-transform: uppercase;
            letter-spacing: 0.5px;
        }
        
        input[type="text"] {
            width: 100%;
            padding: 14px 16px;
            border: 2px solid transparent;
            background: var(--tg-theme-bg-color);
            color: var(--tg-theme-text-color);
            border-radius: 8px;
            font-size: 16px;
            transition: all 0.2s ease;
            font-family: inherit;
        }
        
        input[type="text"]:focus {
            outline: none;
            border-color: var(--tg-theme-button-color);
            background: var(--tg-theme-secondary-bg-color);
            box-shadow: 0 0 0 3px rgba(82, 136, 193, 0.1);
        }
        
        input[type="text"]::placeholder {
            color: var(--tg-theme-hint-color);
        }
        
        .cover-section {
            text-align: center;
        }
        
        .cover-preview {
            width: 200px;
            height: 200px;
            object-fit: cover;
            border-radius: 12px;
            margin: 0 auto 16px;
            background: var(--tg-theme-bg-color);
            border: 2px solid rgba(255,255,255,0.1);
            display: block;
        }
        
        .cover-btn {
            background: transparent;
            color: var(--tg-theme-link-color);
            padding: 10px 20px;
            border: 2px solid var(--tg-theme-link-color);
            border-radius: 8px;
            cursor: pointer;
            font-size: 14px;
            font-weight: 500;
            transition: all 0.2s ease;
        }
        
        .cover-btn:hover {
            background: var(--tg-theme-link-color);
            color: var(--tg-theme-bg-color);
        }
        
        .save-btn {
            width: 100%;
            background: var(--tg-theme-button-color);
            color: var(--tg-theme-button-text-color);
            padding: 16px;
            border: none;
            border-radius: 8px;
            font-size: 16px;
            font-weight: 600;
            cursor: pointer;
            margin-top: 24px;
            transition: all 0.2s ease;
            box-shadow: 0 2px 8px rgba(82, 136, 193, 0.3);
        }
        
        .save-btn:hover {
            background: #4a7bb8;
            transform: translateY(-1px);
            box-shadow: 0 4px 12px rgba(82, 136, 193, 0.4);
        }
        
        .save-btn:active {
            transform: translateY(0);
        }
        
        .save-btn:disabled {
            background: var(--tg-theme-hint-color);
            cursor: not-allowed;
            transform: none;
            box-shadow: none;
        }
        
        .loader {
            display: none;
            border: 3px solid rgba(255,255,255,0.1);
            border-top: 3px solid var(--tg-theme-button-color);
            border-radius: 50%;
            width: 24px;
            height: 24px;
            animation: spin 1s linear infinite;
            margin: 20px auto;
        }
        
        @keyframes spin {
            0% { transform: rotate(0deg); }
            100% { transform: rotate(360deg); }
        }
        
        .skeleton {
            background: linear-gradient(90deg, var(--tg-theme-bg-color) 25%, var(--tg-theme-secondary-bg-color) 50%, var(--tg-theme-bg-color) 75%);
            background-size: 200% 100%;
            border-radius: 8px;
            height: 48px;
            margin-bottom: 20px;
            animation: skeleton-loading 1.5s infinite;
        }
        
        @keyframes skeleton-loading {
            0% { background-position: 200% 0; }
            100% { background-position: -200% 0; }
        }
        
        .progress {
            height: 4px;
            background: var(--tg-theme-bg-color);
            border-radius: 2px;
            margin: 16px 0;
            display: none;
            overflow: hidden;
        }
        
        .progress-bar {
            height: 100%;
            background: linear-gradient(90deg, var(--tg-theme-button-color), var(--tg-theme-link-color));
            width: 0%;
            transition: width 0.3s ease;
            border-radius: 2px;
        }
        
        .status {
            text-align: center;
            font-size: 14px;
            color: var(--tg-theme-hint-color);
            margin-top: 12px;
            display: none;
        }
        
        .status.success {
            color: #4caf50;
        }
        
        .status.error {
            color: var(--tg-theme-destructive-text-color);
        }
        
        .hidden { 
            display: none !important; 
        }
        
        .back-btn {
            position: absolute;
            left: 20px;
            top: 50%;
            transform: translateY(-50%);
            background: none;
            border: none;
            color: var(--tg-theme-text-color);
            font-size: 18px;
            cursor: pointer;
            padding: 8px;
            border-radius: 50%;
            transition: background 0.2s ease;
        }
        
        .back-btn:hover {
            background: rgba(255,255,255,0.1);
        }
        
        .file-info {
            background: var(--tg-theme-bg-color);
            border-radius: 8px;
            padding: 12px 16px;
            margin-bottom: 20px;
            border: 1px solid rgba(255,255,255,0.1);
        }
        
        .file-name {
            font-size: 14px;
            color: var(--tg-theme-text-color);
            font-weight: 500;
            margin-bottom: 4px;
        }
        
        .file-size {
            font-size: 12px;
            color: var(--tg-theme-hint-color);
        }
        
        .history-section {
            margin-bottom: 24px;
        }
        
        .history-title {
            font-size: 16px;
            font-weight: 600;
            color: var(--tg-theme-text-color);
            margin-bottom: 12px;
            padding: 0 4px;
        }
        
        .file-list {
            display: flex;
            flex-direction: column;
            gap: 8px;
        }
        
        .file-item {
            background: var(--tg-theme-secondary-bg-color);
            border-radius: 12px;
            padding: 12px 16px;
            border: 1px solid rgba(255,255,255,0.1);
            display: flex;
            align-items: center;
            justify-content: space-between;
            transition: all 0.2s ease;
            cursor: pointer;
        }
        
        .file-item:hover {
            background: var(--tg-theme-bg-color);
            transform: translateY(-1px);
            box-shadow: 0 4px 12px rgba(0,0,0,0.15);
        }
        
        .file-info-left {
            display: flex;
            align-items: center;
            flex: 1;
            min-width: 0;
        }
        
        .file-icon {
            width: 40px;
            height: 40px;
            background: var(--tg-theme-button-color);
            border-radius: 8px;
            display: flex;
            align-items: center;
            justify-content: center;
            margin-right: 12px;
            font-size: 18px;
            color: white;
            flex-shrink: 0;
        }
        
        .file-details {
            flex: 1;
            min-width: 0;
        }
        
        .file-item-name {
            font-size: 14px;
            font-weight: 500;
            color: var(--tg-theme-text-color);
            margin-bottom: 2px;
            white-space: nowrap;
            overflow: hidden;
            text-overflow: ellipsis;
        }
        
        .file-item-meta {
            font-size: 12px;
            color: var(--tg-theme-hint-color);
            display: flex;
            align-items: center;
            justify-content: center;
            gap: 8px;
            text-align: center;
            font-weight: 500;
        }
        
        .file-item-meta span {
            display: inline-block;
            text-align: center;
        }
        
        .file-actions {
            display: flex;
            align-items: center;
            gap: 8px;
        }
        
        .file-action-btn {
            width: 32px;
            height: 32px;
            border: none;
            border-radius: 6px;
            background: transparent;
            color: var(--tg-theme-hint-color);
            cursor: pointer;
            display: flex;
            align-items: center;
            justify-content: center;
            transition: all 0.2s ease;
            font-size: 16px;
        }
        
        .file-action-btn:hover {
            background: rgba(255,255,255,0.1);
            color: var(--tg-theme-text-color);
        }
        
        .file-action-btn.delete:hover {
            background: var(--tg-theme-destructive-text-color);
            color: white;
        }
        
        .empty-history {
            text-align: center;
            padding: 40px 20px;
            color: var(--tg-theme-hint-color);
        }
        
        .empty-history-icon {
            font-size: 48px;
            margin-bottom: 16px;
            opacity: 0.5;
        }
        
        .empty-history-text {
            font-size: 14px;
            margin-bottom: 8px;
        }
        
        .empty-history-subtext {
            font-size: 12px;
            opacity: 0.7;
        }
        
        .history-skeleton {
            display: flex;
            flex-direction: column;
            gap: 8px;
        }
        
        .history-skeleton-item {
            background: var(--tg-theme-secondary-bg-color);
            border-radius: 12px;
            padding: 12px 16px;
            display: flex;
            align-items: center;
            gap: 12px;
            animation: skeleton-loading 1.5s infinite;
        }
        
        .history-skeleton-icon {
            width: 40px;
            height: 40px;
            background: var(--tg-theme-bg-color);
            border-radius: 8px;
        }
        
        .history-skeleton-text {
            flex: 1;
        }
        
        .history-skeleton-line {
            height: 14px;
            background: var(--tg-theme-bg-color);
            border-radius: 4px;
            margin-bottom: 6px;
        }
        
        .history-skeleton-line.short {
            width: 60%;
        }
        
        .track-title {
            font-size: 14px;
            font-weight: 500;
            color: var(--tg-theme-text-color);
            margin-bottom: 2px;
            white-space: nowrap;
            overflow: hidden;
            text-overflow: ellipsis;
        }
        
        .track-artist {
            font-size: 12px;
            color: var(--tg-theme-hint-color);
            white-space: nowrap;
            overflow: hidden;
            text-overflow: ellipsis;
        }
        
        /* Mini Player Styles */
        .mini-player {
            position: fixed;
            bottom: 0;
            left: 0;
            right: 0;
            background: var(--tg-theme-secondary-bg-color);
            border-top: 1px solid rgba(255,255,255,0.1);
            padding: 12px 16px;
            display: none;
            z-index: 1000;
            backdrop-filter: blur(10px);
        }
        
        .mini-player.active {
            display: block;
        }
        
        .player-content {
            display: flex;
            align-items: center;
            gap: 12px;
        }
        
        .player-cover {
            width: 40px;
            height: 40px;
            border-radius: 8px;
            object-fit: cover;
            background: var(--tg-theme-bg-color);
            border: 1px solid rgba(255,255,255,0.1);
        }
        
        .player-info {
            flex: 1;
            min-width: 0;
        }
        
        .player-title {
            font-size: 14px;
            font-weight: 500;
            color: var(--tg-theme-text-color);
            margin-bottom: 2px;
            white-space: nowrap;
            overflow: hidden;
            text-overflow: ellipsis;
        }
        
        .player-artist {
            font-size: 12px;
            color: var(--tg-theme-hint-color);
            white-space: nowrap;
            overflow: hidden;
            text-overflow: ellipsis;
        }
        
        .player-controls {
            display: flex;
            align-items: center;
            gap: 8px;
        }
        
        .player-btn {
            width: 36px;
            height: 36px;
            border: none;
            border-radius: 50%;
            background: var(--tg-theme-button-color);
            color: white;
            cursor: pointer;
            display: flex;
            align-items: center;
            justify-content: center;
            font-size: 16px;
            font-weight: bold;
            line-height: 1;
            transition: all 0.2s ease;
            text-align: center;
            padding: 0;
            margin: 0;
        }
        
        .player-btn:hover {
            background: #4a7bb8;
            transform: scale(1.05);
        }
        
        .player-btn:active {
            transform: scale(0.95);
        }
        
        .player-btn.play {
            background: var(--tg-theme-button-color);
        }
        
        .player-btn.pause {
            background: var(--tg-theme-hint-color);
        }
        
        .player-btn.close {
            background: transparent;
            color: var(--tg-theme-hint-color);
            font-size: 18px;
            font-weight: bold;
            line-height: 1;
            text-align: center;
        }
        
        .player-btn.close:hover {
            background: rgba(255,255,255,0.1);
            color: var(--tg-theme-text-color);
        }
        
        /* Специальные стили для центрирования символов */
        .player-btn.play::before,
        .player-btn.pause::before {
            content: '';
            display: inline-block;
            width: 0;
            height: 0;
        }
        
        .player-btn.play {
            font-family: Arial, sans-serif;
            font-size: 14px;
            letter-spacing: -1px;
            transform: translateX(1px);
        }
        
        .player-btn.pause {
            font-family: Arial, sans-serif;
            font-size: 14px;
            letter-spacing: -1px;
            transform: translateX(0px);
        }
        
        .player-btn.close {
            font-family: Arial, sans-serif;
            font-size: 16px;
            letter-spacing: -1px;
            transform: translateX(0px);
        }
        
        .player-progress {
            position: absolute;
            bottom: 0;
            left: 0;
            right: 0;
            height: 4px;
            background: rgba(255,255,255,0.1);
            cursor: pointer;
        }
        
        .player-progress-bar {
            height: 100%;
            background: var(--tg-theme-button-color);
            width: 0%;
            transition: width 0.1s ease;
            position: relative;
        }
        
        .player-progress-bar::after {
            content: '';
            position: absolute;
            right: -6px;
            top: 50%;
            transform: translateY(-50%);
            width: 12px;
            height: 12px;
            background: var(--tg-theme-button-color);
            border-radius: 50%;
            opacity: 0;
            transition: opacity 0.2s ease;
        }
        
        .player-progress:hover .player-progress-bar::after {
            opacity: 1;
        }
        
        .file-item.playable {
            cursor: pointer;
        }
        
        .file-item.playable:hover {
            background: var(--tg-theme-bg-color);
            transform: translateY(-1px);
            box-shadow: 0 4px 12px rgba(0,0,0,0.15);
        }
        
        @media (max-width: 480px) {
            .content {
                padding: 16px;
            }
            
            .upload-card, .form-card {
                padding: 20px 16px;
            }
            
            .cover-preview {
                width: 150px;
                height: 150px;
            }
            
            .file-item {
                padding: 10px 12px;
            }
            
            .file-icon {
                width: 36px;
                height: 36px;
                margin-right: 10px;
            }
        }
    </style>
    <script src="https://telegram.org/js/telegram-web-app.js"></script>
</head>
<body>
    <div class="app-container">
        <div class="header">
            <button class="back-btn hidden" id="back-btn">◀</button>
            <h1 id="header-title">♪ MP3 Tag Editor</h1>
        </div>
        <div id="global-error" class="status error hidden" style="margin:12px; text-align:center;"></div>
        
        <div class="content">
            <div class="upload-section" id="upload-section">
                <div class="history-section" id="history-section">
                    <div class="history-title">Recent Files</div>
                    <div class="file-list" id="file-list">
                        <div class="history-skeleton" id="history-skeleton">
                            <div class="history-skeleton-item">
                                <div class="history-skeleton-icon"></div>
                                <div class="history-skeleton-text">
                                    <div class="history-skeleton-line"></div>
                                    <div class="history-skeleton-line short"></div>
                                </div>
                            </div>
                            <div class="history-skeleton-item">
                                <div class="history-skeleton-icon"></div>
                                <div class="history-skeleton-text">
                                    <div class="history-skeleton-line"></div>
                                    <div class="history-skeleton-line short"></div>
                                </div>
                            </div>
                        </div>
                        <div class="empty-history hidden" id="empty-history">
                            <div class="empty-history-icon">📁</div>
                            <div class="empty-history-text">📭 No files yet</div>
                            <div class="empty-history-subtext">Upload your first MP3 file to get started</div>
                        </div>
                    </div>
                </div>
                
                <div class="upload-card">
                    <div class="upload-icon">♪</div>
                    <div class="upload-text">Upload MP3 File</div>
                    <div class="upload-subtext">Choose an MP3 file to edit its metadata</div>
                    <label for="file-upload" class="upload-btn">📁 Choose File</label>
            <input id="file-upload" type="file" accept=".mp3">
                    <div class="progress" id="upload-progress">
                        <div class="progress-bar" id="upload-bar"></div>
                    </div>
            <div class="loader" id="upload-loader"></div>
            <div class="status" id="upload-status"></div>
        </div>
            </div>
            
            <div class="editor-section" id="editor-section">
                <div class="file-info" id="file-info">
                    <div class="file-name" id="file-name"></div>
                    <div class="file-size" id="file-size"></div>
                </div>
                
                <form id="editor-form" class="form-card">
            <div class="field">
                        <label for="filename">Filename</label>
                <div class="skeleton hidden" id="filename-skeleton"></div>
                        <div style="display: flex; align-items: center; gap: 5px;">
                            <input type="text" id="filename-display" name="filename-display" placeholder="📁 Enter filename" style="flex: 1;">
                            <span style="color: #666; font-weight: bold; font-size: 14px;">.mp3</span>
                        </div>
            </div>
            <div class="field">
                        <label for="title">Title</label>
                <div class="skeleton hidden" id="title-skeleton"></div>
                        <input type="text" id="title" name="title" placeholder="🎵 Enter song title">
            </div>
            <div class="field">
                        <label for="artist">Artist</label>
                <div class="skeleton hidden" id="artist-skeleton"></div>
                        <input type="text" id="artist" name="artist" placeholder="👤 Enter artist name">
            </div>
            <div class="field">
                        <label for="album">Album</label>
                <div class="skeleton hidden" id="album-skeleton"></div>
                        <input type="text" id="album" name="album" placeholder="💿 Enter album name">
            </div>
            <div class="field">
                        <label for="year">Year</label>
                <div class="skeleton hidden" id="year-skeleton"></div>
                        <input type="text" id="year" name="year" placeholder="📅 Enter release year">
            </div>
            <div class="field">
                        <label for="genre">Genre</label>
                <div class="skeleton hidden" id="genre-skeleton"></div>
                        <input type="text" id="genre" name="genre" placeholder="🎭 Enter genre">
            </div>
                    <div class="field cover-section">
                        <label>Cover Art</label>
                        <img id="cover-preview" class="cover-preview hidden" src="" alt="Cover Preview">
                <label for="cover-upload" class="cover-btn">Change Cover</label>
                <input id="cover-upload" type="file" accept="image/*" name="cover">
            </div>
            <input type="hidden" id="filename" name="filename">
            <button type="submit" class="save-btn">💾 Save & Download</button>
                    <div class="progress" id="save-progress">
                        <div class="progress-bar" id="save-bar"></div>
                    </div>
            <div class="loader" id="save-loader"></div>
            <div class="status" id="save-status"></div>
        </form>
            </div>
        </div>
        
        <!-- Mini Player -->
        <div class="mini-player" id="mini-player">
            <div class="player-content">
                <img id="player-cover" class="player-cover" src="" alt="Cover">
                <div class="player-info">
                    <div class="player-title" id="player-title">Track Title</div>
                    <div class="player-artist" id="player-artist">Artist Name</div>
                </div>
                <div class="player-controls">
                    <button class="player-btn play" id="play-btn" onclick="togglePlay()">▶</button>
                    <button class="player-btn close" id="close-btn" onclick="closePlayer()">×</button>
                </div>
            </div>
            <div class="player-progress">
                <div class="player-progress-bar" id="progress-bar"></div>
            </div>
        </div>
    </div>
    <script>
        const urlParams = new URLSearchParams(window.location.search);
        let userId = null;
        let isTelegramWebApp = false;
        
        // Helper function to get cookie
        function getCookie(name) {
            const value = `; ${document.cookie}`;
            const parts = value.split(`; ${name}=`);
            if (parts.length === 2) return parts.pop().split(';').shift();
            return null;
        }
        
        // Helper function to set cookie
        function setCookie(name, value, days = 365) {
            const expires = new Date();
            expires.setTime(expires.getTime() + (days * 24 * 60 * 60 * 1000));
            document.cookie = `${name}=${value};expires=${expires.toUTCString()};path=/;SameSite=Lax`;
        }
        
        // Try to get userId from Telegram
        try {
            const tg = window.Telegram && window.Telegram.WebApp;
            if (tg && tg.initDataUnsafe && tg.initDataUnsafe.user && tg.initDataUnsafe.user.id) {
                userId = tg.initDataUnsafe.user.id;
                isTelegramWebApp = true;
            }
        } catch (e) {}
        
        // Try to get userId from URL parameter
        if (!userId) {
            userId = urlParams.get('userid');
        }
        
        // Try to get userId from cookie
        if (!userId) {
            userId = getCookie('user_id');
        }
        
        // If still no userId, get/create one from server
        if (!userId) {
            // Get user ID from server (will create cookie)
            fetch(`${window.location.pathname.startsWith('/mp3') ? '/mp3' : ''}/api/get-user-id`)
                .then(response => response.json())
                .then(data => {
                    if (data.user_id) {
                        userId = data.user_id;
                        setCookie('user_id', userId);
                        // Now load file history
                        loadFileHistory();
                    } else {
                        console.error('Failed to get user ID:', data.error);
                        const banner = document.getElementById('global-error');
                        if (banner) { 
                            banner.textContent = 'Failed to initialize user session'; 
                            banner.classList.remove('hidden'); 
                        }
                        historySkeleton.style.display = 'none';
                    }
                })
                .catch(error => {
                    console.error('Error getting user ID:', error);
                    const banner = document.getElementById('global-error');
                    if (banner) { 
                        banner.textContent = 'Failed to initialize user session'; 
                        banner.classList.remove('hidden'); 
                    }
                    historySkeleton.style.display = 'none';
                });
        } else {
            // Save userId to cookie if not from Telegram
            if (!isTelegramWebApp) {
                setCookie('user_id', userId);
            }
        }
        
        const apiBaseUrl = window.location.pathname.startsWith('/mp3') ? '/mp3' : '';
        
        console.log('Current hostname:', window.location.hostname);
        console.log('Current URL:', window.location.href);
        console.log('API base URL:', apiBaseUrl);
        console.log('User ID:', userId);
        
        // DOM elements
        const uploadInput = document.getElementById('file-upload');
        const uploadProgress = document.getElementById('upload-progress');
        const uploadBar = document.getElementById('upload-bar');
        const uploadLoader = document.getElementById('upload-loader');
        const uploadStatus = document.getElementById('upload-status');
        const editorSection = document.getElementById('editor-section');
        const uploadSection = document.getElementById('upload-section');
        const form = document.getElementById('editor-form');
        const coverInput = document.getElementById('cover-upload');
        const coverPreview = document.getElementById('cover-preview');
        const saveProgress = document.getElementById('save-progress');
        const saveBar = document.getElementById('save-bar');
        const saveLoader = document.getElementById('save-loader');
        const saveStatus = document.getElementById('save-status');
        const backBtn = document.getElementById('back-btn');
        const headerTitle = document.getElementById('header-title');
        const fileInfo = document.getElementById('file-info');
        const fileName = document.getElementById('file-name');
        const fileSize = document.getElementById('file-size');
        const saveBtn = document.querySelector('.save-btn');
        const fileList = document.getElementById('file-list');
        const emptyHistory = document.getElementById('empty-history');
        const historySkeleton = document.getElementById('history-skeleton');
        
        // Global variables
        let fileHistory = [];
        const DEFAULT_COVER = 'data:image/svg+xml;utf8,%3Csvg xmlns%3D"http%3A//www.w3.org/2000/svg" width%3D"40" height%3D"40" viewBox%3D"0 0 40 40"%3E%3Crect rx%3D"8" ry%3D"8" width%3D"40" height%3D"40" fill%3D"%235288c1"/%3E%3Ctext x%3D"50%25" y%3D"50%25" dominant-baseline%3D"middle" text-anchor%3D"middle" font-size%3D"18" fill%3D"white"%3E%E2%99%AA%3C/text%3E%3C/svg%3E';
        
        // Mini Player elements
        const miniPlayer = document.getElementById('mini-player');
        const playerCover = document.getElementById('player-cover');
        const playerTitle = document.getElementById('player-title');
        const playerArtist = document.getElementById('player-artist');
        const playBtn = document.getElementById('play-btn');
        const progressBar = document.getElementById('progress-bar');
        
        // Audio player
        let currentAudio = null;
        let isPlaying = false;
        let isSeeking = false;
        
        const skeletons = ['filename', 'title', 'artist', 'album', 'year', 'genre'].map(id => document.getElementById(`${id}-skeleton`));

        // Initialize app - only if userId is already available
        if (userId) {
            loadFileHistory();
        }

        // Load file history
        function loadFileHistory() {
            if (!userId) {
                console.error('Cannot load file history: userId is not set');
                historySkeleton.style.display = 'none';
                return;
            }
            
            // Show skeleton while loading
            historySkeleton.style.display = 'block';
            emptyHistory.classList.add('hidden');
            
            fetch(`${apiBaseUrl}/api/files?userid=${userId}`)
                .then(response => {
                    console.log('Response status:', response.status);
                    console.log('Response headers:', response.headers);
                    console.log('Content-Type:', response.headers.get('content-type'));
                    
                    if (!response.ok) {
                        throw new Error(`HTTP error! status: ${response.status}`);
                    }
                    
                    const contentType = response.headers.get('content-type');
                if (!contentType || !contentType.includes('application/json')) {
                        return response.text().then(text => {
                            console.error('Expected JSON but got:', text.substring(0, 200));
                            const banner = document.getElementById('global-error');
                            if (banner) { banner.textContent = 'Server returned unexpected content while loading files'; banner.classList.remove('hidden'); }
                            throw new Error('Server returned HTML instead of JSON');
                        });
                    }
                    
                    return response.json();
                })
                .then(data => {
                    console.log('File history data received:', data);
                    historySkeleton.style.display = 'none';
                    if (data.files && data.files.length > 0) {
                        fileHistory = data.files; // Store in global variable
                        renderFileHistory(data.files);
                        emptyHistory.classList.add('hidden');
                    } else {
                        fileHistory = []; // Clear global variable
                        emptyHistory.classList.remove('hidden');
                    }
                })
                .catch(error => {
                    console.error('Error loading file history:', error);
                    historySkeleton.style.display = 'none';
                    emptyHistory.classList.remove('hidden');
                    const banner = document.getElementById('global-error');
                    if (banner) { banner.textContent = `Files load error: ${error}`; banner.classList.remove('hidden'); }
                });
        }

        // Render file history
        function renderFileHistory(files) {
            fileList.innerHTML = '';
            files.forEach(file => {
                const fileItem = createFileItem(file);
                fileList.appendChild(fileItem);
            });
        }

        // Create file item element
        function createFileItem(file) {
            const fileItem = document.createElement('div');
            fileItem.className = 'file-item playable';
            fileItem.onclick = () => playFile(file);
            
            const coverHtml = file.cover ? 
                `<img src="data:image/jpeg;base64,${file.cover}" class="file-icon" style="object-fit: cover; border-radius: 8px;">` :
                `<div class="file-icon">♪</div>`;
            
            // Get track info
            const trackInfo = file.track_info || {};
            const title = trackInfo.title || '';
            const artist = trackInfo.artist || '';
            
            // Create display text
            let displayText = file.filename;
            if (title && artist) {
                displayText = `${artist} - ${title}`;
            } else if (title) {
                displayText = title;
            } else if (artist) {
                displayText = artist;
            }
            
            fileItem.innerHTML = `
                <div class="file-info-left">
                    ${coverHtml}
                    <div class="file-details">
                        <div class="track-title">${displayText}</div>
                        <div class="track-artist">${file.filename}</div>
                        <div class="file-item-meta">
                            <span>${formatFileSize(file.size)}</span>
                            <span>•</span>
                            <span>${formatDate(file.upload_time)}</span>
                        </div>
                    </div>
                </div>
                <div class="file-actions">
                    <button class="file-action-btn" onclick="event.stopPropagation(); editFile('${file.filename}')" title="Edit">
                        ✎
                    </button>
                    <button class="file-action-btn delete" onclick="event.stopPropagation(); deleteFile('${file.filename}')" title="Delete">
                        🗑️
                    </button>
                </div>
            `;
            return fileItem;
        }

        // Format date
        function formatDate(timestamp) {
            const date = new Date(timestamp);
            const now = new Date();
            const diff = now - date;
            
            if (diff < 60000) return 'Just now';
            if (diff < 3600000) return `${Math.floor(diff / 60000)}m ago`;
            if (diff < 86400000) return `${Math.floor(diff / 3600000)}h ago`;
            return date.toLocaleDateString('en-US', { 
                month: 'short', 
                day: 'numeric',
                year: date.getFullYear() !== now.getFullYear() ? 'numeric' : undefined
            });
        }

        // Edit file
        function editFile(filename) {
            if (!userId) {
                console.error('Cannot edit file: userId is not set');
                showStatus(uploadStatus, 'User session not initialized', 'error');
                return;
            }
            
            // Clear previous state: cover preview, cover input, and save status
            coverPreview.src = '';
            coverPreview.classList.add('hidden');
            coverInput.value = ''; // Reset file input
            hideStatus(saveStatus); // Clear save status message
            
            // Check if file exists in history
            const fileFromHistory = fileHistory.find(f => f.filename === filename);
            if (!fileFromHistory) {
                console.error('File not found in history:', filename);
                showStatus(uploadStatus, 'File not found in history', 'error');
                return;
            }
            
            // Load the file directly for editing (no need to save/update first)
            fetch(`${apiBaseUrl}/api/load-file?userid=${userId}&filename=${encodeURIComponent(filename)}`)
            .then(response => {
                console.log('Load file response status:', response.status);
                console.log('Load file content-type:', response.headers.get('content-type'));
                
                if (!response.ok) {
                    throw new Error(`HTTP error! status: ${response.status}`);
                }
                
                const contentType = response.headers.get('content-type');
                if (!contentType || !contentType.includes('application/json')) {
                    return response.text().then(text => {
                        console.error('Expected JSON but got:', text.substring(0, 200));
                        throw new Error('Server returned HTML instead of JSON');
                    });
                }
                
                return response.json();
            })
            .then(data => {
                if (data.error) {
                    showStatus(uploadStatus, data.error, 'error');
                    const banner = document.getElementById('global-error');
                    if (banner) { banner.textContent = `Load file error: ${data.error}`; banner.classList.remove('hidden'); }
                    return;
                }
                
                // Populate form fields
                document.getElementById('filename').value = data.filename;
                // Remove .mp3 extension for display (it's shown separately)
                const filenameWithoutExt = data.filename.replace(/\.mp3$/i, '');
                document.getElementById('filename-display').value = filenameWithoutExt;
                document.getElementById('title').value = data.title || '';
                document.getElementById('artist').value = data.artist || '';
                document.getElementById('album').value = data.album || '';
                document.getElementById('year').value = data.year || '';
                document.getElementById('genre').value = data.genre || '';
                
                // Update file info display
                const fileNameElement = document.getElementById('file-name');
                const fileSizeElement = document.getElementById('file-size');
                
                if (fileNameElement) {
                    fileNameElement.textContent = data.filename || 'Unknown file';
                }
                
                if (fileSizeElement) {
                    // Try to get file size from the file object in history
                    const fileFromHistory = fileHistory.find(f => f.filename === filename);
                    if (fileFromHistory && fileFromHistory.size) {
                        const sizeInMB = (fileFromHistory.size / (1024 * 1024)).toFixed(2);
                        fileSizeElement.textContent = `${sizeInMB} MB`;
                    } else {
                        fileSizeElement.textContent = 'Unknown size';
                    }
                }
                
                // Handle cover image
                if (data.cover) {
                    coverPreview.src = data.cover;
                    coverPreview.classList.remove('hidden');
                } else {
                    coverPreview.classList.add('hidden');
                }
                
                showEditor();
            })
            .catch(error => {
                console.error('Error loading file:', error);
                showStatus(uploadStatus, 'Error loading file', 'error');
                const banner = document.getElementById('global-error');
                if (banner) { banner.textContent = `Error loading file: ${error}`; banner.classList.remove('hidden'); }
            });
        }

        // Delete file
        function deleteFile(filename) {
            if (!userId) {
                console.error('Cannot delete file: userId is not set');
                showStatus(uploadStatus, 'User session not initialized', 'error');
                return;
            }
            
            if (confirm(`Are you sure you want to delete "${filename}"?`)) {
                fetch(`${apiBaseUrl}/api/delete-file?userid=${userId}&filename=${encodeURIComponent(filename)}`, {
                    method: 'DELETE'
                })
                .then(response => response.json())
                .then(data => {
                    if (data.success) {
                        // Remove from local history immediately
                        fileHistory = fileHistory.filter(f => f.filename !== filename);
                        renderFileHistory(fileHistory);
                        
                        // Show empty state if no files left
                        if (fileHistory.length === 0) {
                            emptyHistory.classList.remove('hidden');
                        }
                        
                        showStatus(uploadStatus, 'File deleted successfully', 'success');
                    } else {
                        showStatus(uploadStatus, data.error || 'Error deleting file', 'error');
                    }
                })
                .catch(error => {
                    console.error('Error deleting file:', error);
                    showStatus(uploadStatus, 'Error deleting file', 'error');
                    const banner = document.getElementById('global-error');
                    if (banner) { banner.textContent = `Error deleting file: ${error}`; banner.classList.remove('hidden'); }
                });
            }
        }

        // Format file size
        function formatFileSize(bytes) {
            if (bytes === 0) return '0 Bytes';
            const k = 1024;
            const sizes = ['Bytes', 'KB', 'MB', 'GB'];
            const i = Math.floor(Math.log(bytes) / Math.log(k));
            return parseFloat((bytes / Math.pow(k, i)).toFixed(2)) + ' ' + sizes[i];
        }

        // Show status message
        function showStatus(element, message, type = '') {
            element.textContent = message;
            element.className = `status ${type}`;
            element.style.display = 'block';
        }

        // Hide status message
        function hideStatus(element) {
            element.style.display = 'none';
            element.className = 'status';
        }

        // Switch to editor view
        function showEditor() {
            uploadSection.style.display = 'none';
            editorSection.style.display = 'block';
            backBtn.classList.remove('hidden');
            headerTitle.textContent = 'Edit MP3 Tags';
        }

        // Switch to upload view
        function showUpload() {
            editorSection.style.display = 'none';
            uploadSection.style.display = 'block';
            backBtn.classList.add('hidden');
            headerTitle.textContent = 'MP3 Tag Editor';
        }

        // Back button handler
        backBtn.addEventListener('click', () => {
            showUpload();
        });

        // File upload handler
        uploadInput.addEventListener('change', () => {
            const file = uploadInput.files[0];
            if (file) {
                if (!userId) {
                    console.error('Cannot upload file: userId is not set');
                    showStatus(uploadStatus, 'User session not initialized. Please refresh the page.', 'error');
                    uploadInput.value = ''; // Clear file input
                    return;
                }
                
                // Clear previous state: cover preview, cover input, and save status
                coverPreview.src = '';
                coverPreview.classList.add('hidden');
                coverInput.value = ''; // Reset file input
                hideStatus(saveStatus); // Clear save status message
                
                // Show file info
                fileName.textContent = file.name;
                fileSize.textContent = formatFileSize(file.size);
                fileInfo.style.display = 'block';
                
                // Show loading state
                uploadLoader.style.display = 'block';
                uploadProgress.style.display = 'block';
                showStatus(uploadStatus, 'Uploading...');
                
                // Show skeletons
                skeletons.forEach(sk => sk.classList.remove('hidden'));
                ['filename', 'title', 'artist', 'album', 'year', 'genre'].forEach(id => {
                    document.getElementById(id).style.display = 'none';
                });

                const formData = new FormData();
                formData.append('file', file);
                formData.append('userid', userId);

                const xhr = new XMLHttpRequest();
                xhr.open('POST', `${apiBaseUrl}/upload`, true);
                
                xhr.upload.onprogress = (e) => {
                    if (e.lengthComputable) {
                        const percent = (e.loaded / e.total) * 100;
                        uploadBar.style.width = percent + '%';
                        showStatus(uploadStatus, `Uploading: ${Math.round(percent)}%`);
                    }
                };
                
                xhr.onload = () => {
                    console.log('Upload response status:', xhr.status);
                    console.log('Upload response headers:', xhr.getAllResponseHeaders());
                    
                    if (xhr.status === 200) {
                        const contentType = xhr.getResponseHeader('content-type');
                        console.log('Upload content-type:', contentType);
                        
                        if (!contentType || !contentType.includes('application/json')) {
                            console.error('Expected JSON but got:', xhr.responseText.substring(0, 200));
                            showStatus(uploadStatus, 'Server returned HTML instead of JSON', 'error');
                            return;
                        }
                        
                        let data;
                        try {
                            data = JSON.parse(xhr.responseText);
                        } catch (parseError) {
                            console.error('JSON parse error:', parseError);
                            console.error('Response text:', xhr.responseText.substring(0, 200));
                            showStatus(uploadStatus, 'Failed to parse server response', 'error');
                            return;
                        }
                        
                        if (data.error) {
                            showStatus(uploadStatus, data.error, 'error');
                            return;
                        }
                        
                        // Populate form fields
                        document.getElementById('filename').value = data.filename;
                        // Remove .mp3 extension for display (it's shown separately)
                        const filenameWithoutExt = data.filename.replace(/\.mp3$/i, '');
                        document.getElementById('filename-display').value = filenameWithoutExt;
                        document.getElementById('title').value = data.title || '';
                        document.getElementById('artist').value = data.artist || '';
                        document.getElementById('album').value = data.album || '';
                        document.getElementById('year').value = data.year || '';
                        document.getElementById('genre').value = data.genre || '';
                        
                        // Handle cover image
                        if (data.cover) {
                            coverPreview.src = data.cover;
                            coverPreview.classList.remove('hidden');
                        } else {
                            coverPreview.classList.add('hidden');
                        }
                        
                        showEditor();
                        showStatus(uploadStatus, 'Upload complete!', 'success');
                        
                        // Reload file history
                        loadFileHistory();
                    } else if (xhr.status === 413) {
                        const banner = document.getElementById('global-error');
                        if (banner) { banner.textContent = 'Upload too large (413). Increase Nginx client_max_body_size for /mp3.'; banner.classList.remove('hidden'); }
                        showStatus(uploadStatus, 'Upload too large (413).', 'error');
                    } else {
                        const banner = document.getElementById('global-error');
                        if (banner) { banner.textContent = `Upload error ${xhr.status}: ${xhr.responseText || ''}`; banner.classList.remove('hidden'); }
                        showStatus(uploadStatus, `Error: ${xhr.status}`, 'error');
                    }
                    resetUploadProgress();
                };
                
                xhr.onerror = () => {
                    showStatus(uploadStatus, 'Upload failed', 'error');
                    resetUploadProgress();
                };
                
                xhr.send(formData);
            }
        });

        function resetUploadProgress() {
            uploadLoader.style.display = 'none';
            uploadProgress.style.display = 'none';
            uploadBar.style.width = '0%';
            hideStatus(uploadStatus);
            skeletons.forEach(sk => sk.classList.add('hidden'));
            ['filename', 'title', 'artist', 'album', 'year', 'genre'].forEach(id => {
                document.getElementById(id).style.display = 'block';
            });
        }

        // Cover image handler
        coverInput.addEventListener('change', () => {
            const file = coverInput.files[0];
            if (file) {
                const reader = new FileReader();
                reader.onload = e => {
                    coverPreview.src = e.target.result;
                    coverPreview.classList.remove('hidden');
                };
                reader.readAsDataURL(file);
            }
        });

        // Form submission handler
        form.addEventListener('submit', e => {
            e.preventDefault();
            
            // Disable save button and show loading
            saveBtn.disabled = true;
            if (!userId) {
                console.error('Cannot save file: userId is not set');
                showStatus(saveStatus, 'User session not initialized', 'error');
                return;
            }
            
            saveLoader.style.display = 'block';
            saveProgress.style.display = 'block';
            showStatus(saveStatus, 'Saving...');

            const formData = new FormData();
            const title = document.getElementById('title').value;
            const artist = document.getElementById('artist').value;
            const album = document.getElementById('album').value;
            const year = document.getElementById('year').value;
            const genre = document.getElementById('genre').value;
            const filenameDisplay = document.getElementById('filename-display').value;
            const oldFilename = document.getElementById('filename').value;
            // Remove .mp3 if user accidentally added it, then add it back
            let newFilename = filenameDisplay.trim().replace(/\.mp3$/i, '');
            if (newFilename) {
                newFilename += '.mp3';
            } else {
                newFilename = oldFilename; // Keep old filename if empty
            }
            
            console.log('Sending metadata:', { title, artist, album, year, genre, oldFilename, newFilename });
            
            formData.append('title', title);
            formData.append('artist', artist);
            formData.append('album', album);
            formData.append('year', year);
            formData.append('genre', genre);
            formData.append('filename', oldFilename);
            formData.append('new_filename', newFilename);
            formData.append('userid', userId);
            
            if (coverInput.files[0]) {
                formData.append('cover', coverInput.files[0]);
            }

            const xhr = new XMLHttpRequest();
            xhr.open('POST', `${apiBaseUrl}/save`, true);
            
            xhr.upload.onprogress = (e) => {
                if (e.lengthComputable) {
                    const percent = (e.loaded / e.total) * 100;
                    saveBar.style.width = percent + '%';
                    showStatus(saveStatus, `Saving: ${Math.round(percent)}%`);
                }
            };
            
            xhr.onload = () => {
                if (xhr.status === 200) {
                    if (isTelegramWebApp) {
                        // Send file to Telegram bot
                        // Use the new filename that was saved (from the form submission)
                        const filenameDisplay = document.getElementById('filename-display').value;
                        let savedFilename = filenameDisplay.trim().replace(/\.mp3$/i, '');
                        if (savedFilename) {
                            savedFilename += '.mp3';
                        } else {
                            savedFilename = document.getElementById('filename').value; // Fallback to old filename
                        }
                        
                        const formData = new FormData();
                        const blob = new Blob([xhr.response], { type: 'audio/mpeg' });
                        formData.append('file', blob, savedFilename);
                        formData.append('userid', userId);
                        formData.append('filename', savedFilename);
                        
                        fetch(`${apiBaseUrl}/api/send-to-telegram`, {
                            method: 'POST',
                            body: formData
                        })
                        .then(response => response.json())
                        .then(data => {
                            if (data.success) {
                                showStatus(saveStatus, 'Save complete! File sent to Telegram.', 'success');
                            } else {
                                showStatus(saveStatus, data.error || 'Failed to send to Telegram', 'error');
                                const banner = document.getElementById('global-error');
                                if (banner) { banner.textContent = `Telegram send error: ${data.error}`; banner.classList.remove('hidden'); }
                            }
                        })
                        .catch(error => {
                            showStatus(saveStatus, 'Failed to send to Telegram', 'error');
                            const banner = document.getElementById('global-error');
                            if (banner) { banner.textContent = `Telegram send error: ${error}`; banner.classList.remove('hidden'); }
                        });
                    } else {
                        // Download file in regular browser
                        const blob = xhr.response;
                        const url = window.URL.createObjectURL(blob);
                        const a = document.createElement('a');
                        a.style.display = 'none';
                        a.href = url;
                        a.download = document.getElementById('filename').value;
                        document.body.appendChild(a);
                        a.click();
                        window.URL.revokeObjectURL(url);
                        showStatus(saveStatus, 'Save complete! Downloading...', 'success');
                    }
                    
                    // Reload file history
                    loadFileHistory();
                } else {
                    try {
                        const err = JSON.parse(xhr.responseText);
                        showStatus(saveStatus, err.error || 'Save failed', 'error');
                        const banner = document.getElementById('global-error');
                        if (banner) { banner.textContent = `Save error ${xhr.status}: ${err.error || xhr.responseText}`; banner.classList.remove('hidden'); }
                    } catch {
                        showStatus(saveStatus, 'Save failed', 'error');
                        const banner = document.getElementById('global-error');
                        if (banner) { banner.textContent = `Save error ${xhr.status}`; banner.classList.remove('hidden'); }
                    }
                }
                resetSaveProgress();
            };
            
            xhr.onerror = () => {
                showStatus(saveStatus, 'Save failed', 'error');
                const banner = document.getElementById('global-error');
                if (banner) { banner.textContent = 'Save network error'; banner.classList.remove('hidden'); }
                resetSaveProgress();
            };
            
            xhr.responseType = 'blob';
            xhr.send(formData);
        });

        function resetSaveProgress() {
            saveLoader.style.display = 'none';
            saveProgress.style.display = 'none';
            saveBar.style.width = '0%';
            hideStatus(saveStatus);
            saveBtn.disabled = false;
        }

        // Mini Player Functions
        function playFile(file) {
            if (!userId) {
                console.error('Cannot play file: userId is not set');
                showStatus(uploadStatus, 'User session not initialized', 'error');
                return;
            }
            
            // Stop current audio if playing
            if (currentAudio) {
                currentAudio.pause();
                currentAudio = null;
            }
            
            // Create new audio element
            currentAudio = new Audio(`${apiBaseUrl}/api/play-file?userid=${userId}&filename=${encodeURIComponent(file.filename)}`);
            
            // Set player info
            const trackInfo = file.track_info || {};
            playerTitle.textContent = trackInfo.title || file.filename;
            playerArtist.textContent = trackInfo.artist || 'Unknown Artist';
            
            // Set cover
            if (file.cover) {
                playerCover.src = `data:image/jpeg;base64,${file.cover}`;
            } else {
                playerCover.src = DEFAULT_COVER;
            }
            
            // Show player
            miniPlayer.classList.add('active');
            
            // Reset button state
            playBtn.textContent = '⏳';
            playBtn.className = 'player-btn play';
            progressBar.style.width = '0%';
            
            // Set up audio events
            currentAudio.addEventListener('loadstart', () => {
                playBtn.textContent = '⏳';
                playBtn.className = 'player-btn play';
            });
            
            currentAudio.addEventListener('canplay', () => {
                if (!isSeeking) {
                    playBtn.textContent = '▶';
                    playBtn.className = 'player-btn play';
                }
            });
            
            currentAudio.addEventListener('play', () => {
                isPlaying = true;
                playBtn.textContent = '⏸';
                playBtn.className = 'player-btn pause';
            });
            
            currentAudio.addEventListener('pause', () => {
                isPlaying = false;
                playBtn.textContent = '▶';
                playBtn.className = 'player-btn play';
            });
            
            currentAudio.addEventListener('ended', () => {
                isPlaying = false;
                playBtn.textContent = '▶';
                playBtn.className = 'player-btn play';
                progressBar.style.width = '0%';
            });
            
            currentAudio.addEventListener('timeupdate', () => {
                if (currentAudio.duration) {
                    const progress = (currentAudio.currentTime / currentAudio.duration) * 100;
                    progressBar.style.width = progress + '%';
                }
            });
            
            // Add click handler for progress bar
            const progressContainer = document.querySelector('.player-progress');
            progressContainer.onclick = (e) => {
                if (currentAudio && currentAudio.duration) {
                    isSeeking = true;
                    const rect = progressContainer.getBoundingClientRect();
                    const clickX = e.clientX - rect.left;
                    const width = rect.width;
                    const percentage = clickX / width;
                    const newTime = percentage * currentAudio.duration;
                    currentAudio.currentTime = newTime;
                    // Reset seeking flag after a short delay
                    setTimeout(() => { isSeeking = false; }, 100);
                }
            };
            
            // Wait for audio to be ready before playing
            currentAudio.addEventListener('canplay', () => {
                if (!isSeeking) {
                    currentAudio.play().catch(e => {
                        console.error('Error playing audio:', e);
                        showStatus(uploadStatus, 'Error playing audio', 'error');
                    });
                }
            });
        }
        
        function togglePlay() {
            if (!currentAudio) return;
            
            if (isPlaying) {
                currentAudio.pause();
                // State will be updated by the pause event listener
            } else {
                currentAudio.play().catch(e => {
                    console.error('Error playing audio:', e);
                    // Reset button state on error
                    playBtn.textContent = '▶';
                    playBtn.className = 'player-btn play';
                });
                // State will be updated by the play event listener
            }
        }
        
        function closePlayer() {
            if (currentAudio) {
                currentAudio.pause();
                currentAudio = null;
            }
            miniPlayer.classList.remove('active');
            isPlaying = false;
            // Reset button state
            playBtn.textContent = '▶️';
            playBtn.className = 'player-btn play';
            progressBar.style.width = '0%';
        }
    </script>
</body>
</html>
'''

@app.route('/api/get-user-id')
def get_user_id():
    """Get or create a unique user ID from cookie"""
    try:
        # Check if user_id cookie exists
        user_id = request.cookies.get('user_id')
        
        if not user_id:
            # Generate new unique ID
            user_id = f"guest_{uuid.uuid4().hex[:16]}"
        
        # Ensure user exists in database
        ensure_user_exists(user_id)
        
        response = jsonify({'user_id': user_id})
        response.set_cookie('user_id', user_id, max_age=31536000, httponly=False, samesite='Lax')  # 1 year
        return response
    except Exception as e:
        logger.error(f"Error in get_user_id: {e}")
        logger.error(traceback.format_exc())
        return jsonify({'error': str(e)}), 500

@app.route('/')
def index():
    # Check if this is an API request by looking at the Accept header
    accept_header = request.headers.get('Accept', '')
    if 'application/json' in accept_header or request.path.startswith('/api/'):
        # This is likely an API request, redirect to files endpoint
        userid = request.args.get('userid')
        if userid:
            return get_user_files()
        else:
            return jsonify({'error': 'User ID is required. Add ?userid=YOUR_USER_ID to the URL'}), 400
    
    # Regular web request - return HTML
    response = make_response(render_template_string(HTML_TEMPLATE))
    response.headers['Access-Control-Allow-Origin'] = '*'
    response.headers['Cache-Control'] = 'no-cache, no-store, must-revalidate'
    
    # Set cookie if not exists
    user_id = request.cookies.get('user_id')
    if not user_id:
        user_id = f"guest_{uuid.uuid4().hex[:16]}"
        response.set_cookie('user_id', user_id, max_age=31536000, httponly=False, samesite='Lax')
        ensure_user_exists(user_id)
    
    return response

@app.route('/<path:path>', methods=['OPTIONS'])
def handle_options(path):
    """Handle OPTIONS requests for CORS"""
    response = make_response('', 200)
    response.headers['Access-Control-Allow-Origin'] = '*'
    response.headers['Access-Control-Allow-Methods'] = 'GET, POST, PUT, DELETE, OPTIONS'
    response.headers['Access-Control-Allow-Headers'] = 'Content-Type, Authorization, X-Requested-With'
    response.headers['Access-Control-Max-Age'] = '86400'
    return response

# Webhook route removed - using polling instead

@bot.message_handler(commands=['start'])
def on_start(message):
    try:
        kb = types.InlineKeyboardMarkup()
        web_btn = types.InlineKeyboardButton(text='🎵 Открыть MP3 Редактор', web_app=types.WebAppInfo(url=f"{SITE_BASE_URL.rstrip('/')}{BASE_PATH}?userid={message.from_user.id}"))
        kb.add(web_btn)
        
        welcome_text = """🎵 <b>MP3 Tag Editor</b>

<b>🇷🇺 Русский:</b>
Редактируйте метаданные ваших MP3 файлов прямо в Telegram! Загружайте треки, изменяйте названия, исполнителей, альбомы, добавляйте обложки и скачивайте готовые файлы.

<b>🇺🇸 English:</b>
Edit your MP3 file metadata directly in Telegram! Upload tracks, change titles, artists, albums, add cover art and download ready files.

<b>✨ Features / Возможности:</b>
• Upload MP3 files / Загрузка MP3 файлов
• Edit tags & metadata / Редактирование тегов
• Add cover art / Добавление обложек  
• Play tracks in app / Воспроизведение треков
• Download edited files / Скачивание файлов

<b>📤 Как загрузить файл:</b>
Просто отправьте MP3 файл боту, и он появится в веб-приложении!

Нажмите кнопку ниже, чтобы начать!"""
        
        bot.send_message(message.chat.id, welcome_text, reply_markup=kb, parse_mode='HTML')
    except telebot.apihelper.ApiTelegramException as e:
        logger.error(f"Telegram API error in on_start: {e}")
        try:
            bot.send_message(message.chat.id, "❌ Произошла ошибка. Попробуйте позже.")
        except:
            pass
    except Exception as e:
        logger.error(f"Error in on_start: {e}")
        logger.error(traceback.format_exc())
        try:
            bot.send_message(message.chat.id, "❌ Произошла ошибка. Попробуйте позже.")
        except:
            pass

@bot.message_handler(content_types=['document', 'audio'])
def handle_file_upload(message):
    try:
        if not message.from_user:
            logger.error("Message has no from_user")
            return
        
        user_id = message.from_user.id
        
        # Get file info and preserve original filename
        if message.document:
            file_info = bot.get_file(message.document.file_id)
            original_name = message.document.file_name
            file_type = message.document.mime_type
            
            # Use original filename, ensure it ends with .mp3
            if original_name:
                if original_name.lower().endswith('.mp3'):
                    filename = original_name
                else:
                    filename = original_name + '.mp3'
            else:
                filename = 'document.mp3'
        elif message.audio:
            file_info = bot.get_file(message.audio.file_id)
            original_name = getattr(message.audio, 'file_name', None) or getattr(message.audio, 'title', None)
            file_type = message.audio.mime_type
            
            # Use original filename if available, otherwise use title or default
            if original_name:
                if original_name.lower().endswith('.mp3'):
                    filename = original_name
                else:
                    filename = original_name + '.mp3'
            else:
                # Try to get title from audio metadata
                title = getattr(message.audio, 'title', None)
                if title:
                    filename = f"{title}.mp3"
                else:
                    filename = 'audio.mp3'
        else:
            bot.send_message(message.chat.id, "❌ Неподдерживаемый тип файла. Отправьте MP3 файл.")
            return
        
        # Sanitize filename (remove invalid characters)
        filename = re.sub(r'[<>:"/\\|?*]', '_', filename)
        
        # Check if it's an MP3 file
        if not (file_type == 'audio/mpeg' or filename.lower().endswith('.mp3')):
            bot.send_message(message.chat.id, "❌ Пожалуйста, отправьте MP3 файл.")
            return
        
        # Download file
        file_data = bot.download_file(file_info.file_path)
        
        # Save to user folder
        user_folder = get_user_folder(user_id)
        filepath = os.path.join(user_folder, filename)
        
        with open(filepath, 'wb') as f:
            f.write(file_data)
        
        # Extract metadata
        try:
            from mutagen.mp3 import MP3
            from mutagen.id3 import ID3
            from mutagen.easyid3 import EasyID3
            from PIL import Image
            import base64
            
            audio = MP3(filepath, ID3=ID3)
            tags = EasyID3(filepath)
            
            # Extract basic metadata
            title = tags.get('title', [''])[0] if tags.get('title') else ''
            artist = tags.get('artist', [''])[0] if tags.get('artist') else ''
            album = tags.get('album', [''])[0] if tags.get('album') else ''
            year = tags.get('date', [''])[0] if tags.get('date') else ''
            genre = tags.get('genre', [''])[0] if tags.get('genre') else ''
            
            # Extract cover art
            cover_data = None
            if audio.tags:
                for key in audio.tags.keys():
                    if key.startswith('APIC:'):
                        try:
                            cover = audio.tags[key].data
                            img = Image.open(BytesIO(cover))
                            if img.mode != 'RGB':
                                img = img.convert('RGB')
                            img.thumbnail((400, 400), Image.LANCZOS)
                            buffered = BytesIO()
                            img.save(buffered, format="JPEG", quality=95)
                            cover_data = base64.b64encode(buffered.getvalue()).decode('utf-8')
                            break
                        except Exception as e:
                            logger.warning(f"Error extracting cover: {e}")
                            continue
            
            # Add to database
            file_size = os.path.getsize(filepath)
            moscow_tz = pytz.timezone('Europe/Moscow')
            upload_time = datetime.now(moscow_tz).isoformat()
            track_info = {
                'title': title,
                'artist': artist,
                'album': album,
                'year': year,
                'genre': genre
            }
            
            add_user_file(user_id, filename, file_size, upload_time, cover_data, track_info)
            
            # Send confirmation with web app button
            kb = types.InlineKeyboardMarkup()
            web_btn = types.InlineKeyboardButton(text='🎵 Открыть для редактирования', web_app=types.WebAppInfo(url=f"{SITE_BASE_URL.rstrip('/')}{BASE_PATH}?userid={user_id}"))
            kb.add(web_btn)
            
            bot.send_message(
                message.chat.id, 
                f"✅ <b>Файл загружен и сохранен!</b>\n\n"
                f"📁 <b>Файл:</b> {filename}\n"
                f"🎵 <b>Название:</b> {title or 'Не указано'}\n"
                f"👤 <b>Исполнитель:</b> {artist or 'Не указан'}\n"
                f"💿 <b>Альбом:</b> {album or 'Не указан'}\n\n"
                f"Нажмите кнопку ниже, чтобы отредактировать метаданные!",
                reply_markup=kb,
                parse_mode='HTML'
            )
            
        except Exception as e:
            logger.error(f"Error processing uploaded file: {e}")
            logger.error(traceback.format_exc())
            try:
                bot.send_message(message.chat.id, f"❌ Ошибка при обработке файла: {str(e)}")
            except:
                pass
            
    except telebot.apihelper.ApiTelegramException as e:
        logger.error(f"Telegram API error in handle_file_upload: {e}")
        logger.error(traceback.format_exc())
        try:
            bot.send_message(message.chat.id, "❌ Ошибка при загрузке файла. Попробуйте позже.")
        except:
            pass
    except Exception as e:
        logger.error(f"Error handling file upload: {e}")
        logger.error(traceback.format_exc())
        try:
            bot.send_message(message.chat.id, f"❌ Ошибка при загрузке файла: {str(e)}")
        except:
            pass

@app.errorhandler(404)
def not_found(error):
    """Handle 404 errors with JSON response"""
    logger.warning(f"404 Error: {request.url} - {error}")
    return jsonify({'error': 'Endpoint not found', 'url': request.url}), 404

@app.errorhandler(405)
def method_not_allowed(error):
    """Handle 405 errors with JSON response"""
    logger.warning(f"405 Error: {request.method} {request.url} - {error}")
    return jsonify({'error': 'Method not allowed', 'method': request.method, 'url': request.url}), 405

@app.errorhandler(500)
def internal_error(error):
    """Handle 500 errors with JSON response"""
    logger.error(f"500 Error: {request.url} - {error}")
    logger.error(traceback.format_exc())
    return jsonify({'error': 'Internal server error', 'details': str(error)}), 500

@app.errorhandler(Exception)
def handle_exception(e):
    """Handle all unhandled exceptions with JSON response"""
    try:
        logger.error(f"Unhandled exception: {request.url} - {e}")
        logger.error(traceback.format_exc())
        
        # Check if this is an API request
        if request.path.startswith('/api/') or 'application/json' in request.headers.get('Accept', ''):
            response = jsonify({'error': 'Internal server error', 'details': str(e)})
            response.headers['Content-Type'] = 'application/json'
            return response, 500
        else:
            # For web requests, return a simple error page
            return f"<html><body><h1>Error</h1><p>Internal server error: {str(e)}</p></body></html>", 500
    except Exception as handler_error:
        # If even the error handler fails, return a basic response
        logger.error(f"Error handler failed: {handler_error}")
        return "Internal server error", 500

@app.route('/api/health')
def health_check():
    """Health check endpoint"""
    try:
        # Test database connection
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute('SELECT 1')
        conn.close()
        
        return jsonify({
            'status': 'healthy',
            'timestamp': datetime.now().isoformat(),
            'services': {
                'database': 'ok',
                'filesystem': 'ok' if os.path.exists(app.config['UPLOAD_FOLDER']) else 'error'
            }
        })
    except Exception as e:
        logger.error(f"Health check failed: {e}")
        return jsonify({
            'status': 'unhealthy',
            'error': str(e),
            'timestamp': datetime.now().isoformat()
        }), 500

@app.route('/api/files')
def get_user_files():
    """Get list of files for a user"""
    try:
        logger.info("=== API FILES REQUEST ===")
        userid = request.args.get('userid')
        logger.info(f"User ID from request: {userid}")
        
        if not userid:
            logger.warning("No user ID provided")
            response = jsonify({'error': 'User ID is required. Add ?userid=YOUR_USER_ID to the URL'})
            response.headers['Content-Type'] = 'application/json'
            return response, 400
        
        logger.info(f"Getting files for user: {userid}")
        files = get_user_files_list(userid)
        logger.info(f"Found {len(files)} files: {files}")
        
        response_data = {'files': files}
        logger.info(f"Returning response: {response_data}")
        
        response = jsonify(response_data)
        response.headers['Content-Type'] = 'application/json'
        return response
        
    except Exception as e:
        logger.error(f"Error getting user files: {e}")
        logger.error(traceback.format_exc())
        response = jsonify({'error': f'Internal server error: {str(e)}'})
        response.headers['Content-Type'] = 'application/json'
        return response, 500

@app.route('/api/load-file')
def load_file():
    """Load file for editing"""
    try:
        logger.info("=== API LOAD FILE REQUEST ===")
        userid = request.args.get('userid')
        filename = request.args.get('filename')
        logger.info(f"User ID: {userid}, Filename: {filename}")
        
        if not userid:
            logger.warning("No user ID provided for load-file")
            return jsonify({'error': 'User ID is required. Add ?userid=YOUR_USER_ID to the URL'}), 400
        if not filename:
            logger.warning("No filename provided for load-file")
            return jsonify({'error': 'Filename is required'}), 400
        
        # Get file path from database
        conn = get_db_connection()
        try:
            cursor = conn.cursor()
            cursor.execute('SELECT file_path FROM files WHERE user_id = ? AND filename = ?', (str(userid), filename))
            row = cursor.fetchone()
            if not row:
                return jsonify({'error': 'File not found in database'}), 404
            filepath = row['file_path']
        finally:
            conn.close()
        
        if not os.path.exists(filepath):
            return jsonify({'error': 'Physical file not found'}), 404
        
        # Load MP3 file and extract metadata
        audio = MP3(filepath, ID3=ID3)
        tags = EasyID3(filepath)
        
        # Extract basic metadata
        title = tags.get('title', [''])[0] if tags.get('title') else ''
        artist = tags.get('artist', [''])[0] if tags.get('artist') else ''
        album = tags.get('album', [''])[0] if tags.get('album') else ''
        year = tags.get('date', [''])[0] if tags.get('date') else ''
        genre = tags.get('genre', [''])[0] if tags.get('genre') else ''
        
        # Extract cover art
        cover_data = None
        if audio.tags:
            # Try different APIC tag variations
            for key in audio.tags.keys():
                if key.startswith('APIC:'):
                    try:
                        cover = audio.tags[key].data
                        img = Image.open(BytesIO(cover))
                        
                        # Convert to RGB if necessary (RGBA, P, etc.)
                        if img.mode != 'RGB':
                            img = img.convert('RGB')
                        
                        img.thumbnail((800, 800), Image.LANCZOS)
                        buffered = BytesIO()
                        img.save(buffered, format="JPEG", quality=95)
                        cover_data = base64.b64encode(buffered.getvalue()).decode('utf-8')
                        logger.info(f"Cover art extracted from {key}")
                        break
                    except Exception as cover_error:
                        logger.warning(f"Error extracting cover art from {key}: {cover_error}")
                        continue
        
        response_data = {
            'filename': filename,
            'title': title,
            'artist': artist,
            'album': album,
            'year': year,
            'genre': genre,
            'cover': f"data:image/jpeg;base64,{cover_data}" if cover_data else None
        }
        logger.info(f"Load file response data: {response_data}")
        return jsonify(response_data)
        
    except Exception as e:
        logger.error(f"Error loading file: {e}")
        return jsonify({'error': 'Internal server error'}), 500

@app.route('/api/delete-file', methods=['DELETE'])
def delete_file():
    """Delete a file"""
    try:
        userid = request.args.get('userid')
        filename = request.args.get('filename')
        
        if not userid:
            return jsonify({'error': 'User ID is required. Add ?userid=YOUR_USER_ID to the URL'}), 400
        if not filename:
            return jsonify({'error': 'Filename is required'}), 400
        
        success = remove_user_file(userid, filename)
        if success:
            return jsonify({'success': True})
        else:
            return jsonify({'error': 'File not found'}), 404
            
    except Exception as e:
        logger.error(f"Error deleting file: {e}")
        return jsonify({'error': 'Internal server error'}), 500

@app.route('/api/play-file')
def play_file():
    """Stream MP3 file for playback"""
    try:
        userid = request.args.get('userid')
        filename = request.args.get('filename')
        
        if not userid:
            return jsonify({'error': 'User ID is required. Add ?userid=YOUR_USER_ID to the URL'}), 400
        if not filename:
            return jsonify({'error': 'Filename is required'}), 400
        
        # Get file path from database
        conn = get_db_connection()
        try:
            cursor = conn.cursor()
            cursor.execute('SELECT file_path FROM files WHERE user_id = ? AND filename = ?', (str(userid), filename))
            row = cursor.fetchone()
            if not row:
                return jsonify({'error': 'File not found in database'}), 404
            filepath = row['file_path']
        finally:
            conn.close()
        
        if not os.path.exists(filepath):
            return jsonify({'error': 'Physical file not found'}), 404
        
        return send_file_with_cors(filepath, mimetype='audio/mpeg')
        
    except Exception as e:
        logger.error(f"Error playing file: {e}")
        return jsonify({'error': 'Internal server error'}), 500

@app.route('/api/file-exists')
def api_file_exists():
    try:
        userid = request.args.get('userid')
        filename = request.args.get('filename')
        if not userid:
            return jsonify({'error': 'User ID is required. Add ?userid=YOUR_USER_ID to the URL'}), 400
        if not filename:
            return jsonify({'error': 'Filename is required'}), 400
        conn = get_db_connection()
        try:
            cursor = conn.cursor()
            cursor.execute('SELECT file_path FROM files WHERE user_id = ? AND filename = ?', (str(userid), filename))
            row = cursor.fetchone()
            if not row:
                return jsonify({'error': 'File not found in database'}), 404
            filepath = row['file_path']
        finally:
            conn.close()
        if not os.path.exists(filepath):
            return jsonify({'error': 'Physical file not found'}), 404
        return jsonify({'ok': True})
    except Exception as e:
        logger.error(f"Error in file-exists: {e}")
        return jsonify({'error': 'Internal server error'}), 500

@app.route('/api/send-to-telegram', methods=['POST'])
def send_to_telegram():
    try:
        userid = request.form.get('userid')
        filename = request.form.get('filename')
        if not userid:
            return jsonify({'error': 'User ID is required'}), 400
        if not filename:
            return jsonify({'error': 'Filename is required'}), 400
        
        # Read file directly from disk (the saved file with all metadata and cover)
        filepath = os.path.join(get_user_folder(userid), filename)
        if not os.path.exists(filepath):
            return jsonify({'error': 'File not found'}), 404
        
        try:
            # Read the saved file from disk
            with open(filepath, 'rb') as f:
                file_data = BytesIO(f.read())
            file_data.name = filename
            
            # Extract cover art from the saved MP3 file for thumbnail
            thumbnail = None
            try:
                audio = MP3(filepath, ID3=ID3)
                if audio.tags:
                    for key in audio.tags.keys():
                        if key.startswith('APIC:'):
                            try:
                                cover = audio.tags[key].data
                                img = Image.open(BytesIO(cover))
                                if img.mode != 'RGB':
                                    img = img.convert('RGB')
                                
                                # Resize for thumbnail (max 320x320 for Telegram)
                                img.thumbnail((320, 320), Image.LANCZOS)
                                
                                # Save thumbnail to BytesIO
                                thumb_data = BytesIO()
                                img.save(thumb_data, format="JPEG", quality=95)
                                thumb_data.seek(0)
                                thumbnail = thumb_data
                                logger.info(f"Cover art extracted for thumbnail from {key}")
                                break
                            except Exception as e:
                                logger.warning(f"Error extracting cover for thumbnail from {key}: {e}")
                                continue
            except Exception as e:
                logger.warning(f"Error extracting thumbnail: {e}")
            
            # Get title and artist from database (most up-to-date)
            title = filename.replace('.mp3', '')
            artist = ''
            try:
                conn = get_db_connection()
                cursor = conn.cursor()
                cursor.execute('SELECT title, artist FROM files WHERE user_id = ? AND filename = ?', (userid, filename))
                row = cursor.fetchone()
                if row:
                    if row['title']:
                        title = row['title']
                    if row['artist']:
                        artist = row['artist']
                conn.close()
            except Exception as e:
                logger.warning(f"Error getting metadata from database: {e}")
            
            # If not in database, try to get from MP3 file
            if title == filename.replace('.mp3', ''):
                try:
                    audio = MP3(filepath, ID3=ID3)
                    if audio.tags and 'TIT2' in audio.tags:
                        title = str(audio.tags['TIT2'][0])
                except Exception as e:
                    logger.warning(f"Error extracting title from MP3: {e}")
            
            # Send as audio with thumbnail if available
            if thumbnail:
                bot.send_audio(
                    chat_id=userid,
                    audio=file_data,
                    title=title,
                    performer=artist or None,
                    thumb=thumbnail
                )
            else:
                bot.send_audio(
                    chat_id=userid,
                    audio=file_data,
                    title=title,
                    performer=artist or None
                )
            
            logger.info(f"File sent to Telegram user {userid}: {filename}")
            return jsonify({'success': True})
        except Exception as e:
            logger.error(f"Failed to send file to Telegram: {e}")
            return jsonify({'error': f'Failed to send to Telegram: {str(e)}'}), 500
            
    except Exception as e:
        logger.error(f"Error in send-to-telegram: {e}")
        return jsonify({'error': 'Internal server error'}), 500

@app.route('/upload', methods=['POST'])
def upload():
    try:
        logger.info("Upload request received")
        
        # Get user ID
        userid = request.form.get('userid')
        if not userid:
            logger.warning("No user ID provided")
            return jsonify({'error': 'User ID is required. Add ?userid=YOUR_USER_ID to the URL'}), 400
        
        if 'file' not in request.files:
            logger.warning("No file part in request")
            return jsonify({'error': 'No file part'}), 400
            
        file = request.files['file']
        if file.filename == '':
            logger.warning("No file selected")
            return jsonify({'error': 'No selected file'}), 400
            
        if not file.filename.lower().endswith('.mp3'):
            logger.warning(f"Invalid file type: {file.filename}")
            return jsonify({'error': 'Invalid file type. Please upload an MP3 file.'}), 400
        
        # Sanitize filename (remove invalid characters)
        filename = re.sub(r'[<>:"/\\|?*]', '_', file.filename)
        
        # Save uploaded file to user folder
        user_folder = get_user_folder(userid)
        filepath = os.path.join(user_folder, filename)
        file.save(filepath)
        logger.info(f"File saved: {filepath}")
        
        try:
            # Load MP3 file and extract metadata
            audio = MP3(filepath, ID3=ID3)
            tags = EasyID3(filepath)
            
            # Extract basic metadata
            title = tags.get('title', [''])[0] if tags.get('title') else ''
            artist = tags.get('artist', [''])[0] if tags.get('artist') else ''
            album = tags.get('album', [''])[0] if tags.get('album') else ''
            year = tags.get('date', [''])[0] if tags.get('date') else ''
            genre = tags.get('genre', [''])[0] if tags.get('genre') else ''
            
            # Extract cover art for history
            cover_data = None
            if audio.tags:
                # Try different APIC tag variations
                for key in audio.tags.keys():
                    if key.startswith('APIC:'):
                        try:
                            cover = audio.tags[key].data
                            img = Image.open(BytesIO(cover))
                            
                            # Convert to RGB if necessary (RGBA, P, etc.)
                            if img.mode != 'RGB':
                                img = img.convert('RGB')
                            
                            img.thumbnail((400, 400), Image.LANCZOS)
                            buffered = BytesIO()
                            img.save(buffered, format="JPEG", quality=95)
                            cover_data = base64.b64encode(buffered.getvalue()).decode('utf-8')
                            logger.info(f"Cover extracted for history from {key}")
                            break
                        except Exception as cover_error:
                            logger.warning(f"Error extracting cover for history from {key}: {cover_error}")
                            continue
            
            # Note: File will be added to history only after user clicks "Save & Download"
            
            # Extract cover art for display (larger size)
            display_cover_data = None
            if audio.tags:
                # Try different APIC tag variations
                for key in audio.tags.keys():
                    if key.startswith('APIC:'):
                        try:
                            cover = audio.tags[key].data
                            img = Image.open(BytesIO(cover))
                            
                            # Convert to RGB if necessary (RGBA, P, etc.)
                            if img.mode != 'RGB':
                                img = img.convert('RGB')
                            
                            img.thumbnail((600, 600), Image.LANCZOS)
                            buffered = BytesIO()
                            img.save(buffered, format="JPEG", quality=95)
                            display_cover_data = base64.b64encode(buffered.getvalue()).decode('utf-8')
                            logger.info(f"Cover art extracted for display from {key}")
                            break
                        except Exception as cover_error:
                            logger.warning(f"Error extracting cover art for display from {key}: {cover_error}")
                            continue
            
            logger.info(f"Metadata extracted - Title: {title}, Artist: {artist}")
            
            return jsonify({
                'filename': filename,
                'title': title,
                'artist': artist,
                'album': album,
                'year': year,
                'genre': genre,
                'cover': f"data:image/jpeg;base64,{display_cover_data}" if display_cover_data else None
            })
            
        except Exception as e:
            logger.error(f"Error processing MP3 file: {e}")
            logger.error(traceback.format_exc())
            return jsonify({'error': f'Error processing MP3 file: {str(e)}'}), 500
            
    except Exception as e:
        logger.error(f"Unexpected error in upload: {e}")
        logger.error(traceback.format_exc())
        return jsonify({'error': 'Internal server error'}), 500

@app.route('/save', methods=['POST'])
def save():
    try:
        logger.info("Save request received")
        
        # Validate request method and content type
        if request.method != 'POST':
            return jsonify({'error': 'Method not allowed'}), 405
        
        # Get form data with error handling
        try:
            data = request.form
            filename = data.get('filename', '').strip()
            new_filename = data.get('new_filename', '').strip()
            userid = data.get('userid', '').strip()
        except Exception as form_error:
            logger.error(f"Error parsing form data: {form_error}")
            return jsonify({'error': 'Invalid form data'}), 400
        
        # Validate required fields
        if not filename:
            logger.warning("No filename provided")
            return jsonify({'error': 'No filename provided'}), 400
        
        if not userid:
            logger.warning("No user ID provided")
            return jsonify({'error': 'User ID is required. Add ?userid=YOUR_USER_ID to the URL'}), 400
        
        # Validate filename format
        if not filename.endswith('.mp3'):
            logger.warning(f"Invalid filename format: {filename}")
            return jsonify({'error': 'Invalid filename format'}), 400
        
        # Use new filename if provided, otherwise keep original
        if new_filename and new_filename.strip():
            final_filename = new_filename.strip()
            if not final_filename.endswith('.mp3'):
                final_filename += '.mp3'
        else:
            final_filename = filename
        
        # Get file path from database or create if not exists
        filepath = None
        try:
            conn = get_db_connection()
            cursor = conn.cursor()
            cursor.execute('SELECT file_path FROM files WHERE user_id = ? AND filename = ?', (str(userid), filename))
            row = cursor.fetchone()
            
            if not row:
                # File not in database, check if physical file exists in upload folder
                filepath = os.path.join(get_user_folder(userid), filename)
                if not os.path.exists(filepath):
                    logger.warning(f"File not found: {filename}")
                    return jsonify({'error': 'File not found'}), 404
                logger.info(f"File found in upload folder, will be added to database after save: {filename}")
            else:
                filepath = row['file_path']
                if not os.path.exists(filepath):
                    logger.warning(f"Physical file not found: {filepath}")
                    return jsonify({'error': 'Physical file not found'}), 404
        except Exception as db_error:
            logger.error(f"Database error: {db_error}")
            return jsonify({'error': 'Database error'}), 500
        finally:
            if 'conn' in locals():
                conn.close()
        
        if not filepath:
            logger.error("File path not determined")
            return jsonify({'error': 'File path not found'}), 404
        
        # If filename changed, rename physical file
        if final_filename != filename:
            old_filepath = filepath
            new_filepath = os.path.join(get_user_folder(userid), final_filename)
            
            if os.path.exists(old_filepath):
                try:
                    os.rename(old_filepath, new_filepath)
                    filepath = new_filepath
                    logger.info(f"Renamed physical file from {old_filepath} to {new_filepath}")
                except Exception as e:
                    logger.error(f"Failed to rename physical file: {e}")
                    return jsonify({'error': 'Failed to rename file'}), 500
            else:
                logger.warning(f"Old physical file not found for renaming: {old_filepath}")
        
        logger.info(f"Processing file: {filename}")
        
        # Load and update MP3 tags with error handling
        try:
            audio = MP3(filepath, ID3=ID3)
            if audio.tags is None:
                audio.add_tags()
                logger.info("Added new ID3 tags to file")
        except Exception as audio_error:
            logger.error(f"Error loading MP3 file: {audio_error}")
            return jsonify({'error': f'Failed to load MP3 file: {str(audio_error)}'}), 400
        
        # Update metadata with validation
        try:
            title = data.get('title', '').strip()
            artist = data.get('artist', '').strip()
            album = data.get('album', '').strip()
            year = data.get('year', '').strip()
            genre = data.get('genre', '').strip()
            
            # Validate year format if provided
            if year and not year.isdigit():
                logger.warning(f"Invalid year format: {year}, clearing")
                year = ''
            
            # Limit field lengths to prevent issues
            title = title[:200] if title else ''
            artist = artist[:200] if artist else ''
            album = album[:200] if album else ''
            year = year[:4] if year else ''
            genre = genre[:100] if genre else ''
            
            logger.info(f"Received metadata - Title: '{title}', Artist: '{artist}', Album: '{album}', Year: '{year}', Genre: '{genre}'")
        except Exception as meta_error:
            logger.error(f"Error processing metadata: {meta_error}")
            return jsonify({'error': f'Failed to process metadata: {str(meta_error)}'}), 400
        
        # Use EasyID3 for better tag handling with verification
        tags_saved_successfully = False
        try:
            tags = EasyID3(filepath)
            
            # Clear existing tags first
            for tag in ['title', 'artist', 'album', 'date', 'genre']:
                if tag in tags:
                    del tags[tag]
            
            # Set new tags
            if title:
                tags['title'] = title
            if artist:
                tags['artist'] = artist
            if album:
                tags['album'] = album
            if year:
                tags['date'] = year
            if genre:
                tags['genre'] = genre
            
            tags.save()
            
            # Verify tags were saved correctly
            try:
                verify_tags = EasyID3(filepath)
                verification_passed = True
                if title and verify_tags.get('title', [''])[0] != title:
                    verification_passed = False
                    logger.warning(f"Title verification failed: expected '{title}', got '{verify_tags.get('title', [''])[0]}'")
                if artist and verify_tags.get('artist', [''])[0] != artist:
                    verification_passed = False
                    logger.warning(f"Artist verification failed: expected '{artist}', got '{verify_tags.get('artist', [''])[0]}'")
                if album and verify_tags.get('album', [''])[0] != album:
                    verification_passed = False
                    logger.warning(f"Album verification failed: expected '{album}', got '{verify_tags.get('album', [''])[0]}'")
                if year and verify_tags.get('date', [''])[0] != year:
                    verification_passed = False
                    logger.warning(f"Year verification failed: expected '{year}', got '{verify_tags.get('date', [''])[0]}'")
                if genre and verify_tags.get('genre', [''])[0] != genre:
                    verification_passed = False
                    logger.warning(f"Genre verification failed: expected '{genre}', got '{verify_tags.get('genre', [''])[0]}'")
                
                if verification_passed:
                    tags_saved_successfully = True
                    logger.info(f"EasyID3 tags saved and verified - Title: '{title}', Artist: '{artist}', Album: '{album}', Year: '{year}', Genre: '{genre}'")
                else:
                    logger.error("Tag verification failed, trying fallback method")
            except Exception as verify_error:
                logger.warning(f"Tag verification failed: {verify_error}, trying fallback method")
            
        except Exception as e:
            logger.warning(f"EasyID3 failed, trying direct ID3: {e}")
        
        # Fallback to direct ID3 manipulation if EasyID3 failed or verification failed
        if not tags_saved_successfully:
            try:
                # Reload audio file to ensure clean state
                audio = MP3(filepath, ID3=ID3)
                if audio.tags is None:
                    audio.add_tags()
                
                if title:
                    audio.tags['TIT2'] = TIT2(encoding=3, text=title)
                if artist:
                    audio.tags['TPE1'] = TPE1(encoding=3, text=artist)
                if album:
                    audio.tags['TALB'] = TALB(encoding=3, text=album)
                if year:
                    audio.tags['TDRC'] = TDRC(encoding=3, text=year)
                if genre:
                    audio.tags['TCON'] = TCON(encoding=3, text=genre)
                
                audio.save()
                
                # Verify direct ID3 tags
                try:
                    verify_audio = MP3(filepath, ID3=ID3)
                    verification_passed = True
                    if title and verify_audio.tags.get('TIT2', [TIT2()])[0].text[0] != title:
                        verification_passed = False
                        logger.warning(f"Direct ID3 title verification failed")
                    if artist and verify_audio.tags.get('TPE1', [TPE1()])[0].text[0] != artist:
                        verification_passed = False
                        logger.warning(f"Direct ID3 artist verification failed")
                    if album and verify_audio.tags.get('TALB', [TALB()])[0].text[0] != album:
                        verification_passed = False
                        logger.warning(f"Direct ID3 album verification failed")
                    if year and verify_audio.tags.get('TDRC', [TDRC()])[0].text[0] != year:
                        verification_passed = False
                        logger.warning(f"Direct ID3 year verification failed")
                    if genre and verify_audio.tags.get('TCON', [TCON()])[0].text[0] != genre:
                        verification_passed = False
                        logger.warning(f"Direct ID3 genre verification failed")
                    
                    if verification_passed:
                        tags_saved_successfully = True
                        logger.info(f"Direct ID3 tags saved and verified - Title: '{title}', Artist: '{artist}', Album: '{album}', Year: '{year}', Genre: '{genre}'")
                    else:
                        logger.error("Direct ID3 tag verification also failed")
                except Exception as verify_error:
                    logger.warning(f"Direct ID3 verification failed: {verify_error}")
                
            except Exception as direct_error:
                logger.error(f"Direct ID3 manipulation failed: {direct_error}")
                return jsonify({'error': f'Failed to save tags: {str(direct_error)}'}), 500
        
        # If tags still couldn't be saved, return error
        if not tags_saved_successfully:
            logger.error("All tag saving methods failed")
            return jsonify({'error': 'Failed to save tags to file'}), 500
        
        # Handle cover image if provided
        if 'cover' in request.files:
            cover_file = request.files['cover']
            if cover_file and cover_file.filename != '':
                try:
                    logger.info("Processing cover image")
                    cover_data = cover_file.read()
                    
                    # Validate cover file size
                    if len(cover_data) > 10 * 1024 * 1024:  # 10MB limit
                        logger.warning("Cover image too large, skipping")
                        cover_data = None
                    else:
                        img = Image.open(BytesIO(cover_data))
                        
                        # Convert to RGB if necessary
                        if img.mode != 'RGB':
                            img = img.convert('RGB')
                        
                        # Crop to square
                        size = min(img.size)
                        left = (img.width - size) // 2
                        top = (img.height - size) // 2
                        right = (img.width + size) // 2
                        bottom = (img.height + size) // 2
                        img = img.crop((left, top, right, bottom))
                        
                        # Resize to standard size
                        img = img.resize((500, 500), Image.LANCZOS)
                        
                        buffered = BytesIO()
                        img.save(buffered, format="JPEG", quality=95)
                        cover_data = buffered.getvalue()
                        
                        # Remove existing cover and add new one
                        try:
                            audio = MP3(filepath, ID3=ID3)
                            if audio.tags is None:
                                audio.add_tags()
                            audio.tags.delall('APIC')
                            audio.tags.add(APIC(encoding=3, mime='image/jpeg', type=3, desc='Cover', data=cover_data))
                            audio.save()
                            logger.info("Cover image updated successfully")
                        except Exception as audio_error:
                            logger.warning(f"Error adding cover to audio file: {audio_error}")
                            cover_data = None
                    
                except Exception as img_error:
                    logger.warning(f"Error processing cover image: {img_error}")
                    cover_data = None
        
        # Cover processing is now handled in the history update logic below
        
        # Add file to history after successful save (if not already exists)
        try:
            # Check if file already exists in history
            conn = get_db_connection()
            cursor = conn.cursor()
            cursor.execute('SELECT id FROM files WHERE user_id = ? AND filename = ?', (str(userid), filename))
            exists = cursor.fetchone()
            conn.close()
            
            # Extract cover for history
            cover_data = None
            
            # First try to get cover from uploaded file
            if 'cover' in request.files:
                cover_file = request.files['cover']
                if cover_file and cover_file.filename != '':
                    try:
                        cover_file.seek(0)
                        cover_data = cover_file.read()
                        img = Image.open(BytesIO(cover_data))
                        if img.mode != 'RGB':
                            img = img.convert('RGB')
                        img.thumbnail((100, 100), Image.LANCZOS)
                        buffered = BytesIO()
                        img.save(buffered, format="JPEG", quality=80)
                        cover_data = base64.b64encode(buffered.getvalue()).decode('utf-8')
                        logger.info("Cover extracted from uploaded file for history")
                    except Exception as e:
                        logger.warning(f"Error extracting cover from uploaded file for history: {e}")
                        cover_data = None
            
            # If no cover from upload, try to extract from MP3 file
            if not cover_data:
                try:
                    audio = MP3(filepath, ID3=ID3)
                    if audio.tags:
                        for key in audio.tags.keys():
                            if key.startswith('APIC:'):
                                try:
                                    cover = audio.tags[key].data
                                    img = Image.open(BytesIO(cover))
                                    if img.mode != 'RGB':
                                        img = img.convert('RGB')
                                    img.thumbnail((100, 100), Image.LANCZOS)
                                    buffered = BytesIO()
                                    img.save(buffered, format="JPEG", quality=80)
                                    cover_data = base64.b64encode(buffered.getvalue()).decode('utf-8')
                                    logger.info(f"Cover extracted from MP3 file for history from {key}")
                                    break
                                except Exception as e:
                                    logger.warning(f"Error extracting cover from MP3 for history from {key}: {e}")
                                    continue
                except Exception as e:
                    logger.warning(f"Error extracting cover from MP3 for history: {e}")
            
            if not exists:
                # Add to history with updated metadata
                file_size = os.path.getsize(filepath)
                moscow_tz = pytz.timezone('Europe/Moscow')
                upload_time = datetime.now(moscow_tz).isoformat()
                track_info = {
                    'title': title,
                    'artist': artist,
                    'album': album,
                    'year': year,
                    'genre': genre
                }
                
                add_user_file(userid, final_filename, file_size, upload_time, cover_data, track_info)
                logger.info("File added to history after save")
            else:
                # Update existing file metadata and filename if changed
                if final_filename != filename:
                    # Update filename in database
                    conn = get_db_connection()
                    try:
                        cursor = conn.cursor()
                        cursor.execute('''
                            UPDATE files SET filename = ?, file_path = ?
                            WHERE user_id = ? AND filename = ?
                        ''', (final_filename, filepath, str(userid), filename))
                        conn.commit()
                        logger.info(f"Filename updated in database from {filename} to {final_filename}")
                    finally:
                        conn.close()
                
                # Update existing file metadata
                update_file_metadata(userid, final_filename, title, artist, album, year, genre, cover_data)
                logger.info("File metadata updated in history")
            
            # Always update the file in database with current metadata after save
            # This ensures the file has the latest tags when sent to Telegram
            try:
                conn = get_db_connection()
                cursor = conn.cursor()
                cursor.execute('''
                    UPDATE files SET title = ?, artist = ?, album = ?, year = ?, genre = ?, cover_data = ?
                    WHERE user_id = ? AND filename = ?
                ''', (title, artist, album, year, genre, cover_data, str(userid), final_filename))
                conn.commit()
                logger.info("File metadata synced to database after save")
            finally:
                conn.close()
        except Exception as e:
            logger.warning(f"Error adding file to history: {e}")
        
        
        # Final verification before sending file
        try:
            # Verify file still exists and is readable
            if not os.path.exists(filepath):
                logger.error(f"File not found before sending: {filepath}")
                return jsonify({'error': 'File not found'}), 404
            
            # Check file size
            file_size = os.path.getsize(filepath)
            if file_size == 0:
                logger.error(f"File is empty: {filepath}")
                return jsonify({'error': 'File is empty'}), 400
            
            # Final tag verification before sending
            try:
                final_audio = MP3(filepath, ID3=ID3)
                if final_audio.tags:
                    logger.info("Final tag verification - file ready for download")
                else:
                    logger.warning("No tags found in final file, but continuing")
            except Exception as final_verify_error:
                logger.warning(f"Final tag verification failed: {final_verify_error}, but continuing")
            
            logger.info(f"File processing completed successfully - sending {final_filename} ({file_size} bytes)")
            
            return send_file(filepath, as_attachment=True, download_name=final_filename)
            
        except Exception as send_error:
            logger.error(f"Error sending file: {send_error}")
            return jsonify({'error': f'Failed to send file: {str(send_error)}'}), 500
        
    except Exception as e:
        logger.error(f"Error in save function: {e}")
        logger.error(traceback.format_exc())
        return jsonify({'error': f'Failed to save file: {str(e)}'}), 500

def run_with_restart():
    """Run the app with automatic restart on crash"""
    import time
    import sys
    import subprocess
    
    max_restarts = 10
    restart_count = 0
    
    while restart_count < max_restarts:
        try:
            logger.info(f"Starting application (attempt {restart_count + 1}/{max_restarts})")
            
            # Initialize database
            init_database()
            logger.info("Database initialized")
            
            # Start Telegram bot polling in a separate thread with error handling
            import threading
            def start_bot_polling():
                max_polling_restarts = 100
                polling_restart_count = 0
                
                while polling_restart_count < max_polling_restarts:
                    try:
                        logger.info(f"Starting Telegram bot polling (attempt {polling_restart_count + 1}/{max_polling_restarts})...")
                        bot.remove_webhook()  # Remove any existing webhook
                        bot.polling(none_stop=True, interval=0, timeout=20, long_polling_timeout=20)
                        # If polling returns normally, break
                        break
                    except telebot.apihelper.ApiTelegramException as e:
                        polling_restart_count += 1
                        logger.error(f"Telegram API error in bot polling: {e}")
                        logger.error(traceback.format_exc())
                        if polling_restart_count < max_polling_restarts:
                            wait_time = min(60, polling_restart_count * 5)
                            logger.info(f"Restarting bot polling in {wait_time} seconds...")
                            time.sleep(wait_time)
                        else:
                            logger.error("Maximum bot polling restart attempts reached.")
                            break
                    except Exception as e:
                        polling_restart_count += 1
                        logger.error(f"Bot polling error: {e}")
                        logger.error(traceback.format_exc())
                        if polling_restart_count < max_polling_restarts:
                            wait_time = min(60, polling_restart_count * 5)
                            logger.info(f"Restarting bot polling in {wait_time} seconds...")
                            time.sleep(wait_time)
                        else:
                            logger.error("Maximum bot polling restart attempts reached.")
                            break
            
            bot_thread = threading.Thread(target=start_bot_polling, daemon=True)
            bot_thread.start()
            logger.info("Telegram bot polling started in background thread")

            # Run with all interfaces and better error handling
            app.run(
                debug=False,  # Disable debug in production to prevent crashes
                host='0.0.0.0', 
                port=5023,
                threaded=True,
                use_reloader=False,  # Disable reloader for stability
                use_debugger=False
            )
            
            # If we reach here, the server stopped normally
            break
            
        except KeyboardInterrupt:
            logger.info("Application stopped by user")
            break
        except Exception as e:
            restart_count += 1
            logger.error(f"Application crashed: {e}")
            logger.error(traceback.format_exc())
            
            if restart_count < max_restarts:
                wait_time = min(30, restart_count * 5)  # Progressive backoff
                logger.info(f"Restarting in {wait_time} seconds...")
                time.sleep(wait_time)
            else:
                logger.error("Maximum restart attempts reached. Exiting.")
                sys.exit(1)

if __name__ == '__main__':
    # Configure for maximum compatibility
    import os
    import sys
    os.environ['FLASK_ENV'] = 'production'
    os.environ['FLASK_DEBUG'] = '0'
    
    # Add signal handlers for graceful shutdown
    import signal
    
    def signal_handler(sig, frame):
        logger.info("Received shutdown signal")
        sys.exit(0)
    
    signal.signal(signal.SIGINT, signal_handler)
    signal.signal(signal.SIGTERM, signal_handler)
    
    # Start with restart mechanism
    run_with_restart()
    