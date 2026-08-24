"""Telegram Bot API integration.

Uses the self-hosted API server at telegram.ebalo.lol - fully compatible with
the official Bot API but reachable from RU without proxy/VPN and with 2 GB
file limits in both directions (https://telegram.ebalo.lol/docs).

Crucially, this module NEVER touches HTTP(S)_PROXY environment variables, so the
bot talks to the API server directly.
"""
import logging
import threading
import time

import telebot
import telebot.apihelper as apihelper
from telebot import types

import config

logger = logging.getLogger(__name__)

# Point telebot at the self-hosted API (no proxy needed).
apihelper.API_URL = config.TELEGRAM_BOT_API_URL
apihelper.FILE_URL = config.TELEGRAM_BOT_FILE_URL
apihelper.proxy = None


class Telegram:
    def __init__(self):
        self.bot = telebot.TeleBot(config.TELEGRAM_BOT_TOKEN, parse_mode='HTML')
        self._register_handlers()

    # ------------------------------------------------------------------ API
    def get_me(self):
        return self.bot.get_me()

    def send_message(self, chat_id, text, **kwargs):
        return self.bot.send_message(chat_id, text, **kwargs)

    def send_web_app_button(self, chat_id, text, button_text='🎵 Открыть для редактирования'):
        kb = types.InlineKeyboardMarkup()
        url = f"{config.SITE_BASE_URL.rstrip('/')}{config.BASE_PATH}?userid={chat_id}"
        kb.add(types.InlineKeyboardButton(text=button_text, web_app=types.WebAppInfo(url=url)))
        return self.bot.send_message(chat_id, text, reply_markup=kb, parse_mode='HTML')

    # ---------------------------------------------------------- file upload
    def download_user_file(self, file_id):
        """Download a user-sent file. Raises on failure, caller handles retries."""
        info = self.bot.get_file(file_id)
        return self.bot.download_file(info.file_path)

    # ------------------------------------------------------------------ send
    def send_audio_robust(self, chat_id, file_path, title, artist='', thumbnail=None):
        """Send an audio with thumbnail, retrying with exponential backoff.

        Also emits a 'upload_audio' chat action first so large transfers are
        visibly in progress and the message is not dropped as spam.
        """
        last_error = None
        for attempt in range(1, config.BOT_SEND_MAX_RETRIES + 1):
            try:
                self.bot.send_chat_action(chat_id, 'upload_audio')
                return self.bot.send_audio(
                    chat_id=chat_id,
                    audio=open(file_path, 'rb'),
                    title=title,
                    performer=artist or None,
                    thumbnail=thumbnail,
                    timeout=config.BOT_SEND_TIMEOUT,
                )
            except Exception as exc:
                last_error = exc
                logger.warning(
                    'send_audio attempt %d/%d failed for %s: %s',
                    attempt, config.BOT_SEND_MAX_RETRIES, file_path, exc,
                )
                if attempt < config.BOT_SEND_MAX_RETRIES:
                    time.sleep(config.BOT_SEND_RETRY_DELAY * (2 ** (attempt - 1)))
        raise last_error or RuntimeError('Telegram send failed')

    def send_document_robust(self, chat_id, file_path, caption='', thumbnail=None):
        last_error = None
        for attempt in range(1, config.BOT_SEND_MAX_RETRIES + 1):
            try:
                self.bot.send_chat_action(chat_id, 'upload_document')
                with open(file_path, 'rb') as fh:
                    return self.bot.send_document(
                        chat_id=chat_id,
                        document=fh,
                        caption=caption,
                        thumbnail=thumbnail,
                        timeout=config.BOT_SEND_TIMEOUT,
                    )
            except Exception as exc:
                last_error = exc
                logger.warning(
                    'send_document attempt %d/%d failed for %s: %s',
                    attempt, config.BOT_SEND_MAX_RETRIES, file_path, exc,
                )
                if attempt < config.BOT_SEND_MAX_RETRIES:
                    time.sleep(config.BOT_SEND_RETRY_DELAY * (2 ** (attempt - 1)))
        raise last_error or RuntimeError('Telegram send failed')

    # --------------------------------------------------------------- polling
    def start_polling_thread(self):
        def _loop():
            while True:
                try:
                    self.bot.remove_webhook()
                    self.bot.polling(
                        none_stop=True,
                        interval=0,
                        timeout=config.BOT_POLLING_TIMEOUT,
                        long_polling_timeout=config.BOT_POLLING_TIMEOUT,
                    )
                    logger.info('Polling exited normally, restarting...')
                except Exception as exc:
                    logger.error('Bot polling error: %s', exc)
                time.sleep(5)

        thread = threading.Thread(target=_loop, daemon=True, name='telegram-polling')
        thread.start()
        return thread

    # -------------------------------------------------------------- handlers
    def _register_handlers(self):
        bot = self.bot

        @bot.message_handler(commands=['start'])
        def on_start(message):
            try:
                welcome_text = (
                    '🎵 <b>MP3 Tag Editor</b>\n\n'
                    '<b>Русский:</b>\n'
                    'Редактируйте метаданные аудио прямо в Telegram! '
                    'Загружайте треки (MP3 или WAV), меняйте названия, исполнителей, '
                    'альбомы, добавляйте обложки и получайте готовые файлы. '
                    'WAV конвертируется в MP3 320kbps — максимальное качество.\n\n'
                    '<b>English:</b>\n'
                    'Edit your audio metadata right in Telegram! Upload MP3 or WAV, '
                    'edit tags, add cover art and get the finished file back. '
                    'WAV is converted to best-quality 320kbps MP3.\n\n'
                    '<b>✨ Features:</b>\n'
                    '• MP3 & WAV upload\n'
                    '• WAV → MP3 320kbps\n'
                    '• Edit tags & cover art\n'
                    '• Square cover cropping for any device\n'
                    '• Play tracks in the app\n'
                    '• Instant delivery back to Telegram\n\n'
                    'Нажмите кнопку ниже, чтобы начать! 👇'
                )
                self.send_web_app_button(
                    message.chat.id,
                    welcome_text,
                    button_text='🎵 Открыть MP3 Редактор',
                )
            except Exception as exc:
                logger.error('on_start error: %s', exc)
                try:
                    bot.send_message(message.chat.id, '❌ Ошибка. Попробуйте позже.')
                except Exception:
                    pass

        @bot.message_handler(content_types=['document', 'audio'])
        def on_file(message):
            from bot_handlers import handle_bot_upload  # avoid circular import
            handle_bot_upload(self, message)


telegram = Telegram()