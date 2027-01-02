"""Telegram PTB 22.8 handlers for Muichiro Inline UNO (UnuRobot-based)."""

from __future__ import annotations

import asyncio
import html
import re
import time
from html import escape

from telegram import (
    ChosenInlineResult,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    InlineQueryResultArticle,
    InlineQueryResultCachedSticker,
    InputTextMessageContent,
    Update,
)
from telegram.constants import ChatMemberStatus, ChatType, ParseMode
from telegram.error import BadRequest
from telegram.ext import (
    CallbackQueryHandler,
    ChosenInlineResultHandler,
    CommandHandler,
    ContextTypes,
    InlineQueryHandler,
)

import core.monitoring as monitoring
from core.config import OWNER_ID
from core.error_handler import safe_handler, sanitize_error
from games.points import (
    award_game_win,
    format_win_bonus,
    get_game_points_profile,
    record_game_loss,
)
from games.uno.cards import (
    BLACK,
    COLORS,
    THEMES,
    can_match_normal,
    card_key,
    format_card,
    format_color,
    get_sticker_id,
    get_theme,
    is_card_playable,
    theme_description,
    theme_label,
)
from games.uno.db import (
    ChatSettings,
    get_chat_settings,
    get_user_stats,
    record_match_result,
    toggle_user_stats,
    update_chat_setting,
)
from games.uno.engine import (
    DRAW_UNTIL_MATCH_CAP,
    MINIMUM_PLAYERS,
    NO_MERCY_MAX_CARDS,
    SAY_UNO_TIMEOUT_SECONDS,
    UnoGame,
    UnoPlayer,
    cleanup_game,
    games,
    mention_html,
    play_keyboard,
    player_games,
)
from games.uno.special_cards import THEME_CARD_HANDLERS

_SETTING_INFO = {
    "theme": "Choose the card deck theme: Classic, Colorblind, Minimalist (Mirror card), or No Mercy (+6/+10, Buy Color, Discard All, 25-card elimination).",
    "seven_zero": "When a 7 is played, swap hands with another player. When a 0 is played, everyone passes their hand to the next player.",
    "bluff": "When hit with a +4/+6/+10, challenge the player! If they had a matching card, they draw the penalty; otherwise you draw +2 extra.",
    "one_win": "When OFF (classic), the match ends as soon as the first player empties their hand. When ON, remaining players keep playing!",
    "say_uno": "When a player drops to 1 card, they have 5 seconds to type 'uno' in the group or draw 2 penalty cards.",
    "auto_pin": "Automatically pin the UNO lobby message when a match starts (requires bot Pin Messages permission).",
    "stack_draw": "Allow stacking +2 / +4 / +6 / +10 cards on top of incoming draw penalties.",
    "draw_one": "When ON, drawing gives 1 card and lets you play or pass. When OFF, you draw until you get a playable card.",
}


def _lobby_text(game: UnoGame) -> str:
    player_lines = "\n".join(
        f"  {i}. {p.mention}" + (" 👑" if p.id == game.creator_id else "")
        for i, p in enumerate(game.players.values(), start=1)
    ) or "  <i>No players yet</i>"

    status_line = (
        "🟢 <b>Match in progress</b>"
        if game.is_started
        else ("🔒 <b>Lobby closed</b>" if game.closed else "🟡 <b>Waiting for players</b>")
    )
    settings = game.settings
    flags = []
    if settings.seven_zero:
        flags.append("7-0")
    if settings.bluff:
        flags.append("Bluff")
    if settings.stack_draw:
        flags.append("Stack")
    if settings.say_uno:
        flags.append("Say UNO")
    if not settings.draw_one:
        flags.append("Draw-Until-Match")
    if settings.one_win:
        flags.append("Keep Playing")

    mode_str = " • ".join(flags) if flags else "Standard"
    top = format_card(game.last_card, game.theme) if game.is_started and game.last_card else "—"
    return (
        "╭━━━━━━━━━━━━━━━━━━━━╮\n"
        "        🃏 <b>𝐌𝐔𝐈𝐂𝐇𝐈𝐑𝐎 • 𝐔𝐍𝐎</b>\n"
        "╰━━━━━━━━━━━━━━━━━━━━╯\n"
        f"{status_line}\n\n"
        f"🎨 <b>Theme:</b> {theme_label(game.theme)}\n"
        f"⚙️ <b>Rules:</b> <i>{mode_str}</i>\n"
        + (f"🔝 <b>Top Card:</b> {top}\n" if game.is_started else "")
        + f"\n👥 <b>Players ({len(game.players)}):</b>\n{player_lines}\n\n"
        + (
            "<i>Tap 🎮 Play to pick a card right inside this chat!</i>"
            if game.is_started
            else "<i>Minimum 2 players to start. No DM needed — cards play inline!</i>"
        )
    )


def _lobby_keyboard(game: UnoGame) -> InlineKeyboardMarkup:
    if not game.is_started:
        rows = [
            [
                InlineKeyboardButton("➕ Join", callback_data="uno_join"),
                InlineKeyboardButton("➖ Leave", callback_data="uno_leave"),
            ],
            [
                InlineKeyboardButton("▶️ Start Game", callback_data="uno_start"),
            ],
            [
                InlineKeyboardButton("⚙️ Settings", callback_data="uno_settings"),
                InlineKeyboardButton("🛑 Cancel", callback_data="uno_kill"),
            ],
        ]
    else:
        toggle_btn = (
            InlineKeyboardButton("🔓 Open Lobby", callback_data="uno_open")
            if game.closed
            else InlineKeyboardButton("🔒 Close Lobby", callback_data="uno_close")
        )
        rows = [
            [InlineKeyboardButton("🎮 Play", switch_inline_query_current_chat="")],
            [
                InlineKeyboardButton("➕ Join", callback_data="uno_join"),
                InlineKeyboardButton("➖ Leave", callback_data="uno_leave"),
            ],
            [
                toggle_btn,
                InlineKeyboardButton("🛑 End Game", callback_data="uno_kill"),
            ],
        ]
    return InlineKeyboardMarkup(rows)


def _settings_keyboard(s: ChatSettings) -> InlineKeyboardMarkup:
    mark = lambda v: "✅" if v else "✖️"
    return InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton("🎨 Theme", callback_data="uno_info_theme"),
                InlineKeyboardButton(theme_label(s.theme), callback_data="uno_theme"),
            ],
            [
                InlineKeyboardButton("7-0 Swap", callback_data="uno_info_seven_zero"),
                InlineKeyboardButton(mark(s.seven_zero), callback_data="uno_mode_seven_zero"),
            ],
            [
                InlineKeyboardButton("Bluff (+4)", callback_data="uno_info_bluff"),
                InlineKeyboardButton(mark(s.bluff), callback_data="uno_mode_bluff"),
            ],
            [
                InlineKeyboardButton("Stack Draw", callback_data="uno_info_stack_draw"),
                InlineKeyboardButton(mark(s.stack_draw), callback_data="uno_mode_stack_draw"),
            ],
            [
                InlineKeyboardButton("Draw One", callback_data="uno_info_draw_one"),
                InlineKeyboardButton(mark(s.draw_one), callback_data="uno_mode_draw_one"),
            ],
            [
                InlineKeyboardButton("Say UNO", callback_data="uno_info_say_uno"),
                InlineKeyboardButton(mark(s.say_uno), callback_data="uno_mode_say_uno"),
            ],
            [
                InlineKeyboardButton("Keep Playing", callback_data="uno_info_one_win"),
                InlineKeyboardButton(mark(s.one_win), callback_data="uno_mode_one_win"),
            ],
            [
                InlineKeyboardButton("Auto Pin", callback_data="uno_info_auto_pin"),
                InlineKeyboardButton(mark(s.auto_pin), callback_data="uno_mode_auto_pin"),
            ],
        ]
    )


def _game_info_text(game: UnoGame) -> str:
    top = format_card(game.last_card, game.theme)
    turn_name = game.next_player.mention if game.next_player else "—"
    lines = [
        "🃏 <b>UNO Game Status</b>",
        f"• <b>Turn:</b> {turn_name}",
        f"• <b>Top Card:</b> {top}",
        f"• <b>Theme:</b> {theme_label(game.theme)}",
    ]
    if game.draw > 0:
        lines.append(f"• <b>Pending Draw:</b> +{game.draw}")
    lines.append("")
    lines.append("👥 <b>Hands:</b>")
    for p in game.players.values():
        count = len(p.cards)
        badge = " 🔥 UNO!" if count == 1 else f" {count} card(s)"
        lines.append(f"• {p.mention}:{badge}")
    return "\n".join(lines)


async def _is_admin_or_owner(context: ContextTypes.DEFAULT_TYPE, chat_id: int, user_id: int) -> bool:
    if int(user_id) == int(OWNER_ID):
        return True
    try:
        member = await context.bot.get_chat_member(chat_id, user_id)
        return member.status in {
            ChatMemberStatus.ADMINISTRATOR,
            ChatMemberStatus.OWNER,
        }
    except Exception:
        return False


async def _bot_can_pin(context: ContextTypes.DEFAULT_TYPE, chat_id: int) -> bool:
    try:
        me = await context.bot.get_chat_member(chat_id, context.bot.id)
        return bool(getattr(me, "can_pin_messages", False) or me.status == ChatMemberStatus.OWNER)
    except Exception:
        return False


async def _refresh_lobby_message(context: ContextTypes.DEFAULT_TYPE, game: UnoGame) -> None:
    if not game.message_id:
        return
    try:
        await context.bot.edit_message_text(
            chat_id=game.chat_id,
            message_id=game.message_id,
            text=_lobby_text(game),
            parse_mode=ParseMode.HTML,
            reply_markup=_lobby_keyboard(game),
        )
    except Exception:
        pass


async def _finish_lobby_message(
    context: ContextTypes.DEFAULT_TYPE,
    game: UnoGame,
    text: str,
) -> None:
    if game.message_id:
        try:
            await context.bot.edit_message_text(
                chat_id=game.chat_id,
                message_id=game.message_id,
                text=text,
                parse_mode=ParseMode.HTML,
            )
        except Exception:
            pass
        if game.settings.auto_pin:
            try:
                await context.bot.unpin_chat_message(
                    chat_id=game.chat_id,
                    message_id=game.message_id,
                )
            except Exception:
                pass


async def _send_card_play(
    context: ContextTypes.DEFAULT_TYPE,
    chat_id: int,
    card: tuple[str, str],
    theme: str,
) -> None:
    """Send card sticker if a bot-owned sticker file_id exists; else styled text."""
    sticker_id = get_sticker_id(theme, card_key(card))
    if sticker_id:
        try:
            await context.bot.send_sticker(chat_id=chat_id, sticker=sticker_id)
            return
        except Exception:
            pass
    await context.bot.send_message(
        chat_id=chat_id,
        text=f"🃏 <b>Top Card:</b> {format_card(card, theme)}",
        parse_mode=ParseMode.HTML,
    )


async def _prompt_next_turn(context: ContextTypes.DEFAULT_TYPE, game: UnoGame) -> None:
    if not game.next_player:
        return
    extra = f" (<b>+{game.draw}</b> stacked!)" if game.draw > 0 else ""
    await context.bot.send_message(
        chat_id=game.chat_id,
        text=f"🎯 Next: {game.next_player.mention}{extra}",
        parse_mode=ParseMode.HTML,
        reply_markup=play_keyboard(),
    )


async def _run_say_uno_challenge(
    context: ContextTypes.DEFAULT_TYPE,
    game: UnoGame,
    player: UnoPlayer,
    event: asyncio.Event,
) -> None:
    try:
        try:
            await asyncio.wait_for(event.wait(), timeout=SAY_UNO_TIMEOUT_SECONDS)
            said = True
        except asyncio.TimeoutError:
            said = False

        if games.get(game.chat_id) is not game or player.id not in game.players:
            return
        if said:
            await context.bot.send_message(
                chat_id=game.chat_id,
                text=f"🔥 {player.mention} shouted <b>UNO!</b>",
                parse_mode=ParseMode.HTML,
            )
        else:
            penalty = game.deck.draw(2)
            player.cards.extend(penalty)
            await context.bot.send_message(
                chat_id=game.chat_id,
                text=f"😅 {player.mention} forgot to shout <b>UNO!</b> Drew <b>2</b> penalty cards.",
                parse_mode=ParseMode.HTML,
            )
    except asyncio.CancelledError:
        return
    finally:
        if game.say_uno_event is event:
            game.say_uno_event = None
            game.say_uno_target = None
            game.say_uno_task = None


async def _verify_cards(
    context: ContextTypes.DEFAULT_TYPE,
    game: UnoGame,
    player: UnoPlayer,
) -> bool:
    """Check UNO callout, win condition, and No Mercy 25-card elimination.

    Returns True if the match ended or turn flow was fully handled.
    """
    if player.id not in game.players:
        return False

    hand_size = len(player.cards)

    if hand_size == 1:
        if not game.settings.say_uno:
            await context.bot.send_message(
                chat_id=game.chat_id,
                text=f"🔥 {player.mention} has <b>UNO!</b> (1 card left)",
                parse_mode=ParseMode.HTML,
            )
        else:
            game.stop_say_uno()
            event = asyncio.Event()
            game.say_uno_target = player.id
            game.say_uno_event = event
            await context.bot.send_message(
                chat_id=game.chat_id,
                text=(
                    f"🔥 {player.mention} — type <b>UNO</b> within "
                    f"<b>{SAY_UNO_TIMEOUT_SECONDS}s</b> or draw 2 cards!"
                ),
                parse_mode=ParseMode.HTML,
            )
            game.say_uno_task = asyncio.create_task(
                _run_say_uno_challenge(context, game, player, event)
            )
        return False

    if hand_size == 0:
        is_first = game.winner
        bonus_line = ""
        if is_first:
            earned = award_game_win("uno", player)
            if earned:
                bonus_line = f"\n{format_win_bonus('uno', earned)}"
        headline = (
            f"🏆 {player.mention} <b>won the game in 1st place!</b> 🎉{bonus_line}"
            if is_first
            else f"🎉 {player.mention} finished their hand!"
        )
        await context.bot.send_message(
            chat_id=game.chat_id,
            text=headline,
            parse_mode=ParseMode.HTML,
        )
        if is_first:
            game.winner = False

        if game.settings.one_win and len(game.players) > MINIMUM_PLAYERS:
            record_match_result(
                player.id,
                won=is_first,
                cards_played=player.total_cards,
                count_match=True,
            )
            if not is_first:
                record_game_loss("uno", player)
            was_current = game.next_player and game.next_player.id == player.id
            if was_current:
                game.advance_player()
            game.remove_player(player.id)
            game.restart_timer()
            await context.bot.send_message(
                chat_id=game.chat_id,
                text=f"▶️ Continuing with <b>{len(game.players)}</b> players remaining!",
                parse_mode=ParseMode.HTML,
            )
            await _prompt_next_turn(context, game)
        else:
            for p in list(game.players.values()):
                won_here = is_first and p.id == player.id
                record_match_result(
                    p.id,
                    won=won_here,
                    cards_played=p.total_cards,
                    count_match=True,
                )
                if not won_here:
                    record_game_loss("uno", p)
            cleanup_game(game)
            await _finish_lobby_message(
                context,
                game,
                f"🏆 <b>UNO MATCH OVER</b>\n\n🥇 Winner: {player.mention}{bonus_line}",
            )
            await context.bot.send_message(
                chat_id=game.chat_id,
                text="🏁 <b>Game over!</b> Use <code>/uno</code> to start a new match.",
                parse_mode=ParseMode.HTML,
            )
        return True

    if game.theme == "nomercy" and hand_size >= NO_MERCY_MAX_CARDS:
        await context.bot.send_message(
            chat_id=game.chat_id,
            text=(
                f"💀 <b>NO MERCY!</b> {player.mention} hit "
                f"<b>{hand_size}</b> cards and is <b>eliminated!</b>"
            ),
            parse_mode=ParseMode.HTML,
        )
        record_match_result(
            player.id,
            won=False,
            cards_played=player.total_cards,
            count_match=True,
        )
        record_game_loss("uno", player)
        was_current = game.next_player and game.next_player.id == player.id
        if was_current:
            game.advance_player()
        game.remove_player(player.id)
        if len(game.players) < MINIMUM_PLAYERS:
            survivor = next(iter(game.players.values()), None)
            bonus_line = ""
            if survivor:
                record_match_result(
                    survivor.id,
                    won=True,
                    cards_played=survivor.total_cards,
                    count_match=True,
                )
                earned = award_game_win("uno", survivor)
                if earned:
                    bonus_line = f"\n{format_win_bonus('uno', earned)}"
            cleanup_game(game)
            win_line = f"\n🥇 Winner: {survivor.mention}{bonus_line}" if survivor else ""
            await _finish_lobby_message(context, game, f"🏁 <b>UNO MATCH OVER</b>{win_line}")
            await context.bot.send_message(
                chat_id=game.chat_id,
                text=f"🏁 <b>Game over!</b>{win_line}",
                parse_mode=ParseMode.HTML,
            )
        else:
            game.restart_timer()
            await _prompt_next_turn(context, game)
        return True

    return False


# ==========================================
# COMMAND HANDLERS
# ==========================================


@safe_handler("UNO new")
async def uno_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    msg = update.effective_message
    chat = update.effective_chat
    user = update.effective_user
    if not msg or not chat or not user:
        return

    if chat.type not in {ChatType.GROUP, ChatType.SUPERGROUP}:
        await msg.reply_text("🃏 UNO can only be played in groups!")
        return

    if chat.id in games:
        await msg.reply_text(
            "🎮 <b>A UNO game is already running here!</b>\n"
            "Join it with /unojoin or end it with /enduno.",
            parse_mode=ParseMode.HTML,
        )
        return

    existing = player_games.get(user.id)
    if existing is not None:
        await msg.reply_text(
            f"⚠️ You are already in an active UNO game in <b>{escape(existing.chat_title)}</b>.\n"
            "Leave it first with /unoleave.",
            parse_mode=ParseMode.HTML,
        )
        return

    settings = get_chat_settings(chat.id)
    game = UnoGame(chat.id, chat.title or "Group", user.id, settings)
    game.add_player(user.id, user.full_name, deal_if_started=False)
    games[chat.id] = game

    sent = await msg.reply_text(
        _lobby_text(game),
        parse_mode=ParseMode.HTML,
        reply_markup=_lobby_keyboard(game),
    )
    game.message_id = sent.message_id

    if settings.auto_pin:
        try:
            await context.bot.pin_chat_message(
                chat_id=chat.id,
                message_id=sent.message_id,
                disable_notification=True,
            )
        except Exception:
            pass


@safe_handler("UNO join")
async def uno_join_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await _handle_join(update, context, is_callback=False)


@safe_handler("UNO leave")
async def uno_leave_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await _handle_leave(update, context, is_callback=False)


@safe_handler("UNO start")
async def uno_start_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await _handle_start(update, context, is_callback=False)


@safe_handler("UNO close")
async def uno_close_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await _handle_toggle_lobby(update, context, closed=True, is_callback=False)


@safe_handler("UNO open")
async def uno_open_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await _handle_toggle_lobby(update, context, closed=False, is_callback=False)


@safe_handler("UNO end")
async def enduno_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await _handle_kill(update, context, is_callback=False)


@safe_handler("UNO settings")
async def uno_settings_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    msg = update.effective_message
    chat = update.effective_chat
    user = update.effective_user
    if not msg or not chat or not user:
        return
    if chat.type == ChatType.PRIVATE:
        await msg.reply_text("Use /unosettings inside a group to configure that group's UNO rules.")
        return
    if not await _is_admin_or_owner(context, chat.id, user.id):
        await msg.reply_text("🚫 Only group admins can change UNO settings.")
        return
    if chat.id in games and games[chat.id].is_started:
        await msg.reply_text("⚠️ Finish the current UNO game before changing settings.")
        return

    settings = get_chat_settings(chat.id)
    await msg.reply_text(
        f"⚙️ <b>UNO Settings</b>\n<i>Tap any option label for info, or toggle on the right.</i>\n\n"
        f"🎨 Current theme: <b>{theme_label(settings.theme)}</b>",
        parse_mode=ParseMode.HTML,
        reply_markup=_settings_keyboard(settings),
    )


@safe_handler("UNO stats")
async def uno_stats_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    msg = update.effective_message
    user = update.effective_user
    if not msg or not user:
        return
    stats = get_user_stats(user.id)
    kb = InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton(
                    "📊 Tracking: ON" if stats.track_stats else "📊 Tracking: OFF",
                    callback_data="uno_stats_toggle",
                )
            ]
        ]
    )
    await msg.reply_text(_stats_text(user.id, user.full_name, stats), parse_mode=ParseMode.HTML, reply_markup=kb)


def _stats_text(user_id: int, full_name: str, stats) -> str:
    pts_profile = get_game_points_profile("uno", user_id)
    if not stats.track_stats:
        return (
            f"📊 <b>UNO Stats • {mention_html(user_id, full_name)}</b>\n\n"
            f"• <b>UNO Points:</b> {pts_profile['points']:,}\n\n"
            "<i>Stat tracking is currently OFF. Toggle below to record wins, matches &amp; cards played.</i>"
        )
    win_rate = (stats.wins / stats.matches * 100.0) if stats.matches > 0 else 0.0
    return (
        f"📊 <b>UNO Stats • {mention_html(user_id, full_name)}</b>\n\n"
        f"• <b>UNO Points:</b> {pts_profile['points']:,}\n"
        f"• <b>Matches:</b> {stats.matches}\n"
        f"• <b>Wins:</b> {stats.wins} ({win_rate:.1f}%)\n"
        f"• <b>Cards Played:</b> {stats.cards_played}\n\n"
        "<i>Use <code>/unopoints</code> &amp; <code>/unotop</code> for full UNO Points leaderboard!</i>"
    )


@safe_handler("UNO rules")
async def uno_rules_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    msg = update.effective_message
    if not msg:
        return
    text = (
        "╭━━━━━━━━━━━━━━━━━━━━╮\n"
        "        📖 <b>𝐔𝐍𝐎 • 𝐑𝐔𝐋𝐄𝐒 &amp; 𝐌𝐎𝐃𝐄𝐒</b>\n"
        "╰━━━━━━━━━━━━━━━━━━━━╯\n"
        "<i>Play right inside the group — no DM needed! Tap 🎮 Play on your turn.</i>\n\n"
        "<b>Themes</b> (<code>/unosettings</code>):\n"
        + "\n".join(
            f"• <b>{theme_label(t)}</b> — {escape(theme_description(t))}" for t in THEMES
        )
        + "\n\n<b>Toggleable Modes:</b>\n"
        "• <b>7-0 Swap:</b> 7 swaps hands; 0 rotates all hands.\n"
        "• <b>Bluff (+4):</b> Challenge a +4/+6/+10 bluff!\n"
        "• <b>Stack Draw:</b> Stack draw cards to pass the penalty.\n"
        "• <b>Draw One:</b> OFF = draw until you get a playable card.\n"
        "• <b>Say UNO:</b> Type <code>uno</code> within 5s at 1 card.\n"
        "• <b>Keep Playing:</b> Continue after 1st place finishes.\n"
        "• <b>Auto Pin:</b> Pin the lobby message automatically."
    )
    await msg.reply_text(text, parse_mode=ParseMode.HTML)


# ==========================================
# SHARED LOBBY ACTIONS
# ==========================================


async def _handle_join(update: Update, context: ContextTypes.DEFAULT_TYPE, *, is_callback: bool) -> None:
    chat = update.effective_chat
    user = update.effective_user
    if not chat or not user:
        return
    reply = update.callback_query.answer if is_callback and update.callback_query else update.effective_message.reply_text

    game = games.get(chat.id)
    if not game:
        await reply("No UNO game is running right now. Use /uno to start one!")
        return
    if user.id in game.players:
        await reply("You're already in this UNO game!")
        return
    existing = player_games.get(user.id)
    if existing is not None and existing is not game:
        await reply(f"You're already playing in {existing.chat_title}!")
        return
    if game.closed:
        await reply("This UNO lobby is closed!")
        return

    game.add_player(user.id, user.full_name, deal_if_started=True)
    if is_callback and update.callback_query:
        await update.callback_query.answer("You joined the UNO game!")
        await context.bot.send_message(
            chat_id=chat.id,
            text=f"➕ {mention_html(user.id, user.full_name)} joined the game!",
            parse_mode=ParseMode.HTML,
        )
    else:
        await update.effective_message.reply_text(
            f"➕ {mention_html(user.id, user.full_name)} joined the game!",
            parse_mode=ParseMode.HTML,
        )
    await _refresh_lobby_message(context, game)


async def _handle_leave(update: Update, context: ContextTypes.DEFAULT_TYPE, *, is_callback: bool) -> None:
    chat = update.effective_chat
    user = update.effective_user
    if not chat or not user:
        return
    reply = update.callback_query.answer if is_callback and update.callback_query else update.effective_message.reply_text

    game = games.get(chat.id)
    if not game or user.id not in game.players:
        await reply("You aren't in an active UNO game here.")
        return

    was_turn = game.is_started and game.next_player and game.next_player.id == user.id
    if was_turn:
        game.chosen = None
        game.drawed = False
        game.advance_player()

    leaving_name = mention_html(user.id, user.full_name)
    game.remove_player(user.id)

    if len(game.players) == 0 or (game.is_started and len(game.players) < MINIMUM_PLAYERS):
        survivor = next(iter(game.players.values()), None)
        cleanup_game(game)
        msg_text = f"➖ {leaving_name} left the game. 🏁 <b>Game over!</b>"
        if survivor:
            msg_text += f"\n🥇 Last player standing: {survivor.mention}"
        await _finish_lobby_message(context, game, msg_text)
        if is_callback and update.callback_query:
            await update.callback_query.answer("Game over!")
            await context.bot.send_message(chat_id=chat.id, text=msg_text, parse_mode=ParseMode.HTML)
        else:
            await update.effective_message.reply_text(msg_text, parse_mode=ParseMode.HTML)
        return

    if was_turn and game.next_player:
        game.restart_timer()
        await _prompt_next_turn(context, game)

    await _refresh_lobby_message(context, game)
    if is_callback and update.callback_query:
        await update.callback_query.answer("You left the game.")
        await context.bot.send_message(
            chat_id=chat.id,
            text=f"➖ {leaving_name} left the game.",
            parse_mode=ParseMode.HTML,
        )
    else:
        await update.effective_message.reply_text(
            f"➖ {leaving_name} left the game.",
            parse_mode=ParseMode.HTML,
        )


async def _handle_start(update: Update, context: ContextTypes.DEFAULT_TYPE, *, is_callback: bool) -> None:
    chat = update.effective_chat
    user = update.effective_user
    if not chat or not user:
        return
    reply = update.callback_query.answer if is_callback and update.callback_query else update.effective_message.reply_text

    game = games.get(chat.id)
    if not game:
        await reply("No UNO lobby found. Use /uno to create one!")
        return
    if game.is_started:
        await reply("The game has already started!")
        return
    if user.id not in game.players and not await _is_admin_or_owner(context, chat.id, user.id):
        await reply("Only players in the lobby or group admins can start the game.")
        return
    if len(game.players) < MINIMUM_PLAYERS:
        await reply(f"Need at least {MINIMUM_PLAYERS} players to start UNO!")
        return

    game.start(context.bot)
    if is_callback and update.callback_query:
        await update.callback_query.answer("Starting UNO!")

    await _refresh_lobby_message(context, game)
    await context.bot.send_message(
        chat_id=chat.id,
        text=(
            f"🚀 <b>UNO Match Started!</b>\n"
            f"🎨 Theme: <b>{theme_label(game.theme)}</b> • "
            f"👥 Players: <b>{len(game.players)}</b>\n"
            "<i>Each player got 7 cards. Tap 🎮 Play on your turn!</i>"
        ),
        parse_mode=ParseMode.HTML,
    )
    if game.last_card:
        await _send_card_play(context, chat.id, game.last_card, game.theme)
    await _prompt_next_turn(context, game)


async def _handle_toggle_lobby(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
    *,
    closed: bool,
    is_callback: bool,
) -> None:
    chat = update.effective_chat
    user = update.effective_user
    if not chat or not user:
        return
    reply = update.callback_query.answer if is_callback and update.callback_query else update.effective_message.reply_text

    game = games.get(chat.id)
    if not game:
        await reply("No UNO game is running right now.")
        return
    if user.id not in game.players and not await _is_admin_or_owner(context, chat.id, user.id):
        await reply("Only players or group admins can lock/unlock the lobby.")
        return

    game.closed = closed
    await _refresh_lobby_message(context, game)
    await reply("🔒 Lobby closed!" if closed else "🔓 Lobby opened!")


async def _handle_kill(update: Update, context: ContextTypes.DEFAULT_TYPE, *, is_callback: bool) -> None:
    chat = update.effective_chat
    user = update.effective_user
    if not chat or not user:
        return
    reply = update.callback_query.answer if is_callback and update.callback_query else update.effective_message.reply_text

    game = games.get(chat.id)
    if not game:
        await reply("No active UNO game in this group.")
        return
    if user.id not in game.players and not await _is_admin_or_owner(context, chat.id, user.id):
        await reply("Only UNO players or group admins can end this game.")
        return

    cleanup_game(game)
    text = f"🛑 <b>UNO game ended</b> by {mention_html(user.id, user.full_name)}."
    await _finish_lobby_message(context, game, text)
    if is_callback and update.callback_query:
        await update.callback_query.answer("UNO game ended.")
        await context.bot.send_message(chat_id=chat.id, text=text, parse_mode=ParseMode.HTML)
    else:
        await update.effective_message.reply_text(text, parse_mode=ParseMode.HTML)


# ==========================================
# CALLBACK QUERY ROUTER (`^uno_`)
# ==========================================


@safe_handler("UNO callback")
async def uno_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    cq = update.callback_query
    if not cq or not cq.data:
        return
    data = cq.data
    chat = update.effective_chat
    user = update.effective_user
    if not chat or not user:
        return

    if data == "uno_join":
        await _handle_join(update, context, is_callback=True)
    elif data == "uno_leave":
        await _handle_leave(update, context, is_callback=True)
    elif data == "uno_start":
        await _handle_start(update, context, is_callback=True)
    elif data == "uno_close":
        await _handle_toggle_lobby(update, context, closed=True, is_callback=True)
    elif data == "uno_open":
        await _handle_toggle_lobby(update, context, closed=False, is_callback=True)
    elif data == "uno_kill":
        await _handle_kill(update, context, is_callback=True)
    elif data == "uno_stats_toggle":
        stats = toggle_user_stats(user.id)
        kb = InlineKeyboardMarkup(
            [
                [
                    InlineKeyboardButton(
                        "📊 Tracking: ON" if stats.track_stats else "📊 Tracking: OFF",
                        callback_data="uno_stats_toggle",
                    )
                ]
            ]
        )
        await cq.answer("Tracking updated!")
        await cq.edit_message_text(
            _stats_text(user.id, user.full_name, stats),
            parse_mode=ParseMode.HTML,
            reply_markup=kb,
        )
    elif data.startswith("uno_info_"):
        key = data.removeprefix("uno_info_")
        await cq.answer(_SETTING_INFO.get(key, "UNO setting"), show_alert=True)
    elif data == "uno_settings":
        if not await _is_admin_or_owner(context, chat.id, user.id):
            await cq.answer("🚫 Only group admins can change UNO settings.", show_alert=True)
            return
        if chat.id in games and games[chat.id].is_started:
            await cq.answer("Finish the active game before changing settings.", show_alert=True)
            return
        settings = get_chat_settings(chat.id)
        await cq.answer()
        await cq.edit_message_text(
            f"⚙️ <b>UNO Settings</b>\n<i>Tap any option label for info, or toggle on the right.</i>\n\n"
            f"🎨 Current theme: <b>{theme_label(settings.theme)}</b>",
            parse_mode=ParseMode.HTML,
            reply_markup=_settings_keyboard(settings),
        )
    elif data.startswith("uno_mode_"):
        if not await _is_admin_or_owner(context, chat.id, user.id):
            await cq.answer("🚫 Only group admins can change UNO settings.", show_alert=True)
            return
        if chat.id in games and games[chat.id].is_started:
            await cq.answer("Finish the active game before changing settings.", show_alert=True)
            return
        field = data.removeprefix("uno_mode_")
        current = get_chat_settings(chat.id)
        if not hasattr(current, field):
            await cq.answer("Unknown setting.")
            return
        if field == "auto_pin" and not getattr(current, field):
            if not await _bot_can_pin(context, chat.id):
                await cq.answer("Give me the 'Pin Messages' admin permission first!", show_alert=True)
                return
        updated = update_chat_setting(chat.id, field, not getattr(current, field))
        if chat.id in games and not games[chat.id].is_started:
            games[chat.id].settings = updated
            games[chat.id].theme = updated.theme
        await cq.answer("Updated!")
        await cq.edit_message_text(
            f"⚙️ <b>UNO Settings</b>\n<i>Tap any option label for info, or toggle on the right.</i>\n\n"
            f"🎨 Current theme: <b>{theme_label(updated.theme)}</b>",
            parse_mode=ParseMode.HTML,
            reply_markup=_settings_keyboard(updated),
        )
    elif data == "uno_theme":
        if not await _is_admin_or_owner(context, chat.id, user.id):
            await cq.answer("🚫 Only group admins can change the theme.", show_alert=True)
            return
        if chat.id in games and games[chat.id].is_started:
            await cq.answer("Finish the active game before changing the theme.", show_alert=True)
            return
        rows = [
            [InlineKeyboardButton(theme_label(name), callback_data=f"uno_theme_{name}")]
            for name in THEMES
        ]
        rows.append([InlineKeyboardButton("⬅️ Back", callback_data="uno_settings")])
        await cq.answer()
        await cq.edit_message_text(
            "🎨 <b>Choose a UNO Card Theme</b>\n\n"
            + "\n".join(f"• <b>{theme_label(n)}</b>: {escape(theme_description(n))}" for n in THEMES),
            parse_mode=ParseMode.HTML,
            reply_markup=InlineKeyboardMarkup(rows),
        )
    elif data.startswith("uno_theme_"):
        if not await _is_admin_or_owner(context, chat.id, user.id):
            await cq.answer("🚫 Only group admins can change the theme.", show_alert=True)
            return
        if chat.id in games and games[chat.id].is_started:
            await cq.answer("Finish the active game before changing the theme.", show_alert=True)
            return
        chosen = data.removeprefix("uno_theme_")
        if chosen not in THEMES:
            await cq.answer("Unknown theme.")
            return
        updated = update_chat_setting(chat.id, "theme", chosen)
        if chat.id in games and not games[chat.id].is_started:
            games[chat.id].settings = updated
            games[chat.id].theme = updated.theme
            games[chat.id].deck.theme = updated.theme
            games[chat.id].deck.build()
        await cq.answer(f"Theme set to {theme_label(chosen)}!")
        await cq.edit_message_text(
            f"🎨 Theme changed to <b>{theme_label(chosen)}</b>!\n<i>{escape(theme_description(chosen))}</i>",
            parse_mode=ParseMode.HTML,
            reply_markup=InlineKeyboardMarkup(
                [[InlineKeyboardButton("⬅️ Back to Settings", callback_data="uno_settings")]]
            ),
        )


# ==========================================
# INLINE QUERY HANDLER (PLAY RIGHT IN GROUP)
# ==========================================


def _make_card_result(
    result_id: str,
    card: tuple[str, str],
    theme: str,
    *,
    playable: bool,
    info_text: str,
):
    key = card_key(card)
    sticker_id = get_sticker_id(theme, key, grey=not playable)
    if sticker_id:
        if playable:
            return InlineQueryResultCachedSticker(id=result_id, sticker_file_id=sticker_id)
        return InlineQueryResultCachedSticker(
            id=result_id,
            sticker_file_id=sticker_id,
            input_message_content=InputTextMessageContent(info_text, parse_mode=ParseMode.HTML),
        )

    label = format_card(card, theme)
    if playable:
        return InlineQueryResultArticle(
            id=result_id,
            title=f"✅ {label}",
            description="Tap to play this card",
            input_message_content=InputTextMessageContent(
                f"🃏 I played <b>{label}</b>!",
                parse_mode=ParseMode.HTML,
            ),
        )
    return InlineQueryResultArticle(
        id=result_id,
        title=f"🔒 {label}",
        description="Cannot play right now — tap for game status",
        input_message_content=InputTextMessageContent(info_text, parse_mode=ParseMode.HTML),
    )


def _normalize_inline_text(text: str) -> str:
    """Strip HTML tags and normalize whitespace for matching via_bot fallback."""
    plain = re.sub(r"<[^>]+>", "", text or "")
    plain = html.unescape(plain)
    return " ".join(plain.split())


def _record_pending_inline(game: UnoGame, user_id: int, results: list) -> None:
    """Map normalized outgoing article text -> result_id for via_bot fallback."""
    mapping: dict[str, str] = {}
    for item in results:
        rid = getattr(item, "id", "") or ""
        if not rid or rid == "none" or rid.startswith("info-"):
            continue
        content = getattr(item, "input_message_content", None)
        msg_text = getattr(content, "message_text", None) if content else None
        if msg_text:
            norm = _normalize_inline_text(msg_text)
            if norm and norm not in mapping:
                mapping[norm] = rid
    game.pending_inline[user_id] = mapping


async def _answer_inline_safely(iq, results: list, *, fallback_title: str = "UNO") -> None:
    """Answer an inline query, falling back to plain-text articles on BadRequest."""
    try:
        await iq.answer(results[:50], cache_time=0, is_personal=True)
        return
    except BadRequest as exc:
        monitoring.activity_event(
            f"UNO inline BadRequest ({sanitize_error(exc)}); retrying plain fallback",
            "WARNING",
        )
    except Exception as exc:
        monitoring.activity_event(
            f"UNO inline answer error: {sanitize_error(exc)}",
            "ERROR",
        )
        return

    safe_results = [
        InlineQueryResultArticle(
            id="none",
            title=fallback_title,
            description="Tap to refresh or check game status in the group",
            input_message_content=InputTextMessageContent("🃏 UNO inline refresh"),
        )
    ]
    try:
        await iq.answer(safe_results, cache_time=0, is_personal=True)
    except Exception:
        pass


async def uno_inline_query(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    iq = update.inline_query
    if not iq or not iq.from_user:
        return

    user_id = iq.from_user.id
    raw_query = (iq.query or "").strip()

    # Secret group whispers: @bot @username <message> OR @bot <user_id> <message>
    if raw_query:
        parts = raw_query.split(maxsplit=1)
        if len(parts) == 2 and (parts[0].startswith("@") or parts[0].isdigit()):
            target_key, secret_text = parts[0], parts[1].strip()
            if secret_text:
                from muichiro_gaming.social_fun import store_whisper

                wid, kb = store_whisper(user_id, target_key, secret_text)
                await _answer_inline_safely(
                    iq,
                    [
                        InlineQueryResultArticle(
                            id=f"whisper-{wid}",
                            title=f"🔒 Secret whisper to {target_key}",
                            description="Only you and the target can read it.",
                            input_message_content=InputTextMessageContent(
                                f"🔒 <b>Secret Whisper</b> for <code>{html.escape(target_key)}</code>\n"
                                "<i>Only the sender and recipient can open this message.</i>",
                                parse_mode=ParseMode.HTML,
                            ),
                            reply_markup=kb,
                        )
                    ],
                    fallback_title="Send secret whisper",
                )
                return

    try:
        game = player_games.get(user_id)
        if not game or user_id not in game.players:
            await _answer_inline_safely(
                iq,
                [
                    InlineQueryResultArticle(
                        id="none",
                        title="No active UNO game",
                        description="Start or join a game in a group with /uno",
                        input_message_content=InputTextMessageContent(
                            "No active UNO game. Use <code>/uno</code> in a group to play!",
                            parse_mode=ParseMode.HTML,
                        ),
                    )
                ],
                fallback_title="No active UNO game",
            )
            return

        if not game.is_started:
            await _answer_inline_safely(
                iq,
                [
                    InlineQueryResultArticle(
                        id="none",
                        title="⏳ UNO lobby hasn't started yet",
                        description=f"Tap Start Game in {game.chat_title} first!",
                        input_message_content=InputTextMessageContent(
                            "⏳ UNO lobby is still waiting — tap <b>Start Game</b> in the group!",
                            parse_mode=ParseMode.HTML,
                        ),
                    )
                ],
                fallback_title="UNO lobby hasn't started yet",
            )
            return

        theme = game.theme
        player = game.players[user_id]
        info_text = _game_info_text(game)
        is_my_turn = bool(game.next_player and game.next_player.id == user_id)

        # Color picker mode (after Wild / +4 / +6 / +10 / Buy Color)
        if game.chosen == "color" and is_my_turn:
            results = [
                InlineQueryResultArticle(
                    id=f"col-{color}",
                    title=format_color(color, theme),
                    description="Choose the active color",
                    input_message_content=InputTextMessageContent(
                        f"🎨 I chose <b>{format_color(color, theme)}</b>!",
                        parse_mode=ParseMode.HTML,
                    ),
                )
                for color in COLORS
            ]
            if player.cards:
                hand_preview = ", ".join(format_card(c, theme) for c in player.cards[:20])
                results.append(
                    InlineQueryResultArticle(
                        id="info-hand",
                        title=f"Your Hand ({len(player.cards)} cards)",
                        description=hand_preview[:100],
                        input_message_content=InputTextMessageContent(info_text, parse_mode=ParseMode.HTML),
                    )
                )
            _record_pending_inline(game, user_id, results)
            await _answer_inline_safely(iq, results, fallback_title="Choose a color")
            return

        # Player picker mode (7 swap or No Mercy Buy Color)
        if game.chosen == "player" and is_my_turn:
            opponents = [p for p in game.players.values() if p.id != user_id]
            if not opponents:
                opponents = [player]
            results = [
                InlineQueryResultArticle(
                    id=f"plr-{p.id}",
                    title=f"👤 {p.name}",
                    description=f"{len(p.cards)} card(s) in hand",
                    input_message_content=InputTextMessageContent(
                        f"🎯 I picked {p.mention}!",
                        parse_mode=ParseMode.HTML,
                    ),
                )
                for p in opponents
            ]
            _record_pending_inline(game, user_id, results)
            await _answer_inline_safely(iq, results, fallback_title="Pick a player")
            return

        # Not player's turn: show hand as locked + game status
        if not is_my_turn:
            results = [
                InlineQueryResultArticle(
                    id="info-status",
                    title=f"⏳ Waiting for {game.next_player.name if game.next_player else 'next player'}",
                    description=f"Top: {format_card(game.last_card, theme)} • You have {len(player.cards)} card(s)",
                    input_message_content=InputTextMessageContent(info_text, parse_mode=ParseMode.HTML),
                )
            ]
            for idx, card in enumerate(player.cards[:48]):
                results.append(
                    _make_card_result(f"info-{idx}", card, theme, playable=False, info_text=info_text)
                )
            await _answer_inline_safely(iq, results, fallback_title="Waiting for turn")
            return

        # Player's turn!
        results = []
        if game.drawed:
            opt_sticker = get_sticker_id(theme, "option_pass")
            if opt_sticker:
                results.append(
                    InlineQueryResultCachedSticker(
                        id="opt-pass",
                        sticker_file_id=opt_sticker,
                        input_message_content=InputTextMessageContent("⏭ Pass"),
                    )
                )
            else:
                results.append(
                    InlineQueryResultArticle(
                        id="opt-pass",
                        title="⏭ Pass Turn",
                        description="End your turn without playing",
                        input_message_content=InputTextMessageContent("⏭ I pass my turn."),
                    )
                )
        else:
            draw_count = game.draw if game.draw > 0 else 1
            draw_desc = (
                f"Draw {draw_count} penalty card(s)"
                if game.draw > 0
                else ("Draw 1 card" if game.settings.draw_one else "Draw until you get a playable card")
            )
            opt_sticker = get_sticker_id(theme, "option_draw")
            if opt_sticker:
                results.append(
                    InlineQueryResultCachedSticker(
                        id="opt-draw",
                        sticker_file_id=opt_sticker,
                        input_message_content=InputTextMessageContent(f"🃏 Draw {draw_count}"),
                    )
                )
            else:
                results.append(
                    InlineQueryResultArticle(
                        id="opt-draw",
                        title=f"🃏 Draw {draw_count}" if (game.settings.draw_one or game.draw > 0) else "🃏 Draw",
                        description=draw_desc,
                        input_message_content=InputTextMessageContent(
                            f"🃏 Drawing {draw_count} card(s)..."
                            if (game.settings.draw_one or game.draw > 0)
                            else "🃏 Drawing until playable..."
                        ),
                    )
                )

        if game.bluff and game.settings.bluff and game.last_card_2:
            bluff_sticker = get_sticker_id(theme, "option_bluff")
            if bluff_sticker:
                results.append(
                    InlineQueryResultCachedSticker(
                        id="opt-bluff",
                        sticker_file_id=bluff_sticker,
                        input_message_content=InputTextMessageContent("🕵 I think you're bluffing!"),
                    )
                )
            else:
                results.append(
                    InlineQueryResultArticle(
                        id="opt-bluff",
                        title="🕵 Challenge Bluff!",
                        description=f"Suspect a bluff? If wrong, draw +{game.draw + 2}!",
                        input_message_content=InputTextMessageContent(
                            "🕵 <b>I think you're bluffing!</b>",
                            parse_mode=ParseMode.HTML,
                        ),
                    )
                )

        query_filter = (iq.query or "").strip().lower()
        playable_items = []
        locked_items = []
        for idx, card in enumerate(player.cards):
            can_play = bool(
                game.last_card
                and is_card_playable(
                    card,
                    game.last_card,
                    draw_pending=game.draw,
                    theme=theme,
                    allow_stack=game.settings.stack_draw,
                )
            )
            rid = f"c-{idx}-{card[0]}-{card[1]}" if can_play else f"info-{idx}"
            if len(rid) > 64:
                rid = rid[:64]
            item = _make_card_result(rid, card, theme, playable=can_play, info_text=info_text)
            if can_play:
                playable_items.append((card, item))
            else:
                locked_items.append((card, item))

        if query_filter:
            def _matches(c: tuple[str, str]) -> bool:
                label = format_card(c, theme).lower()
                return query_filter in label or query_filter in c[0] or query_filter in c[1]

            matched_play = [it for c, it in playable_items if _matches(c)]
            other_play = [it for c, it in playable_items if not _matches(c)]
            matched_lock = [it for c, it in locked_items if _matches(c)]
            other_lock = [it for c, it in locked_items if not _matches(c)]
            results.extend(matched_play + matched_lock + other_play + other_lock)
        else:
            results.extend([it for _, it in playable_items])
            results.extend([it for _, it in locked_items])

        _record_pending_inline(game, user_id, results[:50])
        await _answer_inline_safely(iq, results[:50], fallback_title="Your UNO hand")
    except Exception as exc:
        monitoring.activity_event(
            f"ERROR · UNO inline query · user={user_id} · {sanitize_error(exc)}",
            "ERROR",
        )
        await _answer_inline_safely(iq, [], fallback_title="UNO error — try again")


# ==========================================
# CHOSEN INLINE RESULT HANDLER (+ VIA_BOT FALLBACK)
# ==========================================


async def _process_inline_choice(
    context: ContextTypes.DEFAULT_TYPE,
    game: UnoGame,
    user_id: int,
    result_id: str,
) -> None:
    if not game.is_started or not game.next_player or game.next_player.id != user_id:
        return

    player = game.players.get(user_id)
    if not player:
        return

    theme = game.theme
    cards_cfg = get_theme(theme)["CARDS"]
    theme_cards = set(cards_cfg.get("THEME_CARDS", []))

    # 1. Color choice completion
    if game.chosen == "color" and result_id.startswith("col-"):
        chosen_color = result_id.removeprefix("col-")
        if chosen_color not in COLORS or not game.last_card:
            return
        game.last_card = (chosen_color, game.last_card[1])
        game.chosen = None

        if not await _verify_cards(context, game, player):
            if game.last_card[1] == "buycolor":
                game.chosen = "player"
                await context.bot.send_message(
                    chat_id=game.chat_id,
                    text=f"🎯 {player.mention}, choose a player to draw until {format_color(chosen_color, theme)}!",
                    parse_mode=ParseMode.HTML,
                    reply_markup=play_keyboard("🎯 Pick Player"),
                )
                game.restart_timer()
                return
            game.next()
            await _prompt_next_turn(context, game)
        return

    # 2. Player choice completion (7-swap or No Mercy buycolor)
    if game.chosen == "player" and result_id.startswith("plr-"):
        try:
            target_id = int(result_id.removeprefix("plr-"))
        except ValueError:
            return
        target = game.players.get(target_id)
        if not target:
            await context.bot.send_message(
                chat_id=game.chat_id,
                text="⚠️ That player is no longer in the game.",
            )
            game.chosen = None
            game.next()
            await _prompt_next_turn(context, game)
            return

        game.chosen = None
        if game.last_card and game.last_card[1] == "7":
            player.cards, target.cards = target.cards, player.cards
            await context.bot.send_message(
                chat_id=game.chat_id,
                text=f"🔄 {player.mention} swapped hands with {target.mention}!",
                parse_mode=ParseMode.HTML,
            )
            game.next()
            ended = await _verify_cards(context, game, target)
            if not ended and games.get(game.chat_id) is game:
                ended = await _verify_cards(context, game, player)
            if not ended and games.get(game.chat_id) is game:
                await _prompt_next_turn(context, game)
            return

        if game.last_card and game.last_card[1] == "buycolor":
            target_color = game.last_card[0]
            drawn: list[tuple[str, str]] = []
            for _ in range(DRAW_UNTIL_MATCH_CAP):
                card = game.deck.draw(1)[0]
                target.cards.append(card)
                drawn.append(card)
                if card[0] == target_color:
                    break
            summary = ", ".join(format_card(c, theme) for c in drawn[:12])
            if len(drawn) > 12:
                summary += f" … (+{len(drawn) - 12} more)"
            await context.bot.send_message(
                chat_id=game.chat_id,
                text=(
                    f"🌈 {target.mention} drew <b>{len(drawn)}</b> card(s) "
                    f"until {format_color(target_color, theme)}!\n<i>{summary}</i>"
                ),
                parse_mode=ParseMode.HTML,
            )
            if not await _verify_cards(context, game, target):
                game.next()
                await _prompt_next_turn(context, game)
            return

    # 3. Draw option
    if result_id == "opt-draw":
        buy = game.draw if game.draw > 0 else 1
        drawn_count = 0
        if not game.settings.draw_one and game.draw == 0 and game.last_card:
            for _ in range(DRAW_UNTIL_MATCH_CAP):
                card = game.deck.draw(1)[0]
                player.cards.append(card)
                drawn_count += 1
                if can_match_normal(card, game.last_card):
                    break
        else:
            cards_drawn = game.deck.draw(buy)
            player.cards.extend(cards_drawn)
            drawn_count = len(cards_drawn)

        await context.bot.send_message(
            chat_id=game.chat_id,
            text=f"🃏 {player.mention} drew <b>{drawn_count}</b> card(s)!",
            parse_mode=ParseMode.HTML,
        )

        # Eliminate in No Mercy if drawing pushed them over 25 cards.
        if theme == "nomercy" and len(player.cards) >= NO_MERCY_MAX_CARDS:
            game.draw = 0
            game.bluff = False
            await _verify_cards(context, game, player)
            return

        if len(game.players) > 1 and game.draw == 0:
            game.drawed = True
            game.restart_timer()
            await context.bot.send_message(
                chat_id=game.chat_id,
                text=f"🎯 {player.mention}, play a card or tap <b>Pass</b>!",
                parse_mode=ParseMode.HTML,
                reply_markup=play_keyboard(),
            )
            return

        game.draw = 0
        game.bluff = False
        game.next()
        await _prompt_next_turn(context, game)
        return

    # 4. Pass option
    if result_id == "opt-pass":
        game.draw = 0
        game.next()
        await _prompt_next_turn(context, game)
        return

    # 5. Bluff challenge option
    if result_id == "opt-bluff":
        if not game.bluff or not game.last_card_2:
            return
        game.bluff = False
        attacker_id = game.last_card_2.get("player")
        prev_card = game.last_card_2.get("card")
        attacker = game.players.get(attacker_id)
        if not attacker or not prev_card:
            return

        had_match = any(
            (c[0] == prev_card[0] or c[1] == prev_card[1])
            for c in attacker.cards
        )
        if had_match:
            penalty = game.draw
            attacker.cards.extend(game.deck.draw(penalty))
            await context.bot.send_message(
                chat_id=game.chat_id,
                text=(
                    f"🚨 <b>BLUFF CAUGHT!</b>\n"
                    f"{attacker.mention} had a matching card and drew <b>{penalty}</b> card(s)!"
                ),
                parse_mode=ParseMode.HTML,
            )
            game.draw = 0
            if not await _verify_cards(context, game, attacker):
                game.restart_timer()
                await _prompt_next_turn(context, game)
            return

        penalty = game.draw + 2
        player.cards.extend(game.deck.draw(penalty))
        await context.bot.send_message(
            chat_id=game.chat_id,
            text=(
                f"😈 <b>NO BLUFF!</b>\n"
                f"{attacker.mention} played fair — {player.mention} drew <b>{penalty}</b> card(s)!"
            ),
            parse_mode=ParseMode.HTML,
        )
        game.draw = 0
        ended = await _verify_cards(context, game, player)
        if not ended and games.get(game.chat_id) is game:
            game.next()
            await _prompt_next_turn(context, game)
        return

    # 6. Play a card: `c-<idx>-<color>-<value>`
    if not result_id.startswith("c-") or not game.last_card:
        return
    parts = result_id.split("-", 3)
    if len(parts) < 4:
        return
    try:
        card_idx = int(parts[1])
    except ValueError:
        return
    expected_color, expected_value = parts[2], parts[3]

    if not (0 <= card_idx < len(player.cards)):
        return
    card = player.cards[card_idx]
    if card[0] != expected_color or card[1] != expected_value:
        return

    if not is_card_playable(
        card,
        game.last_card,
        draw_pending=game.draw,
        theme=theme,
        allow_stack=game.settings.stack_draw,
    ):
        await context.bot.send_message(
            chat_id=game.chat_id,
            text=f"🚫 Invalid move, {player.mention}!",
            parse_mode=ParseMode.HTML,
        )
        return

    # Theme-specific card hook (e.g., minimalist Mirror)
    if card[1] in theme_cards:
        handler = THEME_CARD_HANDLERS.get(theme, {}).get(card[1])
        if handler:
            handled = await handler(context, game, user_id, card_idx)
            if handled:
                return

    # Wild cards
    if card[0] == BLACK and card[1] in {
        "colorchooser",
        "draw_four",
        "draw_six",
        "draw_ten",
        "buycolor",
    }:
        player.total_cards += 1
        game.last_card_2 = {"card": game.last_card, "player": user_id}
        played = player.cards.pop(card_idx)
        game.deck.discard_card(game.last_card)
        game.last_card = played

        if card[1] == "draw_four":
            if theme == "nomercy":
                game.reverse_order()
            game.bluff = True
            game.draw += 4
        elif card[1] == "draw_six":
            game.bluff = True
            game.draw += 6
        elif card[1] == "draw_ten":
            game.bluff = True
            game.draw += 10

        game.chosen = "color"
        game.restart_timer()
        await context.bot.send_message(
            chat_id=game.chat_id,
            text=f"🎨 {player.mention}, choose a color!",
            parse_mode=ParseMode.HTML,
            reply_markup=play_keyboard("🎨 Choose Color"),
        )
        return

    # Colored number & action cards
    player.total_cards += 1
    game.last_card_2 = {"card": game.last_card, "player": user_id}
    played = player.cards.pop(card_idx)
    game.deck.discard_card(game.last_card)
    game.last_card = played

    c_color, c_val = played
    if c_val == "draw":
        game.draw += 2
    elif c_val == "draw_gfour":
        game.draw += 4
    elif c_val == "reverse":
        game.reverse_order()
        if len(game.players) == 2:
            game.advance_player()
        await context.bot.send_message(
            chat_id=game.chat_id,
            text=f"🔁 {player.mention} reversed the turn order!",
            parse_mode=ParseMode.HTML,
        )
    elif c_val == "skip":
        skipped = game.advance_player()
        if skipped:
            await context.bot.send_message(
                chat_id=game.chat_id,
                text=f"🚫 {skipped.mention} was skipped!",
                parse_mode=ParseMode.HTML,
            )
    elif c_val == "skipall":
        await context.bot.send_message(
            chat_id=game.chat_id,
            text=f"🚫 {player.mention} <b>skipped everyone!</b> Go again!",
            parse_mode=ParseMode.HTML,
        )
        if not await _verify_cards(context, game, player):
            game.restart_timer()
            await _prompt_next_turn(context, game)
        return
    elif c_val == "discart_all":
        removed = [c for c in player.cards if c[0] == c_color]
        if removed:
            player.cards = [c for c in player.cards if c[0] != c_color]
            for rc in removed:
                game.deck.discard_card(rc)
                player.total_cards += 1
        extra = ", ".join(format_card(c, theme) for c in removed[:12])
        await context.bot.send_message(
            chat_id=game.chat_id,
            text=(
                f"🗑️ {player.mention} discarded <b>{len(removed)}</b> more card(s)!"
                + (f"\n<i>{extra}</i>" if extra else "")
            ),
            parse_mode=ParseMode.HTML,
        )
    elif game.settings.seven_zero and c_val == "7":
        if len(game.players) == 1:
            await context.bot.send_message(
                chat_id=game.chat_id,
                text="ℹ️ Not enough players to swap hands.",
            )
        else:
            game.chosen = "player"
            game.restart_timer()
            await context.bot.send_message(
                chat_id=game.chat_id,
                text=f"🔄 {player.mention}, pick a player to swap hands with!",
                parse_mode=ParseMode.HTML,
                reply_markup=play_keyboard("👤 Pick Player"),
            )
            return
    elif game.settings.seven_zero and c_val == "0":
        p_list = list(game.players.values())
        hands = [p.cards for p in p_list]
        for i, p in enumerate(p_list):
            p.cards = hands[(i - 1) % len(p_list)]
        await context.bot.send_message(
            chat_id=game.chat_id,
            text="🔁 <b>0 played!</b> Everyone passed their hand to the next player!",
            parse_mode=ParseMode.HTML,
        )
        for p in list(p_list):
            if await _verify_cards(context, game, p):
                return

    if games.get(game.chat_id) is game and not await _verify_cards(context, game, player):
        game.next()
        await _prompt_next_turn(context, game)


@safe_handler("UNO chosen inline result")
async def uno_chosen_inline_result(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    cir: ChosenInlineResult | None = update.chosen_inline_result
    if not cir or not cir.from_user:
        return

    user_id = cir.from_user.id
    result_id = cir.result_id or ""
    if not result_id or result_id == "none" or result_id.startswith("info-"):
        return

    game = player_games.get(user_id)
    if not game or not game.is_started or user_id not in game.players:
        return

    async with game.get_move_lock():
        recent = game.recent_inline.get(user_id)
        now = time.monotonic()
        if recent and recent[1] == result_id and (now - recent[0]) < 2.5:
            return
        game.recent_inline[user_id] = (now, result_id)
        game.pending_inline.pop(user_id, None)
        await _process_inline_choice(context, game, user_id, result_id)


@safe_handler("UNO via_bot inline fallback")
async def uno_via_bot_fallback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Fallback when BotFather inline feedback (/setinlinefeedback) isn't 100%.

    Telegram still delivers the user's chosen inline message (`via_bot == me`)
    into the group chat, so we resolve it using the last inline results sent
    to that user if ChosenInlineResult didn't already handle it.
    """
    msg = update.effective_message
    chat = update.effective_chat
    user = update.effective_user
    if not msg or not chat or not user or not msg.text or not msg.via_bot:
        return
    if msg.via_bot.id != context.bot.id:
        return

    game = games.get(chat.id)
    if not game or not game.is_started or not game.next_player or game.next_player.id != user.id:
        return

    # Yield briefly so ChosenInlineResult runs first whenever feedback is enabled.
    await asyncio.sleep(0.25)

    async with game.get_move_lock():
        pending = game.pending_inline.get(user.id)
        if not pending:
            return
        norm = _normalize_inline_text(msg.text)
        result_id = pending.get(norm)
        if not result_id:
            return
        recent = game.recent_inline.get(user.id)
        now = time.monotonic()
        if recent and recent[1] == result_id and (now - recent[0]) < 2.5:
            return
        game.recent_inline[user.id] = (now, result_id)
        game.pending_inline.pop(user.id, None)
        await _process_inline_choice(context, game, user.id, result_id)


# ==========================================
# SAY UNO LISTENER (NON-BLOCKING)
# ==========================================


async def uno_say_listener(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Resolve an active 5-second 'Say UNO!' prompt when the player types 'uno'."""
    msg = update.effective_message
    chat = update.effective_chat
    user = update.effective_user
    if not msg or not chat or not user or not msg.text:
        return

    game = games.get(chat.id)
    if not game or not game.say_uno_event or game.say_uno_target != user.id:
        return

    if "uno" in msg.text.lower():
        game.say_uno_event.set()


_STICKER_GEN_LOCK: asyncio.Lock | None = None


@safe_handler("UNO sticker generator")
async def uno_gen_stickers_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Owner-only: render UNO card stickers with Pillow & upload them to Telegram."""
    global _STICKER_GEN_LOCK
    msg = update.effective_message
    user = update.effective_user
    if not msg or not user:
        return
    if int(user.id) != int(OWNER_ID):
        await msg.reply_text("🚫 Owner only command.")
        return

    if _STICKER_GEN_LOCK is None:
        _STICKER_GEN_LOCK = asyncio.Lock()
    if _STICKER_GEN_LOCK.locked():
        await msg.reply_text("⏳ Sticker generation is already running!")
        return

    arg = (context.args[0].strip().lower() if context.args else "classic")
    if arg == "all":
        targets = list(THEMES.keys())
    elif arg in THEMES:
        targets = [arg]
    else:
        await msg.reply_text(
            "Usage: <code>/genunostickers [classic|colorblind|minimalist|nomercy|all]</code>",
            parse_mode=ParseMode.HTML,
        )
        return

    status_msg = await msg.reply_text(
        f"🎨 <b>Generating UNO stickers</b> for: <code>{', '.join(targets)}</code>...\n"
        "<i>This uploads ~110–140 stickers per theme to Telegram. Please wait.</i>",
        parse_mode=ParseMode.HTML,
    )

    from games.uno.sticker_gen import generate_theme_stickers

    async def _progress(text: str) -> None:
        try:
            await status_msg.edit_text(
                f"🎨 <b>Generating UNO stickers...</b>\n<code>{escape(text)}</code>",
                parse_mode=ParseMode.HTML,
            )
        except Exception:
            pass

    async with _STICKER_GEN_LOCK:
        summaries = []
        for theme in targets:
            res = await generate_theme_stickers(
                context.bot,
                OWNER_ID,
                theme,
                progress_cb=_progress,
            )
            summaries.append(
                f"✅ <b>{theme_label(theme)}</b> ({res['colored_count']} + {res['grey_count']} stickers)\n"
                f"  • <a href=\"https://t.me/addstickers/{res['colored_pack']}\">Colored Pack</a> | "
                f"<a href=\"https://t.me/addstickers/{res['grey_pack']}\">Locked Pack</a>"
            )

    await status_msg.edit_text(
        "🃏 <b>UNO Stickers Ready!</b>\n"
        "<i>Theme JSON files &amp; live cache updated.</i>\n\n" + "\n".join(summaries),
        parse_mode=ParseMode.HTML,
        disable_web_page_preview=True,
    )


def get_uno_handlers() -> list:
    """Return all PTB handlers for the UnuRobot-inspired Inline UNO feature."""
    return [
        CommandHandler(["uno", "unonew"], uno_command),
        CommandHandler("unojoin", uno_join_command),
        CommandHandler("unoleave", uno_leave_command),
        CommandHandler("unostart", uno_start_command),
        CommandHandler("unoopen", uno_open_command),
        CommandHandler("unoclose", uno_close_command),
        CommandHandler(["enduno", "unokill"], enduno_command),
        CommandHandler("unosettings", uno_settings_command),
        CommandHandler("unostats", uno_stats_command),
        CommandHandler("unorules", uno_rules_command),
        CommandHandler("genunostickers", uno_gen_stickers_command),
        CallbackQueryHandler(uno_callback, pattern=r"^uno_"),
        InlineQueryHandler(uno_inline_query),
        ChosenInlineResultHandler(uno_chosen_inline_result),
    ]
