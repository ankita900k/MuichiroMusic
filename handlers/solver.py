"""Math/question solver command (/solve) and math-text sanitizer."""

import base64
import re

from telegram import Update
from telegram.ext import ContextTypes

from core.clients import groq_client


def clean_math_text(text):

    if not text:
        return ""

    # ==========================================
    # REMOVE CODE BLOCKS
    # ==========================================

    text = text.replace("```text", "")
    text = text.replace("```", "")

    # ==========================================
    # REMOVE LATEX DELIMITERS
    # ==========================================

    replacements = {
        "$$": "",
        "$": "",
        "\\(": "",
        "\\)": "",
        "\\[": "",
        "\\]": "",

        "\\cdot": "×",
        "\\times": "×",
        "\\div": "÷",

        "\\rightarrow": "→",
        "\\to": "→",

        "\\leq": "≤",
        "\\geq": "≥",
        "\\neq": "≠",

        "\\pm": "±",
        "\\infty": "∞",

        "\\alpha": "α",
        "\\beta": "β",
        "\\gamma": "γ",
        "\\theta": "θ",
        "\\omega": "ω",
        "\\mu": "μ",
        "\\rho": "ρ",
        "\\lambda": "λ",
        "\\pi": "π",
        "\\Delta": "Δ",
    }

    for old, new in replacements.items():
        text = text.replace(old, new)

    # ==========================================
    # FRACTIONS
    # ==========================================

    text = re.sub(
        r"\\frac\{([^{}]+)\}\{([^{}]+)\}",
        r"\1 ÷ \2",
        text
    )

    # ==========================================
    # SQUARE ROOT
    # ==========================================

    text = re.sub(
        r"\\sqrt\{([^{}]+)\}",
        r"√(\1)",
        text
    )

    # ==========================================
    # COMMON SUBSCRIPT CONVERSIONS
    # ==========================================

    subscript_map = str.maketrans({
        "0": "₀",
        "1": "₁",
        "2": "₂",
        "3": "₃",
        "4": "₄",
        "5": "₅",
        "6": "₆",
        "7": "₇",
        "8": "₈",
        "9": "₉",

        "+": "₊",
        "-": "₋",

        "a": "ₐ",
        "e": "ₑ",
        "h": "ₕ",
        "i": "ᵢ",
        "j": "ⱼ",
        "k": "ₖ",
        "l": "ₗ",
        "m": "ₘ",
        "n": "ₙ",
        "o": "ₒ",
        "p": "ₚ",
        "r": "ᵣ",
        "s": "ₛ",
        "t": "ₜ",
        "u": "ᵤ",
        "v": "ᵥ",
        "x": "ₓ",
    })

    # ==========================================
    # CONVERT UNDERSCORES TO SUBSCRIPTS
    # ==========================================

    def convert_subscript(match):

        content = match.group(1)

        # Remove braces if model generated them
        content = content.replace("{", "")
        content = content.replace("}", "")

        return content.translate(subscript_map)

    # Handles:
    # ω_max
    # f_s
    # F_net
    # a_r
    # ω_min

    text = re.sub(
        r"_([A-Za-z0-9+\-]+)",
        convert_subscript,
        text
    )

    # Handles:
    # x_{max}
    # F_{net}
    # a_{radial}

    text = re.sub(
        r"_\{([^{}]+)\}",
        convert_subscript,
        text
    )

    # ==========================================
    # SUPERSCRIPTS
    # ==========================================

    superscript_map = str.maketrans({
        "0": "⁰",
        "1": "¹",
        "2": "²",
        "3": "³",
        "4": "⁴",
        "5": "⁵",
        "6": "⁶",
        "7": "⁷",
        "8": "⁸",
        "9": "⁹",

        "+": "⁺",
        "-": "⁻",

        "n": "ⁿ",
        "i": "ⁱ",
    })

    def convert_power(match):

        base = match.group(1)
        power = match.group(2)

        return base + power.translate(superscript_map)

    text = re.sub(
        r"([A-Za-z0-9\)])\^([0-9+\-ni]+)",
        convert_power,
        text
    )

    # ==========================================
    # REMOVE REMAINING LATEX COMMANDS
    # ==========================================

    text = re.sub(
        r"\\([a-zA-Z]+)",
        r"\1",
        text
    )

    # ==========================================
    # REMOVE LEFTOVER BRACES
    # ==========================================

    text = text.replace("{", "")
    text = text.replace("}", "")

    # ==========================================
    # CLEAN SPACES
    # ==========================================

    text = re.sub(
        r"[ \t]+",
        " ",
        text
    )

    text = re.sub(
        r"\n{3,}",
        "\n\n",
        text
    )

    return text.strip()


async def solve(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE
):

    # ==========================================
    # CHECK MESSAGE
    # ==========================================

    if not update.message:
        return

    # ==========================================
    # CHECK REPLY
    # ==========================================

    if not update.message.reply_to_message:

        await update.message.reply_text(
            "📸 Reply to a question picture with /solve."
        )

        return

    replied = update.message.reply_to_message

    # ==========================================
    # CHECK PHOTO
    # ==========================================

    if not replied.photo:

        await update.message.reply_text(
            "❌ Please reply to a picture containing a question."
        )

        return

    # ==========================================
    # TYPING
    # ==========================================

    try:

        await context.bot.send_chat_action(
            chat_id=update.effective_chat.id,
            action="typing"
        )

    except Exception:
        pass

    # ==========================================
    # DOWNLOAD IMAGE
    # ==========================================

    try:

        photo = replied.photo[-1]

        telegram_file = await context.bot.get_file(
            photo.file_id
        )

        image_bytes = await telegram_file.download_as_bytearray()

    except Exception as e:

        print("❌ Image download error:", e)

        await update.message.reply_text(
            "❌ I couldn't read that picture. Try again."
        )

        return

    # ==========================================
    # BASE64
    # ==========================================

    try:

        base64_image = base64.b64encode(
            bytes(image_bytes)
        ).decode("utf-8")

    except Exception as e:

        print("❌ Base64 conversion error:", e)

        await update.message.reply_text(
            "❌ I couldn't process that picture."
        )

        return

    # ==========================================
    # SOLVER PROMPT
    # ==========================================

    prompt = """
You are Muichiro's question solver.

Look at the image carefully and solve the question correctly.

Your answer must be CLEAN, SHORT and EASY TO READ on Telegram.

==================================================
⭐ MOST IMPORTANT: MATHEMATICAL STYLE
==================================================

NEVER use LaTeX.

NEVER use:

$
$$
\\frac
\\sqrt{}
_{ }
^{ }

Do NOT write Greek letters as words when a proper symbol exists.

Use actual Unicode mathematical symbols:

√
×
÷
±
≤
≥
≠
≈
∞
→
⇒
π
ω
μ
θ
α
β
Δ
λ
ρ
σ

For powers use Unicode superscripts:

x²
x³
v²
m²
10⁻³

For subscripts use Unicode subscripts when possible:

Fₙ
x₁
x₂
aᵣ
ωₘₐₓ
μₛ
μₖ

For fractions use simple notation:

1/2
3/4
(a+b)/(c+d)

For square roots:

√x
√(a+b)
√(μₛg/r)

GOOD:

ωₘₐₓ = √(μₛg/r)

BAD:

omega_max = sqrt(mu_s*g/r)

BAD:

ω_max = \\sqrt{\\frac{μ_s g}{r}}

==================================================
⭐ CLEAN SOLUTION FORMAT
==================================================

Use this structure:

📝 Question:
[Very short version of the question]

📌 Given:
• [important values]
• [important values]

💡 Solution:

1️⃣ [First part]

Formula:
[formula]

[Short calculation]

2️⃣ [Second part]

Formula:
[formula]

[Short calculation]

3️⃣ [Third part]

[Short calculation]

4️⃣ [Short explanation if needed]

✅ Final Answer:
1. [answer]
2. [answer]
3. [answer]

If the question has only one part, don't create unnecessary numbered sections.

==================================================
⭐ PHYSICS
==================================================

• Identify the relevant force/law/formula.
• Substitute values clearly.
• Keep calculations short.
• Always use correct symbols.
• Distinguish between force required and force actually available.
• Be careful with direction/signs.
• Do not invent assumptions.

Example:

Formula:
F = mv²/r

For circular motion:

v = ωr

Therefore:

F = mω²r

==================================================
⭐ MATHEMATICS
==================================================

Show:

Formula
↓
Substitution
↓
Calculation
↓
Answer

Example:

2x + 5 = 17

2x = 17 − 5

2x = 12

x = 6

✅ Answer:
x = 6

==================================================
⭐ DIMENSIONAL ANALYSIS
==================================================

Keep it short.

Example:

Required dimension:
L

Option A:
L⁻¹ ❌

Option B:
L ✅

Therefore:

✅ Answer: Option B

==================================================
⭐ MULTIPLE CHOICE
==================================================

Check the options.

Give only the necessary reasoning.

Finish with:

✅ Answer: (option)

==================================================
⭐ DIAGRAMS
==================================================

Use a small diagram only when genuinely useful.

Do not create huge ASCII diagrams.

==================================================
⭐ LENGTH
==================================================

Be concise.

Maximum around 20-30 lines for a normal problem.

Use short sentences.

Do not repeat the question unnecessarily.

Do not repeat calculations.

Do not provide unnecessary theory.

Do not reveal internal reasoning.

Do not write <think>.

==================================================
NO QUESTION
==================================================

If the image does not contain a clear question, return exactly:

NO_QUESTION

==================================================
FINAL RULE
==================================================

The answer must look like a clean human-written school solution.

Use Unicode mathematics.

NO LATEX.

NO dollar signs.

NO backslash mathematical commands.

NO "omega", "mu", "theta", etc. when a proper symbol exists.
"""

    # ==========================================
    # GROQ VISION
    # ==========================================

    try:

        completion = await groq_client.chat.completions.create(

            model="qwen/qwen3.8-27b",

            messages=[
                {
                    "role": "user",

                    "content": [

                        {
                            "type": "text",
                            "text": prompt
                        },

                        {
                            "type": "image_url",
                            "image_url": {
                                "url":
                                    "data:image/jpeg;base64,"
                                    + base64_image
                            }
                        }

                    ]
                }
            ],

            reasoning_effort="low",

            temperature=0.3,

            max_completion_tokens=2500,

            stream=False
        )

        message = completion.choices[0].message

        answer = message.content

        print("🔎 Groq vision response received.")

        # ======================================
        # EMPTY RESPONSE
        # ======================================

        if not answer or not answer.strip():

            print("❌ Groq returned empty content.")

            await update.message.reply_text(
                "⚠️ I couldn't generate the solution.\n"
                "Please try the picture again."
            )

            return

        answer = answer.strip()

    except Exception as e:

        print("❌ Groq Solve Error:", e)

        await update.message.reply_text(
            "❌ Something went wrong while solving.\n"
            "Please try again."
        )

        return

    # ==========================================
    # NO QUESTION
    # ==========================================

    if answer.strip().upper() == "NO_QUESTION":

        await update.message.reply_text(
            "❌ This picture doesn't contain a clear question."
        )

        return

    # ==========================================
    # CLEAN MATH
    # ==========================================

    answer = clean_math_text(answer)

    # ==========================================
    # EXTRA CLEANUP
    # ==========================================

    answer = answer.replace("```", "")

    answer = answer.replace(" x ", " × ")

    answer = answer.replace("->", "→")
    answer = answer.replace("=>", "⇒")

    answer = re.sub(
        r"\n{3,}",
        "\n\n",
        answer
    )

    answer = answer.strip()

    # ==========================================
    # FINAL EMPTY CHECK
    # ==========================================

    if not answer:

        await update.message.reply_text(
            "⚠️ I couldn't generate a readable solution."
        )

        return

    # ==========================================
    # SEND ANSWER
    # ==========================================

    max_length = 4000

    try:

        if len(answer) <= max_length:

            await update.message.reply_text(
                answer
            )

        else:

            for i in range(
                0,
                len(answer),
                max_length
            ):

                await update.message.reply_text(
                    answer[i:i + max_length]
                )

        print("✅ Solve answer sent.")

    except Exception as e:

        print("❌ Telegram answer error:", e)
