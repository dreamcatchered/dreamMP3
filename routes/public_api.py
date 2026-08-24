"""Open, unauthenticated API for one-shot MP3 tag editing.

Anybody can upload an audio file, edit its tags and cover art, and download the
result. Files are NOT stored long-term — they live in a temp folder and are
swept away after ``PUBLIC_TRACK_TTL`` seconds. There is no auth, no user
account, no rate limit beyond nginx. Treat it as a stateless "edit-once"
service.

Endpoints
---------
POST   /api/v1/tracks                     create a temp track (multipart)
GET    /api/v1/tracks/<token>             read metadata of a temp track
PUT    /api/v1/tracks/<token>             update tags/cover of a temp track
GET    /api/v1/tracks/<token>/download    download the edited file
DELETE /api/v1/tracks/<token>             delete a temp track
GET    /api/v1/docs                       this documentation page
"""
import logging
import os
import traceback

from flask import jsonify, render_template, request, send_file

import config
import temp_store
from audio_utils import (
    convert_wav_to_mp3,
    extract_cover_data_url,
    extract_metadata,
    is_supported_upload,
    sanitize_filename,
    save_tags,
    set_cover,
)

from . import public_api_bp

logger = logging.getLogger(__name__)


def _track_payload(token):
    """Build the JSON body describing a temp track."""
    path = temp_store.get(token)
    if not path or not os.path.exists(path):
        return None
    meta = extract_metadata(path)
    return {
        'token': token,
        'filename': os.path.basename(path),
        'metadata': {
            'title': meta['title'],
            'artist': meta['artist'],
            'album': meta['album'],
            'year': meta['year'],
            'genre': meta['genre'],
        },
        'cover': f'data:image/jpeg;base64,{meta["cover"]}' if meta.get('cover') else None,
        'download_url': f'/api/v1/tracks/{token}/download',
        'ttl_seconds': config.PUBLIC_TRACK_TTL,
    }


def _apply_fields(path, data):
    """Apply tag fields + optional cover file to an MP3 on disk."""
    title = (data.get('title') or '').strip()[:200]
    artist = (data.get('artist') or '').strip()[:200]
    album = (data.get('album') or '').strip()[:200]
    year = (data.get('year') or '').strip()[:4]
    genre = (data.get('genre') or '').strip()[:100]
    if year and not year.isdigit():
        year = ''

    save_tags(path, title, artist, album, year, genre)

    if 'cover' in request.files:
        cover_file = request.files['cover']
        if cover_file and cover_file.filename:
            cover_bytes = cover_file.read()
            if cover_bytes and len(cover_bytes) <= config.MAX_COVER_SIZE:
                set_cover(path, cover_bytes)


# ---------------------------------------------------------------------------
# Create / read / update / delete
# ---------------------------------------------------------------------------

@public_api_bp.route('/api/v1/tracks', methods=['POST'])
def create_track():
    """Upload an MP3/WAV and immediately get an edit token back."""
    try:
        if 'file' not in request.files:
            return jsonify({'error': 'No file part. Use multipart form with a "file" field.'}), 400
        file = request.files['file']
        if not file or not file.filename:
            return jsonify({'error': 'No file selected'}), 400
        if not is_supported_upload(file.filename):
            return jsonify({'error': 'Invalid file type. Please upload an MP3 or WAV file.'}), 400

        if temp_store.count() >= config.PUBLIC_TRACK_MAX_FILES:
            temp_store.sweep()
        if temp_store.count() >= config.PUBLIC_TRACK_MAX_FILES:
            return jsonify({'error': 'Temporary storage is full. Try again later.'}), 503

        filename = sanitize_filename(file.filename)
        is_wav = filename.lower().endswith('.wav')

        token, path = temp_store.create_token('.wav' if is_wav else '.mp3')
        file.save(path)

        if is_wav:
            mp3_path = os.path.splitext(path)[0] + '.mp3'
            try:
                convert_wav_to_mp3(path, mp3_path)
            except Exception as exc:
                temp_store.delete(token)
                return jsonify({'error': str(exc)}), 500
            try:
                os.remove(path)
            except OSError:
                pass
            temp_store.repoint(token, mp3_path)
            path = mp3_path

        _apply_fields(path, request.form)
        temp_store.refresh(token)

        payload = _track_payload(token)
        return jsonify(payload), 201
    except Exception as exc:
        logger.error('create_track error: %s', exc)
        logger.error(traceback.format_exc())
        return jsonify({'error': f'Internal server error: {exc}'}), 500


@public_api_bp.route('/api/v1/tracks/<token>', methods=['GET'])
def get_track(token):
    """Read the current tags/cover of a temp track."""
    payload = _track_payload(token)
    if not payload:
        return jsonify({'error': 'Track not found or expired'}), 404
    return jsonify(payload)


@public_api_bp.route('/api/v1/tracks/<token>', methods=['PUT'])
def update_track(token):
    """Overwrite tags (and optionally cover) of a temp track."""
    try:
        path = temp_store.get(token)
        if not path or not os.path.exists(path):
            return jsonify({'error': 'Track not found or expired'}), 404

        _apply_fields(path, request.form)
        temp_store.refresh(token)

        payload = _track_payload(token)
        return jsonify(payload)
    except Exception as exc:
        logger.error('update_track error: %s', exc)
        logger.error(traceback.format_exc())
        return jsonify({'error': f'Internal server error: {exc}'}), 500


@public_api_bp.route('/api/v1/tracks/<token>/download', methods=['GET'])
def download_track(token):
    """Download the edited audio file (deletes it afterwards if DELETE used separately)."""
    path = temp_store.get(token)
    if not path or not os.path.exists(path):
        return jsonify({'error': 'Track not found or expired'}), 404
    response = send_file(path, as_attachment=True, mimetype='audio/mpeg')
    return response


@public_api_bp.route('/api/v1/tracks/<token>', methods=['DELETE'])
def delete_track(token):
    """Delete a temp track immediately."""
    path = temp_store.get(token)
    if not path:
        return jsonify({'error': 'Track not found or expired'}), 404
    temp_store.delete(token)
    return jsonify({'success': True})


# ---------------------------------------------------------------------------
# Docs
# ---------------------------------------------------------------------------

@public_api_bp.route('/api/v1/docs')
def docs():
    return render_template('api_docs.html', base=config.SITE_BASE_URL)