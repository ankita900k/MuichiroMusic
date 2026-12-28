import asyncio
import os
import tempfile
from urllib.parse import quote

import aiohttp

from core.ram_manager import (
    CHUNK_SIZE,
    DOWNLOAD_SEM,
    MAX_DOWNLOAD_BYTES,
    ensure_headroom_async,
    release_after_media,
)


class AnnieAPIError(RuntimeError):
    def __init__(self, status_code: int, retry_after: int | None = None):
        self.status_code = int(status_code)
        self.retry_after = retry_after
        message = f"Annie API returned HTTP {self.status_code}"
        if self.status_code == 429 and retry_after:
            message += f"; retry after {retry_after} seconds"
        super().__init__(message)


class AnnieAPI:
    def __init__(self):
        self.base = os.getenv(
            "ANNIE_BASE_URL",
            "https://api.alonexraj.shop",
        ).rstrip("/")
        self.api_key = os.getenv("ANNIE_API_KEY", "").strip()
        self.last_metadata = {}
        self._session: aiohttp.ClientSession | None = None
        self._session_lock = asyncio.Lock()

    async def _get_session(self) -> aiohttp.ClientSession:
        if self._session is not None and not self._session.closed:
            return self._session
        async with self._session_lock:
            if self._session is not None and not self._session.closed:
                return self._session
            connector = aiohttp.TCPConnector(
                limit=12,
                ttl_dns_cache=300,
                enable_cleanup_closed=True,
            )
            self._session = aiohttp.ClientSession(
                connector=connector,
                headers={"User-Agent": "MuichiroMusic/2.0"},
            )
            return self._session

    async def close_session(self) -> None:
        if self._session is not None and not self._session.closed:
            await self._session.close()
        self._session = None

    def _url(self, query: str, media_type: str = "audio"):
        api_key = (os.getenv("ANNIE_API_KEY") or self.api_key).strip()
        if not api_key:
            raise RuntimeError("ANNIE_API_KEY is not configured")
        return (
            f"{self.base}/download?url={quote(query, safe='')}"
            f"&type={media_type}"
            f"&api_key={quote(api_key, safe='')}"
        )

    def audio_url(self, query: str):
        return self._url(query, "audio")

    @staticmethod
    def _parse_retry_after(response) -> int | None:
        retry = response.headers.get("Retry-After")
        try:
            return int(retry) if retry else None
        except (TypeError, ValueError):
            return None

    async def prepare_audio(self, query: str):
        url = self.audio_url(query)
        timeout = aiohttp.ClientTimeout(
            total=300, connect=15, sock_read=60
        )

        await ensure_headroom_async("annie_audio")
        async with DOWNLOAD_SEM:
            try:
                session = await self._get_session()
                async with session.get(
                    url, allow_redirects=True, timeout=timeout
                ) as response:
                    if response.status >= 400:
                        raise AnnieAPIError(
                            response.status, self._parse_retry_after(response)
                        )
                    content_type = (
                        response.headers.get("Content-Type") or ""
                    ).lower()

                    if "json" in content_type:
                        payload = await response.json(content_type=None)
                        self.last_metadata = payload if isinstance(payload, dict) else {}
                        media_url = None
                        if isinstance(payload, dict):
                            for key in (
                                "url",
                                "download_url",
                                "audio_url",
                                "stream_url",
                                "link",
                            ):
                                value = payload.get(key)
                                if isinstance(value, str) and value.startswith(
                                    ("http://", "https://")
                                ):
                                    media_url = value
                                    break

                        if not media_url:
                            raise RuntimeError(
                                "Annie returned JSON without a playable audio URL"
                            )

                        async with session.get(
                            media_url, allow_redirects=True, timeout=timeout
                        ) as media:
                            if media.status >= 400:
                                raise AnnieAPIError(
                                    media.status, self._parse_retry_after(media)
                                )
                            return await self._save_response(media)

                    self.last_metadata = {}
                    return await self._save_response(response)
            finally:
                release_after_media("annie_audio")

    async def prepare_video(self, query: str):
        """Download a video file through Annie's video endpoint."""
        url = self._url(query, "video")
        timeout = aiohttp.ClientTimeout(total=600, connect=15, sock_read=90)
        await ensure_headroom_async("annie_video")
        async with DOWNLOAD_SEM:
            try:
                session = await self._get_session()
                async with session.get(
                    url, allow_redirects=True, timeout=timeout
                ) as response:
                    if response.status >= 400:
                        raise AnnieAPIError(
                            response.status, self._parse_retry_after(response)
                        )
                    content_type = (response.headers.get("Content-Type") or "").lower()
                    if "json" in content_type:
                        payload = await response.json(content_type=None)
                        self.last_metadata = payload if isinstance(payload, dict) else {}
                        media_url = None
                        if isinstance(payload, dict):
                            for key in ("url", "download_url", "video_url", "stream_url", "link"):
                                value = payload.get(key)
                                if isinstance(value, str) and value.startswith(("http://", "https://")):
                                    media_url = value
                                    break
                        if not media_url:
                            raise RuntimeError("Annie returned JSON without a playable video URL")
                        async with session.get(
                            media_url, allow_redirects=True, timeout=timeout
                        ) as media:
                            if media.status >= 400:
                                raise AnnieAPIError(
                                    media.status, self._parse_retry_after(media)
                                )
                            return await self._save_video_response(media)
                    self.last_metadata = {}
                    return await self._save_video_response(response)
            finally:
                release_after_media("annie_video")

    async def _save_video_response(self, response):
        fd, path = tempfile.mkstemp(prefix="muichiro_video_", suffix=".mp4")
        os.close(fd)
        written = 0
        try:
            with open(path, "wb") as output:
                async for chunk in response.content.iter_chunked(CHUNK_SIZE):
                    if chunk:
                        written += len(chunk)
                        if written > MAX_DOWNLOAD_BYTES:
                            raise RuntimeError("Annie video exceeds maximum allowed size")
                        output.write(chunk)
            if written < 1024:
                raise RuntimeError("Annie returned an empty video file")
            return path
        except Exception:
            try:
                os.remove(path)
            except OSError:
                pass
            raise

    async def _save_response(self, response):
        content_type = (
            response.headers.get("Content-Type") or ""
        ).lower()

        suffix = ".mp3"
        if "ogg" in content_type or "opus" in content_type:
            suffix = ".ogg"
        elif "m4a" in content_type or "mp4" in content_type:
            suffix = ".m4a"
        elif "webm" in content_type:
            suffix = ".webm"

        fd, path = tempfile.mkstemp(
            prefix="muichiro_music_", suffix=suffix
        )
        os.close(fd)
        written = 0

        try:
            with open(path, "wb") as output:
                async for chunk in response.content.iter_chunked(CHUNK_SIZE):
                    if chunk:
                        written += len(chunk)
                        if written > MAX_DOWNLOAD_BYTES:
                            raise RuntimeError("Annie audio exceeds maximum allowed size")
                        output.write(chunk)

            if written < 1024:
                raise RuntimeError("Annie returned an empty or corrupted audio file")

            return path
        except Exception:
            try:
                os.remove(path)
            except OSError:
                pass
            raise


annie = AnnieAPI()
