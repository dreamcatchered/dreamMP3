"""Telegram bot message handlers (start command, direct file upload)."""
import logging
import os
import time
import traceback

import config
import database
from audio_utils import (
    extract_metadata,
    is_supported_upload,
    convert_wav_to_mp3,
    sanitize_filename,
)

logger = logging.getLogger(__name__)


def _web_app_url(user_id):
    return f"{config.SITE_BASE_URL.rstrip('/')}{config.BASE_PATH}?userid={user_id}"


def handle_bot_upload(tg, message):
    """Process an MP3/WAV file sent directly to the bot in a private chat."""
    bot = tg.bot
    try:
        if not message.from_user:
            return
        user_id = message.from_user.id

        # ---- resolve file identity -----------------------------------------
        if message.document:
            file_info = bot.get_file(message.document.file_id)
            filename = message.document.file_name or 'document.mp3'
            mime_type = message.document.mime_type or ''
        elif message.audio:
            file_info = bot.get_file(message.audio.file_id)
            mime_type = message.audio.mime_type or ''
            filename = getattr(message.audio, 'file_name', None) or getattr(message.audio, 'title', None)
            if not filename:
                filename = getattr(message.audio, 'title', None) or 'audio.mp3'
                if not filename.endswith('.mp3'):
                    filename += '.mp3'
        else:
            bot.send_message(message.chat.id, '❌ Неподдерживаемый тип. Отправьте MP3 или WAV.')
            return

        filename = sanitize_filename(filename)

        if not is_supported_upload(filename, mime_type):
            bot.send_message(message.chat.id, '❌ Пожалуйста, отправьте MP3 или WAV файл.')
            return

        # ---- download (with retries) ---------------------------------------
        raw = None
        last_err = None
        for attempt in range(1, 4):
            try:
                raw = tg.download_user_file(file_info.file_id)
                break
            except Exception as exc:
                last_err = exc
                logger.warning('Download attempt %d failed: %s', attempt, exc)
                time.sleep(2 * attempt)
        if raw is None:
            raise last_err or RuntimeError('download failed')

        user_folder = os.path.join(config.UPLOAD_FOLDER, f'user_{user_id}')
        os.makedirs(user_folder, exist_ok=True)
        filepath = os.path.join(user_folder, filename)
        with open(filepath, 'wb') as fh:
            fh.write(raw)

        # ---- WAV -> best MP3 ------------------------------------------------
        if filename.lower().endswith('.wav'):
            mp3_name = filename[:-4] + '.mp3'
            mp3_path = os.path.join(user_folder, mp3_name)
            try:
                convert_wav_to_mp3(filepath, mp3_path)
                os.remove(filepath)
                filepath, filename = mp3_path, mp3_name
            except Exception as exc:
                os.remove(filepath)
                bot.send_message(message.chat.id, f'❌ Ошибка конвертации: {exc}')
                return

        # ---- metadata + history ---------------------------------------------
        try:
            meta = extract_metadata(filepath)
        except Exception as exc:
            logger.error('Metadata extraction failed: %s', exc)
            meta = {'title': '', 'artist': '', 'album': '', 'year': '', 'genre': ''}

        database.add_user_file(
            user_id,
            filename,
            os.path.getsize(filepath),
            database.now_iso(),
            cover_data=meta.get('cover'),
            track_info={
                'title': meta.get('title'),
                'artist': meta.get('artist'),
                'album': meta.get('album'),
                'year': meta.get('year'),
                'genre': meta.get('genre'),
            },
        )

        title = meta.get('title') or filename.rsplit('.', 1)[0]
        artist = meta.get('artist') or 'Не указан'

        kb = None
        try:
            tg.send_web_app_button(
                user_id,
                f'✅ <b>Файл загружен и сохранен!</b>\n\n'
                f'📁 <b>Файл:</b> {filename}\n'
                f'🎵 <b>Название:</b> {title}\n'
                f'👤 <b>Исполнитель:</b> {artist}\n\n'
                f'Нажмите кнопку ниже, чтобы отредактировать метаданные!',
                button_text='🎵 Открыть для редактирования',
            )
        except Exception as exc:
            logger.error('Could not send confirmation to %s: %s', user_id, exc)

    except Exception as exc:
        logger.error('Error handling bot upload: %s', exc)
        logger.error(traceback.format_exc())
        try:
            bot.send_message(message.chat.id, f'❌ Ошибка при обработке файла: {exc}')
        except Exception:
            pass