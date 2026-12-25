"""Stylish Unicode text-to-font converter (/font, /fonts).

Ported from VishalMusic's font_styles.py & fonts.py using fast str.maketrans
tables and a bounded LRU original-text store to stay lightweight on Render.
"""
from __future__ import annotations

from collections import OrderedDict
import html

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.constants import ParseMode
from telegram.ext import ContextTypes

from core.error_handler import safe_handler
from core.ui_polish import bold_serif, premium_card, react_random, send_animated_reply

_ALPHA_LOWER = "abcdefghijklmnopqrstuvwxyz"
_ALPHA_UPPER = "ABCDEFGHIJKLMNOPQRSTUVWXYZ"
_DIGITS = "0123456789"
_ALL_ASCII = _ALPHA_LOWER + _ALPHA_UPPER
_ALL_ALNUM = _ALL_ASCII + _DIGITS


def _make_map(lower: str, upper: str, digits: str | None = None) -> dict[int, int]:
    src = _ALPHA_LOWER + _ALPHA_UPPER
    dst = lower + upper
    if digits is not None and len(digits) == 10:
        src += _DIGITS
        dst += digits
    return str.maketrans(src, dst)


def _combining(text: str, mark: str) -> str:
    return "".join(f"{ch}{mark}" if ch.isalnum() else ch for ch in text)


_STYLE_MAPS: dict[str, dict[int, int]] = {
    "typewriter": _make_map(
        "𝚊𝚋𝚌𝚍𝚎𝚏𝚐𝚑𝚒𝚓𝚔𝚕𝚖𝚗𝚘𝚙𝚚𝚛𝚜𝚝𝚞𝚟𝚠𝚡𝚢𝚣",
        "𝙰𝙱𝙲𝙳𝙴𝙵𝙶𝙷𝙸𝙹𝙺𝙻𝙼𝙽𝙾𝙿𝚀𝚁𝚂𝚃𝚄𝚅𝚆𝚇𝚈𝚉",
        "𝟶𝟷𝟸𝟹𝟺𝟻𝟼𝟽𝟾𝟿",
    ),
    "outline": _make_map(
        "𝕒𝕓𝕔𝕕𝕖𝕗𝕘𝕙𝕚𝕛𝕜𝕝𝕞𝕟𝕠𝕡𝕢𝕣𝕤𝕥𝕦𝕧𝕨𝕩𝕪𝕫",
        "𝔸𝔹ℂ𝔻𝔼𝔽𝔾ℍ𝕀𝕁𝕂𝕃𝕄ℕ𝕆ℙℚℝ𝕊𝕋𝕌𝕍𝕎𝕏𝕐ℤ",
        "𝟘𝟙𝟚𝟛𝟜𝟝𝟞𝟟𝟠𝟡",
    ),
    "serif": _make_map(
        "𝐚𝐛𝐜𝐝𝐞𝐟𝐠𝐡𝐢𝐣𝐤𝐥𝐦𝐧𝐨𝐩𝐪𝐫𝐬𝐭𝐮𝐯𝐰𝐱𝐲𝐳",
        "𝐀𝐁𝐂𝐃𝐄𝐅𝐆𝐇𝐈𝐉𝐊𝐋𝐌𝐍𝐎𝐏𝐐𝐑𝐒𝐓𝐔𝐕𝐖𝐗𝐘𝐙",
        "𝟎𝟏𝟐𝟑𝟒𝟓𝟔𝟕𝟖𝟗",
    ),
    "bold_italic": _make_map(
        "𝒂𝒃𝒄𝒅𝒆𝒇𝒈𝒉𝒊𝒋𝒌𝒍𝒎𝒏𝒐𝒑𝒒𝒓𝒔𝒕𝒖𝒗𝒘𝒙𝒚𝒛",
        "𝑨𝑩𝑪𝑫𝑬𝑭𝑮𝑯𝑰𝑱𝑲𝑳𝑴𝑵𝑶𝑷𝑸𝑹𝑺𝑻𝑼𝑽𝑾𝑿𝒀𝒁",
    ),
    "italic": _make_map(
        "𝑎𝑏𝑐𝑑𝑒𝑓𝑔ℎ𝑖𝑗𝑘𝑙𝑚𝑛𝑜𝑝𝑞𝑟𝑠𝑡𝑢𝑣𝑤𝑥𝑦𝑧",
        "𝐴𝐵𝐶𝐷𝐸𝐹𝐺𝐻𝐼𝐽𝐾𝐿𝑀𝑁𝑂𝑃𝑄𝑅𝑆𝑇𝑈𝑉𝑊𝑋𝑌𝑍",
    ),
    "small_caps": _make_map(
        "ᴀʙᴄᴅᴇꜰɢʜɪᴊᴋʟᴍɴᴏᴘǫʀꜱᴛᴜᴠᴡxʏᴢ",
        "ᴀʙᴄᴅᴇꜰɢʜɪᴊᴋʟᴍɴᴏᴘǫʀꜱᴛᴜᴠᴡxʏᴢ",
    ),
    "script": _make_map(
        "𝒶𝒷𝒸𝒹𝑒𝒻𝑔𝒽𝒾𝒿𝓀𝓁𝓂𝓃𝑜𝓅𝓆𝓇𝓈𝓉𝓊𝓋𝓌𝓍𝓎𝓏",
        "𝒜𝐵𝒞𝒟𝐸𝐹𝒢𝐻𝐼𝒥𝒦𝐿𝑀𝒩𝒪𝒫𝒬𝑅𝒮𝒯𝒰𝒱𝒲𝒳𝒴𝒵",
    ),
    "bold_script": _make_map(
        "𝓪𝓫𝓬𝓭𝓮𝓯𝓰𝓱𝓲𝓳𝓴𝓵𝓶𝓷𝓸𝓹𝓺𝓻𝓼𝓽𝓾𝓿𝔀𝔁𝔂𝔃",
        "𝓐𝓑𝓒𝓓𝓔𝓕𝓖𝓗𝓘𝓙𝓚𝓛𝓜𝓝𝓞𝓟𝓠𝓡𝓢𝓣𝓤𝓥𝓦𝓧𝓨𝓩",
    ),
    "tiny": _make_map(
        "ᵃᵇᶜᵈᵉᶠᵍʰⁱʲᵏˡᵐⁿᵒᵖqʳˢᵗᵘᵛʷˣʸᶻ",
        "ᵃᵇᶜᵈᵉᶠᵍʰⁱʲᵏˡᵐⁿᵒᵖqʳˢᵗᵘᵛʷˣʸᶻ",
        "⁰¹²³⁴⁵⁶⁷⁸⁹",
    ),
    "sans": _make_map(
        "𝖺𝖻𝖼𝖽𝖾𝖿𝗀𝗁𝗂𝗃𝗄𝗅𝗆𝗇𝗈𝗉𝗊𝗋𝗌𝗍𝗎𝗏𝗐𝗑𝗒𝗓",
        "𝖠𝖡𝖢𝖣𝖤𝖥𝖦𝖧𝖨𝖩𝖪𝖫𝖬𝖭𝖮𝖯𝖰𝖱𝖲𝖳𝖴𝖵𝖶𝖷𝖸𝖹",
        "𝟢𝟣𝟤𝟥𝟦𝟧𝟨𝟩𝟪𝟫",
    ),
    "sans_bold": _make_map(
        "𝗮𝗯𝗰𝗱𝗲𝗳𝗴𝗵𝗶𝗷𝗸𝗹𝗺𝗻𝗼𝗽𝗾𝗿𝘀𝘁𝘂𝘃𝘄𝘅𝘆𝘇",
        "𝗔𝗕𝗖𝗗𝗘𝗙𝗚𝗛𝗜𝗝𝗞𝗟𝗠𝗡𝗢𝗣𝗤𝗥𝗦𝗧𝗨𝗩𝗪𝗫𝗬𝗭",
        "𝟬𝟭𝟮𝟯𝟰𝟱𝟲𝟳𝟴𝟵",
    ),
    "sans_italic": _make_map(
        "𝘢𝘣𝘤𝘥𝘦𝘧𝘨𝘩𝘪𝘫𝘬𝘭𝘮𝘯𝘰𝘱𝘲𝘳𝘴𝘵𝘶𝘷𝘸𝘹𝘺𝘻",
        "𝘈𝘉𝘊𝘋𝘌𝘍𝘎𝘏𝘐𝘑𝘒𝘓𝘔𝘕𝘖𝘗𝘘𝘙𝘚𝘛𝘜𝘝𝘞𝘟𝘠𝘡",
    ),
    "sans_bold_italic": _make_map(
        "𝙖𝙗𝙘𝙙𝙚𝙛𝙜𝙝𝙞𝙟𝙠𝙡𝙢𝙣𝙤𝙥𝙦𝙧𝙨𝙩𝙪𝙫𝙬𝙭𝙮𝙯",
        "𝘼𝘽𝘾𝘿𝙀𝙁𝙂𝙃𝙄𝙅𝙆𝙇𝙈𝙉𝙊𝙋𝙌𝙍𝙎𝙏𝙐𝙑𝙒𝙓𝙔𝙕",
    ),
    "circles": _make_map(
        "ⓐⓑⓒⓓⓔⓕⓖⓗⓘⓙⓚⓛⓜⓝⓞⓟⓠⓡⓢⓣⓤⓥⓦⓧⓨⓩ",
        "ⒶⒷⒸⒹⒺⒻⒼⒽⒾⒿⓀⓁⓂⓃⓄⓅⓆⓇⓈⓉⓊⓋⓌⓍⓎⓏ",
        "⓪①②③④⑤⑥⑦⑧⑨",
    ),
    "dark_circles": _make_map(
        "🅐🅑🅒🅓🅔🅕🅖🅗🅘🅙🅚🅛🅜🅝🅞🅟🅠🅡🅢🅣🅤🅥🅦🅧🅨🅩",
        "🅐🅑🅒🅓🅔🅕🅖🅗🅘🅙🅚🅛🅜🅝🅞🅟🅠🅡🅢🅣🅤🅥🅦🅧🅨🅩",
    ),
    "gothic": _make_map(
        "𝔞𝔟𝔠𝔡𝔢𝔣𝔤𝔥𝔦𝔧𝔨𝔩𝔪𝔫𝔬𝔭𝔮𝔯𝔰𝔱𝔲𝔳𝔴𝔵𝔶𝔷",
        "𝔄𝔅ℭ𝔇𝔈𝔉𝔊ℌℑ𝔍𝔎𝔏𝔐𝔑𝔒𝔓𝔔ℜ𝔖𝔗𝔘𝔙𝔚𝔛𝔜ℨ",
    ),
    "bold_gothic": _make_map(
        "𝖆𝖇𝖈𝖉𝖊𝖋𝖌𝖍𝖎𝖏𝖐𝖑𝖒𝖓𝖔𝖕𝖖𝖗𝖘𝖙𝖚𝖛𝖜𝖝𝖞𝖟",
        "𝕬𝕭𝕮𝕯𝕰𝕱𝕲𝕳𝕴𝕵𝕶𝕷𝕸𝕹𝕺𝕻𝕼𝕽𝕾𝕿𝖀𝖁𝖂𝖃𝖄𝖅",
    ),
    "squares": _make_map(
        "🄰🄱🄲🄳🄴🄵🄶🄷🄸🄹🄺🄻🄼🄽🄾🄿🅀🅁🅂🅃🅄🅅🅆🅇🅈🅉",
        "🄰🄱🄲🄳🄴🄵🄶🄷🄸🄹🄺🄻🄼🄽🄾🄿🅀🅁🅂🅃🅄🅅🅆🅇🅈🅉",
    ),
    "dark_squares": _make_map(
        "🅰🅱🅲🅳🅴🅵🅶🅷🅸🅹🅺🅻🅼🅽🅾🅿🆀🆁🆂🆃🆄🆅🆆🆇🆈🆉",
        "🅰🅱🅲🅳🅴🅵🅶🅷🅸🅹🅺🅻🅼🅽🅾🅿🆀🆁🆂🆃🆄🆅🆆🆇🆈🆉",
    ),
    "comic": _make_map(
        "ᗩᗷᑕᗪEᖴGᕼIᒍKᒪᗰᑎOᑭᑫᖇՏTᑌᐯᗯ᙭Yᘔ",
        "ᗩᗷᑕᗪEᖴGᕼIᒍKᒪᗰᑎOᑭᑫᖇՏTᑌᐯᗯ᙭Yᘔ",
    ),
    "manga": _make_map(
        "卂乃匚刀モ下ム卄工丁长乚从几口尸㔿尺ち匕∪∨山メㄚ乙",
        "卂乃匚刀モ下ム卄工丁长乚从几口尸㔿尺ち匕∪∨山メㄚ乙",
    ),
    "upside_down": _make_map(
        "ɐqɔpǝɟƃɥᴉɾʞlɯuodbɹsʇnʌʍxʎz",
        "∀qƆpƎℲפHIſʞ˥WNOԀQᴚS┴∩ΛMX⅄Z",
    ),
}

_COMBINING_STYLES: dict[str, str] = {
    "clouds": "\u0361\u035c",
    "happy": "\u0306\u0308",
    "sad": "\u0311\u0308",
    "bubbles": "\u0366\u0325",
    "underline": "\u035f",
    "strike": "\u0336",
    "slash": "\u0338",
    "arrows": "\u034e",
    "stop": "\u20e0",
    "frozen": "\u0f19",
    "rays": "\u0489",
    "birds": "\u0488",
}

ALL_STYLE_KEYS = tuple(_STYLE_MAPS.keys()) + tuple(_COMBINING_STYLES.keys())


def apply_font(text: str, style: str) -> str:
    """Apply a named Unicode font style to plain text."""
    if style in _STYLE_MAPS:
        out = text.translate(_STYLE_MAPS[style])
        return out[::-1] if style == "upside_down" else out
    if style in _COMBINING_STYLES:
        return _combining(text, _COMBINING_STYLES[style])
    return text


_PAGE_1: list[list[tuple[str, str]]] = [
    [("𝚃𝚢𝚙𝚎𝚠𝚛𝚒𝚝𝚎𝚛", "typewriter"), ("𝕆𝕦𝕥𝕝𝕚𝕟𝕖", "outline"), ("𝐒𝐞𝐫𝐢𝐟", "serif")],
    [("𝑺𝒆𝒓𝒊𝒇", "bold_italic"), ("𝑆𝑒𝑟𝑖𝑓", "italic"), ("Sᴍᴀʟʟ Cᴀᴘꜱ", "small_caps")],
    [("𝓈𝒸𝓇𝒾𝓅𝓉", "script"), ("𝓼𝓬𝓻𝓲𝓹𝓽", "bold_script"), ("ᵗⁱⁿʸ", "tiny")],
    [("𝗦𝗮𝗻𝘀 𝗕𝗼𝗹𝗱", "sans_bold"), ("𝙎𝙖𝙣𝙨", "sans_bold_italic"), ("𝘚𝘢𝘯𝘴", "sans_italic")],
    [("𝖲𝖺𝗇𝗌", "sans"), ("Ⓒⓘⓡⓒⓛⓔⓢ", "circles"), ("🅒🅘🅡🅒🅛🅔🅢", "dark_circles")],
    [("𝔊𝔬𝔱𝔥𝔦𝔠", "gothic"), ("𝕲𝖔𝖙𝖍𝖎𝖈", "bold_gothic"), ("ᑕOᗰIᑕ", "comic")],
]

_PAGE_2: list[list[tuple[str, str]]] = [
    [("🅂🅀🅄🄰🅁🄴🅂", "squares"), ("🆂🆀🆄🅰🆁🅴🆂", "dark_squares"), ("爪卂几ム卂", "manga")],
    [("C͜͡l͜͡o͜͡u͜͡d͜͡s͜͡", "clouds"), ("H̆̈ă̈p̆̈p̆̈y̆̈", "happy"), ("S̑̈ȃ̈d̑̈", "sad")],
    [("B̥ͦu̥ͦb̥ͦb̥ͦl̥ͦe̥ͦs̥ͦ", "bubbles"), ("U͟n͟d͟e͟r͟", "underline"), ("S̶t̶r̶i̶k̶e̶", "strike")],
    [("S̸l̸a̸s̸h̸", "slash"), ("A͎r͎r͎o͎w͎s͎", "arrows"), ("s⃠t⃠o⃠p⃠", "stop")],
    [("F༙r༙o༙z༙e༙n༙", "frozen"), ("R҉a҉y҉s҉", "rays"), ("B҈i҈r҈d҈s҈", "birds")],
    [("uʍop", "upside_down"), ("✨ ʀᴇꜱᴇᴛ", "plain")],
]

_PAGE_2_KEYS = {key for row in _PAGE_2 for _, key in row}

# Bounded LRU cache: (chat_id, message_id) -> original plain text
_MAX_ORIG_TEXTS = 256
_orig_texts: OrderedDict[tuple[int, int], str] = OrderedDict()


def _store_orig_text(chat_id: int, message_id: int, text: str) -> None:
    key = (chat_id, message_id)
    _orig_texts[key] = text[:500]
    _orig_texts.move_to_end(key)
    while len(_orig_texts) > _MAX_ORIG_TEXTS:
        _orig_texts.popitem(last=False)


def _font_keyboard(page: int = 1) -> InlineKeyboardMarkup:
    layout = _PAGE_2 if page == 2 else _PAGE_1
    rows = [
        [
            InlineKeyboardButton(label, callback_data=f"font:style:{key}", style="primary")
            for label, key in row
        ]
        for row in layout
    ]
    nav = [InlineKeyboardButton("✖ ᴄʟᴏꜱᴇ", callback_data="font:close", style="danger")]
    if page == 1:
        nav.append(InlineKeyboardButton("ɴᴇxᴛ ➻", callback_data="font:page:2", style="success"))
    else:
        nav.insert(0, InlineKeyboardButton("⮜ ʙᴀᴄᴋ", callback_data="font:page:1", style="success"))
    rows.append(nav)
    return InlineKeyboardMarkup(rows)


def _render_card(styled_text: str, style_label: str) -> str:
    body = (
        f"<b>{bold_serif('Style')}:</b> <code>{html.escape(style_label)}</code>\n\n"
        f"<code>{html.escape(styled_text)}</code>"
    )
    return premium_card(
        "Font Studio",
        body,
        footer="Tap any style button below • Tap text to copy",
        icon="🎨",
    )


@safe_handler("Font converter")
async def font_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Convert supplied or replied text into stylish Unicode fonts (/font, /fonts)."""
    message = update.effective_message
    chat = update.effective_chat
    if not message or not chat:
        return

    raw_text = ""
    if context.args:
        raw_text = message.text.partition(" ")[2].strip() if message.text else " ".join(context.args).strip()
    elif message.reply_to_message:
        raw_text = (message.reply_to_message.text or message.reply_to_message.caption or "").strip()

    if not raw_text:
        await message.reply_text(
            premium_card(
                "Font Studio",
                "✨ <b>Send text or reply to a message to stylize it!</b>\n\n"
                "<b>Usage:</b>\n"
                "• <code>/font Hello Muichiro</code>\n"
                "• Reply to any message with <code>/fonts</code>",
                footer="30+ Unicode font styles • Tap-to-copy output",
                icon="🎨",
            ),
            parse_mode=ParseMode.HTML,
        )
        return

    await react_random(message, "font")
    sent = await send_animated_reply(
        message,
        [
            "🎨 <b>Opening Font Studio</b>.",
            "🎨 <b>Preparing 30+ styles</b>..",
        ],
        _render_card(raw_text, "Original"),
        delay=0.18,
        reply_markup=_font_keyboard(page=1),
    )
    if sent is not None:
        _store_orig_text(chat.id, sent.message_id, raw_text)


@safe_handler("Font studio")
async def font_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Handle Font Studio pagination, styling, and close buttons."""
    call = update.callback_query
    if not call or not call.message:
        return

    data = call.data or ""
    chat_id = call.message.chat.id
    msg_id = call.message.message_id

    if data == "font:close":
        await call.answer("Closed")
        try:
            await call.message.delete()
        except Exception:
            pass
        _orig_texts.pop((chat_id, msg_id), None)
        return

    if data.startswith("font:page:"):
        page = 2 if data.endswith(":2") else 1
        await call.answer(f"Page {page}")
        await call.edit_message_reply_markup(reply_markup=_font_keyboard(page=page))
        return

    if data.startswith("font:style:"):
        style_key = data.split(":", 2)[2]
        orig = _orig_texts.get((chat_id, msg_id))
        if orig is None:
            await call.answer(
                "This font panel expired. Run /font again!",
                show_alert=True,
            )
            return

        if style_key == "plain":
            styled = orig
            label = "Original"
        else:
            styled = apply_font(orig, style_key)
            label = style_key.replace("_", " ").title()

        page = 2 if style_key in _PAGE_2_KEYS else 1
        await call.answer(f"Applied: {label}")
        await call.edit_message_text(
            _render_card(styled, label),
            parse_mode=ParseMode.HTML,
            reply_markup=_font_keyboard(page=page),
        )
        return

    await call.answer()
