# 🌫️ MuichiroXMusic

An all-in-one **Telegram Music, AI, Group Management, and Multiplayer Games Bot** built with `python-telegram-bot`, `FastAPI`, `Pyrogram`, and `py-tgcalls` — complete with a **PostgreSQL (Neon)** backend, **512 MB Render-tuned RAM manager**, **Owner Control Room**, and a **Muichiro HQ** web monitoring & analytics dashboard.

---

## ✨ Key Features

### 🎵 Voice Chat Music & Smart AutoPlay
- **Group Voice Chat Streaming**: Stream audio (`/play`) and video (`/vplay`) directly into Telegram group voice chats via `Pyrogram` + `py-tgcalls` with `FFmpeg`.
- **Media Downloads**: Download tracks as MP3 audio (`/audio`) or MP4 video (`/video`) powered by the Annie music provider.
- **Queue & Playback Controls**: `/now`, `/queue`, `/pause`, `/resume`, `/skip`, `/loop`, `/stop`.
- **Smart AutoPlay**: `/autoplay` suggests similar tracks using **Groq AI**, with fallbacks to **MusicAPI**, **YouTube Data API**, and `yt-dlp`.
- **Favourites & Custom Artwork**: Save up to 10 favourite tracks per user (`/fav`, `/playfav`, `/delfav`) and enjoy generated Muichiro-themed now-playing cards.
- **Global Provider Persistence**: Owner can check/set the active music provider with `/musicconnection` (persisted in PostgreSQL).

### 🤖 AI Chat, Math/Study Solver & Translation
- **Conversational AI**: Contextual group/private AI chat powered by **Groq**, with customizable personalities (`/personality`), moods (`/mood`), and history reset (`/creset`).
- **AI Solver**: `/solve` for step-by-step problem solving with clean math formatting.
- **Translator**: `/tr` for multi-language text translation.

### 🛡️ Group Management & Moderation
- **Moderation**: `/ban`, `/unban`, `/mute`, `/unmute`, `/promote`, `/demote`, `/admins`.
- **Member & Mention Tools**: `/tagall`, `/stoptag`, `/zombies` (scan and remove deleted accounts), `/id`, `/userid`.
- **Custom & Default Welcome Cards**: `/welcome`, `/setwelcome` with generated Muichiro welcome artwork displaying member Name, Username, and User ID.
- **Activity Leaderboard**: `/awards` tracks and ranks active group members.

### 🎮 Multiplayer Games & Demon Slayer Hunt
- **Inline UNO**: Full UNO engine with custom sticker themes (`classic`, `colorblind`, `minimalist`, `nomercy`) — `/uno`, `/unojoin`, `/unoleave`, `/unostart`, `/unosettings`, `/unostats`, `/unorules`.
- **Board & Party Games** (PvP & vs Bot):
  - **Tic-Tac-Toe**: `/ttt`, `/tttbot`, `/endtttbot`
  - **Rock-Paper-Scissors**: `/rps`, `/endrps`, `/rpsbot`, `/endrpsbot`
  - **Connect 4**: `/connect4`, `/endconnect4`, `/connect4bot`, `/endconnect4bot`
  - **Mystery Word Game**: `/mystery`, `/guess`, `/reveal`
- **Demon Slayer Hunt**: Periodic character spawns in groups with catching (`/g`), economy (`/balance`, `/store`, `/buy`), inventory & badges (`/inventory`, `/equipbadge`, `/profile`), and leaderboards (`/top5`, `/huntstats`).

### 🛠️ Utilities
- `/start`, `/help` — Interactive, button-driven inline menu system.
- `/font` — Stylish Unicode font converter.
- `/weather` — City weather lookup via OpenWeatherMap.
- `/ping` — Latency, uptime, and live RAM usage.
- `/time` — Current IST & UTC time.

### 👑 Owner Control Room & Muichiro HQ Web Dashboard
- **In-Telegram Control Room (`/control` / `/controlroom`)**: Live telemetry (RAM, temp files, DB counts, active VCs), manual RAM trim, temp cleanup, maintenance mode toggle, reaction toggles, and default AutoPlay switch.
- **Admin Broadcast & Stats**: `/sendall`, `/users`, `/groups`.
- **Web Monitoring Dashboard (`/`)**: Protected by HTTP Basic Auth with separate `owner` and read-only `viewer` roles. Displays Music Logs, Bot Activity & Health, and Application Logs backed by SQLite.
- **Owner HQ (`/owner`)**: Pulse score, music intelligence, error detective, audit trail, runtime diagnostics, JSON/CSV log export, SQLite integrity check, and database backup download.

---

## 🧰 Tech Stack

| Layer | Technologies |
| :--- | :--- |
| **Bot Framework** | `python-telegram-bot` (v22.8, webhook mode) |
| **Web & API** | `FastAPI`, `Uvicorn` |
| **Voice Chat & Media** | `Pyrogram`, `TgCrypto`, `py-tgcalls` (v2.2.0), `yt-dlp`, `FFmpeg`, `Pillow` |
| **AI & Metadata** | `Groq` SDK, YouTube Data API v3, OpenWeatherMap, Annie API |
| **Databases** | **PostgreSQL** (Neon / `psycopg2-binary`) + **SQLite** (monitoring & emergency journal) |
| **Runtime** | Python 3.13 (`Dockerfile` & `render.yaml` configured for 512 MB containers) |

---

## 📁 Project Structure

See [PROJECT_STRUCTURE.md](PROJECT_STRUCTURE.md) for the full module breakdown.

```text
├── bot.py                 # Telegram Application setup & handler registration
├── webhook.py             # FastAPI webhook server, health checks & monitor UI
├── core/                  # Config, Neon DB, RAM manager, monitoring, UI polish
├── handlers/              # Modular Telegram command & callback handlers
├── music/                 # Annie provider, AutoPlay, downloader, queue, voice chat
├── games/                 # UNO (with themes), Tic-Tac-Toe, RPS, Connect 4
├── features/              # Demon Slayer Hunt engine & commands
├── event_handlers/        # Welcome cards & group membership events
├── dashboard/             # Owner HQ web dashboard & API routes
├── prompts/               # AI system prompts, personalities, moods & filters
├── assets/                # Media templates & Demon Slayer character images
├── docs/                  # Setup, recovery, and monitoring notes
├── Dockerfile             # Python 3.13-slim container with FFmpeg & fonts
├── render.yaml            # Render Web Service blueprint (512 MB tuned)
└── requirements.txt       # Python dependencies
```

---

## ⚙️ Environment Variables

Create a `.env` file locally (never commit `.env` or secrets to GitHub) or configure these in your hosting dashboard (e.g. Render):

### Core Bot & Database
| Variable | Required | Description |
| :--- | :---: | :--- |
| `BOT_TOKEN` | ✅ | Telegram Bot API token from `@BotFather` |
| `NEON_DATABASE_URL` | ✅ | PostgreSQL connection string (`DATABASE_URL` / `POSTGRES_URL` also supported) |
| `WEBHOOK_URL` | ✅ | Public HTTPS URL for Telegram webhooks (falls back to `RENDER_EXTERNAL_URL`) |
| `WEBHOOK_SECRET` | ⬜ | Secret token header to verify incoming `/telegram` webhook requests |

### Voice Chat & Music
| Variable | Required | Description |
| :--- | :---: | :--- |
| `API_ID` | ✅ | Telegram MTProto API ID for the VC assistant |
| `API_HASH` | ✅ | Telegram MTProto API Hash for the VC assistant |
| `SESSION_STRING` | ✅ | Pyrogram session string for the VC assistant account |
| `ANNIE_API_KEY` | ✅ | API key for the Annie music provider (`ANNIE_BASE_URL` defaults to `https://api.alonexraj.shop`) |
| `YOUTUBE_API_KEY` | ⬜ | YouTube Data API v3 key for rich metadata (`YOUTUBE_REGION_CODE`, `YOUTUBE_RELEVANCE_LANGUAGE` optional) |
| `YTDLP_COOKIE_FILE` | ⬜ | Path to cookies file if needed for `yt-dlp` fallback |

### AI & Utilities
| Variable | Required | Description |
| :--- | :---: | :--- |
| `GROQ_API_KEY` | ✅ | Groq API key for AI chat, `/solve`, and smart AutoPlay |
| `GROQ_AUTOPLAY_MODEL` | ⬜ | Groq model used for AutoPlay suggestions (default in `render.yaml`: `openai/gpt-oss-120b`) |
| `API_KEY` | ⬜ | OpenWeatherMap API key for `/weather` |

### Monitoring Dashboard & RAM Tuning
| Variable | Required | Description |
| :--- | :---: | :--- |
| `MONITOR_OWNER_USERNAME` | ✅ | Private owner username for `/` and `/owner` web dashboards |
| `MONITOR_OWNER_PASSWORD` | ✅ | Strong private password for the owner web account |
| `MONITOR_VIEWER_USERNAME` | ⬜ | Optional read-only monitoring username |
| `MONITOR_VIEWER_PASSWORD` | ⬜ | Password for the read-only viewer account |
| `MONITOR_DB_PATH` | ⬜ | SQLite path (default `monitor_logs.sqlite3`; use `/var/data/muichiro_monitor.sqlite3` on a persistent disk) |
| `MONITOR_MAX_ENTRIES` | ⬜ | Max stored log entries (default `1000`, max `20000`) |
| `KEEPALIVE_URL` | ⬜ | Optional service URL for free-tier keep-alive pings (`KEEPALIVE_INTERVAL` default `600`s) |
| `RAM_LIMIT_MB` | ⬜ | Container RAM budget (default `512`; paired with `RAM_SOFT_TRIM_MB`, `RAM_WARN_MB`, `RAM_CRITICAL_MB`) |

> See [.env.monitoring.example](.env.monitoring.example) and [docs/MONITORING_SETUP.txt](docs/MONITORING_SETUP.txt) for additional monitoring details.

---

## 🚀 Getting Started

### 1. Local Development

> **Prerequisites:** Python 3.13+, `ffmpeg` installed on `PATH`, and a PostgreSQL database (e.g., Neon).

```bash
# Clone the repository
git clone <your-repo-url>
cd main_project

# Create and activate a virtual environment
python -m venv .venv
source .venv/bin/activate  # On Windows: .venv\Scripts\activate

# Install dependencies
pip install -r requirements.txt

# Configure your .env file, then run the FastAPI + webhook service
uvicorn webhook:app --host 0.0.0.0 --port 8000
```

Run commands from the repository root so relative `assets/` paths resolve properly.

### 2. Deploy on Render (Docker)

This repository includes a ready-to-use [Dockerfile](Dockerfile) and [render.yaml](render.yaml) tuned for Render's 512 MB free tier (`MALLOC_ARENA_MAX=2`, single worker, memory watchdog, and `/health` check):

1. Push the repository to GitHub.
2. Create a new **Blueprint** or **Web Service** on Render connected to the repo.
3. Set all required secret environment variables (`BOT_TOKEN`, `NEON_DATABASE_URL`, `API_ID`, `API_HASH`, `SESSION_STRING`, `ANNIE_API_KEY`, `GROQ_API_KEY`, `MONITOR_OWNER_USERNAME`, `MONITOR_OWNER_PASSWORD`, etc.).
4. *(Optional)* Mount a persistent disk at `/var/data` and set `MONITOR_DB_PATH=/var/data/muichiro_monitor.sqlite3` to retain SQLite logs across redeploys.

---

## 🌐 Web & Health Endpoints

| Endpoint | Auth | Description |
| :--- | :---: | :--- |
| `GET /health` | Public | Basic service health check |
| `GET /health/database` | Public | PostgreSQL connectivity check |
| `POST /telegram` | Secret Header | Telegram bot webhook receiver |
| `GET /` | Basic Auth | Muichiro HQ Live Monitor UI |
| `GET /monitor/data` | Basic Auth | JSON log snapshot & RAM stats |
| `GET /monitor/ram` | Basic Auth | Current memory snapshot |
| `POST /monitor/ram/trim` | Owner Only | Trigger manual garbage collection & cache clear |
| `GET /monitor/export` | Owner Only | Export monitoring logs as JSON |
| `POST /monitor/clear` | Owner Only | Clear stored SQLite monitoring logs |
| `GET /owner` | Owner Only | Owner HQ Command Center UI |
| `GET /owner/api/integrity` | Owner Only | SQLite database integrity check |
| `GET /owner/api/backup` | Owner Only | Download SQLite monitoring backup |
| `GET /owner/api/export.csv` | Owner Only | Export monitoring logs as CSV |
