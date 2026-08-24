"""File listing, loading, deletion, playback and existence endpoints."""
import logging
import os

from flask import jsonify, request

import database
from audio_utils import extract_metadata

from . import files_bp

logger = logging.getLogger(__name__)


def _require_identity():
    userid = request.args.get('userid')
    if not userid:
        return None, (jsonify({'error': 'User ID is required. Add ?userid=YOUR_USER_ID to the URL'}), 400)
    return userid, None


def _message_file_forbidden():
    return (jsonify({'error': 'File not found in database'}), 404)


@files_bp.route('/api/files')
def get_user_files():
    userid, err = _require_identity()
    if err:
        return err
    try:
        files = database.get_user_files_list(userid)
        return jsonify({'files': files})
    except Exception as exc:
        logger.error('files error: %s', exc)
        return jsonify({'error': f'Internal server error: {exc}'}), 500


@files_bp.route('/api/load-file')
def load_file():
    userid, err = _require_identity()
    if err:
        return err
    filename = request.args.get('filename')
    if not filename:
        return jsonify({'error': 'Filename is required'}), 400

    filepath = database.file_path_for(userid, filename)
    if not filepath or not os.path.exists(filepath):
        return _message_file_forbidden()

    try:
        meta = extract_metadata(filepath)
    except Exception as exc:
        logger.error('load-file metadata error: %s', exc)
        return jsonify({'error': 'Internal server error'}), 500

    return jsonify({
        'filename': filename,
        'title': meta['title'],
        'artist': meta['artist'],
        'album': meta['album'],
        'year': meta['year'],
        'genre': meta['genre'],
        'cover': f'data:image/jpeg;base64,{meta["cover_display"]}' if meta.get('cover_display') else None,
    })


@files_bp.route('/api/delete-file', methods=['DELETE'])
def delete_file():
    userid, err = _require_identity()
    if err:
        return err
    filename = request.args.get('filename')
    if not filename:
        return jsonify({'error': 'Filename is required'}), 400
    try:
        if database.remove_user_file(userid, filename):
            return jsonify({'success': True})
        return jsonify({'error': 'File not found'}), 404
    except Exception as exc:
        logger.error('delete-file error: %s', exc)
        return jsonify({'error': 'Internal server error'}), 500


@files_bp.route('/api/play-file')
def play_file():
    from flask import send_file

    userid, err = _require_identity()
    if err:
        return err
    filename = request.args.get('filename')
    if not filename:
        return jsonify({'error': 'Filename is required'}), 400

    filepath = database.file_path_for(userid, filename)
    if not filepath or not os.path.exists(filepath):
        return _message_file_forbidden()

    response = send_file(filepath, mimetype='audio/mpeg')
    response.headers['Accept-Ranges'] = 'bytes'
    return response


@files_bp.route('/api/file-exists')
def file_exists():
    userid, err = _require_identity()
    if err:
        return err
    filename = request.args.get('filename')
    if not filename:
        return jsonify({'error': 'Filename is required'}), 400
    filepath = database.file_path_for(userid, filename)
    if not filepath or not os.path.exists(filepath):
        return _message_file_forbidden()
    return jsonify({'ok': True})