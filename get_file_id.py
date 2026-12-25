<<<<<<< HEAD
from telegram import Update
from telegram.ext import (
    Application,
    MessageHandler,
    ContextTypes,
    filters,
)

BOT_TOKEN = "8145399753:AAGNzoDGgRufcw7eIJXvrfquFXQeMFKaeWg"


async def get_photo_file_id(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE
):
    if not update.message or not update.message.photo:
        return

    photo = update.message.photo[-1]

    print("\n" + "=" * 60)
    print("PHOTO FILE ID:")
    print(photo.file_id)
    print("=" * 60 + "\n")

    await update.message.reply_text(
        f"📸 Photo received!\n\n"
        f"<code>{photo.file_id}</code>",
        parse_mode="HTML"
    )


def main():

    app = Application.builder().token(BOT_TOKEN).build()

    app.add_handler(
        MessageHandler(
            filters.PHOTO,
            get_photo_file_id
        )
    )

    print("🤖 File ID Bot is running...")
    print("Send a photo to your bot!")

    app.run_polling()


if __name__ == "__main__":
=======
from telegram import Update
from telegram.ext import (
    Application,
    MessageHandler,
    ContextTypes,
    filters,
)

BOT_TOKEN = "8145399753:AAGNzoDGgRufcw7eIJXvrfquFXQeMFKaeWg"


async def get_photo_file_id(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE
):
    if not update.message or not update.message.photo:
        return

    photo = update.message.photo[-1]

    print("\n" + "=" * 60)
    print("PHOTO FILE ID:")
    print(photo.file_id)
    print("=" * 60 + "\n")

    await update.message.reply_text(
        f"📸 Photo received!\n\n"
        f"<code>{photo.file_id}</code>",
        parse_mode="HTML"
    )


def main():

    app = Application.builder().token(BOT_TOKEN).build()

    app.add_handler(
        MessageHandler(
            filters.PHOTO,
            get_photo_file_id
        )
    )

    print("🤖 File ID Bot is running...")
    print("Send a photo to your bot!")

    app.run_polling()


if __name__ == "__main__":
>>>>>>> c111f11 (initial commit)
    main()