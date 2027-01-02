"""Muichiro Social, Fun Interactions, Intros, Friends, Whispers, Spy & Events."""
from __future__ import annotations

import ast
import html
import operator
import random
import secrets
from typing import Any

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.constants import ChatType, ParseMode
from telegram.ext import CallbackQueryHandler, CommandHandler, ContextTypes

from core.config import OWNER_ID
from core.error_handler import safe_handler
from muichiro_gaming import db as mdb

# In-memory secret whisper store (keyed by whisper_id)
_WHISPERS: dict[str, dict[str, Any]] = {}

# Recent active group users for /couples (chat_id -> {user_id: full_name})
_RECENT_MEMBERS: dict[int, dict[int, str]] = {}

_ACTION_LINES = {
    "kiss": ("😘", "kissed"),
    "hug": ("🤗", "hugged"),
    "slap": ("👋", "slapped"),
    "punch": ("👊", "punched"),
    "bite": ("🦷", "bit"),
    "murder": ("🔪", "dramatically defeated"),
}

_TRUTHS = [
    "What's the last lie you told?",
    "Who in this group do you trust the most?",
    "What's your most embarrassing Telegram moment?",
    "Have you ever ghosted someone on purpose?",
    "What's one secret talent nobody here knows about?",
    "Who is the funniest person in this chat?",
]

_DARES = [
    "Send a voice note singing your favorite line!",
    "Change your bio to 'Muichiro owns my coins' for 10 minutes.",
    "Compliment the last 3 people who spoke in this chat.",
    "Send the 5th emoji in your recent list and explain it.",
    "Challenge someone here to /ttt or /rps right now!",
    "Confess your most controversial food opinion.",
]

_PUZZLES = [
    ("I speak without a mouth and hear without ears. What am I?", "echo"),
    ("The more of me there is, the less you see. What am I?", "darkness"),
    ("What has keys that can't open locks?", "piano"),
    ("What has hands, but can't clap?", "clock"),
    ("What gets wetter the more it dries?", "towel"),
]

_SAFE_OPS = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.FloorDiv: operator.floordiv,
    ast.Mod: operator.mod,
    ast.Pow: operator.pow,
    ast.USub: operator.neg,
    ast.UAdd: operator.pos,
}


def _safe_eval(node: ast.AST) -> float:
    if isinstance(node, ast.Expression):
        return _safe_eval(node.body)
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
        return float(node.value)
    if isinstance(node, ast.BinOp) and type(node.op) in _SAFE_OPS:
        left = _safe_eval(node.left)
        right = _safe_eval(node.right)
        if isinstance(node.op, ast.Pow) and abs(right) > 100:
            raise ValueError("Exponent too large")
        return _SAFE_OPS[type(node.op)](left, right)
    if isinstance(node, ast.UnaryOp) and type(node.op) in _SAFE_OPS:
        return _SAFE_OPS[type(node.op)](_safe_eval(node.operand))
    raise ValueError("Unsupported expression")


def record_seen_member(chat_id: int, user) -> None:
    if not chat_id or chat_id >= 0 or not user or user.is_bot:
        return
    bucket = _RECENT_MEMBERS.setdefault(int(chat_id), {})
    bucket[int(user.id)] = user.full_name or user.username or "Member"
    if len(bucket) > 100:
        first_key = next(iter(bucket))
        bucket.pop(first_key, None)


# ── Fun Interaction Commands ─────────────────────────────────────────────

def _make_action_handler(cmd: str):
    emoji, verb = _ACTION_LINES[cmd]

    @safe_handler(f"Action {cmd}")
    async def _handler(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        msg = update.effective_message
        user = update.effective_user
        if not msg or not user:
            return
        record_seen_member(update.effective_chat.id, user)
        if msg.reply_to_message and msg.reply_to_message.from_user:
            target = msg.reply_to_message.from_user
            await msg.reply_text(
                f"{emoji} <b>{html.escape(user.full_name)}</b> {verb} <b>{html.escape(target.full_name)}</b>!",
                parse_mode=ParseMode.HTML,
            )
        else:
            await msg.reply_text(f"{emoji} Reply to someone to {cmd} them!", parse_mode=ParseMode.HTML)

    return _handler


def _make_meter_handler(label: str, emoji: str):
    @safe_handler(label)
    async def _handler(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        msg = update.effective_message
        if not msg:
            return
        target = (
            msg.reply_to_message.from_user
            if msg.reply_to_message and msg.reply_to_message.from_user
            else update.effective_user
        )
        pct = random.randint(0, 100)
        bar = "█" * (pct // 10) + "░" * (10 - pct // 10)
        await msg.reply_text(
            f"{emoji} <b>{label}</b>\n"
            f"Target: <b>{html.escape(target.full_name)}</b>\n"
            f"<code>[{bar}] {pct}%</code>",
            parse_mode=ParseMode.HTML,
        )

    return _handler


@safe_handler("Love / Crush meter")
async def pair_meter_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    msg = update.effective_message
    user = update.effective_user
    cmd = (msg.text or "/love").split()[0].lstrip("/").split("@")[0].lower()
    if not msg.reply_to_message or not msg.reply_to_message.from_user:
        await msg.reply_text(f"💖 Reply to someone with <code>/{cmd}</code>!", parse_mode=ParseMode.HTML)
        return
    target = msg.reply_to_message.from_user
    pct = random.randint(1, 100)
    bar = "💗" * max(1, pct // 20) + "🤍" * (5 - max(1, pct // 20))
    title = "Love Meter" if cmd == "love" else "Crush Meter"
    await msg.reply_text(
        f"💖 <b>{title}</b>\n"
        f"{html.escape(user.full_name)} × {html.escape(target.full_name)}\n"
        f"{bar} <b>{pct}%</b>",
        parse_mode=ParseMode.HTML,
    )


@safe_handler("Random couples")
async def couples_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    chat = update.effective_chat
    msg = update.effective_message
    user = update.effective_user
    if not chat or not msg:
        return
    record_seen_member(chat.id, user)
    pool = list(_RECENT_MEMBERS.get(chat.id, {}).items())
    if len(pool) < 2:
        await msg.reply_text("💑 Need at least 2 active members in this chat to pick couples!")
        return
    (id1, n1), (id2, n2) = random.sample(pool, 2)
    pct = random.randint(25, 100)
    await msg.reply_text(
        f"💑 <b>Today's Muichiro Couple</b>\n"
        f"━━━━━━━━━━━━━━━━━━━━\n"
        f"<a href='tg://user?id={id1}'>{html.escape(n1)}</a> ❤️ "
        f"<a href='tg://user?id={id2}'>{html.escape(n2)}</a>\n"
        f"Chemistry: <b>{pct}%</b> ✨",
        parse_mode=ParseMode.HTML,
    )


@safe_handler("Truth")
async def truth_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await update.effective_message.reply_text(f"🤔 <b>Truth:</b> {random.choice(_TRUTHS)}", parse_mode=ParseMode.HTML)


@safe_handler("Dare")
async def dare_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await update.effective_message.reply_text(f"🔥 <b>Dare:</b> {random.choice(_DARES)}", parse_mode=ParseMode.HTML)


@safe_handler("Puzzle")
async def puzzle_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    q, a = random.choice(_PUZZLES)
    await update.effective_message.reply_text(
        f"🧩 <b>Muichiro Puzzle:</b>\n{q}\n\n<tg-spoiler>Answer: {a.title()}</tg-spoiler>",
        parse_mode=ParseMode.HTML,
    )


# ── Intros ───────────────────────────────────────────────────────────────

@safe_handler("Set intro")
async def setintro_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    msg = update.effective_message
    user = update.effective_user
    text = " ".join(context.args).strip()
    if not text:
        await msg.reply_text("Usage: <code>/setintro &lt;your short bio&gt;</code>", parse_mode=ParseMode.HTML)
        return
    mdb.set_intro(user.id, text[:400])
    await msg.reply_text("✅ Your Muichiro intro has been saved! View with <code>/intro me</code>.", parse_mode=ParseMode.HTML)


@safe_handler("View intro")
async def intro_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    msg = update.effective_message
    if msg.reply_to_message and msg.reply_to_message.from_user:
        target = msg.reply_to_message.from_user
    else:
        target = update.effective_user
    intro = mdb.get_intro(target.id)
    if not intro:
        await msg.reply_text(
            f"ℹ️ <b>{html.escape(target.full_name)}</b> hasn't set an intro yet.\n"
            "Set yours with <code>/setintro &lt;text&gt;</code>!",
            parse_mode=ParseMode.HTML,
        )
        return
    await msg.reply_text(
        f"📝 <b>{html.escape(target.full_name)}'s Intro</b>\n"
        f"━━━━━━━━━━━━━━━━━━━━\n{html.escape(intro)}",
        parse_mode=ParseMode.HTML,
    )


# ── Friends & Custom Tag Groups ──────────────────────────────────────────

@safe_handler("Add friend")
async def addf_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    msg = update.effective_message
    user = update.effective_user
    if not msg.reply_to_message or not msg.reply_to_message.from_user or not context.args:
        await msg.reply_text("Reply to a friend with <code>/addf &lt;tag_name&gt;</code>!", parse_mode=ParseMode.HTML)
        return
    tag = context.args[0].lower().strip()
    target = msg.reply_to_message.from_user
    if target.is_bot:
        return
    members = mdb.add_friend_to_tag(user.id, tag, {"id": target.id, "name": target.full_name})
    await msg.reply_text(
        f"👥 Added <b>{html.escape(target.full_name)}</b> to tag <code>{html.escape(tag)}</code> ({len(members)} member(s)).",
        parse_mode=ParseMode.HTML,
    )


@safe_handler("Tag friends")
async def tag_friends_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    msg = update.effective_message
    user = update.effective_user
    tag = (context.args[0].lower().strip() if context.args else "all")
    all_tags = mdb.get_all_friend_tags(user.id)
    if tag == "all":
        uniq: dict[int, str] = {}
        for lst in all_tags.values():
            for m in lst:
                uniq[int(m["id"])] = m["name"]
        targets = [{"id": i, "name": n} for i, n in uniq.items()]
    else:
        targets = all_tags.get(tag, [])
    if not targets:
        await msg.reply_text(f"ℹ️ No friends saved under <code>{html.escape(tag)}</code>. Use <code>/addf &lt;tag&gt;</code>!", parse_mode=ParseMode.HTML)
        return
    mentions = " ".join(f'<a href="tg://user?id={int(t["id"])}">{html.escape(t["name"])}</a>' for t in targets[:25])
    await msg.reply_text(f"📣 <b>Tagging ({html.escape(tag)}):</b>\n{mentions}", parse_mode=ParseMode.HTML)


@safe_handler("List friends")
async def list_friends_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    tags = mdb.get_all_friend_tags(update.effective_user.id)
    if not tags:
        await update.effective_message.reply_text("👥 No friend tags yet! Reply to a friend with <code>/addf squad</code>.", parse_mode=ParseMode.HTML)
        return
    lines = [f"• <code>{html.escape(t)}</code>: {len(ms)} member(s)" for t, ms in tags.items()]
    await update.effective_message.reply_text("👥 <b>Your Friend Tags</b>\n\n" + "\n".join(lines), parse_mode=ParseMode.HTML)


@safe_handler("Delete friend tag")
async def delf_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    tag = context.args[0].lower().strip() if context.args else None
    mdb.delete_friend_tag(update.effective_user.id, tag)
    if tag:
        await update.effective_message.reply_text(f"🗑️ Deleted friend tag <code>{html.escape(tag)}</code>.", parse_mode=ParseMode.HTML)
    else:
        await update.effective_message.reply_text("🗑️ Cleared all your friend tags.", parse_mode=ParseMode.HTML)


# ── Spy / Detail / Calculator / IsDeleted / Report ───────────────────────

@safe_handler("User detail & spy")
async def detail_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    msg = update.effective_message
    user = update.effective_user
    target_id = None
    target_name = None

    if msg.reply_to_message and msg.reply_to_message.from_user:
        tg = msg.reply_to_message.from_user
        target_id = tg.id
        target_name = tg.full_name
        mdb.get_or_create_user(tg.id, tg.username, tg.full_name)
    elif context.args:
        # Lookup by ID or @username requires Spy power (or Owner)
        if not mdb.has_power(user.id, "spy") and int(user.id) != int(OWNER_ID):
            await msg.reply_text(
                "🕵️ Looking up users by ID/@username requires the <b>Spy</b> power (<code>/powers</code>)!\n"
                "Tip: replying to a message with <code>/detail</code> is always free.",
                parse_mode=ParseMode.HTML,
            )
            return
        arg = context.args[0].strip()
        if arg.isdigit():
            target_id = int(arg)
        else:
            found = mdb.get_user_by_username(arg)
            if found:
                target_id = found["user_id"]
                target_name = found.get("full_name") or arg
            else:
                await msg.reply_text("❓ User not found in Muichiro database.", parse_mode=ParseMode.HTML)
                return
    else:
        target_id = user.id
        target_name = user.full_name

    hist = mdb.get_name_history(target_id, 10)
    lines = [
        f"• {html.escape(n or '—')} ({html.escape(u or 'no username')})"
        for u, n, _ts in hist
    ] or ["<i>No recorded changes yet.</i>"]
    await msg.reply_text(
        f"🕵️ <b>User History</b> — <code>{target_id}</code>"
        + (f" ({html.escape(target_name)})" if target_name else "")
        + "\n━━━━━━━━━━━━━━━━━━━━\n"
        + "\n".join(lines),
        parse_mode=ParseMode.HTML,
    )


@safe_handler("Calculator")
async def calc_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    expr = " ".join(context.args).strip().replace("×", "*").replace("÷", "/")
    if not expr:
        await update.effective_message.reply_text("Usage: <code>/calc 25 * (4 + 6)</code>", parse_mode=ParseMode.HTML)
        return
    try:
        tree = ast.parse(expr, mode="eval")
        res = _safe_eval(tree)
        out = str(int(res)) if res.is_integer() else f"{res:.6g}"
        await update.effective_message.reply_text(f"🧮 <code>{html.escape(expr)}</code> = <b>{out}</b>", parse_mode=ParseMode.HTML)
    except Exception:
        await update.effective_message.reply_text("⚠️ Invalid math expression.", parse_mode=ParseMode.HTML)


@safe_handler("Is deleted check")
async def isdeleted_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    msg = update.effective_message
    if not context.args or not context.args[0].isdigit():
        await msg.reply_text("Usage: <code>/isdeleted &lt;user_id&gt;</code>", parse_mode=ParseMode.HTML)
        return
    uid = int(context.args[0])
    try:
        chat_obj = await context.bot.get_chat(uid)
        if not chat_obj.first_name:
            await msg.reply_text(f"🧟 User <code>{uid}</code> appears to be <b>Deleted</b>.", parse_mode=ParseMode.HTML)
        else:
            await msg.reply_text(f"✅ User <code>{uid}</code> is <b>Active</b> ({html.escape(chat_obj.first_name)}).", parse_mode=ParseMode.HTML)
    except Exception:
        await msg.reply_text(f"❓ Could not verify user <code>{uid}</code> (may be deleted or never started bot).", parse_mode=ParseMode.HTML)


@safe_handler("Report to admins")
async def report_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    chat = update.effective_chat
    msg = update.effective_message
    user = update.effective_user
    if not chat or chat.type == ChatType.PRIVATE:
        return
    try:
        admins = await context.bot.get_chat_administrators(chat.id)
        tags = " ".join(
            f'<a href="tg://user?id={a.user.id}">\u2060</a>'
            for a in admins if not a.user.is_bot
        )
        await msg.reply_text(
            f"🚨 <b>Report submitted by {html.escape(user.full_name)}</b> — admins have been silently notified.{tags}",
            parse_mode=ParseMode.HTML,
        )
    except Exception:
        await msg.reply_text("🚨 Admins notified.")


# ── Valentine Matchmaking Event ──────────────────────────────────────────

@safe_handler("Valentine")
async def valentine_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    msg = update.effective_message
    user = update.effective_user
    picks = [int(a) for a in context.args if a.isdigit() and int(a) != user.id][:3]
    if not picks:
        cur = mdb.get_valentine_picks(user.id)
        await msg.reply_text(
            "💘 <b>𝐌𝐮𝐢𝐜𝐡𝐢𝐫𝐨 𝐕𝐚𝐥𝐞𝐧𝐭𝐢𝐧𝐞 𝐄𝐯𝐞𝐧𝐭</b>\n"
            "Pick up to 3 secret User IDs:\n"
            "• <code>/valentine &lt;id1&gt; [id2] [id3]</code>\n"
            "• <code>/valentine_stats</code> • <code>/valentine_cancel</code> • <code>/valentine_delete</code>\n\n"
            f"Your current picks: <code>{cur or 'None'}</code>",
            parse_mode=ParseMode.HTML,
        )
        return
    mdb.set_valentine_picks(user.id, picks)
    await msg.reply_text(f"💘 Saved {len(picks)} secret Valentine pick(s)! Mutual matches are revealed automatically.", parse_mode=ParseMode.HTML)


@safe_handler("Valentine stats")
async def valentine_stats_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    st = mdb.get_valentine_stats()
    await update.effective_message.reply_text(
        f"💘 <b>Valentine Event Stats</b>\nParticipants: <b>{st['participants']}</b>\nMutual Matches: <b>{st['mutual_matches']}</b>",
        parse_mode=ParseMode.HTML,
    )


@safe_handler("Valentine cancel")
async def valentine_cancel_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    mdb.delete_valentine(update.effective_user.id)
    await update.effective_message.reply_text("💔 Your Valentine picks have been cleared.")


# ── Secret Group Whispers (via inline @bot <user> <text>) ─────────────────

def store_whisper(sender_id: int, target_key: str, text: str) -> tuple[str, InlineKeyboardMarkup]:
    wid = secrets.token_hex(4)
    if len(_WHISPERS) > 500:
        _WHISPERS.pop(next(iter(_WHISPERS)), None)
    _WHISPERS[wid] = {
        "sender_id": int(sender_id),
        "target_key": target_key.strip().lower(),
        "text": text[:190],
    }
    kb = InlineKeyboardMarkup([[
        InlineKeyboardButton("🔒 Read Secret Whisper", callback_data=f"mg:whisper:{wid}"),
    ]])
    return wid, kb


@safe_handler("Whisper callback")
async def whisper_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    q = update.callback_query
    if not q or not q.data:
        return
    wid = q.data.split(":", 2)[2]
    data = _WHISPERS.get(wid)
    if not data:
        await q.answer("Whisper expired.", show_alert=True)
        return
    uid = q.from_user.id
    uname = f"@{(q.from_user.username or '').lower()}"
    target = data["target_key"]
    allowed = (
        uid == data["sender_id"]
        or str(uid) == target
        or (uname != "@" and uname == target)
    )
    if not allowed:
        await q.answer("🔒 This whisper is not for you!", show_alert=True)
        return
    await q.answer(data["text"], show_alert=True)


@safe_handler("Track active member")
async def track_member_for_couples(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if update.effective_chat and update.effective_user:
        record_seen_member(update.effective_chat.id, update.effective_user)


def get_social_fun_handlers() -> list:
    handlers = [
        CommandHandler(cmd, _make_action_handler(cmd))
        for cmd in _ACTION_LINES
    ]
    handlers.extend([
        CommandHandler(["love", "crush"], pair_meter_command),
        CommandHandler("look", _make_meter_handler("Look Meter", "✨")),
        CommandHandler("brain", _make_meter_handler("Brain Meter", "🧠")),
        CommandHandler("stupid_meter", _make_meter_handler("Silly Meter", "🤪")),
        CommandHandler("couples", couples_command),
        CommandHandler("truth", truth_command),
        CommandHandler("dare", dare_command),
        CommandHandler("puzzle", puzzle_command),
        CommandHandler(["setintro", "set_intro"], setintro_command),
        CommandHandler("intro", intro_command),
        CommandHandler("addf", addf_command),
        CommandHandler(["tag", "t", "ctag"], tag_friends_command),
        CommandHandler(["allf", "friend", "friends"], list_friends_command),
        CommandHandler("delf", delf_command),
        CommandHandler(["detail", "spy"], detail_command),
        CommandHandler(["calc", "c"], calc_command),
        CommandHandler("isdeleted", isdeleted_command),
        CommandHandler("report", report_command),
        CommandHandler("valentine", valentine_command),
        CommandHandler("valentine_stats", valentine_stats_command),
        CommandHandler(["valentine_cancel", "valentine_delete"], valentine_cancel_command),
        CallbackQueryHandler(whisper_callback, pattern=r"^mg:whisper:"),
    ])
    return handlers
