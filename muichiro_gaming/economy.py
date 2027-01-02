"""Muichiro Economy, Jobs, Police System, Leaderboards & Account Recovery."""
from __future__ import annotations

import html
import random
import re
import time
from typing import Any

from telegram import Update
from telegram.constants import ChatMemberStatus, ChatType, ParseMode
from telegram.ext import CommandHandler, ContextTypes

from core.config import OWNER_ID
from core.error_handler import safe_handler
from muichiro_gaming import db as mdb

# Anti-spam tracking for kill/rob per message
_killed_on_msg: set[tuple[int, int, int]] = set()
_robs_on_msg: dict[tuple[int, int, int], int] = {}
_last_kill_ts: dict[int, float] = {}


def fmt_money(amount: int) -> str:
    return f"${int(amount):,}"


def fmt_duration(seconds: float) -> str:
    secs = max(0, int(seconds))
    days, rem = divmod(secs, 86400)
    hours, rem = divmod(rem, 3600)
    mins = rem // 60
    if days > 0:
        return f"{days:02d}d:{hours:02d}h:{mins:02d}m"
    return f"{hours:02d}h:{mins:02d}m"


def parse_amount(raw: str | None) -> int | None:
    if not raw:
        return None
    s = raw.strip().lower().replace(",", "").replace("$", "")
    mult = 1
    if s.endswith("k"):
        mult = 1_000
        s = s[:-1]
    elif s.endswith("m"):
        mult = 1_000_000
        s = s[:-1]
    elif s.endswith("l"):
        mult = 100_000
        s = s[:-1]
    try:
        val = float(s) * mult
        if val <= 0 or val > 10**14:
            return None
        return int(val)
    except ValueError:
        return None


def display_name(user_row: dict[str, Any], fallback: str = "Player") -> str:
    badge = ""
    if mdb.is_premium_active(user_row):
        badge = f"{user_row.get('custom_emoji') or '🌫️'} "
    raw = user_row.get("full_name") or user_row.get("username") or fallback
    return f"{badge}{html.escape(str(raw))}"


def is_group_games_enabled(chat_id: int) -> bool:
    if chat_id >= 0:
        return True
    return mdb.get_group_settings(chat_id).get("games_enabled", True)


async def ensure_games_open(update: Update) -> bool:
    chat = update.effective_chat
    msg = update.effective_message
    if not chat or not msg:
        return False
    if chat.type in (ChatType.GROUP, ChatType.SUPERGROUP):
        if not is_group_games_enabled(chat.id):
            await msg.reply_text(
                "🔒 <b>Muichiro Gaming is currently closed in this group.</b>\n"
                "An admin can re-enable it with <code>/open</code>.",
                parse_mode=ParseMode.HTML,
            )
            return False
    return True


async def _is_chat_admin(update: Update, context: ContextTypes.DEFAULT_TYPE) -> bool:
    user = update.effective_user
    chat = update.effective_chat
    if not user or not chat:
        return False
    if int(user.id) == int(OWNER_ID):
        return True
    if chat.type == ChatType.PRIVATE:
        return True
    try:
        member = await context.bot.get_chat_member(chat.id, user.id)
        return member.status in (ChatMemberStatus.ADMINISTRATOR, ChatMemberStatus.OWNER)
    except Exception:
        return False


def _sync_user(tg_user) -> dict[str, Any]:
    return mdb.get_or_create_user(
        tg_user.id,
        getattr(tg_user, "username", None),
        getattr(tg_user, "full_name", None),
    )


def _is_service_reply(msg) -> bool:
    rep = getattr(msg, "reply_to_message", None)
    if not rep:
        return False
    return bool(rep.new_chat_members or rep.left_chat_member)


def _is_protected(target: dict[str, Any]) -> float:
    pu = target.get("protected_until")
    if not pu:
        return 0.0
    rem = float(pu) - mdb.now_ts()
    return rem if rem > 0 else 0.0


def _prune_msg_caches() -> None:
    if len(_killed_on_msg) > 5000:
        _killed_on_msg.clear()
    if len(_robs_on_msg) > 5000:
        _robs_on_msg.clear()


# ── Commands ─────────────────────────────────────────────────────────────

@safe_handler("Economy guide")
async def economy_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    msg = update.effective_message
    if not msg:
        return
    await msg.reply_text(
        "💰 <b>𝐌𝐮𝐢𝐜𝐡𝐢𝐫𝐨 𝐄𝐜𝐨𝐧𝐨𝐦𝐲 𝐒𝐲𝐬𝐭𝐞𝐦</b>\n"
        "━━━━━━━━━━━━━━━━━━━━\n\n"
        "💵 <b>Core</b>\n"
        "• <code>/bal</code> — Coins, wallet, held coins &amp; rank\n"
        "• <code>/pfp</code> — Kills, robs, gems, XP &amp; protection\n"
        "• <code>/daily</code> — Daily Muichiro Coins ($2k / $5k Prem)\n"
        "• <code>/kill</code> (reply) — Kill for coins &amp; XP\n"
        "• <code>/rob &lt;amount&gt;</code> (reply) — Rob another user\n"
        "• <code>/revive</code> — Revive yourself or a replied user\n"
        "• <code>/give &lt;amount&gt;</code> (reply) — Transfer coins (10% / 5% tax)\n"
        "• <code>/protect 1d|2d</code> — Robbery shield ($500 / $1,000)\n"
        "• <code>/check</code> (reply) — Check shield timer (Premium)\n"
        "• <code>/wallet deposit|withdraw &lt;amt&gt;</code> — Safe vault (Premium)\n"
        "• <code>/claim</code> — One-time 500+ member group reward ($10k)\n\n"
        "🏆 <b>Leaderboards</b>\n"
        "• <code>/toprich</code> • <code>/toprank</code> • <code>/topkill</code> • <code>/toprob</code>\n"
        "• <code>/topgroup</code> • <code>/legends</code>\n\n"
        "👮 <b>Jobs &amp; Police</b>\n"
        "• <code>/jobs</code> • <code>/job</code> • <code>/apply</code>\n"
        "• <code>/complaint</code> (reply to officer) • <code>/arrest</code> (reply to robber)\n\n"
        "🔐 <b>Admin &amp; Recovery</b>\n"
        "• <code>/close</code> / <code>/open</code> — Toggle gaming in group\n"
        "• <code>/setpass</code> • <code>/mpass</code> • <code>/cpass</code> • <code>/merge</code>\n\n"
        "<i>Play fair and enjoy with Muichiro! 🌫️</i>\n"
        "📖 <a href=\"https://t.me/MuichiroUpdates/53\">Full Economy Guide</a> • "
        "<a href=\"https://t.me/MuichiroUpdates/58\">Feature Index</a>",
        parse_mode=ParseMode.HTML,
    )


@safe_handler("Balance")
async def bal_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    msg = update.effective_message
    if not msg or not await ensure_games_open(update):
        return
    target_tg = (
        msg.reply_to_message.from_user
        if msg.reply_to_message and msg.reply_to_message.from_user and not msg.reply_to_message.from_user.is_bot
        else update.effective_user
    )
    if not target_tg or target_tg.is_bot:
        return
    mdb.settle_expired_rob_holds(target_tg.id)
    u = _sync_user(target_tg)
    held = mdb.get_held_coins_for_robber(u["user_id"])
    total = int(u["coins"]) + int(u["wallet"])
    rank = mdb.get_global_rank(u["user_id"], "rich") or 1
    bal_line = fmt_money(u["coins"])
    if held > 0:
        bal_line = f"{bal_line} + {fmt_money(held)} <i>(held)</i>"
    prot_rem = _is_protected(u)
    prot_str = f"🛡️ {fmt_duration(prot_rem)}" if prot_rem > 0 else "Unprotected"

    await msg.reply_text(
        f"💰 <b>𝐌𝐮𝐢𝐜𝐡𝐢𝐫𝐨 𝐁𝐚𝐥𝐚𝐧𝐜𝐞</b>\n"
        f"━━━━━━━━━━━━━━━━━━━━\n"
        f"👤 <b>Player:</b> {display_name(u)}\n"
        f"💵 <b>Coins:</b> {bal_line}\n"
        f"🏦 <b>Wallet:</b> {fmt_money(u['wallet'])}\n"
        f"📊 <b>Total:</b> <b>{fmt_money(total)}</b>\n"
        f"💎 <b>Gems:</b> {u['gems']:,}\n"
        f"🌍 <b>Global Rank:</b> #{rank:,}\n"
        f"🛡️ <b>Shield:</b> {prot_str}",
        parse_mode=ParseMode.HTML,
    )


@safe_handler("Economy profile")
async def pfp_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    msg = update.effective_message
    if not msg or not await ensure_games_open(update):
        return
    target_tg = (
        msg.reply_to_message.from_user
        if msg.reply_to_message and msg.reply_to_message.from_user and not msg.reply_to_message.from_user.is_bot
        else update.effective_user
    )
    if not target_tg or target_tg.is_bot:
        return
    u = _sync_user(target_tg)
    prem = mdb.is_premium_active(u)
    lvl, cur_xp, nxt_xp = mdb.xp_to_level(u["xp"])
    rich_rank = mdb.get_global_rank(u["user_id"], "rich") or 1
    kill_rank = mdb.get_global_rank(u["user_id"], "kills") or 1
    kill_cap = (300 if prem else 200) if mdb.has_power(u["user_id"], "rampage") else (200 if prem else 100)
    rob_cap = kill_cap
    status = "❤️ Alive" if u["alive"] else "💀 Dead"
    season = mdb.get_current_season()
    powers = mdb.get_active_powers(u["user_id"])
    power_str = ", ".join(p[0].upper() for p in powers) if powers else "None"

    await msg.reply_text(
        f"👤 <b>{display_name(u)}</b> {'⭐ <i>Premium</i>' if prem else ''}\n"
        f"━━━━━━━━━━━━━━━━━━━━\n"
        f"💵 <b>Coins:</b> {fmt_money(u['coins'])} | 🏦 <b>Wallet:</b> {fmt_money(u['wallet'])}\n"
        f"💎 <b>Gems:</b> {u['gems']:,} | 🌍 <b>Rank:</b> #{rich_rank:,}\n"
        f"⚡ <b>Level {lvl}</b> ({cur_xp:,}/{nxt_xp:,} XP)\n"
        f"❤️ <b>Status:</b> {status}\n\n"
        f"⚔️ <b>Kills:</b> {u['kills']:,} (#{kill_rank:,}) • Today: {u['daily_kills']}/{kill_cap}\n"
        f"🦹 <b>Robs:</b> {u['robs']:,} ({fmt_money(u['total_robbed'])}) • Today: {u['daily_robs']}/{rob_cap}\n"
        f"🔥 <b>Active Powers:</b> {power_str}\n"
        f"🏆 <b>{html.escape(season['label'])}</b>",
        parse_mode=ParseMode.HTML,
    )


@safe_handler("Daily reward")
async def daily_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    msg = update.effective_message
    user = update.effective_user
    if not msg or not user or user.is_bot:
        return
    u = _sync_user(user)
    now = mdb.now_ts()
    last = u.get("last_daily")
    if last and now - float(last) < 86400:
        rem = 86400 - (now - float(last))
        await msg.reply_text(
            f"⏳ <b>You already claimed today's Muichiro daily reward!</b>\n"
            f"Come back in <code>{fmt_duration(rem)}</code>.",
            parse_mode=ParseMode.HTML,
        )
        return
    prem = mdb.is_premium_active(u)
    reward = 5000 if prem else 2000
    base_xp = 200 if prem else 50
    new_bal = int(u["coins"]) + reward
    mdb.update_user_fields(user.id, coins=new_bal, last_daily=now)
    gained_xp = mdb.add_xp(user.id, base_xp)
    await msg.reply_text(
        f"🎁 <b>𝐌𝐮𝐢𝐜𝐡𝐢𝐫𝐨 𝐃𝐚𝐢𝐥𝐲 𝐑𝐞𝐰𝐚𝐫𝐝!</b>\n"
        f"━━━━━━━━━━━━━━━━━━━━\n"
        f"💵 <b>+{fmt_money(reward)}</b> {'(Premium Boost)' if prem else ''}\n"
        f"⚡ <b>+{gained_xp} XP</b>\n"
        f"💰 <b>New Balance:</b> {fmt_money(new_bal)}",
        parse_mode=ParseMode.HTML,
    )


@safe_handler("Kill")
async def kill_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    msg = update.effective_message
    user = update.effective_user
    chat = update.effective_chat
    if not msg or not user or not chat or user.is_bot or not await ensure_games_open(update):
        return
    if not msg.reply_to_message or not msg.reply_to_message.from_user:
        await msg.reply_text("⚔️ Reply to a player's message with <code>/kill</code>!", parse_mode=ParseMode.HTML)
        return
    if _is_service_reply(msg):
        await msg.reply_text("⚠️ Join/leave messages cannot be used for kills.", parse_mode=ParseMode.HTML)
        return
    target_tg = msg.reply_to_message.from_user
    if target_tg.is_bot or target_tg.id == user.id:
        await msg.reply_text("🌫️ Pick another real player to kill!", parse_mode=ParseMode.HTML)
        return

    _prune_msg_caches()
    now = mdb.now_ts()
    if now - _last_kill_ts.get(user.id, 0.0) < 2.0:
        await msg.reply_text("⏳ Easy! Wait 2 seconds between kills.", parse_mode=ParseMode.HTML)
        return
    mk = (chat.id, msg.reply_to_message.message_id, user.id)
    if mk in _killed_on_msg:
        await msg.reply_text("⚠️ You already killed on this message!", parse_mode=ParseMode.HTML)
        return

    killer = _sync_user(user)
    target = _sync_user(target_tg)
    if not killer["alive"]:
        await msg.reply_text("💀 You are dead! Use <code>/revive</code> first.", parse_mode=ParseMode.HTML)
        return
    if not target["alive"]:
        await msg.reply_text(
            f"💀 <b>{display_name(target)}</b> is already dead! Revive them with <code>/revive</code>.",
            parse_mode=ParseMode.HTML,
        )
        return

    prem = mdb.is_premium_active(killer)
    rampage = mdb.has_power(user.id, "rampage")
    limit = (300 if prem else 200) if rampage else (200 if prem else 100)
    if killer["daily_kills"] >= limit:
        await msg.reply_text(
            f"🛑 Daily kill limit reached (<code>{limit}</code>)!"
            + ("" if rampage else " Activate <b>rampage</b> power to boost your limit."),
            parse_mode=ParseMode.HTML,
        )
        return

    reward = random.randint(150, 200) if prem else random.randint(100, 150)
    base_xp = random.randint(10, 20) if prem else random.randint(0, 10)
    new_coins = int(killer["coins"]) + reward
    mdb.update_user_fields(
        user.id,
        coins=new_coins,
        kills=int(killer["kills"]) + 1,
        daily_kills=int(killer["daily_kills"]) + 1,
        last_kill_at=now,
    )
    mdb.update_user_fields(target_tg.id, alive=False, dead_at=now)
    gained_xp = mdb.add_xp(user.id, base_xp)
    mdb.bump_group_stat(chat.id, user.id, user.username, user.full_name, kills=1, coins_won=reward)
    mdb.bump_weekly_task_progress(user.id, "kills", 1)
    _killed_on_msg.add(mk)
    _last_kill_ts[user.id] = now

    await msg.reply_text(
        f"⚔️ <b>{display_name(killer)}</b> eliminated <b>{display_name(target)}</b>!\n"
        f"💵 Earned <b>{fmt_money(reward)}</b> | ⚡ <b>+{gained_xp} XP</b>\n"
        f"<i>Today's kills: {killer['daily_kills'] + 1}/{limit}</i>",
        parse_mode=ParseMode.HTML,
    )


@safe_handler("Rob")
async def rob_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    msg = update.effective_message
    user = update.effective_user
    chat = update.effective_chat
    if not msg or not user or not chat or user.is_bot or not await ensure_games_open(update):
        return
    if not msg.reply_to_message or not msg.reply_to_message.from_user:
        await msg.reply_text("🦹 Reply to a player's message: <code>/rob &lt;amount&gt;</code>", parse_mode=ParseMode.HTML)
        return
    if _is_service_reply(msg):
        await msg.reply_text("⚠️ Join/leave messages cannot be robbed.", parse_mode=ParseMode.HTML)
        return
    amount = parse_amount(context.args[0]) if context.args else None
    if not amount:
        await msg.reply_text("Usage: <code>/rob &lt;amount&gt;</code> (reply to target)", parse_mode=ParseMode.HTML)
        return
    target_tg = msg.reply_to_message.from_user
    if target_tg.is_bot or target_tg.id == user.id:
        await msg.reply_text("🌫️ Pick another real player to rob!", parse_mode=ParseMode.HTML)
        return

    robber = _sync_user(user)
    target = _sync_user(target_tg)
    if not robber["alive"]:
        await msg.reply_text("💀 You are dead! Use <code>/revive</code> first.", parse_mode=ParseMode.HTML)
        return

    # Protection check
    prot_rem = _is_protected(target)
    if prot_rem > 0:
        await msg.reply_text(
            f"🛡️ <b>{display_name(target)}</b> is protected!\n"
            f"⏳ Remaining: <code>{fmt_duration(prot_rem)}</code>",
            parse_mode=ParseMode.HTML,
        )
        return

    # 30-day old message rule
    rep_date = getattr(msg.reply_to_message, "date", None)
    if rep_date and (mdb.now_ts() - rep_date.timestamp()) > 30 * 86400 and int(target["coins"]) < 5000:
        await msg.reply_text(
            "⚠️ Messages older than 30 days can only be robbed if the target holds $5,000+.",
            parse_mode=ParseMode.HTML,
        )
        return

    prem = mdb.is_premium_active(robber)
    rampage = mdb.has_power(user.id, "rampage")
    limit = (300 if prem else 200) if rampage else (200 if prem else 100)
    if robber["daily_robs"] >= limit:
        await msg.reply_text(f"🛑 Daily rob limit reached (<code>{limit}</code>)!", parse_mode=ParseMode.HTML)
        return

    max_rob = (150_000 if prem else 30_000) if rampage else (50_000 if prem else 10_000)
    if amount > max_rob:
        await msg.reply_text(
            f"⚠️ Max rob per action is <b>{fmt_money(max_rob)}</b>"
            + ("" if rampage else " (boost with <b>rampage</b> power!)."),
            parse_mode=ParseMode.HTML,
        )
        return

    if int(target["coins"]) < amount:
        await msg.reply_text(
            f"💸 <b>{display_name(target)}</b> only has <b>{fmt_money(target['coins'])}</b> unprotected!",
            parse_mode=ParseMode.HTML,
        )
        return

    # Same-message double rob rule
    _prune_msg_caches()
    mk = (chat.id, msg.reply_to_message.message_id, user.id)
    used = _robs_on_msg.get(mk, 0)
    max_on_msg = 2 if int(target["coins"]) > 2000 else 1
    if used >= max_on_msg:
        await msg.reply_text("⚠️ You already reached the rob limit on this message!", parse_mode=ParseMode.HTML)
        return

    tax_rate = 0.05 if prem else 0.10
    tax = int(amount * tax_rate)
    net = amount - tax

    # Police hold check: robbing $10,000+ from same user within 6h
    recent_total = mdb.get_recent_rob_total(user.id, target_tg.id) + amount
    held_amount = 0
    immediate_amount = net
    case_id = None
    if recent_total >= mdb.HOLD_THRESHOLD_COINS:
        held_amount = int(net * 0.60)
        immediate_amount = net - held_amount
        case_id = mdb.create_rob_hold(user.id, target_tg.id, chat.id, amount, held_amount)

    mdb.update_user_fields(target_tg.id, coins=max(0, int(target["coins"]) - amount))
    mdb.update_user_fields(
        user.id,
        coins=int(robber["coins"]) + immediate_amount,
        robs=int(robber["robs"]) + 1,
        total_robbed=int(robber["total_robbed"]) + amount,
        daily_robs=int(robber["daily_robs"]) + 1,
    )
    base_xp = min(100 if prem else 50, max(5, amount // 200))
    gained_xp = mdb.add_xp(user.id, base_xp)
    mdb.bump_group_stat(chat.id, user.id, user.username, user.full_name, robs=1, coins_won=immediate_amount)
    mdb.bump_weekly_task_progress(user.id, "robs", 1)
    _robs_on_msg[mk] = used + 1

    extra = ""
    if case_id is not None:
        extra = (
            f"\n\n🚨 <b>POLICE ALERT! Case #{case_id}</b>\n"
            f"• Immediate: <b>{fmt_money(immediate_amount)}</b> (40%)\n"
            f"• On Hold (6h): <b>{fmt_money(held_amount)}</b> (60%)\n"
            f"Victim can reply to a Police Officer with <code>/complaint {case_id}</code>!"
        )
    await msg.reply_text(
        f"🦹 <b>{display_name(robber)}</b> robbed <b>{fmt_money(amount)}</b> from <b>{display_name(target)}</b>!\n"
        f"💸 Tax ({int(tax_rate*100)}%): {fmt_money(tax)} | ⚡ +{gained_xp} XP{extra}",
        parse_mode=ParseMode.HTML,
    )

    # Notify victim in DM (best-effort)
    try:
        dm_text = (
            f"🚨 <b>You were robbed in {html.escape(chat.title or 'a group')}!</b>\n"
            f"Robber: {display_name(robber)}\n"
            f"Amount: <b>{fmt_money(amount)}</b>"
        )
        if case_id is not None:
            dm_text += f"\n\n👮 <b>Complaint ID:</b> <code>{case_id}</code>\nReply to a Police Officer with <code>/complaint {case_id}</code> within 6 hours!"
        await context.bot.send_message(target_tg.id, dm_text, parse_mode=ParseMode.HTML)
    except Exception:
        pass


@safe_handler("Revive")
async def revive_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    msg = update.effective_message
    if not msg or not await ensure_games_open(update):
        return
    target_tg = (
        msg.reply_to_message.from_user
        if msg.reply_to_message and msg.reply_to_message.from_user and not msg.reply_to_message.from_user.is_bot
        else update.effective_user
    )
    if not target_tg or target_tg.is_bot:
        return
    t = _sync_user(target_tg)
    if t["alive"]:
        await msg.reply_text(f"❤️ <b>{display_name(t)}</b> is already alive!", parse_mode=ParseMode.HTML)
        return
    mdb.update_user_fields(target_tg.id, alive=True, dead_at=None)
    await msg.reply_text(f"✨ <b>{display_name(t)}</b> has been revived by Muichiro's mist!", parse_mode=ParseMode.HTML)


@safe_handler("Protect")
async def protect_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    msg = update.effective_message
    user = update.effective_user
    if not msg or not user or user.is_bot or not await ensure_games_open(update):
        return
    arg = (context.args[0].lower() if context.args else "1d").strip()
    u = _sync_user(user)
    prem = mdb.is_premium_active(u)
    rem = _is_protected(u)
    if rem > 0:
        await msg.reply_text(
            f"🛡️ <b>{display_name(u)}</b> is already protected!\n"
            f"⏳ Remaining: <code>{fmt_duration(rem)}</code>",
            parse_mode=ParseMode.HTML,
        )
        return
    if arg == "2d":
        if not prem:
            await msg.reply_text("⭐ <code>/protect 2d</code> is a <b>Muichiro Premium</b> perk! Use <code>/protect 1d</code>.", parse_mode=ParseMode.HTML)
            return
        cost, secs, label = 1000, 2 * 86400, "2 days"
    elif arg == "1d":
        cost, secs, label = 500, 86400, "1 day"
    else:
        await msg.reply_text("Usage: <code>/protect 1d</code> ($500) or <code>/protect 2d</code> ($1,000, Premium)", parse_mode=ParseMode.HTML)
        return

    if int(u["coins"]) < cost:
        await msg.reply_text(f"💸 You need <b>{fmt_money(cost)}</b> to buy a {label} shield.", parse_mode=ParseMode.HTML)
        return
    mdb.update_user_fields(user.id, coins=int(u["coins"]) - cost, protected_until=mdb.now_ts() + secs)
    await msg.reply_text(
        f"🛡️ <b>Shield activated for {label}!</b>\nCost: {fmt_money(cost)} | Remaining: <code>{fmt_duration(secs)}</code>",
        parse_mode=ParseMode.HTML,
    )


@safe_handler("Check protection")
async def check_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    msg = update.effective_message
    user = update.effective_user
    if not msg or not user or user.is_bot or not await ensure_games_open(update):
        return
    u = _sync_user(user)
    if not mdb.is_premium_active(u) and int(user.id) != int(OWNER_ID):
        await msg.reply_text("⭐ <code>/check</code> is exclusive to <b>Muichiro Premium</b> members!", parse_mode=ParseMode.HTML)
        return
    target_tg = msg.reply_to_message.from_user if msg.reply_to_message and msg.reply_to_message.from_user else user
    t = _sync_user(target_tg)
    rem = _is_protected(t)
    if rem > 0:
        await msg.reply_text(f"🛡️ <b>{display_name(t)}</b> is protected for <code>{fmt_duration(rem)}</code>.", parse_mode=ParseMode.HTML)
    else:
        await msg.reply_text(f"🔓 <b>{display_name(t)}</b> has no active robbery shield.", parse_mode=ParseMode.HTML)


@safe_handler("Give coins")
async def give_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    msg = update.effective_message
    user = update.effective_user
    if not msg or not user or user.is_bot or not await ensure_games_open(update):
        return
    if not msg.reply_to_message or not msg.reply_to_message.from_user:
        await msg.reply_text("Usage: reply to a user with <code>/give &lt;amount&gt;</code>", parse_mode=ParseMode.HTML)
        return
    amount = parse_amount(context.args[0]) if context.args else None
    if not amount:
        await msg.reply_text("Usage: <code>/give &lt;amount&gt;</code> (reply to recipient)", parse_mode=ParseMode.HTML)
        return
    target_tg = msg.reply_to_message.from_user
    if target_tg.is_bot or target_tg.id == user.id:
        await msg.reply_text("🌫️ Pick another real user to send coins to!", parse_mode=ParseMode.HTML)
        return
    sender = _sync_user(user)
    recipient = _sync_user(target_tg)
    if int(sender["coins"]) < amount:
        await msg.reply_text(f"💸 Insufficient balance! You have <b>{fmt_money(sender['coins'])}</b>.", parse_mode=ParseMode.HTML)
        return
    prem = mdb.is_premium_active(sender)
    tax_rate = 0.05 if prem else 0.10
    tax = int(amount * tax_rate)
    received = amount - tax
    mdb.update_user_fields(user.id, coins=int(sender["coins"]) - amount)
    mdb.update_user_fields(target_tg.id, coins=int(recipient["coins"]) + received)
    gained_xp = mdb.add_xp(user.id, max(2, min(40, amount // 1000)))
    await msg.reply_text(
        f"💸 <b>Transfer Complete!</b>\n"
        f"{display_name(sender)} ➜ {display_name(recipient)}\n"
        f"• Sent: {fmt_money(amount)}\n"
        f"• Tax ({int(tax_rate*100)}%): {fmt_money(tax)}\n"
        f"• Received: <b>{fmt_money(received)}</b> | ⚡ +{gained_xp} XP",
        parse_mode=ParseMode.HTML,
    )


@safe_handler("Wallet vault")
async def wallet_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    msg = update.effective_message
    user = update.effective_user
    if not msg or not user or user.is_bot:
        return
    u = _sync_user(user)
    if not mdb.is_premium_active(u) and int(user.id) != int(OWNER_ID):
        await msg.reply_text(
            "⭐ <b>Muichiro Wallet Vault</b> is a <b>Premium</b> feature!\n"
            "Safely protects 30% of your total balance (60% with <b>vault</b> power).",
            parse_mode=ParseMode.HTML,
        )
        return
    total = int(u["coins"]) + int(u["wallet"])
    pct = 0.60 if mdb.has_power(user.id, "vault") else 0.30
    cap = int(total * pct)

    if not context.args:
        await msg.reply_text(
            f"🏦 <b>𝐌𝐮𝐢𝐜𝐡𝐢𝐫𝐨 𝐖𝐚𝐥𝐥𝐞𝐭 𝐕𝐚𝐮𝐥𝐭</b>\n"
            f"━━━━━━━━━━━━━━━━━━━━\n"
            f"🔒 Protected: <b>{fmt_money(u['wallet'])}</b> / {fmt_money(cap)} ({int(pct*100)}%)\n"
            f"💵 Pocket: {fmt_money(u['coins'])}\n\n"
            f"• <code>/wallet deposit &lt;amount|all&gt;</code>\n"
            f"• <code>/wallet withdraw &lt;amount|all&gt;</code>",
            parse_mode=ParseMode.HTML,
        )
        return

    action = context.args[0].lower()
    raw_amt = context.args[1].lower() if len(context.args) > 1 else "all"
    if action in ("deposit", "dep", "d"):
        if int(u["coins"]) + int(u["wallet"]) < 10_000:
            await msg.reply_text("⚠️ Wallet deposits require at least <b>$10,000</b> total balance.", parse_mode=ParseMode.HTML)
            return
        space = max(0, cap - int(u["wallet"]))
        amt = min(int(u["coins"]), space) if raw_amt == "all" else parse_amount(raw_amt)
        if not amt or amt > int(u["coins"]) or amt > space:
            await msg.reply_text(
                f"⚠️ Available vault space: <b>{fmt_money(space)}</b> (max {int(pct*100)}% of total balance).",
                parse_mode=ParseMode.HTML,
            )
            return
        mdb.update_user_fields(user.id, coins=int(u["coins"]) - amt, wallet=int(u["wallet"]) + amt)
        await msg.reply_text(f"🏦 Deposited <b>{fmt_money(amt)}</b> into your safe wallet!", parse_mode=ParseMode.HTML)
    elif action in ("withdraw", "wd", "w"):
        amt = int(u["wallet"]) if raw_amt == "all" else parse_amount(raw_amt)
        if not amt or amt > int(u["wallet"]):
            await msg.reply_text(f"⚠️ You only have <b>{fmt_money(u['wallet'])}</b> in your wallet.", parse_mode=ParseMode.HTML)
            return
        mdb.update_user_fields(user.id, coins=int(u["coins"]) + amt, wallet=int(u["wallet"]) - amt)
        await msg.reply_text(f"💵 Withdrew <b>{fmt_money(amt)}</b> from your wallet.", parse_mode=ParseMode.HTML)
    else:
        await msg.reply_text("Usage: <code>/wallet deposit|withdraw &lt;amount|all&gt;</code>", parse_mode=ParseMode.HTML)


@safe_handler("Claim group bonus")
async def claim_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    msg = update.effective_message
    chat = update.effective_chat
    user = update.effective_user
    if not msg or not chat or not user or chat.type not in (ChatType.GROUP, ChatType.SUPERGROUP):
        if msg:
            await msg.reply_text("Use <code>/claim</code> inside a group with 500+ members!", parse_mode=ParseMode.HTML)
        return
    cfg = mdb.get_group_settings(chat.id)
    if cfg.get("claim_claimed"):
        await msg.reply_text("⚠️ This group's one-time Muichiro reward has already been claimed.", parse_mode=ParseMode.HTML)
        return
    try:
        count = await context.bot.get_chat_member_count(chat.id)
    except Exception:
        count = 0
    if count < 500:
        await msg.reply_text(f"👥 This group has <b>{count}</b> members. Need <b>500+</b> to claim <b>$10,000</b>!", parse_mode=ParseMode.HTML)
        return
    _sync_user(user)
    new_bal = mdb.add_coins(user.id, 10_000)
    mdb.set_group_setting(chat.id, claim_claimed=True)
    await msg.reply_text(
        f"🎉 <b>Group Milestone Claimed!</b>\n"
        f"Reward: <b>+$10,000</b> | Balance: <b>{fmt_money(new_bal)}</b>",
        parse_mode=ParseMode.HTML,
    )


@safe_handler("Close gaming")
async def close_games_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    msg = update.effective_message
    chat = update.effective_chat
    if not msg or not chat or chat.type == ChatType.PRIVATE:
        return
    if not await _is_chat_admin(update, context):
        await msg.reply_text("🔐 Only group admins can use <code>/close</code>.", parse_mode=ParseMode.HTML)
        return
    mdb.set_group_setting(chat.id, games_enabled=False)
    await msg.reply_text("🔒 <b>Muichiro Economy &amp; Mini-Games disabled</b> in this group. Use <code>/open</code> to re-enable.", parse_mode=ParseMode.HTML)


@safe_handler("Open gaming")
async def open_games_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    msg = update.effective_message
    chat = update.effective_chat
    if not msg or not chat or chat.type == ChatType.PRIVATE:
        return
    if not await _is_chat_admin(update, context):
        await msg.reply_text("🔐 Only group admins can use <code>/open</code>.", parse_mode=ParseMode.HTML)
        return
    mdb.set_group_setting(chat.id, games_enabled=True)
    await msg.reply_text("🟢 <b>Muichiro Economy &amp; Mini-Games enabled</b> in this group!", parse_mode=ParseMode.HTML)


# ── Leaderboards ─────────────────────────────────────────────────────────

def _render_top(title: str, rows: list[dict[str, Any]], value_fn) -> str:
    if not rows:
        return f"<b>{title}</b>\n\n<i>No players yet!</i>"
    medals = ["🥇", "🥈", "🥉"]
    lines = []
    for i, r in enumerate(rows[:10], start=1):
        prefix = medals[i - 1] if i <= 3 else f"<b>{i}.</b>"
        lines.append(f"{prefix} {display_name(r)} — {value_fn(r)}")
    return f"🏆 <b>{title}</b>\n━━━━━━━━━━━━━━━━━━━━\n\n" + "\n".join(lines)


@safe_handler("Top rich")
async def toprich_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    rows = mdb.get_top_users("rich", 10)
    await update.effective_message.reply_text(
        _render_top("𝐌𝐮𝐢𝐜𝐡𝐢𝐫𝐨 𝐓𝐨𝐩 𝟏𝟎 𝐑𝐢𝐜𝐡𝐞𝐬𝐭", rows, lambda r: f"<b>{fmt_money(int(r['coins']) + int(r['wallet']))}</b>"),
        parse_mode=ParseMode.HTML,
    )


@safe_handler("Top rank")
async def toprank_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    rows = mdb.get_top_users("rank", 10)
    await update.effective_message.reply_text(
        _render_top("𝐌𝐮𝐢𝐜𝐡𝐢𝐫𝐨 𝐓𝐨𝐩 𝟏𝟎 𝐑𝐚𝐧𝐤 (XP)", rows, lambda r: f"Lvl {mdb.xp_to_level(r['xp'])[0]} ({r['xp']:,} XP)"),
        parse_mode=ParseMode.HTML,
    )


@safe_handler("Top kill")
async def topkill_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    rows = mdb.get_top_users("kills", 10)
    await update.effective_message.reply_text(
        _render_top("𝐌𝐮𝐢𝐜𝐡𝐢𝐫𝐨 𝐓𝐨𝐩 𝟏𝟎 𝐊𝐢𝐥𝐥𝐞𝐫𝐬", rows, lambda r: f"<b>{r['kills']:,}</b> kills"),
        parse_mode=ParseMode.HTML,
    )


@safe_handler("Top rob")
async def toprob_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    rows = mdb.get_top_users("robs", 10)
    await update.effective_message.reply_text(
        _render_top("𝐌𝐮𝐢𝐜𝐡𝐢𝐫𝐨 𝐓𝐨𝐩 𝟏𝟎 𝐑𝐨𝐛𝐛𝐞𝐫𝐬", rows, lambda r: f"<b>{fmt_money(r['total_robbed'])}</b>"),
        parse_mode=ParseMode.HTML,
    )


@safe_handler("Top group")
async def topgroup_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    chat = update.effective_chat
    if not chat or chat.type == ChatType.PRIVATE:
        await update.effective_message.reply_text("Use <code>/topgroup</code> inside a group!", parse_mode=ParseMode.HTML)
        return
    rows = mdb.get_top_group(chat.id, 10)
    await update.effective_message.reply_text(
        _render_top(
            f"𝐓𝐨𝐩 𝟏𝟎 • {html.escape(chat.title or 'Group')}",
            rows,
            lambda r: f"<b>{fmt_money(r['total'])}</b> • {r['kills']}K",
        ),
        parse_mode=ParseMode.HTML,
    )


@safe_handler("Season legends")
async def legends_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    data = mdb.get_last_season_legends()
    if not data:
        await update.effective_message.reply_text(
            "🏛️ <b>𝐌𝐮𝐢𝐜𝐡𝐢𝐫𝐨 𝐋𝐞𝐠𝐞𝐧𝐝𝐬</b>\n\n"
            "<i>Season 1 is currently active! Legends will be crowned when the season concludes.</i>",
            parse_mode=ParseMode.HTML,
        )
        return
    legends = data.get("legends", {})
    parts = [f"🏛️ <b>𝐌𝐮𝐢𝐜𝐡𝐢𝐫𝐨 𝐋𝐞𝐠𝐞𝐧𝐝𝐬 — {html.escape(data['label'])}</b>\n━━━━━━━━━━━━━━━━━━━━"]
    for key, label in (
        ("richest", "💰 Richest"),
        ("killers", "⚔️ Killers"),
        ("card", "🃏 Card"),
        ("bomb", "💣 Bomb"),
        ("hack", "💻 Hack"),
        ("bluff", "🎭 Bluff"),
        ("roulette", "🎲 Roulette"),
        ("trio", "♠️ Trio"),
    ):
        entries = legends.get(key) or []
        if entries:
            top3 = ", ".join(f"{i+1}. {html.escape(str(e['name']))}" for i, e in enumerate(entries[:3]))
            parts.append(f"<b>{label}:</b> {top3}")
    await update.effective_message.reply_text("\n\n".join(parts), parse_mode=ParseMode.HTML)


# ── Jobs & Police System ─────────────────────────────────────────────────

@safe_handler("Jobs")
async def jobs_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await update.effective_message.reply_text(
        "💼 <b>𝐌𝐮𝐢𝐜𝐡𝐢𝐫𝐨 𝐉𝐨𝐛𝐬</b>\n"
        "━━━━━━━━━━━━━━━━━━━━\n\n"
        "👮 <b>Police Officer</b> — <code>/apply</code>\n"
        "• When someone robs <b>$10,000+</b> within 6 hours, 60% of the loot is held.\n"
        "• Victim replies to an officer with <code>/complaint [case_id]</code>.\n"
        "• Officer replies to robber with <code>/arrest</code>.\n"
        "• When <b>5 officers</b> accept within 6h: victim recovers <b>40%</b> &amp; officers split <b>20%</b>!\n\n"
        "Check your badge: <code>/job</code>",
        parse_mode=ParseMode.HTML,
    )


@safe_handler("Job profile")
async def job_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    msg = update.effective_message
    target_tg = (
        msg.reply_to_message.from_user
        if msg.reply_to_message and msg.reply_to_message.from_user and not msg.reply_to_message.from_user.is_bot
        else update.effective_user
    )
    job = mdb.get_job(target_tg.id)
    if not job:
        await msg.reply_text(
            f"👤 <b>{html.escape(target_tg.full_name)}</b> is currently unemployed.\n"
            f"Apply as a Police Officer with <code>/apply</code>!",
            parse_mode=ParseMode.HTML,
        )
        return
    await msg.reply_text(
        f"👮 <b>𝐌𝐮𝐢𝐜𝐡𝐢𝐫𝐨 𝐏𝐨𝐥𝐢𝐜𝐞 𝐏𝐫𝐨𝐟𝐢𝐥𝐞</b>\n"
        f"━━━━━━━━━━━━━━━━━━━━\n"
        f"Officer: <b>{html.escape(target_tg.full_name)}</b>\n"
        f"Badge: <b>{job['job_type'].title()}</b>\n"
        f"Cases Solved: <b>{job['cases_solved']:,}</b>\n"
        f"Total Earned: <b>{fmt_money(job['earned'])}</b>",
        parse_mode=ParseMode.HTML,
    )


@safe_handler("Apply job")
async def apply_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    msg = update.effective_message
    user = update.effective_user
    if not msg or not user or user.is_bot:
        return
    _sync_user(user)
    if mdb.get_job(user.id):
        await msg.reply_text("👮 You are already a <b>Muichiro Police Officer</b>! Check <code>/job</code>.", parse_mode=ParseMode.HTML)
        return
    mdb.set_job(user.id, "police")
    await msg.reply_text(
        "👮 <b>Welcome to the Muichiro Police Force!</b>\n"
        "You can now accept robbery complaints and use <code>/arrest</code> by replying to suspects.",
        parse_mode=ParseMode.HTML,
    )


@safe_handler("Complaint")
async def complaint_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    msg = update.effective_message
    user = update.effective_user
    if not msg or not user or user.is_bot:
        return
    if not msg.reply_to_message or not msg.reply_to_message.from_user:
        await msg.reply_text("Reply to a Police Officer's message with <code>/complaint [case_id]</code>!", parse_mode=ParseMode.HTML)
        return
    officer_tg = msg.reply_to_message.from_user
    if not mdb.get_job(officer_tg.id):
        await msg.reply_text("⚠️ That user is not a registered Police Officer! They can join with <code>/apply</code>.", parse_mode=ParseMode.HTML)
        return
    case_id = int(context.args[0]) if context.args and context.args[0].isdigit() else None
    case = mdb.get_open_case_for_victim(user.id, case_id)
    if not case:
        await msg.reply_text("ℹ️ You have no open robbery cases within the last 6 hours.", parse_mode=ParseMode.HTML)
        return
    status, updated = mdb.add_officer_to_case(case["id"], officer_tg.id)
    if status == "already":
        await msg.reply_text("ℹ️ This officer has already accepted this case!", parse_mode=ParseMode.HTML)
        return
    if status == "solved" and updated:
        await msg.reply_text(
            f"🚨 <b>CASE #{case['id']} SOLVED!</b>\n"
            f"5 officers took action! Victim recovered <b>{fmt_money(updated['victim_share'])}</b> (40%) "
            f"&amp; each officer earned <b>{fmt_money(updated['officer_share'])}</b>!",
            parse_mode=ParseMode.HTML,
        )
        return
    count = len(updated["arrested_officers"]) if updated else 1
    await msg.reply_text(
        f"👮 Officer <b>{html.escape(officer_tg.full_name)}</b> accepted Case <b>#{case['id']}</b>! "
        f"({count}/{mdb.OFFICERS_NEEDED} officers)",
        parse_mode=ParseMode.HTML,
    )


@safe_handler("Arrest")
async def arrest_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    msg = update.effective_message
    user = update.effective_user
    if not msg or not user or user.is_bot:
        return
    if not mdb.get_job(user.id):
        await msg.reply_text("👮 Only Police Officers can arrest! Use <code>/apply</code> first.", parse_mode=ParseMode.HTML)
        return
    if not msg.reply_to_message or not msg.reply_to_message.from_user:
        await msg.reply_text("Reply to a robber's message with <code>/arrest</code>!", parse_mode=ParseMode.HTML)
        return
    robber_tg = msg.reply_to_message.from_user
    case = mdb.get_open_case_for_robber(robber_tg.id)
    if not case:
        await msg.reply_text("ℹ️ No open robbery hold found for this user.", parse_mode=ParseMode.HTML)
        return
    status, updated = mdb.add_officer_to_case(case["id"], user.id)
    if status == "already":
        await msg.reply_text("ℹ️ You already acted on this case!", parse_mode=ParseMode.HTML)
        return
    if status == "solved" and updated:
        await msg.reply_text(
            f"🚓 <b>SUSPECT ARRESTED — Case #{case['id']} CLOSED!</b>\n"
            f"Victim recovered <b>{fmt_money(updated['victim_share'])}</b> &amp; each officer received <b>{fmt_money(updated['officer_share'])}</b>!",
            parse_mode=ParseMode.HTML,
        )
        return
    count = len(updated["arrested_officers"]) if updated else 1
    await msg.reply_text(
        f"🚓 <b>{html.escape(user.full_name)}</b> joined the arrest on Case <b>#{case['id']}</b>! "
        f"({count}/{mdb.OFFICERS_NEEDED} officers needed)",
        parse_mode=ParseMode.HTML,
    )


# ── Account Recovery (/setpass, /mpass, /cpass, /merge) ──────────────────

@safe_handler("Set password")
async def setpass_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    msg = update.effective_message
    user = update.effective_user
    chat = update.effective_chat
    if not msg or not user or not chat:
        return
    if chat.type != ChatType.PRIVATE:
        await msg.reply_text("🔐 For security, please use <code>/setpass &lt;password&gt;</code> in my DM!", parse_mode=ParseMode.HTML)
        return
    if not context.args or len(context.args[0]) < 6:
        await msg.reply_text("Usage: <code>/setpass &lt;password (min 6 chars)&gt;</code>", parse_mode=ParseMode.HTML)
        return
    _sync_user(user)
    mdb.update_user_fields(user.id, password_hash=mdb.hash_password(context.args[0]))
    await msg.reply_text(
        "✅ <b>Recovery password saved!</b> (stored securely as a salted hash).\n"
        f"Your Account ID: <code>{user.id}</code>\n"
        "Keep it safe to restore coins, gems, premium &amp; powers with <code>/merge</code>.",
        parse_mode=ParseMode.HTML,
    )


@safe_handler("My password")
async def mpass_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    msg = update.effective_message
    user = update.effective_user
    chat = update.effective_chat
    if not msg or not user or not chat:
        return
    if chat.type != ChatType.PRIVATE:
        await msg.reply_text("🔐 Use <code>/mpass</code> in my DM.", parse_mode=ParseMode.HTML)
        return
    u = _sync_user(user)
    if u.get("password_hash"):
        await msg.reply_text(
            f"🔐 <b>Recovery Status: SET</b>\n"
            f"Account ID: <code>{user.id}</code>\n"
            "Passwords are stored hashed and cannot be viewed. Use <code>/cpass &lt;old&gt; &lt;new&gt;</code> to change it.",
            parse_mode=ParseMode.HTML,
        )
    else:
        await msg.reply_text("ℹ️ No recovery password set yet. Use <code>/setpass &lt;password&gt;</code> in DM.", parse_mode=ParseMode.HTML)


@safe_handler("Change password")
async def cpass_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    msg = update.effective_message
    user = update.effective_user
    chat = update.effective_chat
    if not msg or not user or not chat:
        return
    if chat.type != ChatType.PRIVATE:
        await msg.reply_text("🔐 Use <code>/cpass</code> in my DM!", parse_mode=ParseMode.HTML)
        return
    if len(context.args) < 2 or len(context.args[1]) < 6:
        await msg.reply_text("Usage: <code>/cpass &lt;old_password&gt; &lt;new_password&gt;</code>", parse_mode=ParseMode.HTML)
        return
    u = _sync_user(user)
    if not mdb.verify_password(context.args[0], u.get("password_hash")):
        await msg.reply_text("❌ Current password is incorrect.", parse_mode=ParseMode.HTML)
        return
    mdb.update_user_fields(user.id, password_hash=mdb.hash_password(context.args[1]))
    await msg.reply_text("✅ Recovery password updated!", parse_mode=ParseMode.HTML)


@safe_handler("Merge account")
async def merge_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    msg = update.effective_message
    user = update.effective_user
    chat = update.effective_chat
    if not msg or not user or not chat:
        return
    if chat.type != ChatType.PRIVATE:
        await msg.reply_text("🔐 Use <code>/merge &lt;old_user_id&gt; &lt;password&gt;</code> in my DM!", parse_mode=ParseMode.HTML)
        return
    if len(context.args) < 2 or not context.args[0].isdigit():
        await msg.reply_text("Usage: <code>/merge &lt;old_user_id&gt; &lt;password&gt;</code>", parse_mode=ParseMode.HTML)
        return
    old_id = int(context.args[0])
    if old_id == user.id:
        await msg.reply_text("⚠️ Cannot merge an account with itself.", parse_mode=ParseMode.HTML)
        return
    old_u = mdb.get_or_create_user(old_id)
    if not mdb.verify_password(context.args[1], old_u.get("password_hash")):
        await msg.reply_text("❌ Invalid account ID or password.", parse_mode=ParseMode.HTML)
        return
    new_u = _sync_user(user)
    moved_coins = int(old_u["coins"]) + int(old_u["wallet"])
    moved_gems = int(old_u["gems"])
    mdb.update_user_fields(
        user.id,
        coins=int(new_u["coins"]) + moved_coins,
        gems=int(new_u["gems"]) + moved_gems,
        is_premium=bool(new_u["is_premium"] or old_u["is_premium"]),
        premium_until=max(float(new_u["premium_until"] or 0), float(old_u["premium_until"] or 0)) or None,
    )
    for pk, exp in mdb.get_active_powers(old_id):
        rem_days = max(1, int((exp - mdb.now_ts()) / 86400))
        mdb.activate_power(user.id, pk, rem_days)
    mdb.update_user_fields(old_id, coins=0, wallet=0, gems=0, is_premium=False, password_hash=None)
    await msg.reply_text(
        f"✅ <b>Account Merged!</b>\n"
        f"• Coins transferred: <b>{fmt_money(moved_coins)}</b>\n"
        f"• Gems transferred: <b>{moved_gems:,}</b>\n"
        f"<i>Kills, XP &amp; ranks stay fresh on your new account.</i>",
        parse_mode=ParseMode.HTML,
    )


# ── Owner Commands ───────────────────────────────────────────────────────

@safe_handler("Owner grant coins")
async def owner_grant_coins(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if int(update.effective_user.id) != int(OWNER_ID):
        return
    if len(context.args) < 2 or not context.args[0].isdigit():
        await update.effective_message.reply_text("Usage: <code>/mg_grantcoins &lt;user_id&gt; &lt;amount&gt;</code>", parse_mode=ParseMode.HTML)
        return
    uid, amt = int(context.args[0]), parse_amount(context.args[1]) or 0
    new_bal = mdb.add_coins(uid, amt)
    await update.effective_message.reply_text(f"✅ Granted {fmt_money(amt)} to <code>{uid}</code> (bal: {fmt_money(new_bal)}).", parse_mode=ParseMode.HTML)


@safe_handler("Owner grant gems")
async def owner_grant_gems(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if int(update.effective_user.id) != int(OWNER_ID):
        return
    if len(context.args) < 2 or not context.args[0].isdigit() or not context.args[1].isdigit():
        await update.effective_message.reply_text("Usage: <code>/mg_grantgems &lt;user_id&gt; &lt;amount&gt;</code>", parse_mode=ParseMode.HTML)
        return
    uid, amt = int(context.args[0]), int(context.args[1])
    new_g = mdb.add_gems(uid, amt)
    await update.effective_message.reply_text(f"✅ Granted {amt:,} Gems to <code>{uid}</code> (gems: {new_g:,}).", parse_mode=ParseMode.HTML)


@safe_handler("Owner grant premium")
async def owner_grant_premium(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if int(update.effective_user.id) != int(OWNER_ID):
        return
    if len(context.args) < 2 or not context.args[0].isdigit() or not context.args[1].isdigit():
        await update.effective_message.reply_text("Usage: <code>/mg_grantpremium &lt;user_id&gt; &lt;days&gt;</code>", parse_mode=ParseMode.HTML)
        return
    uid, days = int(context.args[0]), int(context.args[1])
    u = mdb.get_or_create_user(uid)
    base = max(mdb.now_ts(), float(u["premium_until"] or 0))
    mdb.update_user_fields(uid, is_premium=True, premium_until=base + days * 86400)
    await update.effective_message.reply_text(f"⭐ Granted <b>{days} days</b> of Muichiro Premium to <code>{uid}</code>.", parse_mode=ParseMode.HTML)


@safe_handler("Owner new season")
async def owner_new_season(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if int(update.effective_user.id) != int(OWNER_ID):
        return
    res = mdb.start_new_season()
    await update.effective_message.reply_text(
        f"🏛️ <b>Season Reset Complete!</b>\n"
        f"Archived: {html.escape(res['archived'])}\n"
        f"Started: <b>{html.escape(res['new_season'])}</b>\n"
        f"<i>Premium, Gems &amp; Powers were preserved.</i>",
        parse_mode=ParseMode.HTML,
    )


def get_economy_handlers() -> list:
    return [
        CommandHandler("economy", economy_command),
        CommandHandler("bal", bal_command),
        CommandHandler("pfp", pfp_command),
        CommandHandler("daily", daily_command),
        CommandHandler("kill", kill_command),
        CommandHandler("rob", rob_command),
        CommandHandler("revive", revive_command),
        CommandHandler("protect", protect_command),
        CommandHandler("check", check_command),
        CommandHandler("give", give_command),
        CommandHandler("wallet", wallet_command),
        CommandHandler("claim", claim_command),
        CommandHandler("close", close_games_command),
        CommandHandler("open", open_games_command),
        CommandHandler("toprich", toprich_command),
        CommandHandler("toprank", toprank_command),
        CommandHandler("topkill", topkill_command),
        CommandHandler("toprob", toprob_command),
        CommandHandler("topgroup", topgroup_command),
        CommandHandler("legends", legends_command),
        CommandHandler("jobs", jobs_command),
        CommandHandler("job", job_command),
        CommandHandler("apply", apply_command),
        CommandHandler("complaint", complaint_command),
        CommandHandler("arrest", arrest_command),
        CommandHandler("setpass", setpass_command),
        CommandHandler("mpass", mpass_command),
        CommandHandler("cpass", cpass_command),
        CommandHandler("merge", merge_command),
        CommandHandler("mg_grantcoins", owner_grant_coins),
        CommandHandler("mg_grantgems", owner_grant_gems),
        CommandHandler("mg_grantpremium", owner_grant_premium),
        CommandHandler("mg_newseason", owner_new_season),
    ]
