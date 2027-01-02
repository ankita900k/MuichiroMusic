"""Muichiro Mini-Games: Trio, Card, Bomb, Hack, Bluff, Roulette, Word Exchange & Ludo."""
from __future__ import annotations

import asyncio
import html
import os
import random
from collections import Counter
from typing import Any

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update, WebAppInfo
from telegram.constants import ChatMemberStatus, ChatType, ParseMode
from telegram.ext import CallbackQueryHandler, CommandHandler, ContextTypes

from core.config import OWNER_ID
from core.error_handler import safe_handler
from muichiro_gaming import db as mdb
from muichiro_gaming.economy import ensure_games_open, fmt_money, parse_amount

# Active games keyed by chat_id
ACTIVE_TRIO: dict[int, dict[str, Any]] = {}
ACTIVE_CARD: dict[int, dict[str, Any]] = {}
ACTIVE_BOMB: dict[int, dict[str, Any]] = {}
ACTIVE_HACK: dict[int, dict[str, Any]] = {}
ACTIVE_BLUFF: dict[int, dict[str, Any]] = {}
ACTIVE_ROULETTE: dict[int, dict[str, Any]] = {}

WORD_BANK = [
    "MIST", "STAR", "WIND", "FIRE", "GOLD", "MOON", "WOLF", "KING",
    "SNOW", "CLOUD", "BLADE", "STORM", "LIGHT", "FLAME", "DREAM",
    "CROWN", "GHOST", "HEART", "MAGIC", "POWER",
]


def _sync_user(tg_user) -> dict[str, Any]:
    return mdb.get_or_create_user(
        tg_user.id,
        getattr(tg_user, "username", None),
        getattr(tg_user, "full_name", None),
    )


def _charge(user_id: int, amount: int, currency: str) -> bool:
    u = mdb.get_or_create_user(user_id)
    if currency == "gems":
        if not mdb.is_premium_active(u) and int(user_id) != int(OWNER_ID):
            return False
        if int(u["gems"]) < amount:
            return False
        mdb.update_user_fields(user_id, gems=int(u["gems"]) - amount)
        return True
    if int(u["coins"]) < amount:
        return False
    mdb.update_user_fields(user_id, coins=int(u["coins"]) - amount)
    return True


def _payout(user_id: int, pot: int, currency: str, game_key: str, bet: int = 0) -> tuple[int, int]:
    """Pay winner after 5% Premium / 10% Normal tax. Returns ``(net_payout, xp_gained)``."""
    u = mdb.get_or_create_user(user_id)
    tax_rate = 0.05 if mdb.is_premium_active(u) else 0.10
    net = max(1, int(pot * (1.0 - tax_rate))) if pot > 0 else 0
    if currency == "gems":
        mdb.add_gems(user_id, net)
        mdb.record_minigame_result(user_id, game_key, won=True, net_gems=net - bet)
    else:
        mdb.add_coins(user_id, net)
        mdb.record_minigame_result(user_id, game_key, won=True, net_coins=net - bet)
    xp = mdb.add_xp(user_id, 50)
    return net, xp


def _refund(user_id: int, amount: int, currency: str) -> None:
    if amount <= 0:
        return
    if currency == "gems":
        mdb.add_gems(user_id, amount)
    else:
        mdb.add_coins(user_id, amount)


def _fmt_cur(amount: int, currency: str) -> str:
    return f"{amount:,} 💎" if currency == "gems" else fmt_money(amount)


async def _is_admin(update: Update, context: ContextTypes.DEFAULT_TYPE) -> bool:
    chat = update.effective_chat
    user = update.effective_user
    if not chat or not user:
        return False
    if int(user.id) == int(OWNER_ID):
        return True
    if chat.type == ChatType.PRIVATE:
        return True
    try:
        m = await context.bot.get_chat_member(chat.id, user.id)
        return m.status in (ChatMemberStatus.ADMINISTRATOR, ChatMemberStatus.OWNER)
    except Exception:
        return False


def _parse_currency(args: list[str], default: str = "coins") -> str:
    for a in args:
        al = a.lower()
        if al in ("gem", "gems"):
            return "gems"
        if al in ("coin", "coins"):
            return "coins"
    return default


# ── Shared Guide, Smart /join & Rankings ─────────────────────────────────

@safe_handler("Mini-games guide")
async def game_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await update.effective_message.reply_text(
        "🎮 <b>𝐌𝐮𝐢𝐜𝐡𝐢𝐫𝐨 𝐌𝐢𝐧𝐢-𝐆𝐚𝐦𝐞𝐬</b>\n"
        "━━━━━━━━━━━━━━━━━━━━\n\n"
        "♠️ <b>Trio (Teen Patti)</b>\n"
        "• <code>/trio &lt;amount&gt; [players]</code> • <code>/join</code>\n\n"
        "🃏 <b>Muichiro Card Game</b>\n"
        "• <code>/card &lt;amount&gt; &lt;players&gt;</code> • <code>/bet &lt;amt&gt; [coins|gems]</code> • <code>/flip a|b|c|d</code>\n\n"
        "💣 <b>Muichiro Bomb Game</b>\n"
        "• <code>/bomb &lt;amount&gt;</code> • <code>/join</code> • <code>/pass</code> • <code>/bombcancel</code>\n\n"
        "💻 <b>Muichiro Hack (Bulls &amp; Cows)</b>\n"
        "• <code>/hack &lt;amount&gt; &lt;3-6 digits&gt;</code> • <code>/hack p &lt;digits&gt;</code> (practice)\n"
        "• <code>/register &lt;amt&gt;</code> • <code>/hguess &lt;code&gt;</code> • <code>/end_hack</code>\n\n"
        "🎭 <b>Muichiro Bluff</b>\n"
        "• <code>/bluff &lt;amount&gt; &lt;players&gt;</code> • <code>/enter &lt;amt&gt;</code> • <code>/drop a [b]</code> • <code>/judge</code>\n\n"
        "🎲 <b>Muichiro Roulette</b>\n"
        "• <code>/roulette &lt;amount&gt; &lt;players&gt;</code> • <code>/join</code> • <code>/bid &lt;amount&gt;</code> (in DM)\n\n"
        "🔤 <b>Word Exchange</b>\n"
        "• <code>/wordgame</code> • <code>/task</code> • <code>/word</code> • <code>/exch &lt;A&gt; &lt;B&gt;</code>\n\n"
        "🎯 <b>Ludo Mini App:</b> <code>/ludo</code>\n"
        "🏆 <b>Ranks:</b> <code>/rank</code> • <code>/myrank</code> • <code>/leaders [game]</code>\n"
        "<i>Winnings tax: 10% Normal • 5% Premium</i>\n"
        "📖 <a href=\"https://t.me/MuichiroUpdates/54\">Full Mini-Games Guide</a> • "
        "<a href=\"https://t.me/MuichiroUpdates/58\">Feature Index</a>",
        parse_mode=ParseMode.HTML,
    )


@safe_handler("Rank")
async def rank_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    msg = update.effective_message
    target = (
        msg.reply_to_message.from_user
        if msg.reply_to_message and msg.reply_to_message.from_user and not msg.reply_to_message.from_user.is_bot
        else update.effective_user
    )
    stats = mdb.get_minigame_stats(target.id)
    if not stats:
        await msg.reply_text(
            f"🎮 <b>{html.escape(target.full_name)}</b> hasn't played any Muichiro mini-games yet!\n"
            "Try <code>/game</code> to get started.",
            parse_mode=ParseMode.HTML,
        )
        return
    total_wins = sum(v["wins"] for v in stats.values())
    total_played = sum(v["played"] for v in stats.values())
    lines = [
        f"• <b>{gk.title()}:</b> {st['wins']}W / {st['played']}P (net {fmt_money(st['net_coins'])})"
        for gk, st in sorted(stats.items())
    ]
    await msg.reply_text(
        f"🏅 <b>{html.escape(target.full_name)} • Game Rank</b>\n"
        f"━━━━━━━━━━━━━━━━━━━━\n"
        f"Total Wins: <b>{total_wins}</b> / {total_played} played\n\n"
        + "\n".join(lines),
        parse_mode=ParseMode.HTML,
    )


@safe_handler("Leaders")
async def leaders_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    gk = context.args[0].lower() if context.args else None
    valid = {"trio", "card", "bomb", "hack", "bluff", "roulette", "word"}
    if gk not in valid:
        gk = None
    rows = mdb.get_minigame_leaders(gk, 10)
    title = f"𝐌𝐮𝐢𝐜𝐡𝐢𝐫𝐨 {gk.title()} 𝐋𝐞𝐚𝐝𝐞𝐫𝐬" if gk else "𝐌𝐮𝐢𝐜𝐡𝐢𝐫𝐨 𝐌𝐢𝐧𝐢-𝐆𝐚𝐦𝐞 𝐋𝐞𝐚𝐝𝐞𝐫𝐬"
    if not rows:
        await update.effective_message.reply_text(f"🏆 <b>{title}</b>\n\n<i>No wins recorded yet!</i>", parse_mode=ParseMode.HTML)
        return
    medals = ["🥇", "🥈", "🥉"]
    lines = []
    for i, r in enumerate(rows, start=1):
        name = html.escape(str(r.get("username") or r.get("full_name") or r["user_id"]))
        m = medals[i - 1] if i <= 3 else f"<b>{i}.</b>"
        lines.append(f"{m} {name} — <b>{r['wins']} wins</b> ({fmt_money(r['net_coins'])})")
    await update.effective_message.reply_text(
        f"🏆 <b>{title}</b>\n━━━━━━━━━━━━━━━━━━━━\n\n" + "\n".join(lines),
        parse_mode=ParseMode.HTML,
    )


# ── Smart /join router for Bomb, Trio, Roulette ──────────────────────────

@safe_handler("Join game")
async def join_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    chat = update.effective_chat
    if not chat:
        return
    if chat.id in ACTIVE_BOMB and not ACTIVE_BOMB[chat.id]["started"]:
        await _join_bomb(update, context)
        return
    if chat.id in ACTIVE_TRIO and not ACTIVE_TRIO[chat.id]["started"]:
        await _join_trio(update, context)
        return
    if chat.id in ACTIVE_ROULETTE and not ACTIVE_ROULETTE[chat.id]["started"]:
        await _join_roulette(update, context)
        return
    if chat.id in ACTIVE_CARD and not ACTIVE_CARD[chat.id]["started"]:
        await bet_command(update, context)
        return
    if chat.id in ACTIVE_HACK and not ACTIVE_HACK[chat.id]["started"]:
        await register_command(update, context)
        return
    if chat.id in ACTIVE_BLUFF and not ACTIVE_BLUFF[chat.id]["started"]:
        await enter_command(update, context)
        return
    await update.effective_message.reply_text(
        "ℹ️ No open game lobby in this chat. Start one with <code>/bomb</code>, <code>/card</code>, "
        "<code>/trio</code>, <code>/hack</code>, <code>/bluff</code>, or <code>/roulette</code>!",
        parse_mode=ParseMode.HTML,
    )


# ── 1. TRIO CARD GAME (Teen Patti style) ─────────────────────────────────

def _trio_hand_rank(cards: list[int]) -> tuple[int, int, str]:
    s = sorted(cards, reverse=True)
    total = sum(s)
    if s[0] == s[1] == s[2]:
        return (4, total, f"Trio ({s[0]}-{s[1]}-{s[2]})")
    if s[0] - 1 == s[1] and s[1] - 1 == s[2]:
        return (3, total, f"Sequence ({s[2]}-{s[1]}-{s[0]})")
    if len(set(s)) == 2:
        pair_val = Counter(s).most_common(1)[0][0]
        return (2, pair_val * 100 + total, f"Pair ({pair_val}s)")
    return (1, total, f"Sum ({total})")


def _trio_kb(chat_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton("👁 Show Cards", callback_data=f"mg:trio:show:{chat_id}"),
            InlineKeyboardButton("📞 Call/Blind", callback_data=f"mg:trio:call:{chat_id}"),
        ],
        [
            InlineKeyboardButton("⬆️ Raise 2×", callback_data=f"mg:trio:raise:{chat_id}"),
            InlineKeyboardButton("🏳️ Pack", callback_data=f"mg:trio:pack:{chat_id}"),
        ],
        [
            InlineKeyboardButton("🆚 Side Show", callback_data=f"mg:trio:side:{chat_id}"),
            InlineKeyboardButton("🎴 Showdown", callback_data=f"mg:trio:down:{chat_id}"),
        ],
    ])


@safe_handler("Trio start")
async def trio_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    msg = update.effective_message
    chat = update.effective_chat
    user = update.effective_user
    if not msg or not chat or not user or not await ensure_games_open(update):
        return
    if chat.id in ACTIVE_TRIO:
        await msg.reply_text("♠️ A Trio game is already active here! Use <code>/join</code>.", parse_mode=ParseMode.HTML)
        return
    amt = parse_amount(context.args[0]) if context.args else 500
    if not amt or amt < 100:
        await msg.reply_text("Usage: <code>/trio &lt;amount (min 100)&gt; [max_players]</code>", parse_mode=ParseMode.HTML)
        return
    max_p = int(context.args[1]) if len(context.args) > 1 and context.args[1].isdigit() else 6
    max_p = max(2, min(10, max_p))
    _sync_user(user)
    if not _charge(user.id, amt, "coins"):
        await msg.reply_text(f"💸 You need <b>{fmt_money(amt)}</b> to host Trio!", parse_mode=ParseMode.HTML)
        return
    pot_part = max(1, int(amt * 0.10))
    chips = amt - pot_part
    ACTIVE_TRIO[chat.id] = {
        "host": user.id, "amount": amt, "max_players": max_p, "started": False,
        "pot": pot_part, "current_stake": max(10, pot_part // 2), "turn_idx": 0,
        "players": {user.id: {"name": user.full_name, "chips": chips, "cards": [], "seen": False, "packed": False}},
        "order": [user.id],
    }
    await msg.reply_text(
        f"♠️ <b>𝐌𝐮𝐢𝐜𝐡𝐢𝐫𝐨 𝐓𝐫𝐢𝐨 (Teen Patti)</b>\n"
        f"Buy-in: <b>{fmt_money(amt)}</b> (10% pot, 90% chips)\n"
        f"Players: 1/{max_p}\n\n"
        f"Join with <code>/join</code> or tap below! Host starts with button when 2+ joined.",
        parse_mode=ParseMode.HTML,
        reply_markup=InlineKeyboardMarkup([[
            InlineKeyboardButton("➕ Join Trio", callback_data=f"mg:trio:join:{chat.id}"),
            InlineKeyboardButton("▶️ Start", callback_data=f"mg:trio:start:{chat.id}"),
        ]]),
    )


async def _join_trio(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    chat = update.effective_chat
    user = update.effective_user
    g = ACTIVE_TRIO.get(chat.id)
    if not g or g["started"]:
        return
    if user.id in g["players"]:
        await update.effective_message.reply_text("You're already in this Trio lobby!")
        return
    if len(g["players"]) >= g["max_players"]:
        await update.effective_message.reply_text("Lobby is full!")
        return
    _sync_user(user)
    if not _charge(user.id, g["amount"], "coins"):
        await update.effective_message.reply_text(f"💸 You need <b>{fmt_money(g['amount'])}</b> to join!", parse_mode=ParseMode.HTML)
        return
    pot_part = max(1, int(g["amount"] * 0.10))
    g["pot"] += pot_part
    g["players"][user.id] = {"name": user.full_name, "chips": g["amount"] - pot_part, "cards": [], "seen": False, "packed": False}
    g["order"].append(user.id)
    await update.effective_message.reply_text(
        f"➕ <b>{html.escape(user.full_name)}</b> joined Trio! ({len(g['players'])}/{g['max_players']})",
        parse_mode=ParseMode.HTML,
    )


def _start_trio_game(chat_id: int) -> str:
    g = ACTIVE_TRIO[chat_id]
    deck = [n for n in range(1, 11) for _ in range(4)]
    random.shuffle(deck)
    for uid in g["order"]:
        g["players"][uid]["cards"] = [deck.pop(), deck.pop(), deck.pop()]
    g["started"] = True
    g["turn_idx"] = 0
    cur_uid = g["order"][0]
    return (
        f"♠️ <b>Trio Started!</b> ({len(g['order'])} players)\n"
        f"Pot: <b>{fmt_money(g['pot'])}</b> | Base Stake: <b>{fmt_money(g['current_stake'])}</b>\n"
        f"Turn: <b>{html.escape(g['players'][cur_uid]['name'])}</b>\n\n"
        "<i>Tap Show Cards (private alert), Call/Blind, Raise 2×, Pack, Side Show, or Showdown!</i>"
    )


def _finish_trio(chat_id: int, winner_id: int, reason: str) -> str:
    g = ACTIVE_TRIO.pop(chat_id)
    net, xp = _payout(winner_id, g["pot"], "coins", "trio", g["amount"])
    for uid, p in g["players"].items():
        if p["chips"] > 0:
            _refund(uid, p["chips"], "coins")
        if uid != winner_id:
            mdb.record_minigame_result(uid, "trio", won=False, net_coins=-g["amount"])
    return (
        f"🏆 <b>{html.escape(g['players'][winner_id]['name'])} wins Trio!</b>\n"
        f"{reason}\n"
        f"💰 Won <b>{fmt_money(net)}</b> (unused chips refunded) | ⚡ +{xp} XP"
    )


# ── 2. MUICHIRO CARD GAME (4 hidden cards, 4 rounds) ─────────────────────

@safe_handler("Card game start")
async def card_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    msg = update.effective_message
    chat = update.effective_chat
    user = update.effective_user
    if not msg or not chat or not user or not await ensure_games_open(update):
        return
    if chat.id in ACTIVE_CARD:
        await msg.reply_text("🃏 A Card game is already active here! Join with <code>/bet &lt;amt&gt;</code>.", parse_mode=ParseMode.HTML)
        return
    if len(context.args) < 2 or not context.args[1].isdigit():
        await msg.reply_text("Usage: <code>/card &lt;amount&gt; &lt;players (2-6)&gt; [coins|gems]</code>", parse_mode=ParseMode.HTML)
        return
    amt = parse_amount(context.args[0])
    max_p = max(2, min(6, int(context.args[1])))
    currency = _parse_currency(context.args[2:])
    if not amt:
        return
    _sync_user(user)
    if not _charge(user.id, amt, currency):
        await msg.reply_text(f"💸 Insufficient {currency} to start Card game ({_fmt_cur(amt, currency)}).", parse_mode=ParseMode.HTML)
        return
    ACTIVE_CARD[chat.id] = {
        "host": user.id, "amount": amt, "currency": currency, "max_players": max_p,
        "started": False, "round": 1, "plays": {},
        "players": {user.id: {"name": user.full_name, "hand": {}, "score": 0}},
    }
    await msg.reply_text(
        f"🃏 <b>𝐌𝐮𝐢𝐜𝐡𝐢𝐫𝐨 𝐂𝐚𝐫𝐝 𝐆𝐚𝐦𝐞</b>\n"
        f"Bet: <b>{_fmt_cur(amt, currency)}</b> | Players: 1/{max_p}\n\n"
        f"Join with <code>/bet {amt} {currency}</code>!",
        parse_mode=ParseMode.HTML,
    )


def _deal_equal_hands(count: int) -> list[dict[str, int]]:
    # Deal 4 cards (1-10) with equal sum across all players
    base = [random.randint(1, 10) for _ in range(4)]
    target_sum = sum(base)
    hands = [list(base)]
    for _ in range(count - 1):
        cand = [random.randint(1, 10) for _ in range(4)]
        diff = target_sum - sum(cand)
        for _step in range(abs(diff)):
            idx = random.randint(0, 3)
            if diff > 0 and cand[idx] < 10:
                cand[idx] += 1
            elif diff < 0 and cand[idx] > 1:
                cand[idx] -= 1
        hands.append(cand)
    labels = ["a", "b", "c", "d"]
    out = []
    for h in hands:
        random.shuffle(h)
        out.append({labels[i]: h[i] for i in range(4)})
    return out


@safe_handler("Card bet join")
async def bet_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    msg = update.effective_message
    chat = update.effective_chat
    user = update.effective_user
    g = ACTIVE_CARD.get(chat.id)
    if not g or g["started"]:
        await msg.reply_text("ℹ️ No open Card game lobby here.", parse_mode=ParseMode.HTML)
        return
    if user.id in g["players"]:
        await msg.reply_text("You already joined this Card game!")
        return
    _sync_user(user)
    if not _charge(user.id, g["amount"], g["currency"]):
        await msg.reply_text(f"💸 Need <b>{_fmt_cur(g['amount'], g['currency'])}</b> to join!", parse_mode=ParseMode.HTML)
        return
    g["players"][user.id] = {"name": user.full_name, "hand": {}, "score": 0}
    if len(g["players"]) < g["max_players"]:
        await msg.reply_text(
            f"🃏 <b>{html.escape(user.full_name)}</b> joined! ({len(g['players'])}/{g['max_players']})",
            parse_mode=ParseMode.HTML,
        )
        return
    hands = _deal_equal_hands(len(g["players"]))
    for (uid, p), h in zip(g["players"].items(), hands):
        p["hand"] = h
    g["started"] = True
    await msg.reply_text(
        f"🃏 <b>Card Game Started! Round 1/4</b>\n"
        f"Pot: <b>{_fmt_cur(g['amount'] * len(g['players']), g['currency'])}</b>\n"
        f"All players received 4 equal-sum hidden cards (<code>a, b, c, d</code>).\n\n"
        f"Play your card: <code>/flip a</code>, <code>b</code>, <code>c</code>, or <code>d</code>!",
        parse_mode=ParseMode.HTML,
    )


@safe_handler("Card flip")
async def flip_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    msg = update.effective_message
    chat = update.effective_chat
    user = update.effective_user
    g = ACTIVE_CARD.get(chat.id)
    if not g or not g["started"]:
        return
    if user.id not in g["players"]:
        return
    if user.id in g["plays"]:
        await msg.reply_text("You already flipped a card this round!")
        return
    choice = context.args[0].lower().strip() if context.args else ""
    p = g["players"][user.id]
    if choice not in p["hand"]:
        avail = ", ".join(p["hand"].keys())
        await msg.reply_text(f"Pick one of your remaining cards: <code>{avail}</code>", parse_mode=ParseMode.HTML)
        return
    val = p["hand"].pop(choice)
    g["plays"][user.id] = (choice, val)
    if len(g["plays"]) < len(g["players"]):
        await msg.reply_text(f"🃏 <b>{html.escape(p['name'])}</b> flipped card <code>{choice}</code> ({len(g['plays'])}/{len(g['players'])})", parse_mode=ParseMode.HTML)
        return
    # Score round (ties award points to ALL tied highest players)
    total_pts = sum(v for _, v in g["plays"].values())
    max_val = max(v for _, v in g["plays"].values())
    winners = [uid for uid, (_, v) in g["plays"].items() if v == max_val]
    reveal_lines = []
    for uid, (lbl, v) in g["plays"].items():
        mark = "👑" if uid in winners else "•"
        reveal_lines.append(f"{mark} <b>{html.escape(g['players'][uid]['name'])}</b>: {lbl.upper()} → <b>{v}</b>")
    for uid in winners:
        g["players"][uid]["score"] += total_pts
    g["plays"].clear()
    g["round"] += 1
    if g["round"] <= 4:
        await msg.reply_text(
            f"🃏 <b>Round {g['round'] - 1} Result</b> (+{total_pts} pts to tied high!)\n"
            + "\n".join(reveal_lines)
            + f"\n\nNext: <b>Round {g['round']}/4</b> — use <code>/flip a|b|c|d</code>!",
            parse_mode=ParseMode.HTML,
        )
        return
    ACTIVE_CARD.pop(chat.id, None)
    pot = g["amount"] * len(g["players"])
    top_score = max(x["score"] for x in g["players"].values())
    champ_ids = [uid for uid, x in g["players"].items() if x["score"] == top_score]
    split = pot // len(champ_ids)
    names = []
    for uid in champ_ids:
        net, _ = _payout(uid, split, g["currency"], "card", g["amount"])
        names.append(f"<b>{html.escape(g['players'][uid]['name'])}</b> ({_fmt_cur(net, g['currency'])})")
    for uid in g["players"]:
        if uid not in champ_ids:
            mdb.record_minigame_result(uid, "card", won=False, net_coins=-g["amount"] if g["currency"] == "coins" else 0)
    score_board = "\n".join(
        f"• {html.escape(x['name'])}: <b>{x['score']} pts</b>"
        for x in sorted(g["players"].values(), key=lambda z: z["score"], reverse=True)
    )
    await msg.reply_text(
        f"🃏 <b>Final Round Result</b>\n" + "\n".join(reveal_lines) + "\n\n"
        f"🏆 <b>Final Scores:</b>\n{score_board}\n\n"
        f"👑 Winner(s): {', '.join(names)}",
        parse_mode=ParseMode.HTML,
    )


# ── 3. MUICHIRO BOMB GAME ────────────────────────────────────────────────

def _bomb_kb(chat_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([[
        InlineKeyboardButton("💣 Pass Bomb!", callback_data=f"mg:bomb:pass:{chat_id}"),
    ]])


@safe_handler("Bomb start")
async def bomb_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    msg = update.effective_message
    chat = update.effective_chat
    user = update.effective_user
    if not msg or not chat or not user or not await ensure_games_open(update):
        return
    if chat.id in ACTIVE_BOMB:
        await msg.reply_text("💣 A Bomb game is already running here! Use <code>/join</code>.", parse_mode=ParseMode.HTML)
        return
    amt = parse_amount(context.args[0]) if context.args else 500
    if not amt:
        return
    _sync_user(user)
    if not _charge(user.id, amt, "coins"):
        await msg.reply_text(f"💸 You need <b>{fmt_money(amt)}</b> to start Bomb!", parse_mode=ParseMode.HTML)
        return
    ACTIVE_BOMB[chat.id] = {
        "host": user.id, "amount": amt, "started": False,
        "players": {user.id: user.full_name}, "alive": [], "holder": None,
        "passes_left": 0, "pot": amt,
    }
    await msg.reply_text(
        f"💣 <b>𝐌𝐮𝐢𝐜𝐡𝐢𝐫𝐨 𝐁𝐨𝐦𝐛 𝐆𝐚𝐦𝐞</b>\n"
        f"Entry: <b>{fmt_money(amt)}</b> | Host: <b>{html.escape(user.full_name)}</b>\n\n"
        f"Join with <code>/join</code>! Host starts with button below (2+ players).",
        parse_mode=ParseMode.HTML,
        reply_markup=InlineKeyboardMarkup([[
            InlineKeyboardButton("➕ Join Bomb", callback_data=f"mg:bomb:join:{chat.id}"),
            InlineKeyboardButton("▶️ Start", callback_data=f"mg:bomb:start:{chat.id}"),
        ]]),
    )


async def _join_bomb(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    chat = update.effective_chat
    user = update.effective_user
    g = ACTIVE_BOMB.get(chat.id)
    if not g or g["started"]:
        return
    if user.id in g["players"]:
        await update.effective_message.reply_text("You already joined this Bomb lobby!")
        return
    _sync_user(user)
    if not _charge(user.id, g["amount"], "coins"):
        await update.effective_message.reply_text(f"💸 Need <b>{fmt_money(g['amount'])}</b> to join!", parse_mode=ParseMode.HTML)
        return
    g["players"][user.id] = user.full_name
    g["pot"] += g["amount"]
    await update.effective_message.reply_text(
        f"💣 <b>{html.escape(user.full_name)}</b> joined! ({len(g['players'])} players • Pot: {fmt_money(g['pot'])})",
        parse_mode=ParseMode.HTML,
    )


def _pass_bomb_logic(chat_id: int, actor_id: int) -> tuple[str, bool]:
    """Returns ``(html_text, finished)``."""
    g = ACTIVE_BOMB.get(chat_id)
    if not g or not g["started"]:
        return "", True
    if actor_id != g["holder"]:
        return "⚠️ You're not holding the bomb!", False
    g["passes_left"] -= 1
    if g["passes_left"] <= 0:
        boom_uid = g["holder"]
        boom_name = g["players"][boom_uid]
        g["alive"].remove(boom_uid)
        mdb.record_minigame_result(boom_uid, "bomb", won=False, net_coins=-g["amount"])
        if len(g["alive"]) == 1:
            win_uid = g["alive"][0]
            win_name = g["players"][win_uid]
            net, xp = _payout(win_uid, g["pot"], "coins", "bomb", g["amount"])
            ACTIVE_BOMB.pop(chat_id, None)
            return (
                f"💥 <b>BOOM!</b> <b>{html.escape(boom_name)}</b> exploded!\n\n"
                f"🏆 <b>{html.escape(win_name)}</b> survives &amp; wins <b>{fmt_money(net)}</b>! ⚡ +{xp} XP",
                True,
            )
        g["holder"] = random.choice(g["alive"])
        g["passes_left"] = random.randint(2, 6)
        return (
            f"💥 <b>BOOM!</b> <b>{html.escape(boom_name)}</b> is eliminated! ({len(g['alive'])} left)\n"
            f"💣 New bomb holder: <b>{html.escape(g['players'][g['holder']])}</b> — use <code>/pass</code>!",
            False,
        )
    others = [uid for uid in g["alive"] if uid != actor_id]
    nxt = random.choice(others)
    g["holder"] = nxt
    return (
        f"💨 Passed! Now <b>{html.escape(g['players'][nxt])}</b> holds the ticking bomb! "
        f"Use <code>/pass</code>!",
        False,
    )


@safe_handler("Pass bomb")
async def pass_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    chat = update.effective_chat
    if chat.id not in ACTIVE_BOMB:
        return
    text, done = _pass_bomb_logic(chat.id, update.effective_user.id)
    if text:
        await update.effective_message.reply_text(
            text, parse_mode=ParseMode.HTML,
            reply_markup=None if done else _bomb_kb(chat.id),
        )


@safe_handler("Cancel bomb")
async def bombcancel_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    chat = update.effective_chat
    if chat.id not in ACTIVE_BOMB:
        return
    if not await _is_admin(update, context):
        await update.effective_message.reply_text("🔐 Only admins can cancel an active Bomb game.", parse_mode=ParseMode.HTML)
        return
    g = ACTIVE_BOMB.pop(chat.id)
    for uid in g["players"]:
        _refund(uid, g["amount"], "coins")
    await update.effective_message.reply_text("🛑 Bomb game cancelled. Entry fees refunded!", parse_mode=ParseMode.HTML)


# ── 4. MUICHIRO HACK GAME (Bulls & Cows + Practice Mode) ─────────────────

def _hack_score(secret: str, guess: str) -> tuple[int, int]:
    hacks = sum(1 for a, b in zip(secret, guess) if a == b)
    sc, gc = Counter(secret), Counter(guess)
    common = sum((sc & gc).values())
    glitches = common - hacks
    return hacks, glitches


@safe_handler("Hack start")
async def hack_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    msg = update.effective_message
    chat = update.effective_chat
    user = update.effective_user
    if not msg or not chat or not user or not await ensure_games_open(update):
        return
    if chat.id in ACTIVE_HACK:
        await msg.reply_text("💻 A Hack game is active! Guess with <code>/hguess &lt;code&gt;</code>.", parse_mode=ParseMode.HTML)
        return
    if not context.args:
        await msg.reply_text(
            "Usage:\n• <code>/hack &lt;amount&gt; &lt;digits 3-6&gt;</code>\n• <code>/hack p &lt;digits 3-6&gt;</code> (Practice mode)",
            parse_mode=ParseMode.HTML,
        )
        return
    practice = context.args[0].lower() == "p"
    if practice:
        digits = int(context.args[1]) if len(context.args) > 1 and context.args[1].isdigit() else 4
        digits = max(3, min(6, digits))
        secret = "".join(str(random.randint(0, 9)) for _ in range(digits))
        ACTIVE_HACK[chat.id] = {
            "host": user.id, "practice": True, "amount": 0, "currency": "coins",
            "digits": digits, "secret": secret, "players": {user.id: user.full_name},
            "started": True, "tries": 0,
        }
        await msg.reply_text(
            f"💻 <b>Practice Hack Started!</b> ({digits}-digit code)\n"
            f"Guess with <code>/hguess &lt;{digits}-digit number&gt;</code> (no coins/rank affected).",
            parse_mode=ParseMode.HTML,
        )
        return

    amt = parse_amount(context.args[0])
    digits = int(context.args[1]) if len(context.args) > 1 and context.args[1].isdigit() else 4
    digits = max(3, min(6, digits))
    currency = _parse_currency(context.args[2:])
    if not amt:
        return
    _sync_user(user)
    if not _charge(user.id, amt, currency):
        await msg.reply_text(f"💸 Insufficient {currency} ({_fmt_cur(amt, currency)}).", parse_mode=ParseMode.HTML)
        return
    secret = "".join(str(random.randint(0, 9)) for _ in range(digits))
    ACTIVE_HACK[chat.id] = {
        "host": user.id, "practice": False, "amount": amt, "currency": currency,
        "digits": digits, "secret": secret, "players": {user.id: user.full_name},
        "started": True, "tries": 0,
    }
    await msg.reply_text(
        f"💻 <b>𝐌𝐮𝐢𝐜𝐡𝐢𝐫𝐨 𝐇𝐚𝐜𝐤 𝐆𝐚𝐦𝐞!</b> ({digits}-digit password)\n"
        f"Entry: <b>{_fmt_cur(amt, currency)}</b> | Join: <code>/register {amt} {currency}</code>\n"
        f"Crack it: <code>/hguess &lt;{digits} digits&gt;</code>",
        parse_mode=ParseMode.HTML,
    )


@safe_handler("Hack register")
async def register_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    chat = update.effective_chat
    user = update.effective_user
    g = ACTIVE_HACK.get(chat.id)
    if not g or g["practice"]:
        return
    if user.id in g["players"]:
        await update.effective_message.reply_text("You're already in this Hack game!")
        return
    _sync_user(user)
    if not _charge(user.id, g["amount"], g["currency"]):
        await update.effective_message.reply_text(f"💸 Need {_fmt_cur(g['amount'], g['currency'])}!", parse_mode=ParseMode.HTML)
        return
    g["players"][user.id] = user.full_name
    await update.effective_message.reply_text(f"💻 <b>{html.escape(user.full_name)}</b> joined the Hack! ({len(g['players'])} players)", parse_mode=ParseMode.HTML)


@safe_handler("Hack guess")
async def hguess_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    msg = update.effective_message
    chat = update.effective_chat
    user = update.effective_user
    g = ACTIVE_HACK.get(chat.id)
    if not g:
        return
    if not g["practice"] and user.id not in g["players"]:
        await msg.reply_text(f"Join first with <code>/register {g['amount']}</code>!", parse_mode=ParseMode.HTML)
        return
    guess = (context.args[0].strip() if context.args else "")
    if not guess.isdigit() or len(guess) != g["digits"]:
        await msg.reply_text(f"Enter exactly <b>{g['digits']} digits</b>: <code>/hguess {'1'*g['digits']}</code>", parse_mode=ParseMode.HTML)
        return
    g["tries"] += 1
    hacks, glitches = _hack_score(g["secret"], guess)
    if hacks == g["digits"]:
        ACTIVE_HACK.pop(chat.id, None)
        if g["practice"]:
            await msg.reply_text(f"🎉 <b>CRACKED!</b> Code was <code>{g['secret']}</code> in {g['tries']} tries!", parse_mode=ParseMode.HTML)
            return
        pot = g["amount"] * len(g["players"])
        net, xp = _payout(user.id, pot, g["currency"], "hack", g["amount"])
        for uid in g["players"]:
            if uid != user.id:
                mdb.record_minigame_result(uid, "hack", won=False, net_coins=-g["amount"] if g["currency"] == "coins" else 0)
        await msg.reply_text(
            f"🔓 <b>{html.escape(user.full_name)} CRACKED THE CODE!</b>\n"
            f"Password: <code>{g['secret']}</code> ({g['tries']} attempts)\n"
            f"💰 Won <b>{_fmt_cur(net, g['currency'])}</b> | ⚡ +{xp} XP",
            parse_mode=ParseMode.HTML,
        )
        return
    await msg.reply_text(
        f"💻 <code>{guess}</code> → <b>{hacks} Hacks</b> (exact) • <b>{glitches} Glitches</b> (wrong spot)",
        parse_mode=ParseMode.HTML,
    )


@safe_handler("End hack")
async def end_hack_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    chat = update.effective_chat
    g = ACTIVE_HACK.get(chat.id)
    if not g:
        return
    if update.effective_user.id != g["host"] and not await _is_admin(update, context):
        await update.effective_message.reply_text("Only the host or an admin can end the Hack game.")
        return
    ACTIVE_HACK.pop(chat.id, None)
    if not g["practice"]:
        for uid in g["players"]:
            _refund(uid, g["amount"], g["currency"])
    await update.effective_message.reply_text(f"🛑 Hack ended! Code was <code>{g['secret']}</code>.", parse_mode=ParseMode.HTML)


# ── 5. MUICHIRO BLUFF GAME ───────────────────────────────────────────────

@safe_handler("Bluff start")
async def bluff_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    msg = update.effective_message
    chat = update.effective_chat
    user = update.effective_user
    if not msg or not chat or not user or not await ensure_games_open(update):
        return
    if chat.id in ACTIVE_BLUFF:
        await msg.reply_text("🎭 A Bluff game is already running! Join with <code>/enter</code>.", parse_mode=ParseMode.HTML)
        return
    if len(context.args) < 2 or not context.args[1].isdigit():
        await msg.reply_text("Usage: <code>/bluff &lt;amount&gt; &lt;players (2-6)&gt; [coins|gems]</code>", parse_mode=ParseMode.HTML)
        return
    amt = parse_amount(context.args[0])
    max_p = max(2, min(6, int(context.args[1])))
    currency = _parse_currency(context.args[2:])
    if not amt:
        return
    _sync_user(user)
    if not _charge(user.id, amt, currency):
        await msg.reply_text(f"💸 Need {_fmt_cur(amt, currency)}!", parse_mode=ParseMode.HTML)
        return
    ACTIVE_BLUFF[chat.id] = {
        "host": user.id, "amount": amt, "currency": currency, "max_players": max_p,
        "started": False, "order": [user.id], "turn_idx": 0, "required": random.randint(1, 4),
        "table": [], "last_play": None,
        "players": {user.id: {"name": user.full_name, "hand": {}}},
    }
    await msg.reply_text(
        f"🎭 <b>𝐌𝐮𝐢𝐜𝐡𝐢𝐫𝐨 𝐁𝐥𝐮𝐟𝐟</b>\n"
        f"Entry: <b>{_fmt_cur(amt, currency)}</b> | Players: 1/{max_p}\n"
        f"Join with <code>/enter {amt} {currency}</code>!",
        parse_mode=ParseMode.HTML,
    )


@safe_handler("Bluff enter")
async def enter_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    msg = update.effective_message
    chat = update.effective_chat
    user = update.effective_user
    g = ACTIVE_BLUFF.get(chat.id)
    if not g or g["started"]:
        return
    if user.id in g["players"]:
        return
    _sync_user(user)
    if not _charge(user.id, g["amount"], g["currency"]):
        await msg.reply_text(f"💸 Need {_fmt_cur(g['amount'], g['currency'])}!", parse_mode=ParseMode.HTML)
        return
    g["players"][user.id] = {"name": user.full_name, "hand": {}}
    g["order"].append(user.id)
    if len(g["players"]) < g["max_players"]:
        await msg.reply_text(f"🎭 <b>{html.escape(user.full_name)}</b> entered! ({len(g['players'])}/{g['max_players']})", parse_mode=ParseMode.HTML)
        return
    labels = ["a", "b", "c", "d"]
    for p in g["players"].values():
        p["hand"] = {labels[i]: random.randint(1, 4) for i in range(4)}
    g["started"] = True
    turn_name = g["players"][g["order"][0]]["name"]
    await msg.reply_text(
        f"🎭 <b>Bluff Started!</b>\n"
        f"REQUIRED CARD: <b>DROP {g['required']}</b>\n"
        f"Turn: <b>{html.escape(turn_name)}</b>\n\n"
        f"Use <code>/drop a</code> (or <code>/drop a b</code>) or tap below to peek your hand!",
        parse_mode=ParseMode.HTML,
        reply_markup=InlineKeyboardMarkup([[
            InlineKeyboardButton("👁 Peek My Cards", callback_data=f"mg:bluff:peek:{chat.id}"),
        ]]),
    )


@safe_handler("Bluff drop")
async def drop_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    msg = update.effective_message
    chat = update.effective_chat
    user = update.effective_user
    g = ACTIVE_BLUFF.get(chat.id)
    if not g or not g["started"]:
        return
    if user.id != g["order"][g["turn_idx"]]:
        await msg.reply_text("⏳ Not your turn!")
        return
    labels = [a.lower().strip() for a in context.args if a.strip()]
    p = g["players"][user.id]
    if not labels or not all(l in p["hand"] for l in labels):
        await msg.reply_text(f"Pick valid card labels from: <code>{' '.join(p['hand'].keys())}</code>", parse_mode=ParseMode.HTML)
        return
    vals = [p["hand"].pop(l) for l in dict.fromkeys(labels)]
    g["table"].extend(vals)
    g["last_play"] = {"uid": user.id, "vals": vals, "required": g["required"]}
    if not p["hand"]:
        ACTIVE_BLUFF.pop(chat.id, None)
        pot = g["amount"] * len(g["players"])
        net, xp = _payout(user.id, pot, g["currency"], "bluff", g["amount"])
        for uid in g["players"]:
            if uid != user.id:
                mdb.record_minigame_result(uid, "bluff", won=False, net_coins=-g["amount"] if g["currency"] == "coins" else 0)
        await msg.reply_text(
            f"🏆 <b>{html.escape(p['name'])} emptied their hand &amp; WINS Bluff!</b>\n"
            f"💰 Won <b>{_fmt_cur(net, g['currency'])}</b> | ⚡ +{xp} XP",
            parse_mode=ParseMode.HTML,
        )
        return
    g["turn_idx"] = (g["turn_idx"] + 1) % len(g["order"])
    nxt = g["players"][g["order"][g["turn_idx"]]]["name"]
    await msg.reply_text(
        f"🎭 <b>{html.escape(p['name'])}</b> dropped <b>{len(vals)} card(s)</b> claiming <b>{g['required']}</b>!\n"
        f"Next: <b>{html.escape(nxt)}</b> — <code>/drop</code> or <code>/judge</code>!",
        parse_mode=ParseMode.HTML,
        reply_markup=InlineKeyboardMarkup([[
            InlineKeyboardButton("👁 Peek My Cards", callback_data=f"mg:bluff:peek:{chat.id}"),
        ]]),
    )


@safe_handler("Bluff judge")
async def judge_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    msg = update.effective_message
    chat = update.effective_chat
    user = update.effective_user
    g = ACTIVE_BLUFF.get(chat.id)
    if not g or not g["started"] or not g["last_play"]:
        return
    if user.id != g["order"][g["turn_idx"]]:
        await msg.reply_text("⏳ Only the next player can /judge!")
        return
    lp = g["last_play"]
    truth = all(v == lp["required"] for v in lp["vals"])
    judge_p = g["players"][user.id]
    # Add table pile to judge
    base_idx = len(judge_p["hand"])
    for i, val in enumerate(g["table"]):
        judge_p["hand"][f"c{base_idx + i + 1}"] = val
    g["table"].clear()
    if not truth:
        # Judge was RIGHT: also remove 1 card from judge's hand!
        if judge_p["hand"]:
            rem_key = next(iter(judge_p["hand"]))
            judge_p["hand"].pop(rem_key)
        verdict = f"🚨 <b>BLUFF CAUGHT!</b> Cards were {lp['vals']} (needed {lp['required']})! Judge removes 1 card."
    else:
        verdict = f"✅ <b>NOT A BLUFF!</b> Cards were truly {lp['vals']}! Judge keeps the pile."
    g["last_play"] = None
    g["required"] = random.randint(1, 4)
    if not judge_p["hand"]:
        ACTIVE_BLUFF.pop(chat.id, None)
        pot = g["amount"] * len(g["players"])
        net, xp = _payout(user.id, pot, g["currency"], "bluff", g["amount"])
        await msg.reply_text(f"{verdict}\n\n🏆 <b>{html.escape(judge_p['name'])} WINS {_fmt_cur(net, g['currency'])}!</b>", parse_mode=ParseMode.HTML)
        return
    await msg.reply_text(
        f"{verdict}\nNew required card: <b>DROP {g['required']}</b>\nTurn: <b>{html.escape(judge_p['name'])}</b>",
        parse_mode=ParseMode.HTML,
    )


# ── 6. MUICHIRO ROULETTE GAME (secret lowest-bid elimination) ────────────

@safe_handler("Roulette start")
async def roulette_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    msg = update.effective_message
    chat = update.effective_chat
    user = update.effective_user
    if not msg or not chat or not user or not await ensure_games_open(update):
        return
    if chat.id in ACTIVE_ROULETTE:
        await msg.reply_text("🎲 A Roulette game is already active here! Join with <code>/join</code>.", parse_mode=ParseMode.HTML)
        return
    amt = parse_amount(context.args[0]) if context.args else 500
    max_p = int(context.args[1]) if len(context.args) > 1 and context.args[1].isdigit() else 4
    max_p = max(2, min(8, max_p))
    currency = _parse_currency(context.args[2:])
    if not amt:
        return
    _sync_user(user)
    if not _charge(user.id, amt, currency):
        await msg.reply_text(f"💸 Need {_fmt_cur(amt, currency)}!", parse_mode=ParseMode.HTML)
        return
    ACTIVE_ROULETTE[chat.id] = {
        "host": user.id, "amount": amt, "currency": currency, "max_players": max_p,
        "started": False, "players": {user.id: user.full_name}, "alive": [user.id],
        "bids": {}, "pot": amt,
    }
    await msg.reply_text(
        f"🎲 <b>𝐌𝐮𝐢𝐜𝐡𝐢𝐫𝐨 𝐑𝐨𝐮𝐥𝐞𝐭𝐭𝐞</b>\n"
        f"Entry: <b>{_fmt_cur(amt, currency)}</b> | Players: 1/{max_p}\n"
        f"Join with <code>/join</code>! Each round lowest secret <code>/bid &lt;amount&gt;</code> in DM is eliminated.",
        parse_mode=ParseMode.HTML,
        reply_markup=InlineKeyboardMarkup([[
            InlineKeyboardButton("➕ Join", callback_data=f"mg:rl:join:{chat.id}"),
            InlineKeyboardButton("▶️ Start", callback_data=f"mg:rl:start:{chat.id}"),
        ]]),
    )


async def _join_roulette(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    chat = update.effective_chat
    user = update.effective_user
    g = ACTIVE_ROULETTE.get(chat.id)
    if not g or g["started"] or user.id in g["players"]:
        return
    _sync_user(user)
    if not _charge(user.id, g["amount"], g["currency"]):
        await update.effective_message.reply_text(f"💸 Need {_fmt_cur(g['amount'], g['currency'])}!", parse_mode=ParseMode.HTML)
        return
    g["players"][user.id] = user.full_name
    g["alive"].append(user.id)
    g["pot"] += g["amount"]
    await update.effective_message.reply_text(
        f"🎲 <b>{html.escape(user.full_name)}</b> joined Roulette! ({len(g['players'])}/{g['max_players']})",
        parse_mode=ParseMode.HTML,
    )


@safe_handler("Roulette bid")
async def bid_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    msg = update.effective_message
    user = update.effective_user
    bid_amt = parse_amount(context.args[0]) if context.args else None
    if not bid_amt:
        await msg.reply_text("Usage (in DM): <code>/bid &lt;amount&gt;</code>", parse_mode=ParseMode.HTML)
        return
    # Find active roulette game this user is alive in
    found_cid = next((cid for cid, g in ACTIVE_ROULETTE.items() if g["started"] and user.id in g["alive"]), None)
    if found_cid is None:
        await msg.reply_text("ℹ️ You are not in any active Roulette round.", parse_mode=ParseMode.HTML)
        return
    g = ACTIVE_ROULETTE[found_cid]
    if user.id in g["bids"]:
        await msg.reply_text("You already placed your secret bid this round!")
        return
    g["bids"][user.id] = bid_amt
    await msg.reply_text(f"🔒 Secret bid of <b>{fmt_money(bid_amt)}</b> locked in!", parse_mode=ParseMode.HTML)
    if len(g["bids"]) < len(g["alive"]):
        return
    # Resolve elimination
    loser = min(g["alive"], key=lambda uid: g["bids"][uid])
    loser_name = g["players"][loser]
    loser_bid = g["bids"][loser]
    g["alive"].remove(loser)
    g["bids"].clear()
    mdb.record_minigame_result(loser, "roulette", won=False, net_coins=-g["amount"] if g["currency"] == "coins" else 0)
    if len(g["alive"]) == 1:
        win = g["alive"][0]
        win_name = g["players"][win]
        net, xp = _payout(win, g["pot"], g["currency"], "roulette", g["amount"])
        ACTIVE_ROULETTE.pop(found_cid, None)
        await context.bot.send_message(
            found_cid,
            f"💀 <b>{html.escape(loser_name)}</b> had the lowest bid ({fmt_money(loser_bid)}) &amp; is eliminated!\n\n"
            f"🏆 <b>{html.escape(win_name)} WINS Roulette!</b>\n"
            f"💰 Won <b>{_fmt_cur(net, g['currency'])}</b> | ⚡ +{xp} XP",
            parse_mode=ParseMode.HTML,
        )
    else:
        await context.bot.send_message(
            found_cid,
            f"💀 <b>{html.escape(loser_name)}</b> had the lowest bid ({fmt_money(loser_bid)}) &amp; is out!\n"
            f"({len(g['alive'])} left) Place next secret <code>/bid</code> in DM!",
            parse_mode=ParseMode.HTML,
        )


# ── 7. WORD EXCHANGE GAME & DAILY TASKS ──────────────────────────────────

def _get_word_task(user_id: int) -> dict[str, Any]:
    today = mdb.today_ist_str()
    task = mdb.get_daily_word_task(user_id, today)
    if task:
        return task
    target = random.choice(WORD_BANK)
    letters = list(target)
    # Swap 2 positions with random letters so players can exchange to complete it!
    for idx in random.sample(range(len(letters)), k=min(2, len(letters))):
        letters[idx] = random.choice("ABCDEFGHIJKLMNOPQRSTUVWXYZ")
    mdb.save_daily_word_task(user_id, today, target, letters, False)
    return {"word_target": target, "letters": letters, "completed": False}


def _word_progress_text(task: dict[str, Any]) -> str:
    target = task["word_target"]
    letters = task["letters"]
    shown = []
    matched = 0
    for i, ch in enumerate(target):
        if i < len(letters) and letters[i] == ch:
            shown.append(ch)
            matched += 1
        elif ch in letters:
            shown.append(ch)
            matched += 1
        else:
            shown.append("_")
    pct = int((matched / len(target)) * 100)
    return (
        f"Target Word: <b>{' '.join(shown)}</b> ({pct}%)\n"
        f"Your Letters: <code>{' '.join(letters)}</code>"
    )


@safe_handler("Word game")
async def wordgame_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await update.effective_message.reply_text(
        "🔤 <b>𝐌𝐮𝐢𝐜𝐡𝐢𝐫𝐨 𝐖𝐨𝐫𝐝 𝐄𝐱𝐜𝐡𝐚𝐧𝐠𝐞</b>\n"
        "━━━━━━━━━━━━━━━━━━━━\n\n"
        "• <code>/task</code> or <code>/word</code> — View today's 4–5 letter target &amp; your letters\n"
        "• <code>/exch &lt;MY_LETTER&gt; &lt;THEIR_LETTER&gt;</code> (reply) — Swap letters with a friend!\n"
        "• Complete your word to earn <b>$2,500 + 2 Gems</b>!",
        parse_mode=ParseMode.HTML,
    )


@safe_handler("Word task")
async def word_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    u = _sync_user(update.effective_user)
    task = _get_word_task(u["user_id"])
    status = "✅ Completed today!" if task["completed"] else "⏳ In Progress"
    await update.effective_message.reply_text(
        f"🔤 <b>Daily Word Task</b> — {status}\n"
        f"━━━━━━━━━━━━━━━━━━━━\n"
        f"{_word_progress_text(task)}\n\n"
        f"<i>Target hint: {task['word_target']} • Reply to someone with <code>/exch A B</code>!</i>",
        parse_mode=ParseMode.HTML,
    )


@safe_handler("Word exchange")
async def exch_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    msg = update.effective_message
    user = update.effective_user
    if not msg or not user or not msg.reply_to_message or not msg.reply_to_message.from_user:
        await msg.reply_text("Reply to a player with <code>/exch &lt;YOUR_LETTER&gt; &lt;THEIR_LETTER&gt;</code>!", parse_mode=ParseMode.HTML)
        return
    if len(context.args) < 2:
        await msg.reply_text("Usage: <code>/exch A B</code> (reply to partner)", parse_mode=ParseMode.HTML)
        return
    target_tg = msg.reply_to_message.from_user
    if target_tg.is_bot or target_tg.id == user.id:
        return
    a, b = context.args[0].upper()[:1], context.args[1].upper()[:1]
    today = mdb.today_ist_str()
    t1 = _get_word_task(user.id)
    t2 = _get_word_task(target_tg.id)
    if a not in t1["letters"] or b not in t2["letters"]:
        await msg.reply_text("⚠️ One of those letters is missing from the player's pouch!", parse_mode=ParseMode.HTML)
        return
    t1["letters"].remove(a)
    t1["letters"].append(b)
    t2["letters"].remove(b)
    t2["letters"].append(a)
    notes = [f"🔄 Swapped <b>{a}</b> ↔ <b>{b}</b> between {html.escape(user.full_name)} &amp; {html.escape(target_tg.full_name)}!"]
    for uid, t in ((user.id, t1), (target_tg.id, t2)):
        done = Counter(t["word_target"]) <= Counter(t["letters"])
        if done and not t["completed"]:
            t["completed"] = True
            mdb.add_coins(uid, 2500)
            mdb.add_gems(uid, 2)
            mdb.record_minigame_result(uid, "word", won=True, net_coins=2500, net_gems=2)
            notes.append(f"🎉 Word <b>{t['word_target']}</b> completed! Reward: <b>+$2,500 &amp; +2 Gems</b>!")
        mdb.save_daily_word_task(uid, today, t["word_target"], t["letters"], t["completed"])
    await msg.reply_text("\n".join(notes), parse_mode=ParseMode.HTML)


# ── 8. LUDO MINI APP ─────────────────────────────────────────────────────

@safe_handler("Ludo")
async def ludo_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    url = os.getenv("LUDO_WEBAPP_URL", "").strip()
    if url:
        kb = InlineKeyboardMarkup([[InlineKeyboardButton("🎲 Open Muichiro Ludo", web_app=WebAppInfo(url=url))]])
        await update.effective_message.reply_text(
            "🎲 <b>𝐌𝐮𝐢𝐜𝐡𝐢𝐫𝐨 𝐋𝐮𝐝𝐨</b>\nTap below to play, spectate matches &amp; chat in the lobby!",
            parse_mode=ParseMode.HTML,
            reply_markup=kb,
        )
    else:
        await update.effective_message.reply_text(
            "🎲 <b>𝐌𝐮𝐢𝐜𝐡𝐢𝐫𝐨 𝐋𝐮𝐝𝐨 (Mini App)</b>\n"
            "<i>Set <code>LUDO_WEBAPP_URL</code> in your environment to connect a live Telegram Ludo WebApp!</i>",
            parse_mode=ParseMode.HTML,
        )


# ── Callback Router for Mini-Game Inline Buttons ─────────────────────────

@safe_handler("Mini-game button")
async def minigame_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    q = update.callback_query
    if not q or not q.data:
        return
    parts = q.data.split(":")
    if len(parts) < 4:
        await q.answer()
        return
    _, game, action, cid_str = parts[:4]
    chat_id = int(cid_str)
    uid = q.from_user.id

    if game == "bomb":
        g = ACTIVE_BOMB.get(chat_id)
        if not g:
            await q.answer("Game ended.", show_alert=True)
            return
        if action == "join":
            if g["started"] or uid in g["players"]:
                await q.answer("Already joined or started.", show_alert=True)
                return
            _sync_user(q.from_user)
            if not _charge(uid, g["amount"], "coins"):
                await q.answer(f"Need {fmt_money(g['amount'])}!", show_alert=True)
                return
            g["players"][uid] = q.from_user.full_name
            g["pot"] += g["amount"]
            await q.answer("Joined Bomb!")
            await q.edit_message_text(
                f"💣 <b>𝐌𝐮𝐢𝐜𝐡𝐢𝐫𝐨 𝐁𝐨𝐦𝐛 𝐆𝐚𝐦𝐞</b>\n"
                f"Entry: <b>{fmt_money(g['amount'])}</b> | Players: <b>{len(g['players'])}</b> (Pot: {fmt_money(g['pot'])})",
                parse_mode=ParseMode.HTML,
                reply_markup=q.message.reply_markup,
            )
        elif action == "start":
            if uid != g["host"]:
                await q.answer("Only the host can start!", show_alert=True)
                return
            if len(g["players"]) < 2:
                await q.answer("Need at least 2 players!", show_alert=True)
                return
            g["started"] = True
            g["alive"] = list(g["players"].keys())
            g["holder"] = random.choice(g["alive"])
            g["passes_left"] = random.randint(2, 6)
            await q.answer("Bomb started!")
            await q.edit_message_text(
                f"💣 <b>Bomb Started!</b> ({len(g['alive'])} players • Pot: {fmt_money(g['pot'])})\n"
                f"Holding the bomb: <b>{html.escape(g['players'][g['holder']])}</b>!",
                parse_mode=ParseMode.HTML,
                reply_markup=_bomb_kb(chat_id),
            )
        elif action == "pass":
            text, done = _pass_bomb_logic(chat_id, uid)
            if text.startswith("⚠️"):
                await q.answer("You're not holding the bomb!", show_alert=True)
                return
            await q.answer()
            await q.message.reply_text(
                text, parse_mode=ParseMode.HTML,
                reply_markup=None if done else _bomb_kb(chat_id),
            )
        return

    if game == "bluff" and action == "peek":
        g = ACTIVE_BLUFF.get(chat_id)
        if not g or uid not in g["players"]:
            await q.answer("Not in this Bluff game.", show_alert=True)
            return
        hand = g["players"][uid]["hand"]
        cards = " | ".join(f"{k.upper()}={v}" for k, v in hand.items())
        await q.answer(f"Your cards: {cards or 'Empty!'}", show_alert=True)
        return

    if game == "rl":
        g = ACTIVE_ROULETTE.get(chat_id)
        if not g:
            await q.answer("Game ended.", show_alert=True)
            return
        if action == "join":
            if g["started"] or uid in g["players"]:
                await q.answer("Already joined or started.", show_alert=True)
                return
            _sync_user(q.from_user)
            if not _charge(uid, g["amount"], g["currency"]):
                await q.answer("Insufficient balance!", show_alert=True)
                return
            g["players"][uid] = q.from_user.full_name
            g["alive"].append(uid)
            g["pot"] += g["amount"]
            await q.answer("Joined Roulette!")
            await q.edit_message_text(
                f"🎲 <b>𝐌𝐮𝐢𝐜𝐡𝐢𝐫𝐨 𝐑𝐨𝐮𝐥𝐞𝐭𝐭𝐞</b>\n"
                f"Entry: <b>{_fmt_cur(g['amount'], g['currency'])}</b> | Players: <b>{len(g['players'])}/{g['max_players']}</b>",
                parse_mode=ParseMode.HTML,
                reply_markup=q.message.reply_markup,
            )
        elif action == "start":
            if uid != g["host"] or len(g["players"]) < 2:
                await q.answer("Host needs 2+ players to start!", show_alert=True)
                return
            g["started"] = True
            await q.answer("Roulette started!")
            await q.edit_message_text(
                f"🎲 <b>Roulette Started!</b> ({len(g['alive'])} players • Pot: {_fmt_cur(g['pot'], g['currency'])})\n"
                "Send your secret <code>/bid &lt;amount&gt;</code> in my DM now!",
                parse_mode=ParseMode.HTML,
            )
        return

    if game == "trio":
        g = ACTIVE_TRIO.get(chat_id)
        if not g:
            await q.answer("Game ended.", show_alert=True)
            return
        if action == "join":
            if g["started"] or uid in g["players"]:
                await q.answer("Already joined or started.", show_alert=True)
                return
            _sync_user(q.from_user)
            if not _charge(uid, g["amount"], "coins"):
                await q.answer("Insufficient coins!", show_alert=True)
                return
            pot_part = max(1, int(g["amount"] * 0.10))
            g["pot"] += pot_part
            g["players"][uid] = {"name": q.from_user.full_name, "chips": g["amount"] - pot_part, "cards": [], "seen": False, "packed": False}
            g["order"].append(uid)
            await q.answer("Joined Trio!")
            return
        if action == "start":
            if uid != g["host"] or len(g["players"]) < 2:
                await q.answer("Host needs 2+ players!", show_alert=True)
                return
            await q.answer("Started!")
            await q.edit_message_text(_start_trio_game(chat_id), parse_mode=ParseMode.HTML, reply_markup=_trio_kb(chat_id))
            return
        if uid not in g["players"]:
            await q.answer("Not in this match.", show_alert=True)
            return
        p = g["players"][uid]
        if action == "show":
            p["seen"] = True
            rank_info = _trio_hand_rank(p["cards"])[2]
            await q.answer(f"Your cards: {p['cards']} — {rank_info}", show_alert=True)
            return
        alive = [u for u in g["order"] if not g["players"][u]["packed"]]
        if len(alive) < 2:
            await q.answer()
            return
        cur_uid = alive[g["turn_idx"] % len(alive)]
        if uid != cur_uid:
            await q.answer(f"Not your turn! Waiting for {g['players'][cur_uid]['name']}.", show_alert=True)
            return
        if action == "pack":
            p["packed"] = True
            alive = [u for u in g["order"] if not g["players"][u]["packed"]]
            if len(alive) == 1:
                await q.answer("Packed!")
                await q.edit_message_text(_finish_trio(chat_id, alive[0], "All opponents packed!"), parse_mode=ParseMode.HTML)
                return
            g["turn_idx"] = g["turn_idx"] % len(alive)
            await q.answer("Packed!")
            await q.edit_message_text(
                f"🏳️ <b>{html.escape(p['name'])}</b> packed! Pot: <b>{fmt_money(g['pot'])}</b>\n"
                f"Turn: <b>{html.escape(g['players'][alive[g['turn_idx']]]['name'])}</b>",
                parse_mode=ParseMode.HTML, reply_markup=_trio_kb(chat_id),
            )
            return
        if action in ("call", "raise"):
            stake = g["current_stake"] * (2 if p["seen"] else 1)
            if action == "raise":
                stake *= 2
                g["current_stake"] = min(g["current_stake"] * 2, g["amount"])
            if p["chips"] < stake:
                await q.answer("Not enough chips — try Showdown or Pack!", show_alert=True)
                return
            p["chips"] -= stake
            g["pot"] += stake
            g["turn_idx"] = (g["turn_idx"] + 1) % len(alive)
            await q.answer(f"{'Raised' if action == 'raise' else 'Called'} {fmt_money(stake)}!")
            await q.edit_message_text(
                f"♠️ <b>{html.escape(p['name'])}</b> {'raised' if action == 'raise' else 'called'} {fmt_money(stake)}! "
                f"Pot: <b>{fmt_money(g['pot'])}</b>\n"
                f"Turn: <b>{html.escape(g['players'][alive[g['turn_idx']]]['name'])}</b>",
                parse_mode=ParseMode.HTML, reply_markup=_trio_kb(chat_id),
            )
            return
        if action in ("side", "down"):
            if action == "down" and len(alive) > 2:
                await q.answer("Showdown is available when 2 players remain!", show_alert=True)
                return
            best = max(alive, key=lambda u: _trio_hand_rank(g["players"][u]["cards"])[:2])
            summary = " | ".join(
                f"{html.escape(g['players'][u]['name'])}: {_trio_hand_rank(g['players'][u]['cards'])[2]}"
                for u in alive
            )
            await q.answer("Showdown!")
            await q.edit_message_text(_finish_trio(chat_id, best, f"Cards: {summary}"), parse_mode=ParseMode.HTML)
            return


def get_minigame_handlers() -> list:
    return [
        CommandHandler("game", game_command),
        CommandHandler(["rank", "myrank"], rank_command),
        CommandHandler("leaders", leaders_command),
        CommandHandler("join", join_command),
        CommandHandler("trio", trio_command),
        CommandHandler("card", card_command),
        CommandHandler("bet", bet_command),
        CommandHandler("flip", flip_command),
        CommandHandler("bomb", bomb_command),
        CommandHandler("pass", pass_command),
        CommandHandler("bombcancel", bombcancel_command),
        CommandHandler("hack", hack_command),
        CommandHandler("register", register_command),
        CommandHandler(["hguess", "hackguess", "hg"], hguess_command),
        CommandHandler("end_hack", end_hack_command),
        CommandHandler("bluff", bluff_command),
        CommandHandler("enter", enter_command),
        CommandHandler("drop", drop_command),
        CommandHandler("judge", judge_command),
        CommandHandler("roulette", roulette_command),
        CommandHandler("bid", bid_command),
        CommandHandler("wordgame", wordgame_command),
        CommandHandler(["word", "task"], word_command),
        CommandHandler("exch", exch_command),
        CommandHandler("ludo", ludo_command),
        CallbackQueryHandler(minigame_callback, pattern=r"^mg:"),
    ]
