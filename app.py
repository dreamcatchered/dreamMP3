"""MP3 Tag Editor - application entry point.

Wires the Flask app (CORS, proxy fix, blueprints), starts the Telegram bot
polling thread and runs the server with an auto-restart guard.
"""
import logging
import os
import signal
import sys
import time

from flask import Flask
from flask_cors import CORS
from werkzeug.middleware.proxy_fix import ProxyFix

import config
import database
import routes
import temp_store
from telegram_service import telegram

logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s [%(levelname)s] %(name)s: %(message)s',
)
logger = logging.getLogger('mp3tag')


def create_app():
    app = Flask(__name__)

    app.config['MAX_CONTENT_LENGTH'] = config.MAX_CONTENT_LENGTH
    app.config['SEND_FILE_MAX_AGE_DEFAULT'] = 0
    app.config['UPLOAD_FOLDER'] = config.UPLOAD_FOLDER

    CORS(app, resources={
        r'/*': {
            'origins': '*',
            'methods': ['GET', 'POST', 'PUT', 'DELETE', 'OPTIONS'],
            'allow_headers': ['Content-Type', 'Authorization', 'X-Requested-With'],
            'supports_credentials': True,
        }
    })

    app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1, x_prefix=1)

    # /<path:path> OPTIONS preflight
    @app.route('/<path:path>', methods=['OPTIONS'])
    def handle_options(path):
        from flask import make_response
        return make_response('', 200)

    for bp in (routes.pages_bp, routes.files_bp, routes.uploads_bp, routes.public_api_bp):
        app.register_blueprint(bp)

    return app


def run_with_restart(app):
    database.init_database()
    logger.info('Database initialized')

    # Verify Telegram API connectivity (ebalo.lol, no proxy) at startup
    try:
        me = telegram.get_me()
        logger.info('Telegram bot connected as @%s via %s', me.username, config.TELEGRAM_API_BASE)
    except Exception as exc:
        logger.error('Telegram API check failed on %s: %s', config.TELEGRAM_API_BASE, exc)

    telegram.start_polling_thread()
    logger.info('Telegram polling started')

    temp_store.start_sweeper()
    logger.info('Public API temp-track sweeper started')

    max_restarts = 10
    restart_count = 0
    while restart_count < max_restarts:
        try:
            app.run(host=config.APP_HOST, port=config.APP_PORT, debug=False, threaded=True,
                    use_reloader=False, use_debugger=False)
            break
        except KeyboardInterrupt:
            raise
        except Exception as exc:
            restart_count += 1
            logger.error('Application crashed: %s', exc)
            if restart_count < max_restarts:
                time.sleep(min(30, restart_count * 5))
            else:
                logger.error('Maximum restart attempts reached. Exiting.')
                sys.exit(1)


def main():
    os.environ['FLASK_ENV'] = 'production'
    os.environ['FLASK_DEBUG'] = '0'

    def signal_handler(sig, frame):
        logger.info('Received shutdown signal, exiting')
        sys.exit(0)

    signal.signal(signal.SIGINT, signal_handler)
    signal.signal(signal.SIGTERM, signal_handler)

    app = create_app()
    run_with_restart(app)


if __name__ == '__main__':
    main()