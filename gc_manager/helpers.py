"""Shared helpers for Rose-style GC management (PTB 22.8 async, RAM-safe)."""
from __future__ import annotations

import html
import re
import time
from typing import Any

from telegram import ChatPermissions, InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.constants import ChatMemberStatus, ChatType, ParseMode
from telegram.ext import ContextTypes

from gc_manager import db as gcdb

SUPPORTED_LANGS: dict[str, str] = {
    "en": "English",
    "hi": "हिन्दी (Hindi)",
    "es": "Español",
    "id": "Bahasa Indonesia",
    "ru": "Русский",
    "ar": "العربية",
    "tr": "Türkçe",
    "pt": "Português",
    "fr": "Français",
    "de": "Deutsch",
}

_LANG_STRINGS: dict[str, dict[str, str]] = {
    "en": {
        "group_only": "❌ This command only works in groups.",
        "admin_only": "❌ Only group admins can use this command.",
        "saved": "✅ Settings updated.",
        "no_user": "❌ Please specify a user (reply, @username, or user ID).",
    },
    "hi": {
        "group_only": "❌ यह कमांड केवल ग्रुप्स में काम करती है।",
        "admin_only": "❌ केवल ग्रुप एडमिन यह कमांड उपयोग कर सकते हैं।",
        "saved": "✅ सेटिंग्स अपडेट हो गईं।",
        "no_user": "❌ कृपया यूज़र चुनें (reply, @username, या ID)।",
    },
    "es": {
        "group_only": "❌ Este comando solo funciona en grupos.",
        "admin_only": "❌ Solo los administradores pueden usar este comando.",
        "saved": "✅ Configuración actualizada.",
        "no_user": "❌ Especifica un usuario (responde, @usuario o ID).",
    },
    "id": {
        "group_only": "❌ Perintah ini hanya berfungsi di grup.",
        "admin_only": "❌ Hanya admin grup yang bisa menggunakan perintah ini.",
        "saved": "✅ Pengaturan diperbarui.",
        "no_user": "❌ Tentukan pengguna (balas, @username, atau ID).",
    },
    "ru": {
        "group_only": "❌ Эта команда работает только в группах.",
        "admin_only": "❌ Эту команду могут использовать только администраторы.",
        "saved": "✅ Настройки обновлены.",
        "no_user": "❌ Укажите пользователя (ответом, @username или ID).",
    },
    "ar": {
        "group_only": "❌ يعمل هذا الأمر في المجموعات فقط.",
        "admin_only": "❌ يمكن للمشرفين فقط استخدام هذا الأمر.",
        "saved": "✅ تم تحديث الإعدادات.",
        "no_user": "❌ يرجى تحديد مستخدم (رد، @username، أو المعرف).",
    },
    "tr": {
        "group_only": "❌ Bu komut yalnızca gruplarda çalışır.",
        "admin_only": "❌ Bu komutu yalnızca yöneticiler kullanabilir.",
        "saved": "✅ Ayarlar güncellendi.",
        "no_user": "❌ Bir kullanıcı belirtin (yanıt, @kullanıcı veya ID).",
    },
    "pt": {
        "group_only": "❌ Este comando só funciona em grupos.",
        "admin_only": "❌ Apenas administradores podem usar este comando.",
        "saved": "✅ Configurações atualizadas.",
        "no_user": "❌ Especifique um usuário (responda, @username ou ID).",
    },
    "fr": {
        "group_only": "❌ Cette commande fonctionne uniquement dans les groupes.",
        "admin_only": "❌ Seuls les administrateurs peuvent utiliser cette commande.",
        "saved": "✅ Paramètres mis à jour.",
        "no_user": "❌ Veuillez spécifier un utilisateur (réponse, @username ou ID).",
    },
    "de": {
        "group_only": "❌ Dieser Befehl funktioniert nur in Gruppen.",
        "admin_only": "❌ Nur Gruppenadmins können diesen Befehl nutzen.",
        "saved": "✅ Einstellungen aktualisiert.",
        "no_user": "❌ Bitte gib einen Benutzer an (Antwort, @username oder ID).",
    },
}

_DURATION_RE = re.compile(r"^(\d+)([smhdw])$", re.IGNORECASE)
_BUTTON_RE = re.compile(r"\[([^\]]+?)\]\(buttonurl:((?:https?://|tg://)[^\s)]+?)(?::(same))?\)")
_MULT_MAP = {"s": 1, "m": 60, "h": 3600, "d": 86400, "w": 604800}

FULL_PERMISSIONS = ChatPermissions(
    can_send_messages=True,
    can_send_audios=True,
    can_send_documents=True,
    can_send_photos=True,
    can_send_videos=True,
    can_send_video_notes=True,
    can_send_voice_notes=True,
    can_send_polls=True,
    can_send_other_messages=True,
    can_add_web_page_previews=True,
    can_invite_users=True,
)
MUTED_PERMISSIONS = ChatPermissions(can_send_messages=False)


def tr(chat_id: int, key: str) -> str:
    lang = gcdb.get_settings(chat_id).get("lang", "en")
    pack = _LANG_STRINGS.get(lang) or _LANG_STRINGS["en"]
    return pack.get(key) or _LANG_STRINGS["en"].get(key, key)


def parse_bool(raw: str | None) -> bool | None:
    if raw is None:
        return None
    val = raw.strip().lower()
    if val in {"on", "yes", "true", "enable", "enabled", "1"}:
        return True
    if val in {"off", "no", "false", "disable", "disabled", "0"}:
        return False
    return None


def parse_duration(raw: str | None) -> int | None:
    """Parse duration like '30s', '10m', '2h', '3d', '1w' into seconds."""
    if not raw:
        return None
    token = raw.strip().lower()
    if token.isdigit():
        return int(token)
    m = _DURATION_RE.match(token)
    if not m:
        return None
    amount = int(m.group(1))
    unit = m.group(2).lower()
    return amount * _MULT_MAP[unit] if amount > 0 else None


def format_duration(seconds: int) -> str:
    secs = max(0, int(seconds))
    if secs == 0:
        return "0s"
    parts = []
    for unit, size in (("w", 604800), ("d", 86400), ("h", 3600), ("m", 60), ("s", 1)):
        if secs >= size:
            qty, secs = divmod(secs, size)
            parts.append(f"{qty}{unit}")
    return " ".join(parts[:3])


def user_mention(user: Any) -> str:
    uid = getattr(user, "id", 0)
    name = html.escape(getattr(user, "full_name", None) or getattr(user, "first_name", None) or str(uid))
    return f'<a href="tg://user?id={uid}">{name}</a>'


async def refresh_admin_cache(context: ContextTypes.DEFAULT_TYPE, chat_id: int) -> set[int]:
    admins = await context.bot.get_chat_administrators(chat_id)
    ids = {int(m.user.id) for m in admins if m.user}
    gcdb.set_cached_admins(chat_id, ids)
    return ids


async def is_user_admin(
    context: ContextTypes.DEFAULT_TYPE,
    chat_id: int,
    user_id: int | None,
    *,
    force_refresh: bool = False,
) -> bool:
    if not user_id:
        return False
    uid = int(user_id)
    if not force_refresh:
        cached = gcdb.get_cached_admins(chat_id)
        if cached is not None:
            return uid in cached
    try:
        ids = await refresh_admin_cache(context, chat_id)
        return uid in ids
    except Exception:
        try:
            member = await context.bot.get_chat_member(chat_id, uid)
            return member.status in (ChatMemberStatus.ADMINISTRATOR, ChatMemberStatus.OWNER)
        except Exception:
            return False


async def is_update_admin(update: Update, context: ContextTypes.DEFAULT_TYPE) -> bool:
    """Check admin status respecting anonadmin setting."""
    chat = update.effective_chat
    if not chat:
        return False
    msg = update.effective_message
    if msg and getattr(msg, "sender_chat", None) and int(msg.sender_chat.id) == int(chat.id):
        # Anonymous group admin message
        return bool(gcdb.get_settings(chat.id).get("anonadmin", True))
    user = update.effective_user
    if not user:
        return False
    return await is_user_admin(context, chat.id, user.id)


async def require_group_admin(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
    *,
    silent_if_disabled: bool = False,
) -> bool:
    chat = update.effective_chat
    msg = update.effective_message
    if not chat or chat.type not in (ChatType.GROUP, ChatType.SUPERGROUP):
        if msg:
            await msg.reply_text("❌ This command only works in groups.")
        return False
    if await is_update_admin(update, context):
        return True
    cfg = gcdb.get_settings(chat.id)
    if not silent_if_disabled and cfg.get("adminerror", True) and msg:
        await msg.reply_text(tr(chat.id, "admin_only"))
    return False


def is_exempt(chat_id: int, user_id: int | None, is_admin: bool) -> bool:
    if is_admin:
        return True
    if not user_id:
        return False
    return int(user_id) in gcdb.get_approvals(chat_id)


def parse_buttons(text: str) -> tuple[str, list[list[dict[str, str]]]]:
    """Extract Rose-style [Text](buttonurl:https://...) buttons from content."""
    rows: list[list[dict[str, str]]] = []
    for match in _BUTTON_RE.finditer(text or ""):
        label = match.group(1).strip()
        url = match.group(2).strip()
        same_row = match.group(3) == "same"
        btn = {"text": label, "url": url}
        if same_row and rows:
            rows[-1].append(btn)
        else:
            rows.append([btn])
    cleaned = _BUTTON_RE.sub("", text or "").strip()
    return cleaned, rows


def build_markup(rows: list[list[dict[str, str]]] | None) -> InlineKeyboardMarkup | None:
    if not rows:
        return None
    kb = []
    for row in rows:
        built = [
            InlineKeyboardButton(text=b["text"], url=b["url"])
            for b in row
            if isinstance(b, dict) and b.get("text") and b.get("url")
        ]
        if built:
            kb.append(built)
    return InlineKeyboardMarkup(kb) if kb else None


def format_template(
    template: str,
    *,
    user: Any = None,
    chat: Any = None,
    count: int | None = None,
    rules_text: str = "",
) -> str:
    first = html.escape(getattr(user, "first_name", "") or "Member")
    last = html.escape(getattr(user, "last_name", "") or "")
    fullname = html.escape(getattr(user, "full_name", "") or first)
    uname = getattr(user, "username", None)
    username = f"@{html.escape(uname)}" if uname else fullname
    uid = str(getattr(user, "id", ""))
    chatname = html.escape(getattr(chat, "title", "") or "this group")
    mention = user_mention(user) if user else first
    mapping = {
        "{first}": first,
        "{last}": last,
        "{fullname}": fullname,
        "{username}": username,
        "{username_display}": username,
        "{mention}": mention,
        "{id}": uid,
        "{user_id}": uid,
        "{chatname}": chatname,
        "{group}": chatname,
        "{count}": str(count if count is not None else "?"),
        "{rules}": html.escape(rules_text or ""),
    }
    out = template
    for k, v in mapping.items():
        out = out.replace(k, v)
    return out


def extract_reply_content(msg: Any) -> tuple[str | None, str | None, str, list[list[dict[str, str]]]]:
    """Return (cleaned_text, file_id, media_type, buttons) from a replied message."""
    if not msg:
        return None, None, "text", []
    raw_text = msg.text_html if getattr(msg, "text", None) else (msg.caption_html if getattr(msg, "caption", None) else "")
    cleaned, buttons = parse_buttons(raw_text or "")
    if getattr(msg, "photo", None):
        return cleaned, msg.photo[-1].file_id, "photo", buttons
    if getattr(msg, "video", None):
        return cleaned, msg.video.file_id, "video", buttons
    if getattr(msg, "animation", None):
        return cleaned, msg.animation.file_id, "animation", buttons
    if getattr(msg, "document", None):
        return cleaned, msg.document.file_id, "document", buttons
    if getattr(msg, "sticker", None):
        return cleaned, msg.sticker.file_id, "sticker", buttons
    if getattr(msg, "audio", None):
        return cleaned, msg.audio.file_id, "audio", buttons
    if getattr(msg, "voice", None):
        return cleaned, msg.voice.file_id, "voice", buttons
    return cleaned, None, "text", buttons


async def send_rich_message(
    bot: Any,
    chat_id: int,
    *,
    text: str | None = None,
    file_id: str | None = None,
    media_type: str = "text",
    buttons: list[list[dict[str, str]]] | None = None,
    reply_to_message_id: int | None = None,
    message_thread_id: int | None = None,
):
    markup = build_markup(buttons)
    kwargs: dict[str, Any] = {
        "chat_id": chat_id,
        "reply_markup": markup,
        "reply_to_message_id": reply_to_message_id,
    }
    if message_thread_id:
        kwargs["message_thread_id"] = message_thread_id
    caption = (text or "")[:1024] or None
    if file_id and media_type == "photo":
        return await bot.send_photo(photo=file_id, caption=caption, parse_mode=ParseMode.HTML, **kwargs)
    if file_id and media_type == "video":
        return await bot.send_video(video=file_id, caption=caption, parse_mode=ParseMode.HTML, **kwargs)
    if file_id and media_type == "animation":
        return await bot.send_animation(animation=file_id, caption=caption, parse_mode=ParseMode.HTML, **kwargs)
    if file_id and media_type == "document":
        return await bot.send_document(document=file_id, caption=caption, parse_mode=ParseMode.HTML, **kwargs)
    if file_id and media_type == "audio":
        return await bot.send_audio(audio=file_id, caption=caption, parse_mode=ParseMode.HTML, **kwargs)
    if file_id and media_type == "voice":
        return await bot.send_voice(voice=file_id, caption=caption, parse_mode=ParseMode.HTML, **kwargs)
    if file_id and media_type == "sticker":
        return await bot.send_sticker(sticker=file_id, **kwargs)
    if not text:
        return None
    return await bot.send_message(
        text=text[:4096],
        parse_mode=ParseMode.HTML,
        disable_web_page_preview=True,
        **kwargs,
    )


async def send_log(context: ContextTypes.DEFAULT_TYPE, chat_id: int, text: str) -> None:
    cfg = gcdb.get_settings(chat_id)
    log_cid = cfg.get("log_channel")
    if not log_cid or not cfg.get("log_enabled", True):
        return
    try:
        await context.bot.send_message(
            chat_id=int(log_cid),
            text=text[:4096],
            parse_mode=ParseMode.HTML,
            disable_web_page_preview=True,
        )
    except Exception:
        pass


async def send_action_notice(
    context: ContextTypes.DEFAULT_TYPE,
    chat_id: int,
    text: str,
    reply_to_message_id: int | None = None,
) -> None:
    cfg = gcdb.get_settings(chat_id)
    if cfg.get("silentactions", False):
        return
    topic = cfg.get("actiontopic")
    kwargs: dict[str, Any] = {
        "chat_id": chat_id,
        "text": text[:4096],
        "parse_mode": ParseMode.HTML,
        "disable_web_page_preview": True,
    }
    if topic:
        kwargs["message_thread_id"] = int(topic)
    elif reply_to_message_id:
        kwargs["reply_to_message_id"] = reply_to_message_id
    try:
        await context.bot.send_message(**kwargs)
    except Exception:
        pass


async def execute_action(
    context: ContextTypes.DEFAULT_TYPE,
    chat_id: int,
    user: Any,
    action: str,
    *,
    reason: str = "",
    duration_secs: int = 0,
    by_user_id: int = 0,
    message_to_delete: Any = None,
) -> str:
    """Apply a moderation action (ban, kick, mute, tban, tmute, warn, delete, nothing)."""
    uid = int(user.id)
    act = (action or "nothing").lower()
    if act == "nothing":
        return "ignored"
    if message_to_delete is not None:
        try:
            await message_to_delete.delete()
        except Exception:
            pass
    if act == "delete":
        return "deleted"

    try:
        if act == "ban":
            await context.bot.ban_chat_member(chat_id, uid)
            return "banned"
        if act == "tban":
            secs = max(60, duration_secs or 3600)
            await context.bot.ban_chat_member(chat_id, uid, until_date=int(time.time() + secs))
            return f"banned ({format_duration(secs)})"
        if act == "kick":
            await context.bot.ban_chat_member(chat_id, uid)
            await context.bot.unban_chat_member(chat_id, uid)
            return "kicked"
        if act == "mute":
            await context.bot.restrict_chat_member(chat_id, uid, permissions=MUTED_PERMISSIONS)
            return "muted"
        if act == "tmute":
            secs = max(30, duration_secs or 600)
            await context.bot.restrict_chat_member(
                chat_id, uid, permissions=MUTED_PERMISSIONS, until_date=int(time.time() + secs),
            )
            return f"muted ({format_duration(secs)})"
        if act == "warn":
            cfg = gcdb.get_settings(chat_id)
            count = gcdb.add_warn(chat_id, uid, reason, by_user_id, int(cfg.get("warntime") or 0))
            limit = max(1, int(cfg.get("warnlimit") or 3))
            if count >= limit:
                gcdb.reset_user_warns(chat_id, uid)
                mode = cfg.get("warnmode", "ban")
                punishment = await execute_action(
                    context, chat_id, user, mode, reason=f"Reached {limit} warnings", by_user_id=by_user_id,
                )
                return f"warn {count}/{limit} → {punishment}"
            return f"warn {count}/{limit}"
    except Exception as exc:
        log.debug("execute_action(%s, %s) failed: %s", act, uid, exc)
        return f"failed ({type(exc).__name__})"
    return "ignored"
