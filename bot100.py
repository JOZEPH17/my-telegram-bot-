#!/usr/bin/env python3
# -*- coding: utf-8 -*-

import sqlite3
import logging
from datetime import datetime
import pytz
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.date import DateTrigger
from apscheduler.jobstores.sqlalchemy import SQLAlchemyJobStore
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import (
    Application, CommandHandler, CallbackQueryHandler,
    MessageHandler, filters, ConversationHandler, ContextTypes
)

# ==================== TOKEN ====================
# သင်၏ Token အဟောင်းကို @BotFather တွင် revoke ပြီး အသစ်ထုတ်၍ ထည့်ပါ
BOT_TOKEN = "8302310664:AAF0BN-huK2CpQVxB_RH_--tn7PMUWC4mpI"
# ================================================

logging.basicConfig(format="%(asctime)s - %(name)s - %(levelname)s - %(message)s", level=logging.INFO)
logger = logging.getLogger(__name__)

MMT_TZ = pytz.timezone("Asia/Yangon")
DB_FILE = "data.db"

# Persistent job store
jobstores = {'default': SQLAlchemyJobStore(url=f'sqlite:///{DB_FILE}')}
scheduler = AsyncIOScheduler(timezone=MMT_TZ, jobstores=jobstores)

# ------------------ Database ------------------
def init_db():
    conn = sqlite3.connect(DB_FILE)
    c = conn.cursor()
    c.execute('''CREATE TABLE IF NOT EXISTS scheduled_posts (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id INTEGER,
                    channel_id TEXT,
                    media_type TEXT,
                    file_id TEXT,
                    caption TEXT,
                    schedule_time TEXT,
                    status TEXT,
                    job_id TEXT
                )''')
    c.execute('''CREATE TABLE IF NOT EXISTS user_lang (
                    user_id INTEGER PRIMARY KEY,
                    lang TEXT DEFAULT 'my'
                )''')
    conn.commit()
    conn.close()

# ------------------ ဘာသာပြန် ------------------
LANGUAGES = {
    'en': {
        'start': "🇬🇧 *Welcome!*\n/schedule - New post\n/myposts - My posts\n/lang - Language",
        'lang_changed': "✅ English",
        'not_admin': "❌ You are not an admin of this channel (or Bot lacks 'Get members' permission).",
        'ask_media': "📎 Send photo or video.",
        'ask_time': "⏰ Time MMT (YYYY-MM-DD HH:MM:SS) e.g., 2025-05-30 18:30:00",
        'invalid_time': "❌ Invalid or past time.",
        'ask_channel': "📢 Send channel ID (must start with -100) or @username",
        'ask_caption': "✏️ Caption (or /skip)",
        'scheduled': "✅ Scheduled at {time} MMT.",
        'no_posts': "📭 No pending posts.",
        'post_list': "📋 *Your pending posts:*\n",
        'canceled': "❌ Canceled.",
    },
    'my': {
        'start': "🇲🇲 *မင်္ဂလာပါ*\n/schedule - အသစ်\n/myposts - ကျွန်ုပ်ပို့စ်များ\n/lang - ဘာသာစကား",
        'lang_changed': "✅ မြန်မာ",
        'not_admin': "❌ သင်သည် Channel ၏ Admin မဟုတ်ပါ (သို့) Bot တွင် 'အဖွဲ့ဝင်များကြည့်ရန်' ခွင့်မရှိပါ။",
        'ask_media': "📎 ဓာတ်ပုံ/ဗီဒီယို ပို့ပါ။",
        'ask_time': "⏰ MMT အချိန် (YYYY-MM-DD HH:MM:SS) ဥပမာ 2025-05-30 18:30:00",
        'invalid_time': "❌ ပုံစံမှား (သို့) အတိတ်အချိန်။",
        'ask_channel': "📢 Channel ID (`-100...`) သို့ @username ထည့်ပါ။",
        'ask_caption': "✏️ စာတန်းထိုး (မထည့်လျှင် /skip)",
        'scheduled': "✅ {time} MMT တွင် တင်မည်။",
        'no_posts': "📭 ပို့စ်မရှိပါ။",
        'post_list': "📋 *သင့်ပို့စ်များ:*\n",
        'canceled': "❌ ဖျက်သိမ်းပြီ။",
    }
}

def get_user_lang(user_id):
    conn = sqlite3.connect(DB_FILE)
    c = conn.cursor()
    c.execute("SELECT lang FROM user_lang WHERE user_id=?", (user_id,))
    row = c.fetchone()
    conn.close()
    return row[0] if row else 'my'

def set_user_lang(user_id, lang):
    conn = sqlite3.connect(DB_FILE)
    c = conn.cursor()
    c.execute("REPLACE INTO user_lang (user_id, lang) VALUES (?,?)", (user_id, lang))
    conn.commit()
    conn.close()

# ---------- Admin Check (Improved) ----------
async def is_channel_admin(user_id, channel_id_str):
    try:
        # channel_id_str သည် "-100..." သို့မဟုတ် "@username"
        chat = await bot_app.bot.get_chat(channel_id_str)
        member = await bot_app.bot.get_chat_member(chat.id, user_id)
        # print(f"Member status: {member.status}")  # debugging
        return member.status in ['administrator', 'creator']
    except Exception as e:
        logger.error(f"Admin check error: {e}")
        # အမှားဖြစ်ပါက လုံခြုံရေးအတွက် False ပြန်ပါ
        return False

# ---------- DB helpers ----------
def save_schedule_to_db(user_id, channel_id, media_type, file_id, caption, schedule_time_iso, job_id):
    conn = sqlite3.connect(DB_FILE)
    c = conn.cursor()
    c.execute('''INSERT INTO scheduled_posts 
                 (user_id, channel_id, media_type, file_id, caption, schedule_time, status, job_id)
                 VALUES (?,?,?,?,?,?,?,?)''',
              (user_id, channel_id, media_type, file_id, caption, schedule_time_iso, 'pending', job_id))
    conn.commit()
    last_id = c.lastrowid
    conn.close()
    return last_id

def get_user_pending_posts(user_id):
    conn = sqlite3.connect(DB_FILE)
    c = conn.cursor()
    c.execute("SELECT id, channel_id, media_type, schedule_time FROM scheduled_posts WHERE user_id=? AND status='pending'", (user_id,))
    rows = c.fetchall()
    conn.close()
    return rows

def delete_post_by_id(post_id, user_id):
    conn = sqlite3.connect(DB_FILE)
    c = conn.cursor()
    c.execute("DELETE FROM scheduled_posts WHERE id=? AND user_id=?", (post_id, user_id))
    conn.commit()
    conn.close()

def restore_jobs_from_db():
    conn = sqlite3.connect(DB_FILE)
    c = conn.cursor()
    c.execute("SELECT id, channel_id, media_type, file_id, caption, schedule_time, job_id FROM scheduled_posts WHERE status='pending'")
    for row in c.fetchall():
        post_id, channel_id, media_type, file_id, caption, schedule_time_iso, old_job_id = row
        try:
            schedule_time = datetime.fromisoformat(schedule_time_iso)
            if schedule_time.tzinfo is None:
                schedule_time = MMT_TZ.localize(schedule_time)
            job = scheduler.add_job(
                send_scheduled_post,
                trigger=DateTrigger(run_date=schedule_time),
                args=[post_id, channel_id, media_type, file_id, caption],
                id=str(post_id),
                replace_existing=True
            )
            conn2 = sqlite3.connect(DB_FILE)
            c2 = conn2.cursor()
            c2.execute("UPDATE scheduled_posts SET job_id=? WHERE id=?", (job.id, post_id))
            conn2.commit()
            conn2.close()
        except Exception as e:
            logger.error(f"Restore job {post_id} failed: {e}")
    conn.close()

async def send_scheduled_post(post_id, channel_id, media_type, file_id, caption):
    try:
        if media_type == 'photo':
            await bot_app.bot.send_photo(chat_id=channel_id, photo=file_id, caption=caption or "")
        else:
            await bot_app.bot.send_video(chat_id=channel_id, video=file_id, caption=caption or "")
        conn = sqlite3.connect(DB_FILE)
        c = conn.cursor()
        c.execute("UPDATE scheduled_posts SET status='done' WHERE id=?", (post_id,))
        conn.commit()
        conn.close()
        logger.info(f"Post {post_id} sent to {channel_id}")
    except Exception as e:
        logger.error(f"Failed to send {post_id}: {e}")

# ---------- Conversation ----------
MEDIA, TIME, CHANNEL, CAPTION = range(4)

async def schedule_start(update: Update, context):
    lang = get_user_lang(update.effective_user.id)
    await update.message.reply_text(LANGUAGES[lang]['ask_media'])
    return MEDIA

async def receive_media(update: Update, context):
    user_id = update.effective_user.id
    lang = get_user_lang(user_id)
    if update.message.photo:
        context.user_data['media_type'] = 'photo'
        context.user_data['file_id'] = update.message.photo[-1].file_id
    elif update.message.video:
        context.user_data['media_type'] = 'video'
        context.user_data['file_id'] = update.message.video.file_id
    else:
        await update.message.reply_text("Please send photo or video.")
        return MEDIA
    await update.message.reply_text(LANGUAGES[lang]['ask_time'])
    return TIME

async def receive_time(update: Update, context):
    user_id = update.effective_user.id
    lang = get_user_lang(user_id)
    time_str = update.message.text.strip()
    try:
        naive = datetime.strptime(time_str, "%Y-%m-%d %H:%M:%S")
        dt = MMT_TZ.localize(naive)
        if dt < datetime.now(MMT_TZ):
            await update.message.reply_text(LANGUAGES[lang]['invalid_time'])
            return TIME
        context.user_data['schedule_time'] = dt
    except:
        await update.message.reply_text(LANGUAGES[lang]['invalid_time'])
        return TIME
    await update.message.reply_text(LANGUAGES[lang]['ask_channel'])
    return CHANNEL

async def receive_channel(update: Update, context):
    user_id = update.effective_user.id
    lang = get_user_lang(user_id)
    channel_input = update.message.text.strip()
    
    # Channel ID စစ်ဆေးချက် - -100 ဖြင့်စခြင်း သို့ @ ပါဝင်ခြင်း
    if not (channel_input.startswith('-100') or channel_input.startswith('@')):
        await update.message.reply_text("❌ Channel ID must start with -100 or @\nPlease send a correct channel ID.")
        return CHANNEL
    
    # Admin ဟုတ်/မဟုတ် စစ်ဆေးပါ
    if not await is_channel_admin(user_id, channel_input):
        await update.message.reply_text(LANGUAGES[lang]['not_admin'])
        return CHANNEL
    
    context.user_data['channel_id'] = channel_input
    await update.message.reply_text(LANGUAGES[lang]['ask_caption'])
    return CAPTION

async def receive_caption(update: Update, context):
    context.user_data['caption'] = update.message.text
    return await finalize_schedule(update, context)

async def skip_caption(update: Update, context):
    context.user_data['caption'] = ""
    return await finalize_schedule(update, context)

async def finalize_schedule(update: Update, context):
    user_id = update.effective_user.id
    lang = get_user_lang(user_id)
    data = context.user_data
    job = scheduler.add_job(
        send_scheduled_post,
        trigger=DateTrigger(run_date=data['schedule_time']),
        args=[None, data['channel_id'], data['media_type'], data['file_id'], data['caption']],
        id=None
    )
    post_id = save_schedule_to_db(
        user_id, data['channel_id'], data['media_type'],
        data['file_id'], data['caption'],
        data['schedule_time'].isoformat(), job.id
    )
    job.modify(args=[post_id, data['channel_id'], data['media_type'], data['file_id'], data['caption']])
    await update.message.reply_text(LANGUAGES[lang]['scheduled'].format(time=data['schedule_time'].strftime("%Y-%m-%d %H:%M:%S")))
    return ConversationHandler.END

async def cancel_schedule(update: Update, context):
    lang = get_user_lang(update.effective_user.id)
    await update.message.reply_text(LANGUAGES[lang]['canceled'])
    return ConversationHandler.END

# ---------- Other Commands ----------
async def start(update: Update, context):
    lang = get_user_lang(update.effective_user.id)
    await update.message.reply_text(LANGUAGES[lang]['start'], parse_mode="Markdown")

async def my_posts(update: Update, context):
    user_id = update.effective_user.id
    lang = get_user_lang(user_id)
    rows = get_user_pending_posts(user_id)
    if not rows:
        await update.message.reply_text(LANGUAGES[lang]['no_posts'])
        return
    msg = LANGUAGES[lang]['post_list']
    for row in rows:
        msg += f"\n🔹 ID `{row[0]}` | {row[2]} | {row[3]} | {row[1]}"
    msg += "\n\n/del <id> to delete"
    await update.message.reply_text(msg, parse_mode="Markdown")

async def delete_post(update: Update, context):
    user_id = update.effective_user.id
    if not context.args:
        await update.message.reply_text("Usage: /del <post_id>")
        return
    try:
        post_id = int(context.args[0])
    except:
        await update.message.reply_text("Invalid ID")
        return
    conn = sqlite3.connect(DB_FILE)
    c = conn.cursor()
    c.execute("SELECT job_id FROM scheduled_posts WHERE id=? AND user_id=?", (post_id, user_id))
    row = c.fetchone()
    if not row:
        await update.message.reply_text("Not found or not yours.")
        conn.close()
        return
    job_id = row[0]
    try:
        scheduler.remove_job(job_id)
    except:
        pass
    c.execute("DELETE FROM scheduled_posts WHERE id=?", (post_id,))
    conn.commit()
    conn.close()
    await update.message.reply_text(f"Post {post_id} deleted.")

async def change_lang(update: Update, context):
    keyboard = [[
        InlineKeyboardButton("🇲🇲 မြန်မာ", callback_data="lang_my"),
        InlineKeyboardButton("🇬🇧 English", callback_data="lang_en")
    ]]
    await update.message.reply_text("Choose language / ဘာသာစကားရွေးပါ", reply_markup=InlineKeyboardMarkup(keyboard))

async def lang_callback(update: Update, context):
    query = update.callback_query
    await query.answer()
    user_id = query.from_user.id
    new_lang = query.data.split('_')[1]
    set_user_lang(user_id, new_lang)
    await query.edit_message_text(LANGUAGES[new_lang]['lang_changed'])

# ---------- Main ----------
def main():
    global bot_app
    init_db()
    app = Application.builder().token(BOT_TOKEN).build()
    bot_app = app

    conv = ConversationHandler(
        entry_points=[CommandHandler('schedule', schedule_start)],
        states={
            MEDIA: [MessageHandler(filters.PHOTO | filters.VIDEO, receive_media)],
            TIME: [MessageHandler(filters.TEXT & ~filters.COMMAND, receive_time)],
            CHANNEL: [MessageHandler(filters.TEXT & ~filters.COMMAND, receive_channel)],
            CAPTION: [MessageHandler(filters.TEXT & ~filters.COMMAND, receive_caption), CommandHandler('skip', skip_caption)],
        },
        fallbacks=[CommandHandler('cancel', cancel_schedule)],
    )
    app.add_handler(conv)
    app.add_handler(CommandHandler('start', start))
    app.add_handler(CommandHandler('lang', change_lang))
    app.add_handler(CommandHandler('myposts', my_posts))
    app.add_handler(CommandHandler('del', delete_post))
    app.add_handler(CallbackQueryHandler(lang_callback, pattern='^lang_'))

    scheduler.start()
    restore_jobs_from_db()
    print("Bot is running...")
    app.run_polling()

if __name__ == '__main__':
    main()