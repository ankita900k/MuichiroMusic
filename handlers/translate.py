"""Translation command (/tr) powered by Groq."""

import json
import re

from telegram import Update
from telegram.ext import ContextTypes

from core.clients import groq_translate_client


LANGUAGES = {
    "english": "English",
    "en": "English",

    "hindi": "Hindi",
    "hi": "Hindi",

    "italian": "Italian",
    "it": "Italian",

    "japanese": "Japanese",
    "ja": "Japanese",

    "korean": "Korean",
    "ko": "Korean",

    "chinese": "Chinese",
    "zh": "Chinese",

    "french": "French",
    "fr": "French",

    "german": "German",
    "de": "German",

    "spanish": "Spanish",
    "es": "Spanish",

    "russian": "Russian",
    "ru": "Russian",

    "arabic": "Arabic",
    "ar": "Arabic",

    "urdu": "Urdu",
    "ur": "Urdu",

    "bengali": "Bengali",
    "bn": "Bengali",

    "tamil": "Tamil",
    "ta": "Tamil",

    "telugu": "Telugu",
    "te": "Telugu",

    "marathi": "Marathi",
    "mr": "Marathi",

    "portuguese": "Portuguese",
    "pt": "Portuguese",

    "turkish": "Turkish",
    "tr": "Turkish",

    "punjabi": "Punjabi",
    "pa": "Punjabi",

    "malayalam": "Malayalam",
    "ml": "Malayalam",

    "gujarati": "Gujarati",
    "gu": "Gujarati"
}


async def translate(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE
):

    # ==========================================
    # BASIC CHECK
    # ==========================================

    if not update.message:
        return

    if not update.message.reply_to_message:

        await update.message.reply_text(
            "❌\n"
            "🥀 Uꜱᴀɢᴇ: /tr <Rᴇᴘʟʏ> <Lᴀɴɢᴜᴀɢᴇ Nᴀᴍᴇ>"
        )

        return

    # ==========================================
    # GET TEXT
    # ==========================================

    replied = update.message.reply_to_message

    text = replied.text or replied.caption

    if not text:

        await update.message.reply_text(
            "❌ No text found in that message."
        )

        return

    text = text.strip()

    if not text:
        return

    # ==========================================
    # TARGET LANGUAGE
    # ==========================================

    target_language = "English"

    if context.args:

        requested = context.args[0].strip().lower()

        # ------------------------------
        # VALID LANGUAGE?
        # ------------------------------

        if requested not in LANGUAGES:

            await update.message.reply_text(
                f"❌ <b>{requested}</b> is not a supported language.\n\n"
                "🌐 Available languages:\n"
                "English • Hindi • Japanese • Korean • Chinese\n"
                "French • German • Spanish • Russian • Arabic\n"
                "Urdu • Bengali • Tamil • Telugu • Marathi",
                parse_mode="HTML"
            )

            return

        target_language = LANGUAGES[requested]

    # ==========================================
    # TERMINAL
    # ==========================================

    print(
        f"🌐 Translation request | "
        f"target={target_language} | "
        f"text={text[:80]}"
    )

    # ==========================================
    # GROQ TRANSLATION PROMPT
    # ==========================================

    system_prompt = """
You are a professional language detection and translation engine.

Your job:

1. Detect the ORIGINAL language of the provided text.
2. Translate the text into the requested target language.
3. Preserve the original meaning, tone, emojis, usernames,
   mentions, punctuation and line breaks.
4. Do NOT translate usernames or Telegram mentions such as @all.
5. Do NOT add explanations.
6. Do NOT add quotation marks around the translation.
7. Do NOT change names.
8. If the text is already in the target language,
   return it naturally without unnecessary changes.
9. Correctly recognize languages written using Latin/Roman
   characters.

IMPORTANT:

Roman/Latin writing does NOT automatically mean English.

Examples:

"Ciao, come stai?"
=> Italian

"Come stai bro?"
=> Italian

"Kaise ho?"
=> Hindi

"Main theek hoon"
=> Hindi

"Comment ça va?"
=> French

"¿Cómo estás?"
=> Spanish

Return ONLY valid JSON in this exact structure:

{
  "source_language": "Italian",
  "translation": "Translated text here"
}

Do not return markdown.
Do not return anything outside the JSON.
"""

    user_prompt = f"""
TARGET LANGUAGE:
{target_language}

TEXT TO TRANSLATE:
{text}
"""

    # ==========================================
    # GROQ REQUEST
    # ==========================================

    try:

        response = await groq_translate_client.chat.completions.create(

            model="openai/gpt-oss-120b",

            messages=[
                {
                    "role": "system",
                    "content": system_prompt
                },
                {
                    "role": "user",
                    "content": user_prompt
                }
            ],

            temperature=0.1,

            max_completion_tokens=1000
        )

        # ======================================
        # GET RESPONSE
        # ======================================

        raw = response.choices[0].message.content

        if not raw:
            raise ValueError("Empty Groq response")

        raw = raw.strip()

        # --------------------------------------
        # REMOVE POSSIBLE CODE BLOCK
        # --------------------------------------

        raw = re.sub(
            r"^```(?:json)?\s*",
            "",
            raw,
            flags=re.IGNORECASE
        )

        raw = re.sub(
            r"\s*```$",
            "",
            raw
        )

        raw = raw.strip()

        # ======================================
        # PARSE JSON
        # ======================================

        data = json.loads(raw)

        source_language = str(
            data.get("source_language", "Unknown")
        ).strip()

        translated_text = str(
            data.get("translation", "")
        ).strip()

        if not translated_text:

            raise ValueError(
                "Groq returned empty translation"
            )

    except Exception as e:

        print(
            f"❌ Groq Translation Error: {e}"
        )

        await update.message.reply_text(
            "❌ Translation failed.\n"
            "Please try again."
        )

        return

    # ==========================================
    # NORMALIZE LANGUAGE NAMES
    # ==========================================

    language_aliases = {
        "en": "English",
        "english": "English",

        "hi": "Hindi",
        "hindi": "Hindi",

        "ja": "Japanese",
        "japanese": "Japanese",

        "ko": "Korean",
        "korean": "Korean",

        "zh": "Chinese",
        "chinese": "Chinese",

        "fr": "French",
        "french": "French",

        "de": "German",
        "german": "German",

        "es": "Spanish",
        "spanish": "Spanish",

        "ru": "Russian",
        "russian": "Russian",

        "ar": "Arabic",
        "arabic": "Arabic",

        "ur": "Urdu",
        "urdu": "Urdu",

        "bn": "Bengali",
        "bengali": "Bengali",

        "ta": "Tamil",
        "tamil": "Tamil",

        "te": "Telugu",
        "telugu": "Telugu",

        "mr": "Marathi",
        "marathi": "Marathi"
    }

    source_key = source_language.lower()

    source_language = language_aliases.get(
        source_key,
        source_language
    )

    # ==========================================
    # SAME LANGUAGE
    # ==========================================

    if source_language.lower() == target_language.lower():

        await update.message.reply_text(
            f"🌐 <b>Text is already in {target_language}.</b>\n\n"
            f"{translated_text}",
            parse_mode="HTML"
        )

        return

    # ==========================================
    # FINAL MESSAGE
    # ==========================================

    await update.message.reply_text(
        f"🌐 <b>Translated from "
        f"{source_language} to {target_language}.</b>\n\n"
        f"{translated_text}",
        parse_mode="HTML"
    )

    # ==========================================
    # TERMINAL
    # ==========================================

    print(
        f"✅ Translation complete | "
        f"{source_language} → {target_language}"
    )
