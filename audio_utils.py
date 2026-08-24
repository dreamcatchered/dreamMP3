"""Audio handling: tag extraction, WAV -> best-quality MP3 conversion,
tag writing, and cover art embedding/processing.

Quality guarantees:
  * Uploaded MP3s are never re-encoded - the original bitstream is kept intact.
  * Uploaded WAVs are encoded to MP3 at the highest spec bitrate (320 kbps)
    using a 32-bit float PCM pipeline so nothing is lossy-clipped on the way.
"""
import base64
import logging
import os
import re
import subprocess

from io import BytesIO

from mutagen.easyid3 import EasyID3
from mutagen.id3 import ID3, APIC, TIT2, TPE1, TALB, TDRC, TCON
from mutagen.mp3 import MP3
from PIL import Image

import config

logger = logging.getLogger(__name__)

ALLOWED_EXTENSIONS = ('.mp3', '.wav')
ALLOWED_AUDIO_TYPES = ('audio/mpeg', 'audio/wav', 'audio/x-wav', 'audio/x-pn-wav')


def sanitize_filename(filename):
    """Replace characters that are invalid on all common OSes."""
    name = re.sub(r'[<>:"/\\|?*]', '_', filename or '')
    return name.strip() or 'audio.mp3'


def is_supported_upload(filename, mime_type=''):
    name = (filename or '').lower()
    return name.endswith(ALLOWED_EXTENSIONS) or mime_type in ALLOWED_AUDIO_TYPES


# ---------------------------------------------------------------------------
# Audio metadata
# ---------------------------------------------------------------------------

def extract_metadata(filepath):
    """Return dict with title/artist/album/year/genre plus cover thumbnails."""
    audio = MP3(filepath, ID3=ID3)
    tags = EasyID3(filepath)

    def first(key):
        val = tags.get(key)
        return val[0] if val else ''

    return {
        'title': first('title'),
        'artist': first('artist'),
        'album': first('album'),
        'year': first('date'),
        'genre': first('genre'),
        'cover': _cover_data_url(filepath, config.HISTORY_COVER_SIZE, config.HISTORY_COVER_QUALITY),
        'cover_display': _cover_data_url(filepath, config.COVER_SIZE, config.COVER_JPEG_QUALITY),
    }


def extract_cover_data_url(filepath, size=config.HISTORY_COVER_SIZE, quality=config.HISTORY_COVER_QUALITY):
    """Return 'data:image/jpeg;base64,...' for embedding in <img src>. None if no cover."""
    data = _cover_data_url(filepath, size, quality)
    return f'data:image/jpeg;base64,{data}' if data else None


def _cover_data_url(filepath, size, quality):
    """Return raw base64 JPEG (square-cropped) from the first APIC frame, or None."""
    try:
        audio = MP3(filepath, ID3=ID3)
        if not audio.tags:
            return None
        for key in audio.tags.keys():
            if key.startswith('APIC:'):
                img = Image.open(BytesIO(audio.tags[key].data))
                square = _square_crop(img)
                square.thumbnail((size, size), Image.LANCZOS)
                if square.mode != 'RGB':
                    square = square.convert('RGB')
                buf = BytesIO()
                square.save(buf, format='JPEG', quality=quality)
                return base64.b64encode(buf.getvalue()).decode('ascii')
    except Exception as exc:
        logger.warning('Could not extract cover from %s: %s', filepath, exc)
    return None


def extract_cover_thumbnail(filepath):
    """Return a square JPEG BytesIO thumbnail for Telegram (or None)."""
    try:
        audio = MP3(filepath, ID3=ID3)
        if not audio.tags:
            return None
        for key in audio.tags.keys():
            if key.startswith('APIC:'):
                img = Image.open(BytesIO(audio.tags[key].data))
                square = _square_crop(img)
                square.thumbnail((config.COVER_THUMBNAIL_SIZE, config.COVER_THUMBNAIL_SIZE), Image.LANCZOS)
                if square.mode != 'RGB':
                    square = square.convert('RGB')
                buf = BytesIO()
                square.save(buf, format='JPEG', quality=config.COVER_THUMBNAIL_QUALITY)
                buf.seek(0)
                return buf
    except Exception as exc:
        logger.warning('Could not build thumbnail from %s: %s', filepath, exc)
    return None


def extract_title_artist(filepath):
    """Fallback title/artist read straight from the file."""
    audio = MP3(filepath, ID3=ID3)
    title, artist = '', ''
    if audio.tags:
        if 'TIT2' in audio.tags:
            title = str(audio.tags['TIT2'][0])
        if 'TPE1' in audio.tags:
            artist = str(audio.tags['TPE1'][0])
    return title, artist


# ---------------------------------------------------------------------------
# Conversion
# ---------------------------------------------------------------------------

def convert_wav_to_mp3(src_path, dst_path):
    """Convert WAV to the highest-quality MP3 (320 kbps CBR, the MP3 max)."""
    cmd = [
        config.FFMPEG_BINARY,
        '-y',
        '-i', src_path,
        '-vn',
        '-codec:a', 'libmp3lame',
        '-b:a', config.MP3_BITRATE,
        '-sample_fmt', config.FFMPEG_SAMPLE_FMT,
        dst_path,
    ]
    logger.info('Running ffmpeg: %s', ' '.join(cmd))
    try:
        result = subprocess.run(
            cmd, capture_output=True, text=True, timeout=900,
            creationflags=subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0
        )
    except subprocess.TimeoutExpired:
        logger.error('ffmpeg conversion timed out for %s', src_path)
        raise RuntimeError('Conversion timed out. Try a shorter file.')
    except FileNotFoundError:
        raise RuntimeError(
            'ffmpeg is not installed. Install ffmpeg or set FFMPEG_BINARY in config.py.'
        )
    if result.returncode != 0:
        logger.error('ffmpeg failed: %s', result.stderr)
        raise RuntimeError(f'Conversion failed: {(result.stderr or result.stdout)[:500]}')
    if not os.path.exists(dst_path) or os.path.getsize(dst_path) == 0:
        raise RuntimeError('Conversion produced an empty file.')


# ---------------------------------------------------------------------------
# Tag / cover writing
# ---------------------------------------------------------------------------

def save_tags(filepath, title, artist, album, year, genre):
    """Write ID3v2 tags with verification. Returns True when verified."""
    if not title and not artist and not album and not year and not genre:
        return True

    # EasyID3 first (most reliable for standard frames)
    try:
        tags = EasyID3(filepath)
        for tag in ['title', 'artist', 'album', 'date', 'genre']:
            if tag in tags:
                del tags[tag]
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

        if _verify_tags(filepath, title, artist, album, year, genre):
            logger.info('Tags saved via EasyID3: %s', title)
            return True
    except Exception as exc:
        logger.warning('EasyID3 path failed: %s', exc)

    # Direct ID3v2 fallback
    try:
        audio = MP3(filepath, ID3=ID3)
        if audio.tags is None:
            audio.add_tags()
        audio.tags.delall('TIT2')
        audio.tags.delall('TPE1')
        audio.tags.delall('TALB')
        audio.tags.delall('TDRC')
        audio.tags.delall('TCON')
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

        return _verify_tags(filepath, title, artist, album, year, genre)
    except Exception as exc:
        logger.error('Direct ID3 save failed: %s', exc)
        return False


def _verify_tags(filepath, title, artist, album, year, genre):
    try:
        tags = EasyID3(filepath)
        checks = [
            (title, 'title'), (artist, 'artist'), (album, 'album'),
            (year, 'date'), (genre, 'genre'),
        ]
        for expected, key in checks:
            if expected and (tags.get(key, [''])[0] != expected):
                logger.warning('Tag verification failed for %s', key)
                return False
        return True
    except Exception:
        return False


def set_cover(filepath, image_bytes):
    """Embed a square-cropped JPEG cover into the MP3. Returns True on success."""
    try:
        img = Image.open(BytesIO(image_bytes))
        square = _square_crop(img)
        square.thumbnail((config.COVER_SIZE, config.COVER_SIZE), Image.LANCZOS)
        if square.mode != 'RGB':
            square = square.convert('RGB')
        buf = BytesIO()
        square.save(buf, format='JPEG', quality=config.COVER_JPEG_QUALITY)
        cover_data = buf.getvalue()

        audio = MP3(filepath, ID3=ID3)
        if audio.tags is None:
            audio.add_tags()
        audio.tags.delall('APIC')
        audio.tags.add(APIC(encoding=3, mime='image/jpeg', type=3, desc='cover', data=cover_data))
        audio.save()
        return True
    except Exception as exc:
        logger.warning('Failed to embed cover into %s: %s', filepath, exc)
        return False


def _square_crop(img):
    """Crop the center square out of any image. No stretching, works for any aspect."""
    img = img.convert('RGB')
    w, h = img.size
    side = min(w, h)
    left = (w - side) // 2
    top = (h - side) // 2
    return img.crop((left, top, left + side, top + side))