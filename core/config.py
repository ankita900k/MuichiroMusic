"""Centralized runtime configuration loaded from environment variables."""

import os
from dotenv import load_dotenv

# Load local environment before database or client modules read env vars.
load_dotenv()

BOT_TOKEN = os.getenv("BOT_TOKEN")
API_KEY = os.getenv("API_KEY")  # OpenWeatherMap API

# Keep secrets in Render/local environment variables. Never hard-code API keys.
GROQ_API_KEY = os.getenv("GROQ_API_KEY", "")

# Telegram MTProto assistant credentials (voice chat / member lookup)
API_ID = os.environ.get("API_ID")
API_HASH = os.environ.get("API_HASH")
SESSION_STRING = os.environ.get("SESSION_STRING")

# Bot owner metadata
OWNER_ID = 6608396796
OWNER_NAME = "NyxLuciferX02"
