"""Upload, save (tag editing + cover), and Telegram delivery endpoints."""
import logging
import os
import traceback

from flask import jsonify, request, send_file

import config
import database
from audio_utils import (
    extract_cover_data_url,
    extract_metadata,
    is_supported_upload,
    convert_wav_to_mp3,
    save_tags,
    sanitize_filename,
    set_cover,
)
from telegram_service import telegram

from . import uploads_bp

logger = logging.getLogger(__name__)


def _user_folder(userid):
    return database.get_user_folder(userid)


# ---------------------------------------------------------------------------
# /upload
# ---------------------------------------------------------------------------

@uploads_bp.route('/upload', methods=['POST'])
def upload():
    try:
        userid = request.form.get('userid')
        if not userid:
            return jsonify({'error': 'User ID is required'}), 400

        if 'file' not in request.files:
            return jsonify({'error': 'No file part'}), 400

        file = request.files['file']
        if not file or file.filename == '':
            return jsonify({'error': 'No selected file'}), 400

        if not is_supported_upload(file.filename):
            return jsonify({'error': 'Invalid file type. Please upload an MP3 or WAV file.'}), 400

        filename = sanitize_filename(file.filename)
        folder = _user_folder(userid)
        filepath = os.path.join(folder, filename)
        file.save(filepath)

        # WAV -> best-quality MP3
        if filename.lower().endswith('.wav'):
            mp3_name = filename[:-4] + '.mp3'
            mp3_path = os.path.join(folder, mp3_name)
            try:
                convert_wav_to_mp3(filepath, mp3_path)
                os.remove(filepath)
                filepath, filename = mp3_path, mp3_name
            except Exception as exc:
                if os.path.exists(filepath):
                    os.remove(filepath)
                return jsonify({'error': str(exc)}), 500

        try:
            meta = extract_metadata(filepath)
        except Exception as exc:
            logger.error('upload metadata error: %s', exc)
            return jsonify({'error': f'Error processing MP3 file: {exc}'}), 500

        return jsonify({
            'filename': filename,
            'title': meta['title'],
            'artist': meta['artist'],
            'album': meta['album'],
            'year': meta['year'],
            'genre': meta['genre'],
            'cover': meta.get('cover_display') and f'data:image/jpeg;base64,{meta["cover_display"]}',
            'converted': True,
        })
    except Exception as exc:
        logger.error('upload error: %s', exc)
        logger.error(traceback.format_exc())
        return jsonify({'error': f'Internal server error: {exc}'}), 500


# ---------------------------------------------------------------------------
# /save
# ---------------------------------------------------------------------------

@uploads_bp.route('/save', methods=['POST'])
def save():
    try:
        data = request.form
        filename = (data.get('filename') or '').strip()
        new_filename = (data.get('new_filename') or '').strip()
        userid = (data.get('userid') or '').strip()

        if not filename or not filename.endswith('.mp3'):
            return jsonify({'error': 'Invalid filename'}), 400
        if not userid:
            return jsonify({'error': 'User ID is required'}), 400

        final_filename = new_filename if new_filename else filename
        if not final_filename.endswith('.mp3'):
            final_filename += '.mp3'

        # Resolve the file on disk
        folder = _user_folder(userid)
        filepath = database.file_path_for(userid, filename) or os.path.join(folder, filename)
        if not os.path.exists(filepath):
            return jsonify({'error': 'File not found'}), 404

        # Rename if requested
        if final_filename != filename:
            new_path = os.path.join(folder, final_filename)
            if os.path.exists(new_path):
                return jsonify({'error': 'A file with this name already exists'}), 400
            os.rename(filepath, new_path)
            filepath = new_path
            filename = final_filename

        # Normalize metadata fields
        title = (data.get('title') or '').strip()[:200]
        artist = (data.get('artist') or '').strip()[:200]
        album = (data.get('album') or '').strip()[:200]
        year = (data.get('year') or '').strip()[:4]
        genre = (data.get('genre') or '').strip()[:100]
        if year and not year.isdigit():
            year = ''

        if not save_tags(filepath, title, artist, album, year, genre):
            return jsonify({'error': 'Failed to save tags to file'}), 500

        # Cover image: square crop + embed (kept lossless pipeline, JPEG 95)
        if 'cover' in request.files:
            cover_file = request.files['cover']
            if cover_file and cover_file.filename != '':
                cover_bytes = cover_file.read()
                if len(cover_bytes) <= config.MAX_COVER_SIZE:
                    if not set_cover(filepath, cover_bytes):
                        logger.warning('Cover embed failed for %s', filename)

        # Persist history + cached thumbnails
        cover_thumb = extract_cover_data_url(filepath)
        track_info = {'title': title, 'artist': artist, 'album': album, 'year': year, 'genre': genre}

        if database.file_exists(userid, filename):
            database.update_file_metadata(userid, filename, title, artist, album, year, genre, cover_thumb)
        else:
            database.add_user_file(
                userid, filename, os.path.getsize(filepath), database.now_iso(),
                cover_data=cover_thumb, track_info=track_info,
            )

        return send_file(
            filepath,
            as_attachment=True,
            download_name=final_filename,
            mimetype='audio/mpeg',
        )
    except Exception as exc:
        logger.error('save error: %s', exc)
        logger.error(traceback.format_exc())
        return jsonify({'error': f'Failed to save file: {exc}'}), 500


# ---------------------------------------------------------------------------
# /api/send-to-telegram
# ---------------------------------------------------------------------------

@uploads_bp.route('/api/send-to-telegram', methods=['GET', 'POST'])
def send_to_telegram():
    """Deliver the saved file to the user's private chat with the bot.

    Preferred call is GET ?userid=..&filename=.. — the file is read straight
    from disk (it was just written by /save), so there is no re-upload.
    POST with a multipart file is also accepted for backward compatibility.
    """
    try:
        if request.method == 'POST':
            userid = request.form.get('userid')
            filename = request.form.get('filename')
            folder = _user_folder(userid) if userid else None
            if folder and filename and 'file' in request.files:
                f = request.files['file']
                f.save(os.path.join(folder, filename))
        else:
            userid = request.args.get('userid')
            filename = request.args.get('filename')

        if not userid or not filename:
            return jsonify({'error': 'userid and filename are required'}), 400

        filepath = database.file_path_for(userid, filename) or os.path.join(_user_folder(userid), filename)
        if not os.path.exists(filepath):
            return jsonify({'error': 'File not found'}), 404

        # Metadata for the audio caption (title / performer)
        title = filename.rsplit('.', 1)[0]
        artist = ''
        meta = database.get_user_files_list(userid, limit=50)
        for item in meta:
            if item['filename'] == filename:
                title = item['track_info']['title'] or title
                artist = item['track_info']['artist'] or artist
                break

        from audio_utils import extract_cover_thumbnail
        thumbnail = extract_cover_thumbnail(filepath)

        try:
            telegram.send_audio_robust(userid, filepath, title=title, artist=artist, thumbnail=thumbnail)
            logger.info('Delivered %s to Telegram user %s', filename, userid)
            return jsonify({'success': True})
        except Exception as exc:
            logger.error('Failed to deliver to Telegram: %s', exc)
            return jsonify({'error': f'Failed to send to Telegram: {exc}'}), 502
    except Exception as exc:
        logger.error('send-to-telegram error: %s', exc)
        return jsonify({'error': f'Internal server error: {exc}'}), 500