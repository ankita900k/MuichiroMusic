"""Core game state, timers, and registries for Muichiro Inline UNO."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from html import escape
from typing import Any

from telegram import InlineKeyboardButton, InlineKeyboardMarkup
from telegram.constants import ParseMode

from games.uno.db import ChatSettings
from games.uno.deck import Deck

TURN_TIMEOUT_SECONDS = 120
MINIMUM_PLAYERS = 2
STARTING_HAND_SIZE = 7
SAY_UNO_TIMEOUT_SECONDS = 5
NO_MERCY_MAX_CARDS = 25
DRAW_UNTIL_MATCH_CAP = 30

# Active games indexed by group chat_id, and reverse index by user_id
# (matching UnuRobot's `games` and `player_game` model).
games: dict[int, UnoGame] = {}
player_games: dict[int, UnoGame] = {}


def play_keyboard(label: str = "🎮 Play") -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        [[InlineKeyboardButton(label, switch_inline_query_current_chat="")]]
    )


def mention_html(user_id: int, name: str) -> str:
    return f'<a href="tg://user?id={user_id}">{escape(name or "Player")}</a>'


@dataclass
class UnoPlayer:
    id: int
    name: str
    cards: list[tuple[str, str]] = field(default_factory=list)
    total_cards: int = 0

    @property
    def mention(self) -> str:
        return mention_html(self.id, self.name)


class UnoGame:
    """Represents a single active UNO lobby/match in a Telegram group."""

    def __init__(
        self,
        chat_id: int,
        chat_title: str,
        creator_id: int,
        settings: ChatSettings,
    ) -> None:
        self.chat_id = int(chat_id)
        self.chat_title = chat_title or "Group"
        self.creator_id = int(creator_id)
        self.settings = settings
        self.theme = settings.theme

        self.deck = Deck(self.theme)
        self.players: dict[int, UnoPlayer] = {}
        self.last_card: tuple[str, str] | None = None
        self.last_card_2: dict[str, Any] | None = None
        self.next_player: UnoPlayer | None = None

        self.is_started: bool = False
        self.closed: bool = False
        self.draw: int = 0
        self.drawed: bool = False
        self.chosen: str | None = None  # None | "color" | "player"
        self.winner: bool = True  # True until first-place winner finishes
        self.bluff: bool = False

        self.message_id: int | None = None
        self.timer_task: asyncio.Task | None = None
        self.say_uno_target: int | None = None
        self.say_uno_event: asyncio.Event | None = None
        self.say_uno_task: asyncio.Task | None = None
        self.bot: Any = None  # Telegram Bot ref for turn timeouts
        self.pending_inline: dict[int, dict[str, str]] = {}
        self.recent_inline: dict[int, tuple[float, str]] = {}
        self._move_lock: asyncio.Lock | None = None

    def get_move_lock(self) -> asyncio.Lock:
        if self._move_lock is None:
            self._move_lock = asyncio.Lock()
        return self._move_lock

    def add_player(self, user_id: int, full_name: str, *, deal_if_started: bool = True) -> UnoPlayer:
        player = UnoPlayer(id=int(user_id), name=full_name or "Player")
        if self.is_started and deal_if_started:
            player.cards = self.deck.draw(STARTING_HAND_SIZE)
        self.players[player.id] = player
        player_games[player.id] = self
        return player

    def remove_player(self, user_id: int) -> UnoPlayer | None:
        player = self.players.pop(int(user_id), None)
        if player_games.get(int(user_id)) is self:
            player_games.pop(int(user_id), None)
        if player and player.cards:
            for card in player.cards:
                self.deck.discard_card(card)
        return player

    def reverse_order(self) -> None:
        items = list(self.players.items())
        items.reverse()
        self.players = dict(items)

    def advance_player(self) -> UnoPlayer | None:
        """Move `next_player` forward by one seat without restarting the timer."""
        if not self.players:
            self.next_player = None
            return None
        ids = list(self.players.keys())
        if self.next_player is None or self.next_player.id not in self.players:
            self.next_player = self.players[ids[0]]
            return self.next_player
        idx = ids.index(self.next_player.id)
        self.next_player = self.players[ids[(idx + 1) % len(ids)]]
        return self.next_player

    def next(self) -> UnoPlayer | None:
        """Finish current turn, clear turn flags, and start next player's timer."""
        self.drawed = False
        self.chosen = None
        self.advance_player()

        if self.last_card is not None and not (
            (self.last_card[1] == "draw_four" and self.draw == 4)
            or (self.last_card[1] == "draw_six" and self.draw == 6)
            or (self.last_card[1] == "draw_ten" and self.draw == 10)
        ):
            self.bluff = False

        self.restart_timer()
        return self.next_player

    def start(self, bot: Any) -> None:
        self.bot = bot
        self.is_started = True
        self.deck.shuffle()
        for player in self.players.values():
            player.cards = self.deck.draw(STARTING_HAND_SIZE)
            player.total_cards = 0

        opening = self.deck.pick_opening_card()
        self.last_card = opening
        if opening[1] == "draw":
            self.draw = 2
        elif opening[1] == "draw_gfour":
            self.draw = 4
        self.next_player = next(iter(self.players.values()), None)
        self.restart_timer()

    def restart_timer(self) -> None:
        self.stop_timer()
        if not self.is_started or self.bot is None:
            return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        self.timer_task = loop.create_task(self._turn_timeout_worker())

    def stop_timer(self) -> None:
        if self.timer_task and not self.timer_task.done():
            self.timer_task.cancel()
        self.timer_task = None

    def stop_say_uno(self) -> None:
        self.say_uno_target = None
        self.say_uno_event = None
        if self.say_uno_task and not self.say_uno_task.done():
            self.say_uno_task.cancel()
        self.say_uno_task = None

    def stop(self) -> None:
        self.stop_timer()
        self.stop_say_uno()

    async def _turn_timeout_worker(self) -> None:
        try:
            await asyncio.sleep(TURN_TIMEOUT_SECONDS)
            if games.get(self.chat_id) is not self or not self.is_started:
                return
            if not self.next_player:
                return

            timed_out = self.next_player
            self.chosen = None
            self.drawed = False
            self.advance_player()

            if self.bot:
                await self.bot.send_message(
                    chat_id=self.chat_id,
                    text=(
                        f"⏰ <b>Time's up!</b> {timed_out.mention} was skipped.\n"
                        + (
                            f"🎯 Next turn: {self.next_player.mention}"
                            if self.next_player
                            else ""
                        )
                    ),
                    parse_mode=ParseMode.HTML,
                    reply_markup=play_keyboard() if self.next_player else None,
                )
            self.restart_timer()
        except asyncio.CancelledError:
            return
        except Exception:
            return


def cleanup_game(game: UnoGame) -> None:
    """Cancel timers and remove a game from both active registries safely."""
    game.stop()
    if games.get(game.chat_id) is game:
        games.pop(game.chat_id, None)
    for uid in list(game.players.keys()):
        if player_games.get(uid) is game:
            player_games.pop(uid, None)
    # Sweep any stale references pointing to this instance.
    for uid, g in [item for item in player_games.items() if item[1] is game]:
        player_games.pop(uid, None)
