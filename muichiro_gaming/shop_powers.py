"""Muichiro Items Shop, Gifting, Gems, Special Powers, Coupons & Lottery."""
from __future__ import annotations

import html
import random
from datetime import datetime
from typing import Any

from telegram import Update
from telegram.constants import ChatMemberStatus, ChatType, ParseMode
from telegram.ext import CommandHandler, ContextTypes

from core.config import OWNER_ID
from core.error_handler import safe_handler
from muichiro_gaming import db as mdb
from muichiro_gaming.economy import display_name, ensure_games_open, fmt_duration, fmt_money, parse_amount

# ── Exact Item Catalog (adapted to Muichiro branding) ────────────────────
SHOP_ITEMS: dict[str, dict[str, Any]] = {
    "rose": {"name": "Rose", "emoji": "🌹", "price": 500},
    "chocolate": {"name": "Chocolate", "emoji": "🍫", "price": 800},
    "ring": {"name": "Ring", "emoji": "💍", "price": 2000},
    "teddy bear": {"name": "Teddy Bear", "emoji": "🧸", "price": 1500},
    "pizza": {"name": "Pizza", "emoji": "🍕", "price": 600},
    "surprise box": {"name": "Surprise Box", "emoji": "🎁", "price": 2500},
    "puppy": {"name": "Puppy", "emoji": "🐶", "price": 3000},
    "cake": {"name": "Cake", "emoji": "🎂", "price": 1000},
    "love letter": {"name": "Love Letter", "emoji": "💌", "price": 400},
    "cat": {"name": "Cat", "emoji": "🐱", "price": 2500},
    "tulip": {"name": "Tulip", "emoji": "🌷", "price": 1500},
    "girlfriend": {"name": "Girlfriend", "emoji": "👩‍❤️‍👨", "price": 1000},
    "boyfriend": {"name": "Boyfriend", "emoji": "👨‍❤️‍👨", "price": 1000},
    "bmw": {"name": "BMW", "emoji": "🚗", "price": 10000},
}

# ── Special Powers (purchased with Gems) ─────────────────────────────────
POWERS: dict[str, dict[str, Any]] = {
    "vault": {
        "name": "Vault",
        "emoji": "🏦",
        "gems_per_day": 2,
        "summary": "Increases wallet protection capacity from 30% to 60% of total balance.",
    },
    "rampage": {
        "name": "Rampage",
        "emoji": "🔥",
        "gems_per_day": 3,
        "summary": "Boosts daily kills/robs (200 Normal / 300 Premium) & max rob ($30k / $150k).",
    },
    "ascend": {
        "name": "Ascend",
        "emoji": "⚡",
        "gems_per_day": 2,
        "summary": "Grants 2× XP from kills, robs, transfers & all Muichiro mini-games.",
    },
    "spy": {
        "name": "Spy",
        "emoji": "🕵️",
        "gems_per_day": 2,
        "summary": "Inspect any user's name/username history via ID or @username.",
    },
}

GEM_COIN_RATE = 10_000
DAILY_GEM_USE_CAP = 50
LOTTERY_MAX_TICKETS = 20
LOTTERY_BASE_PRICE = 2_000


def _sync_user(tg_user) -> dict[str, Any]:
    return mdb.get_or_create_user(
        tg_user.id,
        getattr(tg_user, "username", None),
        getattr(tg_user, "full_name", None),
    )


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


def _lottery_cost(already_owned: int, buy_count: int) -> int:
    # Progressive pricing: 1st = $2,000, 2nd = $4,000, 3rd = $6,000...
    return sum((already_owned + i + 1) * LOTTERY_BASE_PRICE for i in range(buy_count))


# ── Items & Gifting ──────────────────────────────────────────────────────

@safe_handler("Items shop")
async def items_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    lines = [
        f"{v['emoji']} <b>{v['name']}</b> — <code>{fmt_money(v['price'])}</code>"
        for v in SHOP_ITEMS.values()
    ]
    await update.effective_message.reply_text(
        "🛍️ <b>𝐌𝐮𝐢𝐜𝐡𝐢𝐫𝐨 𝐆𝐢𝐟𝐭 𝐒𝐡𝐨𝐩</b>\n"
        "━━━━━━━━━━━━━━━━━━━━\n\n"
        + "\n".join(lines)
        + "\n\n<i>Gift an item: reply to a user with <code>/gift &lt;item name&gt;</code>\n"
        "View inventory: <code>/item</code></i>",
        parse_mode=ParseMode.HTML,
    )


@safe_handler("Item inventory")
async def item_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    msg = update.effective_message
    target_tg = (
        msg.reply_to_message.from_user
        if msg.reply_to_message and msg.reply_to_message.from_user and not msg.reply_to_message.from_user.is_bot
        else update.effective_user
    )
    items = mdb.get_user_items(target_tg.id)
    if not items:
        await msg.reply_text(
            f"🎒 <b>{html.escape(target_tg.full_name)}</b> has no gifted items yet.\n"
            "Browse the shop with <code>/items</code>!",
            parse_mode=ParseMode.HTML,
        )
        return
    lines = []
    for k, qty in items:
        meta = SHOP_ITEMS.get(k, {"emoji": "🎁", "name": k.title()})
        lines.append(f"{meta['emoji']} <b>{meta['name']}</b> × {qty}")
    await msg.reply_text(
        f"🎒 <b>{html.escape(target_tg.full_name)}'s Items</b>\n"
        "━━━━━━━━━━━━━━━━━━━━\n\n"
        + "\n".join(lines),
        parse_mode=ParseMode.HTML,
    )


@safe_handler("Gift item")
async def gift_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    msg = update.effective_message
    user = update.effective_user
    if not msg or not user or user.is_bot or not await ensure_games_open(update):
        return
    if not msg.reply_to_message or not msg.reply_to_message.from_user:
        await msg.reply_text("🎁 Reply to someone with <code>/gift &lt;item name&gt;</code>!", parse_mode=ParseMode.HTML)
        return
    target_tg = msg.reply_to_message.from_user
    if target_tg.is_bot or target_tg.id == user.id:
        await msg.reply_text("🌫️ Pick another real player to gift!", parse_mode=ParseMode.HTML)
        return
    raw_name = " ".join(context.args).strip().lower()
    item = SHOP_ITEMS.get(raw_name)
    if not item:
        await msg.reply_text("❓ Item not found! Check exact names with <code>/items</code>.", parse_mode=ParseMode.HTML)
        return
    sender = _sync_user(user)
    _sync_user(target_tg)
    price = int(item["price"])
    if int(sender["coins"]) < price:
        await msg.reply_text(f"💸 You need <b>{fmt_money(price)}</b> to gift a {item['emoji']} {item['name']}.", parse_mode=ParseMode.HTML)
        return
    mdb.update_user_fields(user.id, coins=int(sender["coins"]) - price)
    mdb.add_item(target_tg.id, raw_name, 1)
    await msg.reply_text(
        f"🎁 <b>{html.escape(user.full_name)}</b> gifted {item['emoji']} <b>{item['name']}</b> "
        f"to <b>{html.escape(target_tg.full_name)}</b>!\n"
        f"<i>Cost: {fmt_money(price)}</i>",
        parse_mode=ParseMode.HTML,
    )


# ── Gems & Premium Info ──────────────────────────────────────────────────

@safe_handler("Muichiro Premium")
async def pay_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await update.effective_message.reply_text(
        "⭐ <b>𝐌𝐮𝐢𝐜𝐡𝐢𝐫𝐨 𝐏𝐫𝐞𝐦𝐢𝐮𝐦</b>\n"
        "━━━━━━━━━━━━━━━━━━━━\n\n"
        "💰 <b>Price:</b> ₹29 / month (or Telegram Stars via owner)\n\n"
        "✨ <b>Perks:</b>\n"
        "• Custom profile badge emoji (<code>/setemoji</code>)\n"
        "• <code>/daily</code> → <b>$5,000</b> + 200 XP\n"
        "• Higher kill/rob rewards &amp; daily limits (200/300)\n"
        "• Lower tax: <b>5%</b> (vs 10%) on rob, give &amp; mini-games\n"
        "• <code>/protect 2d</code> &amp; <code>/check</code> shield timers\n"
        "• <code>/wallet</code> vault (30% protected, 60% with Vault power)\n"
        "• Use &amp; <code>/convert</code> Gems (1 Gem = $10,000)\n"
        "• Create Group Coupons (if admin)\n\n"
        "📩 Contact the bot owner to activate Muichiro Premium!",
        parse_mode=ParseMode.HTML,
    )


@safe_handler("Muichiro Gems")
async def gems_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    u = _sync_user(update.effective_user)
    await update.effective_message.reply_text(
        "💎 <b>𝐌𝐮𝐢𝐜𝐡𝐢𝐫𝐨 𝐆𝐞𝐦𝐬</b>\n"
        "━━━━━━━━━━━━━━━━━━━━\n\n"
        f"Your Gems: <b>{u['gems']:,} 💎</b>\n"
        f"Rate: <b>1 Gem = {fmt_money(GEM_COIN_RATE)} = ₹10</b>\n"
        f"Daily use limit: <b>{DAILY_GEM_USE_CAP} Gems/day</b>\n\n"
        "• Gems cannot be given or robbed like Muichiro Coins.\n"
        "• Convert to coins (Premium): <code>/convert &lt;count&gt;</code>\n"
        "• Activate Special Powers: <code>/powers</code>\n\n"
        "📩 Contact the bot owner to top up Gems!",
        parse_mode=ParseMode.HTML,
    )


@safe_handler("Convert gems")
async def convert_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    msg = update.effective_message
    user = update.effective_user
    if not msg or not user or user.is_bot:
        return
    u = _sync_user(user)
    if not mdb.is_premium_active(u) and int(user.id) != int(OWNER_ID):
        await msg.reply_text("⭐ Converting Gems is a <b>Muichiro Premium</b> perk!", parse_mode=ParseMode.HTML)
        return
    if not context.args or not context.args[0].isdigit():
        await msg.reply_text("Usage: <code>/convert &lt;gem_count&gt;</code> (1 Gem = $10,000)", parse_mode=ParseMode.HTML)
        return
    count = int(context.args[0])
    if count <= 0:
        return
    if int(u["gems"]) < count:
        await msg.reply_text(f"💎 You only have <b>{u['gems']:,}</b> Gems.", parse_mode=ParseMode.HTML)
        return
    used = int(u["gems_used_today"])
    if used + count > DAILY_GEM_USE_CAP:
        await msg.reply_text(
            f"⚠️ Daily gem usage cap is <b>{DAILY_GEM_USE_CAP}</b> (used {used} today).",
            parse_mode=ParseMode.HTML,
        )
        return
    coins_added = count * GEM_COIN_RATE
    mdb.update_user_fields(
        user.id,
        gems=int(u["gems"]) - count,
        coins=int(u["coins"]) + coins_added,
        gems_used_today=used + count,
    )
    await msg.reply_text(
        f"💎 Converted <b>{count:,} Gems</b> → <b>{fmt_money(coins_added)}</b>!\n"
        f"New balance: <b>{fmt_money(int(u['coins']) + coins_added)}</b>",
        parse_mode=ParseMode.HTML,
    )


@safe_handler("Set custom emoji")
async def setemoji_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    msg = update.effective_message
    user = update.effective_user
    if not msg or not user or user.is_bot:
        return
    u = _sync_user(user)
    if not mdb.is_premium_active(u) and int(user.id) != int(OWNER_ID):
        await msg.reply_text("⭐ Custom profile badges are exclusive to <b>Muichiro Premium</b>!", parse_mode=ParseMode.HTML)
        return
    if not context.args:
        await msg.reply_text("Usage: <code>/setemoji &lt;emoji&gt;</code> (or reply to a friend)", parse_mode=ParseMode.HTML)
        return
    emoji = context.args[0][:8]
    target_tg = msg.reply_to_message.from_user if msg.reply_to_message and msg.reply_to_message.from_user else user
    _sync_user(target_tg)
    mdb.update_user_fields(target_tg.id, custom_emoji=emoji)
    await msg.reply_text(f"✨ Updated badge emoji for <b>{html.escape(target_tg.full_name)}</b> to {html.escape(emoji)}!", parse_mode=ParseMode.HTML)


# ── Special Powers ───────────────────────────────────────────────────────

@safe_handler("Powers list")
async def powers_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    lines = [
        f"{p['emoji']} <b>{p['name']}</b> (<code>{k}</code>) — {p['gems_per_day']} Gems/day\n   <i>{p['summary']}</i>"
        for k, p in POWERS.items()
    ]
    await update.effective_message.reply_text(
        "🔥 <b>𝐌𝐮𝐢𝐜𝐡𝐢𝐫𝐨 𝐒𝐩𝐞𝐜𝐢𝐚𝐥 𝐏𝐨𝐰𝐞𝐫𝐬</b>\n"
        "━━━━━━━━━━━━━━━━━━━━\n\n"
        + "\n\n".join(lines)
        + "\n\n• <code>/pinfo &lt;power&gt;</code> — Details\n"
        "• <code>/act &lt;power&gt; &lt;days&gt;</code> — Activate with Gems\n"
        "• <code>/mypowers</code> (<code>/mp</code>) — Your active powers",
        parse_mode=ParseMode.HTML,
    )


@safe_handler("Power info")
async def pinfo_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not context.args:
        await powers_command(update, context)
        return
    key = context.args[0].lower()
    p = POWERS.get(key)
    if not p:
        await update.effective_message.reply_text("❓ Unknown power. Use <code>/powers</code> to see all powers.", parse_mode=ParseMode.HTML)
        return
    await update.effective_message.reply_text(
        f"{p['emoji']} <b>{p['name']}</b>\n"
        f"Cost: <b>{p['gems_per_day']} Gems/day</b>\n"
        f"Effect: {p['summary']}\n\n"
        f"Activate: <code>/act {key} &lt;days&gt;</code>",
        parse_mode=ParseMode.HTML,
    )


@safe_handler("Activate power")
async def act_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    msg = update.effective_message
    user = update.effective_user
    if not msg or not user or user.is_bot:
        return
    if len(context.args) < 2 or not context.args[1].isdigit():
        await msg.reply_text("Usage: <code>/act &lt;power&gt; &lt;days&gt;</code>", parse_mode=ParseMode.HTML)
        return
    key = context.args[0].lower()
    days = max(1, min(30, int(context.args[1])))
    p = POWERS.get(key)
    if not p:
        await msg.reply_text("❓ Unknown power. Check <code>/powers</code>.", parse_mode=ParseMode.HTML)
        return
    u = _sync_user(user)
    if not mdb.is_premium_active(u) and int(user.id) != int(OWNER_ID):
        await msg.reply_text("⭐ Using Gems for Special Powers requires <b>Muichiro Premium</b>!", parse_mode=ParseMode.HTML)
        return
    cost = int(p["gems_per_day"]) * days
    if int(u["gems"]) < cost:
        await msg.reply_text(f"💎 Need <b>{cost} Gems</b> for {days}d of {p['name']}. You have {u['gems']}.", parse_mode=ParseMode.HTML)
        return
    mdb.update_user_fields(user.id, gems=int(u["gems"]) - cost)
    exp = mdb.activate_power(user.id, key, days)
    rem = exp - mdb.now_ts()
    await msg.reply_text(
        f"{p['emoji']} <b>{p['name']} activated!</b>\n"
        f"Duration remaining: <code>{fmt_duration(rem)}</code>\n"
        f"Cost: <b>{cost} Gems</b>",
        parse_mode=ParseMode.HTML,
    )


@safe_handler("My powers")
async def mypowers_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    active = mdb.get_active_powers(update.effective_user.id)
    if not active:
        await update.effective_message.reply_text(
            "🔥 You have no active powers.\nBrowse &amp; activate with <code>/powers</code>!",
            parse_mode=ParseMode.HTML,
        )
        return
    lines = []
    for k, exp in active:
        p = POWERS.get(k, {"emoji": "⚡", "name": k.title()})
        lines.append(f"{p['emoji']} <b>{p['name']}</b> — <code>{fmt_duration(exp - mdb.now_ts())}</code> left")
    await update.effective_message.reply_text(
        "🔥 <b>Your Active Muichiro Powers</b>\n━━━━━━━━━━━━━━━━━━━━\n\n" + "\n".join(lines),
        parse_mode=ParseMode.HTML,
    )


# ── Group Coupons ────────────────────────────────────────────────────────

@safe_handler("Create coupon")
async def create_coupon_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    msg = update.effective_message
    chat = update.effective_chat
    user = update.effective_user
    if not msg or not chat or not user or chat.type == ChatType.PRIVATE:
        if msg:
            await msg.reply_text("Use <code>/create_coupon &lt;code&gt; &lt;amount&gt; &lt;uses&gt;</code> in a group!", parse_mode=ParseMode.HTML)
        return
    if not await _is_admin(update, context):
        await msg.reply_text("🔐 Only group admins can create group coupons.", parse_mode=ParseMode.HTML)
        return
    u = _sync_user(user)
    if not mdb.is_premium_active(u) and int(user.id) != int(OWNER_ID):
        await msg.reply_text("⭐ Creating group coupons requires <b>Muichiro Premium</b>!", parse_mode=ParseMode.HTML)
        return
    if len(context.args) < 3 or not context.args[2].isdigit():
        await msg.reply_text("Usage: <code>/create_coupon &lt;code&gt; &lt;amount_per_user&gt; &lt;max_uses&gt;</code>", parse_mode=ParseMode.HTML)
        return
    code = context.args[0].strip()[:24]
    amt = parse_amount(context.args[1])
    uses = max(1, min(500, int(context.args[2])))
    if not amt:
        await msg.reply_text("⚠️ Enter a valid coin amount.", parse_mode=ParseMode.HTML)
        return
    if mdb.get_coupon_for_chat(chat.id):
        await msg.reply_text("⚠️ This group already has an active coupon! Delete it first with <code>/del_coupon</code>.", parse_mode=ParseMode.HTML)
        return
    if mdb.get_coupon_by_code(code):
        await msg.reply_text("⚠️ That coupon code is already taken!", parse_mode=ParseMode.HTML)
        return
    total_cost = amt * uses
    if int(u["coins"]) < total_cost:
        await msg.reply_text(f"💸 Funding this coupon costs <b>{fmt_money(total_cost)}</b>. You have {fmt_money(u['coins'])}.", parse_mode=ParseMode.HTML)
        return
    mdb.update_user_fields(user.id, coins=int(u["coins"]) - total_cost)
    mdb.save_coupon({
        "chat_id": chat.id, "code": code, "creator_id": user.id,
        "amount_per_user": amt, "max_uses": uses, "used_count": 0,
        "redeemed": [], "created_at": mdb.now_ts(),
    })
    await msg.reply_text(
        f"🎟️ <b>Coupon Created!</b>\n"
        f"Code: <code>{html.escape(code)}</code>\n"
        f"Reward: <b>{fmt_money(amt)}</b> × {uses} users\n"
        f"Redeem: <code>/coupon {html.escape(code)}</code>",
        parse_mode=ParseMode.HTML,
    )


@safe_handler("Redeem coupon")
async def coupon_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    msg = update.effective_message
    user = update.effective_user
    if not msg or not user or user.is_bot or not context.args:
        if msg:
            await msg.reply_text("Usage: <code>/coupon &lt;code&gt;</code>", parse_mode=ParseMode.HTML)
        return
    cp = mdb.get_coupon_by_code(context.args[0])
    if not cp:
        await msg.reply_text("❌ Invalid or expired coupon code.", parse_mode=ParseMode.HTML)
        return
    if cp["used_count"] >= cp["max_uses"]:
        await msg.reply_text("⚠️ This coupon has reached its max uses!", parse_mode=ParseMode.HTML)
        return
    if user.id in cp["redeemed"]:
        await msg.reply_text("ℹ️ You have already redeemed this coupon!", parse_mode=ParseMode.HTML)
        return
    cp["redeemed"].append(user.id)
    cp["used_count"] += 1
    mdb.save_coupon(cp)
    _sync_user(user)
    new_bal = mdb.add_coins(user.id, int(cp["amount_per_user"]))
    await msg.reply_text(
        f"🎉 Redeemed <code>{html.escape(cp['code'])}</code>!\n"
        f"💵 <b>+{fmt_money(cp['amount_per_user'])}</b> | Balance: <b>{fmt_money(new_bal)}</b>",
        parse_mode=ParseMode.HTML,
    )


@safe_handler("Delete coupon")
async def del_coupon_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    chat = update.effective_chat
    if not chat or chat.type == ChatType.PRIVATE or not await _is_admin(update, context):
        await update.effective_message.reply_text("🔐 Group admins only.", parse_mode=ParseMode.HTML)
        return
    if mdb.delete_coupon(chat.id):
        await update.effective_message.reply_text("🗑️ Group coupon deleted.", parse_mode=ParseMode.HTML)
    else:
        await update.effective_message.reply_text("ℹ️ No active coupon in this group.", parse_mode=ParseMode.HTML)


@safe_handler("Coupon status")
async def couponstatus_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    chat = update.effective_chat
    cp = mdb.get_coupon_for_chat(chat.id) if chat else None
    if not cp:
        await update.effective_message.reply_text("ℹ️ No active coupon in this group.", parse_mode=ParseMode.HTML)
        return
    await update.effective_message.reply_text(
        f"🎟️ <b>Group Coupon:</b> <code>{html.escape(cp['code'])}</code>\n"
        f"Reward: <b>{fmt_money(cp['amount_per_user'])}</b>\n"
        f"Used: <b>{cp['used_count']}/{cp['max_uses']}</b>",
        parse_mode=ParseMode.HTML,
    )


@safe_handler("List coupons")
async def coupons_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    cps = mdb.list_all_coupons(10)
    if not cps:
        await update.effective_message.reply_text("🎟️ No active coupons right now.", parse_mode=ParseMode.HTML)
        return
    lines = [
        f"• <code>{html.escape(c['code'])}</code> — {fmt_money(c['amount_per_user'])} ({c['used_count']}/{c['max_uses']})"
        for c in cps
    ]
    await update.effective_message.reply_text("🎟️ <b>Active Muichiro Coupons</b>\n\n" + "\n".join(lines), parse_mode=ParseMode.HTML)


# ── Muichiro Lottery ─────────────────────────────────────────────────────

def _maybe_draw_lottery() -> dict[str, Any] | None:
    draw = mdb.get_or_create_open_lottery()
    if mdb.now_ts() < draw["ends_at"]:
        return None
    entries = mdb.get_lottery_entries(draw["id"])
    if not entries:
        mdb.finalize_lottery_draw(draw["id"], [])
        return None
    prize_pool = int(draw["pool_coins"] * 0.80)  # 20% burned
    bag = []
    for e in entries:
        bag.extend([e] * max(1, e["ticket_count"]))
    winners: list[dict[str, Any]] = []
    seen: set[int] = set()
    splits = [0.50, 0.30, 0.20]
    for frac in splits:
        candidates = [e for e in bag if e["user_id"] not in seen]
        if not candidates:
            break
        pick = random.choice(candidates)
        seen.add(pick["user_id"])
        winners.append({
            "user_id": pick["user_id"],
            "name": pick.get("username") or pick.get("full_name") or str(pick["user_id"]),
            "prize": int(prize_pool * frac),
        })
    mdb.finalize_lottery_draw(draw["id"], winners)
    return {"id": draw["id"], "winners": winners, "pool": draw["pool_coins"]}


@safe_handler("Lottery guide")
async def lottery_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await update.effective_message.reply_text(
        "🎰 <b>𝐌𝐮𝐢𝐜𝐡𝐢𝐫𝐨 𝐋𝐨𝐭𝐭𝐞𝐫𝐲</b>\n"
        "━━━━━━━━━━━━━━━━━━━━\n\n"
        "• Draw runs every <b>2 days at 6 PM IST</b>\n"
        "• Max <b>20 tickets</b> per user per draw\n"
        "• Progressive price: 1st = <b>$2,000</b>, 2nd = <b>$4,000</b>, 3rd = <b>$6,000</b> (+$2,000 each)\n"
        "• <b>3 winners</b> share <b>80%</b> of the pool (50% / 30% / 20%); <b>20% burned</b>\n\n"
        "Commands:\n"
        "• <code>/buyticket &lt;count&gt;</code> — Buy tickets\n"
        "• <code>/jackpot</code> — Current pool &amp; draw time\n"
        "• <code>/tickets</code> — Check your tickets\n"
        "• <code>/lastwinners</code> — Previous draw winners",
        parse_mode=ParseMode.HTML,
    )


@safe_handler("Buy lottery ticket")
async def buyticket_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    msg = update.effective_message
    user = update.effective_user
    if not msg or not user or user.is_bot or not await ensure_games_open(update):
        return
    _maybe_draw_lottery()
    count = int(context.args[0]) if context.args and context.args[0].isdigit() else 1
    if count <= 0:
        return
    draw = mdb.get_or_create_open_lottery()
    owned = mdb.get_lottery_ticket_count(draw["id"], user.id)
    if owned + count > LOTTERY_MAX_TICKETS:
        await msg.reply_text(
            f"⚠️ Max <b>{LOTTERY_MAX_TICKETS} tickets</b> per draw. You already own <b>{owned}</b>.",
            parse_mode=ParseMode.HTML,
        )
        return
    cost = _lottery_cost(owned, count)
    u = _sync_user(user)
    if int(u["coins"]) < cost:
        await msg.reply_text(
            f"💸 Buying <b>{count}</b> ticket(s) costs <b>{fmt_money(cost)}</b>. You have {fmt_money(u['coins'])}.",
            parse_mode=ParseMode.HTML,
        )
        return
    mdb.update_user_fields(user.id, coins=int(u["coins"]) - cost)
    mdb.buy_lottery_tickets(draw["id"], user.id, user.username, user.full_name, count, cost)
    await msg.reply_text(
        f"🎟️ Bought <b>{count}</b> lottery ticket(s)!\n"
        f"• Cost: <b>{fmt_money(cost)}</b>\n"
        f"• Total Tickets: <b>{owned + count}/{LOTTERY_MAX_TICKETS}</b>\n"
        f"• Pool now: <b>{fmt_money(draw['pool_coins'] + cost)}</b>",
        parse_mode=ParseMode.HTML,
    )


@safe_handler("Lottery jackpot")
async def jackpot_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    _maybe_draw_lottery()
    draw = mdb.get_or_create_open_lottery()
    entries = mdb.get_lottery_entries(draw["id"])
    total_tickets = sum(e["ticket_count"] for e in entries)
    prize_pool = int(draw["pool_coins"] * 0.80)
    draw_dt = datetime.fromtimestamp(draw["ends_at"], mdb.IST).strftime("%d %b %Y, %I:%M %p IST")
    await update.effective_message.reply_text(
        f"🎰 <b>𝐌𝐮𝐢𝐜𝐡𝐢𝐫𝐨 𝐉𝐚𝐜𝐤𝐩𝐨𝐭 (Draw #{draw['id']})</b>\n"
        f"━━━━━━━━━━━━━━━━━━━━\n"
        f"💰 Total Pool: <b>{fmt_money(draw['pool_coins'])}</b>\n"
        f"🏆 Payout (80%): <b>{fmt_money(prize_pool)}</b>\n"
        f"🎟️ Total Tickets Sold: <b>{total_tickets}</b> ({len(entries)} players)\n"
        f"⏰ Next Draw: <b>{draw_dt}</b>\n\n"
        f"🥇 1st: {fmt_money(int(prize_pool*0.50))} | 🥈 2nd: {fmt_money(int(prize_pool*0.30))} | 🥉 3rd: {fmt_money(int(prize_pool*0.20))}",
        parse_mode=ParseMode.HTML,
    )


@safe_handler("My lottery tickets")
async def tickets_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    _maybe_draw_lottery()
    draw = mdb.get_or_create_open_lottery()
    owned = mdb.get_lottery_ticket_count(draw["id"], update.effective_user.id)
    entries = mdb.get_lottery_entries(draw["id"])
    total = sum(e["ticket_count"] for e in entries)
    chance = (owned / total * 100.0) if total > 0 else 0.0
    nxt_price = (owned + 1) * LOTTERY_BASE_PRICE
    await update.effective_message.reply_text(
        f"🎟️ <b>Your Lottery Tickets (Draw #{draw['id']})</b>\n"
        f"Owned: <b>{owned}/{LOTTERY_MAX_TICKETS}</b>\n"
        f"Win Chance: <b>{chance:.1f}%</b>\n"
        + (f"Next ticket cost: <b>{fmt_money(nxt_price)}</b>" if owned < LOTTERY_MAX_TICKETS else "Max tickets reached!"),
        parse_mode=ParseMode.HTML,
    )


@safe_handler("Last lottery winners")
async def lastwinners_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    last = mdb.get_last_lottery_winners()
    if not last or not last.get("winners"):
        await update.effective_message.reply_text("🎰 No completed lottery draws yet!", parse_mode=ParseMode.HTML)
        return
    medals = ["🥇", "🥈", "🥉"]
    lines = [
        f"{medals[i] if i < 3 else i+1} <b>{html.escape(str(w['name']))}</b> — <b>{fmt_money(w['prize'])}</b>"
        for i, w in enumerate(last["winners"])
    ]
    await update.effective_message.reply_text(
        f"🏆 <b>Last Lottery Winners (Draw #{last['id']})</b>\n━━━━━━━━━━━━━━━━━━━━\n\n"
        + "\n".join(lines),
        parse_mode=ParseMode.HTML,
    )


# ── Weekly Top 10 Task ───────────────────────────────────────────────────

@safe_handler("My weekly task")
async def mytask_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    u = _sync_user(update.effective_user)
    rank = mdb.get_global_rank(u["user_id"], "rich") or 999
    task = mdb.get_or_assign_weekly_task(u["user_id"])
    status = "✅ Completed" if task["completed"] else f"⏳ {task['progress']}/{task['target']}"
    await update.effective_message.reply_text(
        f"📋 <b>Weekly Top 10 Task ({task['week_key']})</b>\n"
        f"Current Rich Rank: <b>#{rank}</b>\n"
        f"Task: <b>{task['target']} {task['task_type'].title()}</b>\n"
        f"Status: {status}\n\n"
        f"<i>Penalties for Top 10 inactivity: 1st miss -10%, 2nd -30%, 3rd -100%.</i>",
        parse_mode=ParseMode.HTML,
    )


def get_shop_powers_handlers() -> list:
    return [
        CommandHandler("items", items_command),
        CommandHandler("item", item_command),
        CommandHandler("gift", gift_command),
        CommandHandler(["pay", "fpay"], pay_command),
        CommandHandler(["gems", "fgems"], gems_command),
        CommandHandler("convert", convert_command),
        CommandHandler("setemoji", setemoji_command),
        CommandHandler(["powers", "ph"], powers_command),
        CommandHandler("pinfo", pinfo_command),
        CommandHandler("act", act_command),
        CommandHandler(["mp", "mypowers"], mypowers_command),
        CommandHandler("create_coupon", create_coupon_command),
        CommandHandler("coupon", coupon_command),
        CommandHandler("del_coupon", del_coupon_command),
        CommandHandler("couponstatus", couponstatus_command),
        CommandHandler("coupons", coupons_command),
        CommandHandler("lottery", lottery_command),
        CommandHandler("buyticket", buyticket_command),
        CommandHandler("jackpot", jackpot_command),
        CommandHandler("tickets", tickets_command),
        CommandHandler("lastwinners", lastwinners_command),
        CommandHandler("mytask", mytask_command),
    ]
