Muichiro HQ monitoring + Owner Command Center patch.
See MONITORING_SETUP.txt and OWNER_HQ_UPGRADE.txt before installing.
Owner dashboard URL: /owner (requires owner credentials).
This patch does not replace music/voice.py.


MUICHIRO MUSIC PROVIDER
-----------------------
Set ANNIE_API_KEY in Render Environment to use the Annie music provider.
ANNIE_BASE_URL defaults to https://api.alonexraj.shop.

The bot owner can check/confirm the GLOBAL provider with:
/musicconnection annie
/musicconnection

The selected provider is stored in PostgreSQL (music_provider_settings), so it
survives bot restarts.

Provider routing:
- /play, /audio, /video, and /vplay use Annie.
- AutoPlay suggests similar songs using Groq AI (GROQ_API_KEY, optional
  GROQ_AUTOPLAY_MODEL), falling back to MusicAPI (if configured with an ISRC)
  and then YouTube Data API / yt-dlp search.

/video downloads and sends a video to the current chat. /vplay plays an Annie
video in the group's voice chat; use /stop to end it. The /audio command sends
a normal Telegram audio file.

YOUTUBE DATA API METADATA
-------------------------
Set YOUTUBE_API_KEY in Render Environment (or your local .env). The key is read
from the environment and must not be committed to GitHub. The YouTube Data API
is used only to enrich title, channel/artist, duration, and thumbnail metadata;
it does not download media and does not replace Annie. If the key is missing,
the API quota is exhausted, or the API request fails, yt-dlp metadata lookup
remains the fallback and music playback continues through Annie. Optional
localization: YOUTUBE_REGION_CODE=IN and YOUTUBE_RELEVANCE_LANGUAGE=en.

MUICHIRO WELCOME ARTWORK
------------------------
New members receive the generated Muichiro welcome card by default when no
custom welcome message/media has been configured. The image displays Name,
Username, and User ID. Existing custom /setwelcome settings remain supported.
