"""Pages: the web UI, user session bootstrap, health checks, error handlers."""
import logging
import uuid

from flask import jsonify, make_response, render_template, request

import database

from . import pages_bp
from .files import get_user_files

logger = logging.getLogger(__name__)


@pages_bp.route('/api/get-user-id')
def get_user_id():
    """Get or create a persistent anonymous user id (cookie-based)."""
    try:
        user_id = request.cookies.get('user_id')
        if not user_id:
            user_id = f'guest_{uuid.uuid4().hex[:16]}'
        database.ensure_user_exists(user_id)
        response = jsonify({'user_id': user_id})
        response.set_cookie('user_id', user_id, max_age=31536000, httponly=False, samesite='Lax')
        return response
    except Exception as exc:
        logger.error('get-user-id error: %s', exc)
        return jsonify({'error': str(exc)}), 500


@pages_bp.route('/')
def index():
    accept = request.headers.get('Accept', '')
    if 'application/json' in accept or request.path.startswith('/api/'):
        userid = request.args.get('userid')
        if userid:
            return get_user_files()
        return jsonify({'error': 'User ID is required. Add ?userid=YOUR_USER_ID to the URL'}), 400

    response = make_response(render_template('index.html'))
    user_id = request.cookies.get('user_id')
    if not user_id:
        user_id = f'guest_{uuid.uuid4().hex[:16]}'
        response.set_cookie('user_id', user_id, max_age=31536000, httponly=False, samesite='Lax')
        database.ensure_user_exists(user_id)
    return response


@pages_bp.route('/api/health')
def health_check():
    try:
        conn = database.get_db_connection()
        conn.execute('SELECT 1')
        conn.close()
        return jsonify({'status': 'healthy'})
    except Exception as exc:
        return jsonify({'status': 'unhealthy', 'error': str(exc)}), 500


@pages_bp.app_errorhandler(404)
def not_found(error):
    return jsonify({'error': 'Endpoint not found', 'url': request.url}), 404


@pages_bp.app_errorhandler(405)
def method_not_allowed(error):
    return jsonify({'error': 'Method not allowed', 'method': request.method}), 405


@pages_bp.app_errorhandler(500)
def internal_error(error):
    logger.error('500 on %s: %s', request.url, error)
    return jsonify({'error': 'Internal server error', 'details': str(error)}), 500


@pages_bp.app_errorhandler(Exception)
def handle_exception(exc):
    logger.error('Unhandled exception on %s: %s', request.url, exc)
    if request.path.startswith('/api/') or 'application/json' in request.headers.get('Accept', ''):
        return jsonify({'error': 'Internal server error', 'details': str(exc)}), 500
    return f'<html><body><h1>Error</h1><p>Internal server error: {exc}</p></body></html>', 500