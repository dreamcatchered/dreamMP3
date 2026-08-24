# dreamMP3

MP3 metadata tag editor web app. Upload tracks, edit tags (title, artist, album, year, genre, cover art) and download back — right in the browser. Telegram bot for quick access. Now with an open REST API.

## Features

- Batch MP3 upload (WAV is auto-converted to 320 kbps MP3)
- Edit ID3 tags: title, artist, album, year, genre
- Cover art upload, square crop and embed
- Download edited files
- Telegram bot interface
- **Public REST API v1** for one-shot tag editing

## Stack

![Python](https://img.shields.io/badge/Python-3776AB?style=flat&logo=python&logoColor=white)
![Flask](https://img.shields.io/badge/Flask-000000?style=flat&logo=flask&logoColor=white)
![JavaScript](https://img.shields.io/badge/JavaScript-F7DF1E?style=flat&logo=javascript&logoColor=black)
![SQLite](https://img.shields.io/badge/SQLite-003B57?style=flat&logo=sqlite&logoColor=white)

## Setup

```bash
pip install -r requirements.txt
```

Set environment variables:
```env
TELEGRAM_BOT_TOKEN=your_bot_token
# Optional overrides:
TELEGRAM_API_BASE=https://api.telegram.org
SITE_BASE_URL=https://your-domain.example
APP_PORT=5023
MP3_BITRATE=320k
FFMPEG_BINARY=ffmpeg
```

```bash
python app.py
```

Requires `ffmpeg` on PATH for WAV conversion. The app needs a self-hosted or official Telegram Bot API endpoint; if the token/base URL are not configured, the web UI and API still work — only Telegram delivery is unavailable at startup.

## Architecture

The app was refactored from a monolith into blueprints:

| Module | Purpose |
|---|---|
| `app.py` | Flask app factory: CORS, ProxyFix, blueprint wiring, restart guard |
| `routes/pages.py` | Web UI page, anonymous user bootstrap (`/api/get-user-id`), health check |
| `routes/files.py` | Per-user file listing / load / delete / play |
| `routes/uploads.py` | Upload, save (tags + cover), send-to-Telegram |
| `routes/public_api.py` | **Open API v1** — ephemeral tracks |
| `temp_store.py` | In-memory token index + TTL sweeper for temp API files |
| `telegram_service.py` | Bot API client with retry/backoff, polling thread |
| `bot_handlers.py` | Telegram message handlers |

---

# Public API v1

Base URL: the deployment root (e.g. `https://mp3.example.com`). All endpoints are under `/api/v1`.

An interactive documentation page is served at **`GET /api/v1/docs`**.

## Concepts

- **No authentication.** The API is open; abuse protection is delegated to the reverse proxy.
- **Ephemeral storage.** Uploaded tracks live in a temp folder for a limited time (`PUBLIC_TRACK_TTL`, default **1 hour**, refreshed on every successful operation). A background sweeper deletes expired files. Nothing is stored long-term.
- **Capacity cap.** At most `PUBLIC_TRACK_MAX_FILES` (default 2000) concurrent temp tracks; new uploads return `503` when full.
- **Formats.** MP3 uploads pass through untouched; WAV uploads are converted to 320 kbps MP3 automatically.
- **CORS** is enabled for all origins; all errors are returned as JSON `{"error": "..."}`.

## Endpoints

### `POST /api/v1/tracks` — create a temp track

Multipart form:

| Field | Type | Required | Description |
|---|---|---|---|
| `file` | file | yes | MP3 or WAV audio file (max 100 MB request body) |
| `title`, `artist`, `album`, `year`, `genre` | form fields | no | Tags applied immediately after upload |
| `cover` | file | no | Cover image (max 10 MB), square-cropped and embedded |

```bash
curl -X POST https://mp3.example.com/api/v1/tracks \
  -F "file=@song.mp3" \
  -F "title=My Song" -F "artist=Me"
```

Response `201 Created`:

```json
{
  "token": "9f8e7d6c5b4a3f2e1d0c9b8a7f6e5d4c",
  "filename": "song.mp3",
  "metadata": { "title": "My Song", "artist": "Me", "album": "", "year": "", "genre": "" },
  "cover": null,
  "download_url": "/api/v1/tracks/9f8e.../download",
  "ttl_seconds": 3600
}
```

Errors: `400` missing/invalid file type, `503` temp storage full, `500` internal error.

### `GET /api/v1/tracks/<token>` — read track metadata

Returns the same payload as above with current tags. `cover` is a base64 JPEG data URI when present. `404` if unknown/expired.

### `PUT /api/v1/tracks/<token>` — update tags / cover

Same form fields as create (`title`, `artist`, `album`, `year`, `genre`, optional `cover` file). Overwrites the stored tags; resets the TTL clock. Returns the updated payload.

```bash
curl -X PUT https://mp3.example.com/api/v1/tracks/<token> \
  -F "title=New Title" -F "year=2026" -F "cover=@art.jpg"
```

### `GET /api/v1/tracks/<token>/download` — download the edited file

Streams the MP3 as `audio/mpeg` attachment. `404` if unknown/expired.

### `DELETE /api/v1/tracks/<token>` — delete immediately

Removes the file from disk right away. Returns `{"success": true}` or `404`.

### `GET /api/v1/docs` — human-readable docs page

HTML reference rendered by the app itself.

## Example workflow

```bash
BASE=https://mp3.example.com

# 1. Upload + initial tags
TOKEN=$(curl -s -X POST $BASE/api/v1/tracks -F "file=@song.wav" -F "artist=Dream" | jq -r .token)

# 2. Fix tags, embed cover
curl -s -X PUT $BASE/api/v1/tracks/$TOKEN -F "title=Final" -F "cover=@cover.jpg" > /dev/null

# 3. Download result
curl -sOJ $BASE/api/v1/tracks/$TOKEN/download

# 4. Clean up (optional — TTL does it anyway)
curl -s -X DELETE $BASE/api/v1/tracks/$TOKEN
```

## App-facing endpoints (web UI / bot)

These back the browser UI and Telegram mini-app; they identify users via a `userid` parameter (anonymous cookie-based id from `GET /api/get-user-id`, or a Telegram chat id):

| Endpoint | Method | Description |
|---|---|---|
| `/upload` | POST | Multipart upload to a user's library (form: `userid`, `file`) |
| `/save` | POST | Apply tags/rename/cover, returns edited MP3 |
| `/api/files` | GET | List user's files (`?userid=`) |
| `/api/load-file` | GET | Read tags of one file (`?userid=&filename=`) |
| `/api/delete-file` | DELETE | Remove a file from the library |
| `/api/play-file` | GET | Stream a file (range requests supported) |
| `/api/file-exists` | GET | Existence probe |
| `/api/send-to-telegram` | GET/POST | Deliver a saved file to the user's chat |
| `/api/get-user-id` | GET | Issue/read anonymous user id cookie |
| `/api/health` | GET | Health check (verifies DB connectivity) |

## Contact

Telegram: [@dreamcatch_r](https://t.me/dreamcatch_r)

---

# dreamMP3 (RU)

Веб-приложение — редактор MP3-тегов. Загружайте треки, редактируйте теги
(название, исполнитель, альбом, год, жанр, обложка) и скачивайте обратно —
прямо в браузере. Telegram-бот для быстрого доступа. Теперь с открытым REST API.

## Возможности

- Пакетная загрузка MP3 (WAV автоматически конвертируется в MP3 320 кбит/с)
- Редактирование ID3-тегов: название, исполнитель, альбом, год, жанр
- Загрузка обложки, квадратная обрезка и встраивание
- Скачивание отредактированных файлов
- Интерфейс через Telegram-бота
- **Публичный REST API v1** для разового редактирования тегов

## Стек

![Python](https://img.shields.io/badge/Python-3776AB?style=flat&logo=python&logoColor=white)
![Flask](https://img.shields.io/badge/Flask-000000?style=flat&logo=flask&logoColor=white)
![JavaScript](https://img.shields.io/badge/JavaScript-F7DF1E?style=flat&logo=javascript&logoColor=black)
![SQLite](https://img.shields.io/badge/SQLite-003B57?style=flat&logo=sqlite&logoColor=white)

## Установка

```bash
pip install -r requirements.txt
```

Задайте переменные окружения:
```env
TELEGRAM_BOT_TOKEN=your_bot_token
# Опциональные переопределения:
TELEGRAM_API_BASE=https://api.telegram.org
SITE_BASE_URL=https://your-domain.example
APP_PORT=5023
MP3_BITRATE=320k
FFMPEG_BINARY=ffmpeg
```

```bash
python app.py
```

Для конвертации WAV требуется `ffmpeg` в PATH. Приложению нужен собственный
или официальный эндпоинт Telegram Bot API; если токен/базовый URL не настроены,
веб-интерфейс и API всё равно работают — при запуске недоступна только отправка
в Telegram.

## Архитектура

Приложение было переработано из монолита в blueprint'ы:

| Модуль | Назначение |
|---|---|
| `app.py` | Фабрика Flask-приложения: CORS, ProxyFix, подключение blueprint'ов, защита от повторного запуска |
| `routes/pages.py` | Страница веб-интерфейса, анонимная инициализация пользователя (`/api/get-user-id`), health check |
| `routes/files.py` | Список / загрузка / удаление / воспроизведение файлов пользователя |
| `routes/uploads.py` | Загрузка, сохранение (теги + обложка), отправка в Telegram |
| `routes/public_api.py` | **Открытый API v1** — временные треки |
| `temp_store.py` | Индекс токенов в памяти + очистка устаревших временных файлов по TTL |
| `telegram_service.py` | Клиент Bot API с retry/backoff и потоком polling'а |
| `bot_handlers.py` | Обработчики сообщений Telegram |

---

# Публичный API v1 (RU)

Базовый URL: корень развёртывания (например `https://mp3.example.com`).
Все эндпоинты находятся под `/api/v1`.

Интерактивная страница документации доступна на **`GET /api/v1/docs`**.

## Концепты

- **Без аутентификации.** API открыт; защита от злоупотреблений делегирована
  обратному прокси.
- **Эфемерное хранилище.** Загруженные треки живут во временной папке
  ограниченное время (`PUBLIC_TRACK_TTL`, по умолчанию **1 час**, обновляется
  при каждой успешной операции). Фоновый процесс удаляет просроченные файлы.
  Долговременно ничего не хранится.
- **Ограничение ёмкости.** Не более `PUBLIC_TRACK_MAX_FILES` (по умолчанию 2000)
  одновременных временных треков; при заполнении новые загрузки возвращают
  `503`.
- **Форматы.** MP3 сохраняются как есть; WAV автоматически конвертируются
  в MP3 320 кбит/с.
- **CORS** включён для всех источников; все ошибки возвращаются как JSON
  `{"error": "..."}`.

## Эндпоинты

### `POST /api/v1/tracks` — создать временный трек

Multipart-форма:

| Поле | Тип | Обязательно | Описание |
|---|---|---|---|
| `file` | файл | да | Аудиофайл MP3 или WAV (тело запроса до 100 МБ) |
| `title`, `artist`, `album`, `year`, `genre` | поля формы | нет | Теги, применяемые сразу после загрузки |
| `cover` | файл | нет | Изображение обложки (до 10 МБ), квадратная обрезка и встраивание |

```bash
curl -X POST https://mp3.example.com/api/v1/tracks \
  -F "file=@song.mp3" \
  -F "title=My Song" -F "artist=Me"
```

Ответ `201 Created`:

```json
{
  "token": "9f8e7d6c5b4a3f2e1d0c9b8a7f6e5d4c",
  "filename": "song.mp3",
  "metadata": { "title": "My Song", "artist": "Me", "album": "", "year": "", "genre": "" },
  "cover": null,
  "download_url": "/api/v1/tracks/9f8e.../download",
  "ttl_seconds": 3600
}
```

Ошибки: `400` — отсутствие/неверный тип файла, `503` — временное хранилище
заполнено, `500` — внутренняя ошибка.

### `GET /api/v1/tracks/<token>` — прочитать метаданные трека

Возвращает тот же payload, что и выше, с текущими тегами. `cover` — data URI
base64 JPEG, если обложка есть. `404`, если токен неизвестен или истёк.

### `PUT /api/v1/tracks/<token>` — обновить теги / обложку

Те же поля формы, что и при создании (`title`, `artist`, `album`, `year`,
`genre`, опционально файл `cover`). Перезаписывает сохранённые теги; сбрасывает
таймер TTL. Возвращает обновлённый payload.

```bash
curl -X PUT https://mp3.example.com/api/v1/tracks/<token> \
  -F "title=New Title" -F "year=2026" -F "cover=@art.jpg"
```

### `GET /api/v1/tracks/<token>/download` — скачать отредактированный файл

Отдаёт MP3 как вложение `audio/mpeg`. `404`, если токен неизвестен или истёк.

### `DELETE /api/v1/tracks/<token>` — удалить немедленно

Сразу удаляет файл с диска. Возвращает `{"success": true}` или `404`.

### `GET /api/v1/docs` — человекочитаемая страница документации

HTML-справочник, отрисованный самим приложением.

## Пример рабочего процесса

```bash
BASE=https://mp3.example.com

# 1. Загрузка + первичные теги
TOKEN=$(curl -s -X POST $BASE/api/v1/tracks -F "file=@song.wav" -F "artist=Dream" | jq -r .token)

# 2. Исправить теги, встроить обложку
curl -s -X PUT $BASE/api/v1/tracks/$TOKEN -F "title=Final" -F "cover=@cover.jpg" > /dev/null

# 3. Скачать результат
curl -sOJ $BASE/api/v1/tracks/$TOKEN/download

# 4. Удалить (опционально — TTL сделает это сам)
curl -s -X DELETE $BASE/api/v1/tracks/$TOKEN
```

## Эндпоинты для приложения (веб-интерфейс / бот)

Они обслуживают браузерный UI и мини-приложение Telegram; пользователи
идентифицируются параметром `userid` (анонимный cookie-based id из
`GET /api/get-user-id` либо id чата Telegram):

| Эндпоинт | Метод | Описание |
|---|---|---|
| `/upload` | POST | Multipart-загрузка в библиотеку пользователя (форма: `userid`, `file`) |
| `/save` | POST | Применить теги/переименование/обложку, возвращает готовый MP3 |
| `/api/files` | GET | Список файлов пользователя (`?userid=`) |
| `/api/load-file` | GET | Прочитать теги одного файла (`?userid=&filename=`) |
| `/api/delete-file` | DELETE | Удалить файл из библиотеки |
| `/api/play-file` | GET | Стриминг файла (поддерживаются range-запросы) |
| `/api/file-exists` | GET | Проверка существования |
| `/api/send-to-telegram` | GET/POST | Отправить сохранённый файл в чат пользователя |
| `/api/get-user-id` | GET | Выдать/прочитать cookie с анонимным user id |
| `/api/health` | GET | Health check (проверяет доступность БД) |

## Контакты

Telegram: [@dreamcatch_r](https://t.me/dreamcatch_r)
