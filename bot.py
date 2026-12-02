import os
import re
import json
import random
import asyncio
import sqlite3
import logging
from contextlib import closing
from urllib.parse import quote

import aiohttp
from dotenv import load_dotenv
from telegram import (
    Update, InlineKeyboardButton, InlineKeyboardMarkup, ChatPermissions
)
from telegram.constants import ParseMode, ChatType
from telegram.ext import (
    Application, CommandHandler, CallbackQueryHandler,
    MessageHandler, ChatMemberHandler, ContextTypes, filters
)
from telegram.error import TelegramError

load_dotenv()

BOT_TOKEN = os.getenv("BOT_TOKEN")
BOT_USERNAME = os.getenv("BOT_USERNAME", "HYDROKA_AGENT")
API_BASE = os.getenv("API_BASE", "http://hydpox.co.network/api/v1").rstrip("/")
API_KEY = os.getenv("API_KEY", "P0K4")
DB_PATH = os.getenv("DB_PATH", "bot_data.sqlite")
API_TIMEOUT = 20
DELETE_MIN = 50
DELETE_MAX = 60

CHANNELS = [
    {"id": -1003376910382, "url": "https://t.me/+8Q0i3Tme59Q2MjU9", "title": "𝐂𝐢𝐩𝐡𝐞𝐫𝐑𝐨𝐨𝐦"},
    {"id": -1003666010619, "url": "https://t.me/+X_jb2yKUHkdiZmVl", "title": "𝐃𝚶𝚾𝚰𝚴𝚻"},
    {"id": -1003917976232, "url": "https://t.me/+BGNY2YrXjzA0ZTc1", "title": "𝘕𝘌𝘛𝘞𝘖𝘙𝘒"},
    {"id": -1004471443531, "url": "https://t.me/+nXOPF-JdIOA1N2E9", "title": "𝐁𝐋𝐀𝐂𝐊 𝐒𝐘𝐍𝐃𝐈𝐂𝐀𝐓𝐄"},
]

GROUP_URL = "https://t.me/+xwAmz6bd5QFjZWU1"

ENDPOINTS = {
    "number":       {"param": "num",   "file": "number.php",       "regex": r"^\d{6,15}$"},
    "aadhar":       {"param": "uid",   "file": "aadhar.php",       "regex": r"^\d{12}$"},
    "aadharfamily": {"param": "uid",   "file": "aadharfamily.php", "regex": r"^\d{12}$"},
    "imei":         {"param": "imei",  "file": "imei.php",         "regex": r"^\d{14,17}$"},
    "num2name":     {"param": "num",   "file": "numtoname.php",    "regex": r"^\d{6,15}$"},
    "num2namev2":   {"param": "num",   "file": "name.php",         "regex": r"^\d{6,15}$"},
    "databreach":   {"param": "email", "file": "databreach.php",   "regex": r"^[^@\s]+@[^@\s]+\.[^@\s]+$"},
    "upi2name":     {"param": "vpa",   "file": "vpa.php",          "regex": r"^[a-zA-Z0-9.\-]{2,64}@[a-zA-Z]{2,32}$"},
}

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("bot")


def db_init():
    with closing(sqlite3.connect(DB_PATH)) as con:
        con.executescript("""
        CREATE TABLE IF NOT EXISTS verified (user_id INTEGER PRIMARY KEY, verified_at INTEGER NOT NULL);
        CREATE TABLE IF NOT EXISTS groups_cfg (chat_id INTEGER PRIMARY KEY, cleanup_enabled INTEGER NOT NULL DEFAULT 1);
        """)
        con.commit()


def is_verified(user_id: int) -> bool:
    with closing(sqlite3.connect(DB_PATH)) as con:
        cur = con.execute("SELECT 1 FROM verified WHERE user_id = ? LIMIT 1", (user_id,))
        return cur.fetchone() is not None


def mark_verified(user_id: int):
    with closing(sqlite3.connect(DB_PATH)) as con:
        con.execute("INSERT OR IGNORE INTO verified (user_id, verified_at) VALUES (?, strftime('%s','now'))", (user_id,))
        con.commit()


def is_group_cleanup(chat_id: int) -> bool:
    with closing(sqlite3.connect(DB_PATH)) as con:
        cur = con.execute("SELECT cleanup_enabled FROM groups_cfg WHERE chat_id = ?", (chat_id,))
        row = cur.fetchone()
        return True if row is None else row[0] == 1


def set_group_cleanup(chat_id: int, enabled: bool):
    with closing(sqlite3.connect(DB_PATH)) as con:
        con.execute(
            "INSERT INTO groups_cfg (chat_id, cleanup_enabled) VALUES (?, ?) "
            "ON CONFLICT(chat_id) DO UPDATE SET cleanup_enabled = excluded.cleanup_enabled",
            (chat_id, 1 if enabled else 0),
        )
        con.commit()


async def schedule_delete(context, chat_id: int, message_id: int, delay: float = None):
    if delay is None:
        delay = random.uniform(DELETE_MIN, DELETE_MAX)
    async def _do():
        await asyncio.sleep(delay)
        try:
            await context.bot.delete_message(chat_id=chat_id, message_id=message_id)
        except TelegramError:
            pass
    asyncio.create_task(_do())


async def send_auto_delete(context, chat_id: int, text: str, reply_markup=None):
    try:
        msg = await context.bot.send_message(
            chat_id=chat_id,
            text=text,
            parse_mode=ParseMode.HTML,
            reply_markup=reply_markup,
            disable_web_page_preview=True,
        )
        await schedule_delete(context, chat_id, msg.message_id)
        return msg
    except TelegramError as e:
        log.warning("send failed: %s", e)
        return None


def verify_keyboard():
    rows = [[InlineKeyboardButton(f"📢 {c['title']}", url=c["url"])] for c in CHANNELS]
    rows.append([InlineKeyboardButton("✅ Verify", callback_data="verify_member")])
    return InlineKeyboardMarkup(rows)


def main_keyboard(is_group=False):
    rows = []
    if not is_group:
        rows.append([InlineKeyboardButton("➕ Add to Your Group",
                    url=f"https://t.me/{BOT_USERNAME}?startgroup=true")])
        rows.append([InlineKeyboardButton("👥 Group", url=GROUP_URL)])
    return InlineKeyboardMarkup(rows) if rows else None


def verification_text():
    lines = ["<b>🔐 Access Verification Required</b>", "",
             "To use this bot, join all channels below:", ""]
    for i, c in enumerate(CHANNELS, 1):
        lines.append(f'{i}. <a href="{c["url"]}">{c["title"]}</a>')
    lines += ["", "After joining all channels, tap <b>✅ Verify</b>."]
    return "\n".join(lines)


def help_text():
    return (
        "<b>🤖 Available API Commands</b>\n\n"
        "<code>/number 9093614290</code>\n"
        "<code>/aadhar 672459048432</code>\n"
        "<code>/aadharfamily 672459048432</code>\n"
        "<code>/imei 353575360273084</code>\n"
        "<code>/num2name 7074578844</code>\n"
        "<code>/num2namev2 7074578844</code>\n"
        "<code>/databreach test@gmail.com</code>\n"
        "<code>/upi2name 8972974971-1@nyes</code>\n\n"
        "Send any command with a valid argument to receive a live API response."
    )


async def check_all_channels(bot, user_id: int) -> bool:
    for c in CHANNELS:
        try:
            member = await bot.get_chat_member(chat_id=c["id"], user_id=user_id)
            if member.status in ("creator", "administrator", "member"):
                continue
            if member.status == "restricted" and getattr(member, "is_member", False):
                continue
            return False
        except TelegramError:
            return False
    return True


async def call_api(endpoint: str, value: str) -> dict:
    meta = ENDPOINTS[endpoint]
    url = f"{API_BASE}/{meta['file']}?key={quote(API_KEY)}&{meta['param']}={quote(value)}"
    try:
        timeout = aiohttp.ClientTimeout(total=API_TIMEOUT)
        async with aiohttp.ClientSession(timeout=timeout) as session:
            async with session.get(url, headers={"Accept": "application/json"}) as resp:
                raw = await resp.text()
                try:
                    data = json.loads(raw)
                except json.JSONDecodeError:
                    return {"ok": False, "error": "invalid_json", "raw": raw[:4000], "http": resp.status}
                return {"ok": True, "data": data, "http": resp.status}
    except asyncio.TimeoutError:
        return {"ok": False, "error": "timeout"}
    except aiohttp.ClientError as e:
        return {"ok": False, "error": f"network: {e}"}


def format_response(endpoint: str, value: str, user, api_result: dict) -> str:
    full_name = (user.first_name or "").strip()
    if user.last_name:
        full_name += " " + user.last_name.strip()
    username = f"@{user.username}" if user.username else "N/A"

    header = (
        f"<b>🔗 Endpoint:</b> <code>/{endpoint} {value}</code>\n"
        f"<b>👤 User:</b> {full_name or 'N/A'}\n"
        f"<b>🆔 Username:</b> {username}\n"
        f"<b>🔢 User ID:</b> <code>{user.id}</code>\n\n"
    )

    if api_result["ok"]:
        body_json = json.dumps(api_result["data"], indent=2, ensure_ascii=False)
        if len(body_json) > 3500:
            body_json = body_json[:3500] + "\n... [truncated]"
        body = f"<b>📦 Response:</b>\n<pre>{body_json}</pre>"
    else:
        body = f"<b>❌ API Error:</b> <code>{api_result.get('error','unknown')}</code>"

    footer = "\n\n<i>This response will be automatically deleted within 50–60 seconds.</i>"
    return header + body + footer


async def process_api(update: Update, context: ContextTypes.DEFAULT_TYPE,
                      endpoint: str, value: str):
    msg = update.effective_message
    user = update.effective_user
    chat = update.effective_chat

    if not re.match(ENDPOINTS[endpoint]["regex"], value):
        await send_auto_delete(context, chat.id,
            f"<b>⚠️ Invalid input</b> for /{endpoint}. Check value format.")
        return

    if chat.type == ChatType.PRIVATE and not is_verified(user.id):
        await send_auto_delete(context, chat.id, verification_text(), verify_keyboard())
        return

    api_result = await call_api(endpoint, value)
    text = format_response(endpoint, value, user, api_result)
    await send_auto_delete(context, chat.id, text)


async def cmd_start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    chat = update.effective_chat
    if chat.type == ChatType.PRIVATE:
        if is_verified(user.id):
            await send_auto_delete(context, chat.id,
                f"<b>👋 Welcome, {user.first_name}</b>\n\nUse /help to view API commands.",
                main_keyboard(False))
        else:
            await send_auto_delete(context, chat.id, verification_text(), verify_keyboard())
    else:
        await send_auto_delete(context, chat.id,
            f"<b>👋 Welcome {user.first_name}</b>\n\nUse /help for API commands.",
            main_keyboard(True))


async def cmd_help(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    chat = update.effective_chat
    if chat.type == ChatType.PRIVATE and not is_verified(user.id):
        await send_auto_delete(context, chat.id, verification_text(), verify_keyboard())
        return
    await send_auto_delete(context, chat.id, help_text(), main_keyboard(chat.type != ChatType.PRIVATE))


async def cmd_verify(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    chat = update.effective_chat
    if is_verified(user.id):
        await send_auto_delete(context, chat.id, "<b>✅ Already verified.</b>", main_keyboard())
    else:
        await send_auto_delete(context, chat.id, verification_text(), verify_keyboard())


async def on_verify_button(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    user = query.from_user
    await query.answer()
    if await check_all_channels(context.bot, user.id):
        mark_verified(user.id)
        await query.answer("✅ Verified successfully", show_alert=True)
        try:
            await query.message.delete()
        except TelegramError:
            pass
        await send_auto_delete(context, query.message.chat_id,
            "<b>✅ Verification Complete</b>\n\nUse /help to view commands.",
            main_keyboard())
    else:
        await query.answer("❌ Please join all channels first", show_alert=True)


async def cmd_cleanup(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat = update.effective_chat
    user = update.effective_user
    if chat.type not in (ChatType.GROUP, ChatType.SUPERGROUP):
        return
    try:
        member = await context.bot.get_chat_member(chat.id, user.id)
        if member.status not in ("creator", "administrator"):
            await send_auto_delete(context, chat.id,
                "<b>⛔ Only group administrators can use this command.</b>")
            return
    except TelegramError:
        return
    args = context.args
    if not args or args[0].lower() not in ("on", "off"):
        await send_auto_delete(context, chat.id,
            "<b>Usage:</b> <code>/cleanup on</code> or <code>/cleanup off</code>")
        return
    enabled = args[0].lower() == "on"
    set_group_cleanup(chat.id, enabled)
    await send_auto_delete(context, chat.id,
        f"<b>✅ Auto-cleanup {'enabled' if enabled else 'disabled'}.</b>")


async def group_message_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    msg = update.effective_message
    chat = update.effective_chat
    if not msg or not msg.text:
        return
    text = msg.text.strip()
    if text.startswith("/"):
        return
    if not is_group_cleanup(chat.id):
        return
    await schedule_delete(context, chat.id, msg.message_id, delay=1.0)


async def endpoint_dispatcher(update: Update, context: ContextTypes.DEFAULT_TYPE):
    msg = update.effective_message
    if not msg or not msg.text:
        return
    parts = msg.text.split(maxsplit=1)
    cmd = parts[0].lstrip("/").split("@")[0].lower()
    if cmd not in ENDPOINTS:
        return
    if len(parts) < 2 or not parts[1].strip():
        await send_auto_delete(context, msg.chat_id,
            f"<b>⚠️ Usage:</b> <code>/{cmd} &lt;value&gt;</code>")
        return
    await process_api(update, context, cmd, parts[1].strip())


async def private_fallback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    chat = update.effective_chat
    if not is_verified(user.id):
        await send_auto_delete(context, chat.id, verification_text(), verify_keyboard())


async def on_bot_added(update: Update, context: ContextTypes.DEFAULT_TYPE):
    result = update.my_chat_member
    if not result:
        return
    chat = result.chat
    new_status = result.new_chat_member.status
    if chat.type in (ChatType.GROUP, ChatType.SUPERGROUP) and new_status in ("member", "administrator"):
        await send_auto_delete(context, chat.id,
            "<b>👋 Thanks for adding me!</b>\n\n"
            "Use /help for API commands.\n"
            "Admins: <code>/cleanup on</code> | <code>/cleanup off</code>")


async def on_startup(app: Application):
    db_init()
    await app.bot.delete_webhook(drop_pending_updates=False)
    base = os.getenv("RENDER_EXTERNAL_URL")
    if base:
        webhook_url = f"{base}/webhook"
        await app.bot.set_webhook(url=webhook_url, drop_pending_updates=False)
        log.info("Webhook set to %s", webhook_url)


def main():
    app = Application.builder().token(BOT_TOKEN).updater(None).build()

    app.add_handler(CommandHandler("start", cmd_start))
    app.add_handler(CommandHandler("help", cmd_help))
    app.add_handler(CommandHandler("verify", cmd_verify))
    app.add_handler(CommandHandler("cleanup", cmd_cleanup))

    for ep in ENDPOINTS:
        app.add_handler(CommandHandler(ep, endpoint_dispatcher))

    app.add_handler(CallbackQueryHandler(on_verify_button, pattern="^verify_member$"))
    app.add_handler(ChatMemberHandler(on_bot_added, ChatMemberHandler.MY_CHAT_MEMBER))
    app.add_handler(MessageHandler(filters.ChatType.GROUPS & filters.TEXT & ~filters.COMMAND,
                                   group_message_handler))
    app.add_handler(MessageHandler(filters.ChatType.PRIVATE & filters.TEXT & ~filters.COMMAND,
                                   private_fallback))

    async def post_init(app_):
        await on_startup(app_)

    app.post_init = post_init
    port = int(os.getenv("PORT", "8080"))
    app.run_webhook(
        listen="0.0.0.0",
        port=port,
        url_path="/webhook",
        webhook_url=None,
        drop_pending_updates=False,
    )


if __name__ == "__main__":
    main()
