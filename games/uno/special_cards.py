"""Theme-specific special card handlers ported from UnuRobot."""

from __future__ import annotations

from html import escape
from typing import TYPE_CHECKING

from telegram import InlineKeyboardButton, InlineKeyboardMarkup
from telegram.constants import ParseMode

if TYPE_CHECKING:
    from telegram.ext import ContextTypes

    from games.uno.engine import UnoGame


def _mention(user_id: int, name: str) -> str:
    return f'<a href="tg://user?id={user_id}">{escape(name or "Player")}</a>'


async def handle_mirror(
    context: ContextTypes.DEFAULT_TYPE,
    game: UnoGame,
    user_id: int,
    card_index: int,
    *,
    play_button_text: str = "🎮 Play",
) -> bool:
    """Minimalist theme Mirror card: reflects an active draw/skip back."""
    play_kb = InlineKeyboardMarkup(
        [[InlineKeyboardButton(play_button_text, switch_inline_query_current_chat="")]]
    )
    if game.draw < 2:
        await context.bot.send_message(
            chat_id=game.chat_id,
            text="🪞 <i>Mirror can only reflect an incoming +2, +4, or Skip attack!</i>",
            parse_mode=ParseMode.HTML,
        )
        return True

    actor = game.players.get(user_id)
    if not actor or not (0 <= card_index < len(actor.cards)):
        return True

    actor.total_cards += 1
    played_card = actor.cards.pop(card_index)
    game.deck.discard_card(game.last_card)
    game.last_card = played_card

    attacker_id = game.last_card_2.get("player") if game.last_card_2 else None
    attacker = game.players.get(attacker_id) if attacker_id is not None else None
    if attacker is None:
        attacker = actor

    penalty = game.draw
    attacker.cards.extend(game.deck.draw(penalty))
    game.draw = 0
    game.bluff = False

    await context.bot.send_message(
        chat_id=game.chat_id,
        text=(
            f"🪞 <b>MIRRORED!</b>\n"
            f"{_mention(actor.id, actor.name)} bounced the attack back!\n"
            f"🃏 {_mention(attacker.id, attacker.name)} drew <b>{penalty}</b> card(s)!"
        ),
        parse_mode=ParseMode.HTML,
    )

    if game.next_player:
        await context.bot.send_message(
            chat_id=game.chat_id,
            text=f"🎯 Next turn: {_mention(game.next_player.id, game.next_player.name)}",
            parse_mode=ParseMode.HTML,
            reply_markup=play_kb,
        )
    return True


THEME_CARD_HANDLERS = {
    "minimalist": {
        "mirror": handle_mirror,
    }
}
