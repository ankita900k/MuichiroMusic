import asyncio
from contextlib import asynccontextmanager
from .models import PlayerState, Track


class PlayerManager:
    def __init__(self):
        self.players: dict[int, PlayerState] = {}
        self.locks: dict[int, asyncio.Lock] = {}
        self.ui_locks: dict[int, asyncio.Lock] = {}

    def get(self, chat_id: int) -> PlayerState:
        return self.players.setdefault(chat_id, PlayerState())

    def lock(self, chat_id: int) -> asyncio.Lock:
        return self.locks.setdefault(chat_id, asyncio.Lock())

    def ui_lock(self, chat_id: int) -> asyncio.Lock:
        return self.ui_locks.setdefault(chat_id, asyncio.Lock())

    @asynccontextmanager
    async def locked(self, chat_id: int):
        lock = self.lock(chat_id)
        async with lock:
            yield self.get(chat_id)

    def enqueue(self, chat_id: int, track: Track) -> int:
        state = self.get(chat_id)
        state.queue.append(track)
        return len(state.queue)

    def pop_next(self, chat_id: int) -> Track | None:
        state = self.get(chat_id)
        return state.queue.pop(0) if state.queue else None

    def clear(self, chat_id: int):
        self.get(chat_id).queue.clear()

    def active_chats(self):
        return list(self.players.keys())

    def active_media_paths(self) -> set[str]:
        """Return all media paths currently referenced by active or queued tracks."""
        paths: set[str] = set()
        for state in self.players.values():
            if state.playback_path:
                paths.add(state.playback_path)
            if state.current and state.current.media_path:
                paths.add(state.current.media_path)
            for track in state.queue:
                if track.media_path:
                    paths.add(track.media_path)
        return paths

    def remove_if_idle(self, chat_id: int) -> bool:
        """Evict PlayerState and unlocked locks once a chat is idle."""
        state = self.players.get(chat_id)
        if state is None:
            return False
        if state.current or state.queue or state.transition:
            return False
        if state.ui_task and not state.ui_task.done():
            return False
        if state.preload_task and not state.preload_task.done():
            return False
        self.players.pop(chat_id, None)
        lock = self.locks.get(chat_id)
        if lock is not None and not lock.locked():
            self.locks.pop(chat_id, None)
        ui_lock = self.ui_locks.get(chat_id)
        if ui_lock is not None and not ui_lock.locked():
            self.ui_locks.pop(chat_id, None)
        return True

    def cleanup_idle_chats(self) -> int:
        """Remove all idle chat entries to prevent unbounded memory growth."""
        removed = 0
        for chat_id in list(self.players.keys()):
            if self.remove_if_idle(chat_id):
                removed += 1
        return removed


player_manager = PlayerManager()
