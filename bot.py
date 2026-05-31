"""
User-facing bot — fully advanced UI & features.
"""
import asyncio
import logging
import os
import time
import warnings
from datetime import datetime, timezone

warnings.filterwarnings("ignore", category=UserWarning)

from telegram import (
    Update, InlineKeyboardButton, InlineKeyboardMarkup, ReplyKeyboardRemove
)
from telegram.ext import (
    Application, CallbackQueryHandler, CommandHandler,
    MessageHandler, ContextTypes, ConversationHandler, filters,
)

import database as db
import userbot
import gmail_checker
from config import (
    BOT_TOKEN, WELCOME_IMAGE, QR_IMAGE, UPI_ID, PLANS,
    ADMIN_USERNAME, FREE_DM_LIMIT, ADMIN_TG_ID, FREE_ACCEPT_LIMIT
)

logging.basicConfig(
    format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
    level=logging.INFO,
)
logger = logging.getLogger(__name__)

_progress_msg_ids: dict[int, int] = {}
_progress_last_edit: dict[int, float] = {}
_campaign_start_times: dict[int, float] = {}

DIVIDER = "─" * 22


def _build_progress_bar(sent: int, total: int, bar_len: int = 18) -> str:
    if total == 0:
        return "░" * bar_len
    filled = round(bar_len * sent / total)
    return "█" * filled + "░" * (bar_len - filled)


def _stop_kb():
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("⛔ Stop Campaign", callback_data="cb_stop_campaign")],
    ])


# ── Conversation states ───────────────────────────────────────────────────────
(
    ADD_PHONE, ADD_CODE, ADD_2FA,
    SET_MSG_COLLECT,
    PAY_UTR,
    GIFT_CODE_INPUT,
    PAY_UTR_AUTO,
    AP_CHANNEL_INPUT,
    AP_COUNT_INPUT,
) = range(9)


# ── Keyboards ─────────────────────────────────────────────────────────────────
# Cache of custom buttons added by admin — refreshed on startup and after admin changes
_EXTRA_BUTTONS: list = []


async def reload_custom_buttons():
    """Fetch custom buttons from DB and update the in-memory cache."""
    global _EXTRA_BUTTONS
    _EXTRA_BUTTONS = await db.get_custom_buttons()


def main_menu_kb():
    rows = [
        [InlineKeyboardButton("🚀 Start Mass DM Campaign", callback_data="cb_campaign")],
        [InlineKeyboardButton("✉️ Set Message", callback_data="cb_setmsg"),
         InlineKeyboardButton("📋 Preview Message", callback_data="cb_previewmsg")],
        [InlineKeyboardButton("📊 My Stats", callback_data="cb_stats"),
         InlineKeyboardButton("👤 My Account", callback_data="cb_myaccount")],
        [InlineKeyboardButton("👑 Go VIP Premium", callback_data="cb_premium"),
         InlineKeyboardButton("🎁 Redeem Code", callback_data="cb_giftcode")],
        [InlineKeyboardButton("➕ Add Account", callback_data="cb_addaccount"),
         InlineKeyboardButton("➖ Remove Account", callback_data="cb_removeaccount")],
        [InlineKeyboardButton("✅ Accept Pending", callback_data="cb_acceptpending")],
        [InlineKeyboardButton("📖 How to Use", callback_data="cb_tutorial"),
         InlineKeyboardButton("💬 Support", url="https://t.me/shubhxseller")],
    ]
    for btn in _EXTRA_BUTTONS:
        rows.append([InlineKeyboardButton(btn["label"], url=btn["url"])])
    return InlineKeyboardMarkup(rows)


def premium_plans_kb():
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("⚡ 1 Day — ₹10", callback_data="plan_1d")],
        [InlineKeyboardButton("🔥 3 Days — ₹30  ✦ POPULAR", callback_data="plan_3d")],
        [InlineKeyboardButton("💎 7 Days — ₹60", callback_data="plan_7d")],
        [InlineKeyboardButton("🏆 15 Days — ₹100", callback_data="plan_15d")],
        [InlineKeyboardButton("👑 1 Month — ₹190  ✦ BEST VALUE", callback_data="plan_1m")],
        [InlineKeyboardButton("🔙 Back", callback_data="cb_back")],
    ])


def back_kb():
    return InlineKeyboardMarkup([[InlineKeyboardButton("🔙 Back to Menu", callback_data="cb_back")]])


def done_kb(count: int = 0):
    label = f"✅ Done — {count} message(s) saved" if count else "✅ Done — Save & Finish"
    return InlineKeyboardMarkup([
        [InlineKeyboardButton(label, callback_data="msg_done")],
        [InlineKeyboardButton("🔙 Cancel", callback_data="cb_back")],
    ])


def paid_kb(plan_key):
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("✅ I've Paid — Submit UTR", callback_data=f"ipaid_{plan_key}")],
        [InlineKeyboardButton("🔙 Choose Different Plan", callback_data="cb_premium")],
    ])


def payment_method_kb(plan_key):
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("👤 Admin Approval", callback_data=f"paymethod_admin_{plan_key}")],
        [InlineKeyboardButton("⚡ Automatic Pay", callback_data=f"paymethod_auto_{plan_key}")],
        [InlineKeyboardButton("🔙 Cancel", callback_data="cb_premium")],
    ])


def paid_auto_kb(plan_key):
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("✅ I've Paid — Submit UTR", callback_data=f"ipaid_auto_{plan_key}")],
        [InlineKeyboardButton("🔙 Choose Different Plan", callback_data="cb_premium")],
    ])


# ── Helpers ───────────────────────────────────────────────────────────────────
async def _premium_badge(user_id: int) -> str:
    is_active = await db.check_premium_active(user_id)
    if not is_active:
        return "🆓 Free Plan"
    prem = await db.get_premium(user_id)
    if prem:
        try:
            exp = datetime.fromisoformat(prem["expires_at"])
            now = datetime.now(timezone.utc).replace(tzinfo=None)
            diff = (exp - now).days
            if diff <= 0:
                return "⚠️ Premium Expired"
            return f"👑 VIP Premium — {diff}d left"
        except Exception:
            return "👑 VIP Premium"
    return "👑 VIP Premium"


async def _support_url() -> str:
    handle = await db.get_setting("support_username", ADMIN_USERNAME)
    return f"https://t.me/{handle}"


# ── Guards ────────────────────────────────────────────────────────────────────
async def ensure_account(update: Update) -> bool:
    user_id = update.effective_user.id
    acc = await db.get_account(user_id)
    if acc:
        return True
    kb = InlineKeyboardMarkup([[InlineKeyboardButton("➕ Add Account Now", callback_data="cb_addaccount")]])
    msg = (
        f"🔐 *Account Required*\n\n"
        f"{DIVIDER}\n"
        "You need to link your Telegram account first.\n\n"
        "Tap the button below to add your account via OTP — it only takes 30 seconds."
    )
    if update.callback_query:
        await update.callback_query.message.reply_text(msg, parse_mode="Markdown", reply_markup=kb)
    else:
        await update.message.reply_text(msg, parse_mode="Markdown", reply_markup=kb)
    return False


async def ensure_not_banned(update: Update) -> bool:
    user_id = update.effective_user.id
    user = await db.get_user(user_id)
    if user and user.get("is_banned"):
        await update.effective_message.reply_text(
            "🚫 *You have been banned.*\n\n"
            "Contact support if you believe this is a mistake.",
            parse_mode="Markdown",
        )
        return False
    return True


# ── Force join ────────────────────────────────────────────────────────────────
async def _check_force_join(bot, user_id: int) -> list[str]:
    channels = await db.get_force_join_channels()
    pending = []
    for ch in channels:
        try:
            member = await bot.get_chat_member(f"@{ch}", user_id)
            if member.status in ("left", "kicked", "banned"):
                pending.append(ch)
        except Exception:
            pass
    return pending


# ── /start ────────────────────────────────────────────────────────────────────
async def cmd_start(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    await db.upsert_user(user.id, username=user.username or "")

    if not await ensure_not_banned(update):
        return

    pending_channels = await _check_force_join(ctx.bot, user.id)
    if pending_channels:
        rows = [[InlineKeyboardButton(f"📣 Join @{ch}", url=f"https://t.me/{ch}")] for ch in pending_channels]
        rows.append([InlineKeyboardButton("✅ I've Joined All", callback_data="cb_check_joined")])
        await update.message.reply_text(
            "📣 *Channel Membership Required*\n\n"
            f"{DIVIDER}\n"
            "Join all the channels below to use this bot.\n"
            "After joining, tap *I've Joined All* to continue:",
            parse_mode="Markdown",
            reply_markup=InlineKeyboardMarkup(rows),
        )
        return

    await userbot.load_existing_session(user.id)
    acc = await db.get_account(user.id)
    stats = await db.get_stats(user.id) or {}
    badge = await _premium_badge(user.id)
    custom_welcome = await db.get_setting("welcome_text", "")
    uname = f"@{user.username}" if user.username else "N/A"

    if acc:
        total_sent = stats.get("total_sent", 0)
        text = (
            f"👋 *Welcome back, {user.first_name}!*\n\n"
            f"{DIVIDER}\n"
            f"🆔 User ID: `{user.id}`\n"
            f"👤 Username: {uname}\n"
            f"📱 Account: `{acc['phone']}`\n"
            f"💎 Status: {badge}\n"
            f"📨 Total Sent: *{total_sent:,}* DMs\n"
            f"{DIVIDER}\n\n"
            "Choose an option below 👇"
        )
    elif custom_welcome:
        text = custom_welcome
    else:
        text = (
            f"🤖 *AUTO DMs BOT*\n\n"
            f"{DIVIDER}\n"
            f"🆔 Your ID: `{user.id}`\n"
            f"👤 Username: {uname}\n"
            f"{DIVIDER}\n\n"
            "🚀 *The fastest mass DM tool on Telegram*\n\n"
            "✅ Send to *ALL your DMs* at once\n"
            "⚡ Blazing-fast delivery\n"
            "🆓 Free plan: 100 sends\n"
            "👑 Premium: Unlimited sends\n\n"
            f"{DIVIDER}\n"
            "👇 Tap *Add Account* to get started!"
        )

    try:
        with open(WELCOME_IMAGE, "rb") as img:
            await update.message.reply_photo(
                photo=img, caption=text,
                parse_mode="Markdown", reply_markup=main_menu_kb(),
            )
    except Exception:
        await update.message.reply_text(text, parse_mode="Markdown", reply_markup=main_menu_kb())


async def cb_check_joined(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    await q.answer("Checking membership…")
    user = update.effective_user

    pending_channels = await _check_force_join(ctx.bot, user.id)
    if pending_channels:
        rows = [[InlineKeyboardButton(f"📣 Join @{ch}", url=f"https://t.me/{ch}")] for ch in pending_channels]
        rows.append([InlineKeyboardButton("✅ I've Joined All", callback_data="cb_check_joined")])
        await q.message.edit_text(
            "❌ *Still pending!*\n\n"
            "You haven't joined all required channels yet.\n"
            "Please join the ones below first:",
            parse_mode="Markdown",
            reply_markup=InlineKeyboardMarkup(rows),
        )
        return

    await userbot.load_existing_session(user.id)
    acc = await db.get_account(user.id)
    stats = await db.get_stats(user.id) or {}
    badge = await _premium_badge(user.id)
    custom_welcome = await db.get_setting("welcome_text", "")
    uname = f"@{user.username}" if user.username else "N/A"

    if acc:
        text = (
            f"👋 *Welcome back, {user.first_name}!*\n\n"
            f"{DIVIDER}\n"
            f"🆔 User ID: `{user.id}`\n"
            f"👤 Username: {uname}\n"
            f"📱 Account: `{acc['phone']}`\n"
            f"💎 Status: {badge}\n"
            f"📨 Total Sent: *{stats.get('total_sent', 0):,}* DMs\n"
            f"{DIVIDER}\n\nChoose an option below 👇"
        )
    elif custom_welcome:
        text = custom_welcome
    else:
        text = (
            f"✅ *All channels joined! Welcome, {user.first_name}!*\n\n"
            f"{DIVIDER}\n"
            f"🆔 Your ID: `{user.id}`\n"
            f"👤 Username: {uname}\n"
            f"{DIVIDER}\n\n"
            "👇 Tap *Add Account* to get started!"
        )

    await q.message.delete()
    try:
        with open(WELCOME_IMAGE, "rb") as img:
            await ctx.bot.send_photo(
                chat_id=user.id, photo=img, caption=text,
                parse_mode="Markdown", reply_markup=main_menu_kb(),
            )
    except Exception:
        await ctx.bot.send_message(
            chat_id=user.id, text=text,
            parse_mode="Markdown", reply_markup=main_menu_kb()
        )


# ── Back ──────────────────────────────────────────────────────────────────────
async def cb_back(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    await q.answer()
    user = update.effective_user
    acc = await db.get_account(user.id)
    badge = await _premium_badge(user.id)
    uname = f"@{user.username}" if user.username else "N/A"

    if acc:
        text = (
            f"🏠 *Main Menu*\n\n"
            f"{DIVIDER}\n"
            f"🆔 {user.id}  |  👤 {uname}\n"
            f"💎 {badge}\n"
            f"{DIVIDER}\n\nChoose an option 👇"
        )
    else:
        text = (
            f"🏠 *Main Menu*\n\n"
            f"{DIVIDER}\n"
            f"🆔 Your ID: `{user.id}`\n"
            f"{DIVIDER}\n\nChoose an option 👇"
        )
    try:
        await q.message.edit_caption(caption=text, parse_mode="Markdown", reply_markup=main_menu_kb())
    except Exception:
        await q.message.reply_text(text, parse_mode="Markdown", reply_markup=main_menu_kb())


# ── My Account ────────────────────────────────────────────────────────────────
async def cb_myaccount(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    await q.answer()
    user = update.effective_user
    user_id = user.id

    user_row = await db.get_user(user_id)
    acc = await db.get_account(user_id)
    prem = await db.get_premium(user_id)
    stats = await db.get_stats(user_id) or {}
    is_active = await db.check_premium_active(user_id)
    uname = f"@{user.username}" if user.username else "N/A"
    joined = str(user_row.get("created_at", "N/A"))[:10] if user_row else "N/A"

    if is_active and prem:
        try:
            exp = datetime.fromisoformat(prem["expires_at"])
            now = datetime.now(timezone.utc).replace(tzinfo=None)
            diff = max(0, (exp - now).days)
            plan_status = f"👑 *VIP Premium*\n   Plan: `{prem['plan_key']}`\n   Expires: `{prem['expires_at'][:10]}`\n   ⏳ {diff} day(s) remaining"
        except Exception:
            plan_status = "👑 *VIP Premium* (active)"
    else:
        used = stats.get("total_sent", 0)
        remaining = max(0, FREE_DM_LIMIT - used)
        plan_status = f"🆓 *Free Plan*\n   Sends used: `{used}` / `{FREE_DM_LIMIT}`\n   Remaining: `{remaining}`"

    msg = (
        f"👤 *MY PROFILE*\n"
        f"{DIVIDER}\n"
        f"🆔 User ID: `{user_id}`\n"
        f"👤 Username: {uname}\n"
        f"📱 Phone: `{acc['phone'] if acc else 'Not linked'}`\n"
        f"📅 Joined: `{joined}`\n\n"
        f"💎 *PLAN STATUS*\n"
        f"{DIVIDER}\n"
        f"{plan_status}\n\n"
        f"📊 *STATISTICS*\n"
        f"{DIVIDER}\n"
        f"📨 Total DMs Sent: *{stats.get('total_sent', 0):,}*\n"
        f"💰 Plans Purchased: *{stats.get('plans_bought', 0)}*\n"
    )
    await q.message.reply_text(msg, parse_mode="Markdown", reply_markup=back_kb())


# ── My Stats ──────────────────────────────────────────────────────────────────
async def cb_stats(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    await q.answer()
    user_id = update.effective_user.id

    stats = await db.get_stats(user_id) or {}
    camp = await db.get_campaign(user_id)
    is_active = await db.check_premium_active(user_id)
    prem = await db.get_premium(user_id)

    total_sent = stats.get("total_sent", 0)
    plans = stats.get("plans_bought", 0)

    last_camp = "None yet"
    if camp:
        status_map = {"done": "✅ Completed", "running": "🔄 Running", "cancelled": "⛔ Stopped", "error": "❌ Error"}
        last_camp = f"{status_map.get(camp['status'], camp['status'])} — {camp['sent']}/{camp['total']} sent"

    if is_active and prem:
        try:
            exp = datetime.fromisoformat(prem["expires_at"])
            now = datetime.now(timezone.utc).replace(tzinfo=None)
            diff = max(0, (exp - now).days)
            plan_line = f"👑 VIP Premium — {diff}d left"
        except Exception:
            plan_line = "👑 VIP Premium"
    else:
        used = total_sent
        plan_line = f"🆓 Free — {max(0, FREE_DM_LIMIT - used)} sends left"

    msg = (
        f"📊 *YOUR STATISTICS*\n"
        f"{DIVIDER}\n"
        f"💎 Plan: {plan_line}\n\n"
        f"📨 *Sending*\n"
        f"   Total DMs Sent: *{total_sent:,}*\n"
        f"   Plans Purchased: *{plans}*\n\n"
        f"🎯 *Last Campaign*\n"
        f"   {last_camp}\n"
        f"{DIVIDER}\n"
        f"_Keep sending to grow your reach!_ 🚀"
    )
    await q.message.reply_text(msg, parse_mode="Markdown", reply_markup=back_kb())


# ── Tutorial ──────────────────────────────────────────────────────────────────
async def cb_tutorial(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    await q.answer()
    support = await db.get_setting("support_username", ADMIN_USERNAME)
    text = (
        f"📖 *HOW TO USE AUTO DMs BOT*\n"
        f"{DIVIDER}\n\n"
        f"*STEP 1 — Add Your Account*\n"
        f"Tap ➕ Add Account → Enter your phone with country code (e.g. +91XXXXXXXXXX) → Enter the OTP sent to your Telegram → Enter 2FA password if you have one.\n\n"
        f"*STEP 2 — Set Your Message*\n"
        f"Tap ✉️ Set Message → Send your text, link, or image. You can add multiple messages — they'll be sent one after another to every contact.\n\n"
        f"*STEP 3 — Launch Campaign*\n"
        f"Tap 🚀 Start Mass DM Campaign → The bot sends your message to all your DMs instantly. Watch the live progress bar!\n\n"
        f"{DIVIDER}\n"
        f"📦 *PLANS & PRICING*\n\n"
        f"🆓 Free: 100 sends total\n"
        f"⚡ 1 Day — ₹10 (unlimited)\n"
        f"🔥 3 Days — ₹30\n"
        f"💎 7 Days — ₹60\n"
        f"🏆 15 Days — ₹100\n"
        f"👑 1 Month — ₹190\n\n"
        f"{DIVIDER}\n"
        f"⚠️ *TERMS*\n\n"
        f"• Use responsibly — no spam or illegal content\n"
        f"• We are not responsible for account restrictions\n"
        f"• Premium plans are non-refundable\n"
        f"• By using this bot you agree to these terms\n\n"
        f"{DIVIDER}\n"
        f"💬 Support: @{support}"
    )
    await q.message.reply_text(text, parse_mode="Markdown", reply_markup=back_kb())


# ── Preview Message ───────────────────────────────────────────────────────────
async def cb_previewmsg(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    await q.answer()
    user_id = update.effective_user.id

    msgs = await db.get_user_messages(user_id)
    if not msgs:
        await q.message.reply_text(
            f"📋 *Message Preview*\n\n"
            f"{DIVIDER}\n"
            "❌ No messages set yet.\n\n"
            "Tap *Set Message* to compose your campaign message.",
            parse_mode="Markdown",
            reply_markup=InlineKeyboardMarkup([
                [InlineKeyboardButton("✉️ Set Message Now", callback_data="cb_setmsg")],
                [InlineKeyboardButton("🔙 Back", callback_data="cb_back")],
            ]),
        )
        return

    await q.message.reply_text(
        f"📋 *Campaign Messages Preview*\n"
        f"{DIVIDER}\n"
        f"You have *{len(msgs)}* message(s) ready to send:\n",
        parse_mode="Markdown",
    )
    for i, m in enumerate(msgs, 1):
        if m.get("media_path") and os.path.exists(m["media_path"]):
            try:
                with open(m["media_path"], "rb") as f:
                    caption = f"📸 *Message {i}*" + (f"\n_{m['content']}_" if m.get("content") else "")
                    await q.message.reply_photo(photo=f, caption=caption, parse_mode="Markdown")
            except Exception:
                await q.message.reply_text(f"📎 *Message {i}:* [media file]", parse_mode="Markdown")
        elif m.get("content"):
            await q.message.reply_text(
                f"💬 *Message {i}:*\n{m['content']}",
                parse_mode="Markdown",
            )

    await q.message.reply_text(
        f"{DIVIDER}\n"
        "These messages will be sent to *all your DMs*.\n"
        "Ready? 👇",
        parse_mode="Markdown",
        reply_markup=InlineKeyboardMarkup([
            [InlineKeyboardButton("🚀 Start Campaign Now", callback_data="cb_campaign")],
            [InlineKeyboardButton("✉️ Change Messages", callback_data="cb_setmsg")],
            [InlineKeyboardButton("🔙 Back to Menu", callback_data="cb_back")],
        ]),
    )


# ── Premium ───────────────────────────────────────────────────────────────────
async def cb_premium(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    await q.answer()
    user_id = update.effective_user.id
    is_active = await db.check_premium_active(user_id)
    prem = await db.get_premium(user_id)
    upi = await db.get_setting("upi_id", UPI_ID)

    if is_active and prem:
        try:
            exp = datetime.fromisoformat(prem["expires_at"])
            now = datetime.now(timezone.utc).replace(tzinfo=None)
            diff = max(0, (exp - now).days)
            status_line = f"✅ Active — *{diff} day(s)* remaining (expires `{prem['expires_at'][:10]}`)"
        except Exception:
            status_line = "✅ *Premium Active*"
    else:
        used = (await db.get_stats(user_id) or {}).get("total_sent", 0)
        remaining = max(0, FREE_DM_LIMIT - used)
        status_line = f"🆓 Free Plan — `{remaining}` sends remaining"

    text = (
        f"👑 *VIP PREMIUM*\n"
        f"{DIVIDER}\n"
        f"💎 Current Status: {status_line}\n"
        f"{DIVIDER}\n\n"
        f"🚀 *What Premium Unlocks:*\n"
        f"   ✅ Unlimited DM sends\n"
        f"   ⚡ Maximum speed\n"
        f"   🔥 Priority support\n"
        f"   📊 Full campaign analytics\n\n"
        f"{DIVIDER}\n"
        f"💳 Payment: *UPI* — `{upi}`\n"
        f"{DIVIDER}\n\n"
        f"Select a plan to continue 👇"
    )
    await q.message.reply_text(text, parse_mode="Markdown", reply_markup=premium_plans_kb())


async def cb_plan(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    await q.answer()
    plan_key = q.data.replace("plan_", "")
    plan = PLANS.get(plan_key)
    if not plan:
        return

    text = (
        f"💳 *{plan['label']} — ₹{plan['price']}*\n"
        f"{DIVIDER}\n"
        f"💰 Amount: *₹{plan['price']}*\n"
        f"⏳ Duration: *{plan['days']} day(s)*\n"
        f"{DIVIDER}\n\n"
        f"Choose how you'd like to pay 👇\n\n"
        f"👤 *Admin Approval* — Pay and submit your UTR. Admin reviews and activates your plan manually.\n\n"
        f"⚡ *Automatic Pay* — Pay and submit your UTR. The bot verifies your FamPay payment automatically and activates instantly."
    )
    await q.message.reply_text(text, parse_mode="Markdown", reply_markup=payment_method_kb(plan_key))


async def _show_payment_qr(message, plan_key: str, plan: dict, upi: str, kb):
    text = (
        f"💳 *PAYMENT — {plan['label']}*\n"
        f"{DIVIDER}\n"
        f"💰 Amount: *₹{plan['price']}*\n"
        f"⏳ Duration: *{plan['days']} day(s)*\n"
        f"📲 UPI ID: `{upi}`\n"
        f"{DIVIDER}\n\n"
        f"*How to pay:*\n"
        f"1️⃣ Open any UPI app (GPay, PhonePe, Paytm, FamPay…)\n"
        f"2️⃣ Send ₹{plan['price']} to `{upi}`\n"
        f"3️⃣ Note your *UTR / Transaction ID*\n"
        f"4️⃣ Tap *I've Paid* and enter the UTR"
    )
    try:
        if os.path.exists(QR_IMAGE):
            with open(QR_IMAGE, "rb") as img:
                await message.reply_photo(photo=img, caption=text, parse_mode="Markdown", reply_markup=kb)
            return
    except Exception:
        pass
    await message.reply_text(text, parse_mode="Markdown", reply_markup=kb)


async def cb_paymethod_admin(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    await q.answer()
    plan_key = q.data.replace("paymethod_admin_", "")
    plan = PLANS.get(plan_key)
    if not plan:
        return
    upi = await db.get_setting("upi_id", UPI_ID)
    await _show_payment_qr(q.message, plan_key, plan, upi, paid_kb(plan_key))


async def cb_paymethod_auto(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    await q.answer()
    plan_key = q.data.replace("paymethod_auto_", "")
    plan = PLANS.get(plan_key)
    if not plan:
        return
    upi = await db.get_setting("upi_id", UPI_ID)
    await _show_payment_qr(q.message, plan_key, plan, upi, paid_auto_kb(plan_key))


async def cb_ipaid(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    await q.answer()
    plan_key = q.data.replace("ipaid_", "")
    ctx.user_data["pending_plan"] = plan_key
    plan = PLANS.get(plan_key, {})
    await q.message.reply_text(
        f"✅ *Great! Almost done.*\n\n"
        f"{DIVIDER}\n"
        f"Plan: *{plan.get('label', plan_key)}* — ₹{plan.get('price', '')}\n"
        f"{DIVIDER}\n\n"
        "Please enter your *UTR number* (Transaction ID).\n"
        "It's usually 12 digits and found in your payment receipt.",
        parse_mode="Markdown",
    )
    return PAY_UTR


async def handle_utr(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    utr = update.message.text.strip()
    user_id = update.effective_user.id
    plan_key = ctx.user_data.get("pending_plan")
    plan = PLANS.get(plan_key, {})
    if not plan:
        await update.message.reply_text("⚠️ Session expired. Please select a plan again.", reply_markup=main_menu_kb())
        return ConversationHandler.END

    payment = await db.create_payment(user_id, plan_key, plan["price"])
    await db.update_payment(payment["id"], utr=utr)

    user = update.effective_user
    uname = f"@{user.username}" if user.username else "N/A"
    if ADMIN_TG_ID:
        try:
            await ctx.bot.send_message(
                chat_id=ADMIN_TG_ID,
                text=(
                    f"🔔 *New Payment — Admin Approval*\n\n"
                    f"─────────────────────\n"
                    f"👤 User: `{user.id}` | {uname}\n"
                    f"📦 Plan: *{plan['label']}*\n"
                    f"💰 Amount: ₹{plan['price']}\n"
                    f"🔖 UTR: `{utr}`\n"
                    f"─────────────────────\n\n"
                    f"Open your admin bot to approve or reject."
                ),
                parse_mode="Markdown",
            )
        except Exception:
            pass

    support = await db.get_setting("support_username", ADMIN_USERNAME)
    await update.message.reply_text(
        f"🎉 *Payment Submitted!*\n\n"
        f"{DIVIDER}\n"
        f"📦 Plan: *{plan['label']}*\n"
        f"💰 Amount: ₹{plan['price']}\n"
        f"🔖 UTR: `{utr}`\n"
        f"⏳ Status: Pending Review\n"
        f"{DIVIDER}\n\n"
        f"The admin will review and approve your payment shortly.\n"
        f"You'll receive a notification the moment it's approved! 🚀\n\n"
        f"💬 Support: @{support}",
        parse_mode="Markdown",
        reply_markup=main_menu_kb(),
    )
    return ConversationHandler.END


async def cancel_addaccount(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    await update.effective_message.reply_text("Cancelled.", reply_markup=main_menu_kb())
    return ConversationHandler.END


# ── Auto Pay conversation ─────────────────────────────────────────────────────
async def cb_ipaid_auto(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    await q.answer()
    plan_key = q.data.replace("ipaid_auto_", "")
    ctx.user_data["auto_pending_plan"] = plan_key
    plan = PLANS.get(plan_key, {})
    await q.message.reply_text(
        f"⚡ *Auto Verification — Almost Done!*\n\n"
        f"{DIVIDER}\n"
        f"Plan: *{plan.get('label', plan_key)}* — ₹{plan.get('price', '')}\n"
        f"{DIVIDER}\n\n"
        "Please enter your *UTR number* (Transaction ID).\n"
        "It is usually 12 digits and can be found in your FamPay payment receipt.\n\n"
        "_The bot will automatically verify your payment via Gmail._",
        parse_mode="Markdown",
    )
    return PAY_UTR_AUTO


async def handle_utr_auto(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    utr = update.message.text.strip()
    user_id = update.effective_user.id
    plan_key = ctx.user_data.get("auto_pending_plan")
    plan = PLANS.get(plan_key, {})
    if not plan:
        await update.message.reply_text(
            "⚠️ Session expired. Please select a plan again.",
            reply_markup=main_menu_kb(),
        )
        return ConversationHandler.END

    hold_msg = await update.message.reply_text(
        f"⏳ *Please hold…*\n\n"
        f"{DIVIDER}\n"
        f"🔖 UTR: `{utr}`\n"
        f"💰 Amount: ₹{plan['price']}\n"
        f"{DIVIDER}\n\n"
        "_Checking your FamPay payment via Gmail. This takes a few seconds…_",
        parse_mode="Markdown",
    )

    matched = await asyncio.get_event_loop().run_in_executor(
        None, gmail_checker.check_fampay_payment, utr, plan["price"]
    )

    if matched:
        await db.set_premium(user_id, plan_key, plan["days"])
        await db.increment_plans(user_id)
        support = await db.get_setting("support_username", ADMIN_USERNAME)
        await hold_msg.edit_text(
            f"✅ *Payment Verified & Premium Activated!*\n\n"
            f"{DIVIDER}\n"
            f"📦 Plan: *{plan['label']}*\n"
            f"💰 Amount: ₹{plan['price']}\n"
            f"🔖 UTR: `{utr}`\n"
            f"⏳ Duration: *{plan['days']} day(s)*\n"
            f"{DIVIDER}\n\n"
            "🚀 Your premium is now active — enjoy unlimited DMs!\n\n"
            f"💬 Support: @{support}",
            parse_mode="Markdown",
            reply_markup=main_menu_kb(),
        )
    else:
        payment = await db.create_payment(user_id, plan_key, plan["price"])
        await db.update_payment(payment["id"], utr=utr)
        user = update.effective_user
        uname = f"@{user.username}" if user.username else "N/A"
        if ADMIN_TG_ID:
            try:
                await ctx.bot.send_message(
                    chat_id=ADMIN_TG_ID,
                    text=(
                        f"🔔 *New Payment — Auto-Verify Failed*\n\n"
                        f"─────────────────────\n"
                        f"👤 User: `{user.id}` | {uname}\n"
                        f"📦 Plan: *{plan['label']}*\n"
                        f"💰 Amount: ₹{plan['price']}\n"
                        f"🔖 UTR: `{utr}`\n"
                        f"─────────────────────\n\n"
                        f"Auto-verification could not confirm this payment.\n"
                        f"Open your admin bot to approve or reject."
                    ),
                    parse_mode="Markdown",
                )
            except Exception:
                pass
        support = await db.get_setting("support_username", ADMIN_USERNAME)
        retry_kb = InlineKeyboardMarkup([
            [InlineKeyboardButton("🔄 Retry Auto-Verify", callback_data=f"autopay_retry_{plan_key}|{utr}")],
            [InlineKeyboardButton("🏠 Back to Menu", callback_data="cb_back")],
        ])
        await hold_msg.edit_text(
            f"⚠️ *Payment Not Showing*\n\n"
            f"{DIVIDER}\n"
            f"📦 Plan: *{plan['label']}*\n"
            f"💰 Amount: ₹{plan['price']}\n"
            f"🔖 UTR: `{utr}`\n"
            f"{DIVIDER}\n\n"
            "Your payment is not showing. Please contact the admin or retry after 1–2 minutes.\n\n"
            f"💬 Support: @{support}",
            parse_mode="Markdown",
            reply_markup=retry_kb,
        )

    return ConversationHandler.END


# ── Retry Auto-Verify ─────────────────────────────────────────────────────────
async def cb_autopay_retry(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    await q.answer("Retrying verification…", show_alert=False)
    user_id = update.effective_user.id

    raw = q.data.replace("autopay_retry_", "")
    try:
        plan_key, utr = raw.split("|", 1)
    except ValueError:
        await q.message.reply_text("⚠️ Could not retry. Please try again from the menu.", reply_markup=main_menu_kb())
        return

    plan = PLANS.get(plan_key)
    if not plan:
        await q.message.reply_text("⚠️ Plan not found.", reply_markup=main_menu_kb())
        return

    await q.message.edit_text(
        f"⏳ *Retrying verification…*\n\n"
        f"{DIVIDER}\n"
        f"🔖 UTR: `{utr}`\n"
        f"💰 Amount: ₹{plan['price']}\n"
        f"{DIVIDER}\n\n"
        "_Checking your FamPay payment via Gmail again…_",
        parse_mode="Markdown",
    )

    matched = await asyncio.get_event_loop().run_in_executor(
        None, gmail_checker.check_fampay_payment, utr, plan["price"]
    )

    if matched:
        await db.set_premium(user_id, plan_key, plan["days"])
        await db.increment_plans(user_id)
        support = await db.get_setting("support_username", ADMIN_USERNAME)
        await q.message.edit_text(
            f"✅ *Payment Verified & Premium Activated!*\n\n"
            f"{DIVIDER}\n"
            f"📦 Plan: *{plan['label']}*\n"
            f"💰 Amount: ₹{plan['price']}\n"
            f"🔖 UTR: `{utr}`\n"
            f"⏳ Duration: *{plan['days']} day(s)*\n"
            f"{DIVIDER}\n\n"
            "🚀 Your premium is now active — enjoy unlimited DMs!\n\n"
            f"💬 Support: @{support}",
            parse_mode="Markdown",
            reply_markup=main_menu_kb(),
        )
    else:
        support = await db.get_setting("support_username", ADMIN_USERNAME)
        retry_kb = InlineKeyboardMarkup([
            [InlineKeyboardButton("🔄 Retry Again", callback_data=f"autopay_retry_{plan_key}|{utr}")],
            [InlineKeyboardButton("🏠 Back to Menu", callback_data="cb_back")],
        ])
        await q.message.edit_text(
            f"⚠️ *Payment Not Showing*\n\n"
            f"{DIVIDER}\n"
            f"📦 Plan: *{plan['label']}*\n"
            f"💰 Amount: ₹{plan['price']}\n"
            f"🔖 UTR: `{utr}`\n"
            f"{DIVIDER}\n\n"
            "Your payment is not showing. Please contact the admin or retry after 1–2 minutes.\n\n"
            f"💬 Support: @{support}",
            parse_mode="Markdown",
            reply_markup=retry_kb,
        )


async def cancel_autopay(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    await update.effective_message.reply_text("Cancelled.", reply_markup=main_menu_kb())
    return ConversationHandler.END


# ── Campaign ──────────────────────────────────────────────────────────────────
async def cb_campaign(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    await q.answer()
    user_id = update.effective_user.id

    if not await ensure_account(update):
        return
    if not await ensure_not_banned(update):
        return

    msgs = await db.get_user_messages(user_id)
    if not msgs:
        await q.message.reply_text(
            f"✉️ *No Message Set*\n\n"
            f"{DIVIDER}\n"
            "You haven't set a campaign message yet.\n\n"
            "Tap *Set Message* first, then start your campaign.",
            parse_mode="Markdown",
            reply_markup=InlineKeyboardMarkup([
                [InlineKeyboardButton("✉️ Set Message Now", callback_data="cb_setmsg")],
                [InlineKeyboardButton("🔙 Back", callback_data="cb_back")],
            ]),
        )
        return

    is_premium = await db.check_premium_active(user_id)
    stats = await db.get_stats(user_id) or {}
    already_sent = stats.get("total_sent", 0)

    if not is_premium and already_sent >= FREE_DM_LIMIT:
        await q.message.reply_text(
            f"🚫 *Free Limit Reached*\n\n"
            f"{DIVIDER}\n"
            f"You've used all *{FREE_DM_LIMIT}* free sends.\n\n"
            "Upgrade to *VIP Premium* for unlimited sending! 👑",
            parse_mode="Markdown",
            reply_markup=InlineKeyboardMarkup([
                [InlineKeyboardButton("👑 Go VIP Premium", callback_data="cb_premium")],
                [InlineKeyboardButton("🔙 Back", callback_data="cb_back")],
            ]),
        )
        return

    camp = await db.get_campaign(user_id)
    if camp and camp["status"] == "running":
        pct = round(100 * camp["sent"] / camp["total"]) if camp["total"] else 0
        bar = _build_progress_bar(camp["sent"], camp["total"])
        await q.message.reply_text(
            f"⚠️ *Campaign Already Running*\n\n"
            f"{DIVIDER}\n"
            f"`[{bar}]` {pct}%\n"
            f"📨 Sent: `{camp['sent']}` / `{camp['total']}`\n"
            f"{DIVIDER}\n",
            parse_mode="Markdown",
            reply_markup=_stop_kb(),
        )
        return

    bar = _build_progress_bar(0, 0)
    init_text = (
        f"🚀 *Campaign Launched!*\n\n"
        f"{DIVIDER}\n"
        f"`[{bar}]` 0%\n"
        f"📨 Sent: `0 / …`\n"
        f"📍 Last: —\n"
        f"{DIVIDER}"
    )
    prog_msg = await q.message.reply_text(init_text, parse_mode="Markdown", reply_markup=_stop_kb())
    _progress_msg_ids[user_id] = prog_msg.message_id
    _progress_last_edit[user_id] = time.monotonic()
    _campaign_start_times[user_id] = time.monotonic()

    async def on_progress(uid, sent, total, label):
        try:
            now = time.monotonic()
            if sent not in (0, total) and now - _progress_last_edit.get(uid, 0) < 2.0:
                return
            _progress_last_edit[uid] = now
            msg_id = _progress_msg_ids.get(uid)
            if not msg_id:
                return
            bar = _build_progress_bar(sent, total)
            pct = round(100 * sent / total) if total else 0
            last = label or "—"
            elapsed = now - _campaign_start_times.get(uid, now)
            speed = sent / max(elapsed, 1)
            text = (
                f"🚀 *Campaign Running…*\n\n"
                f"{DIVIDER}\n"
                f"`[{bar}]` {pct}%\n"
                f"📨 Sent: `{sent:,}` / `{total:,}`\n"
                f"⚡ Speed: `{speed:.1f}` msg/sec\n"
                f"📍 Last: {last}\n"
                f"{DIVIDER}"
            )
            await ctx.bot.edit_message_text(
                chat_id=uid, message_id=msg_id,
                text=text, parse_mode="Markdown", reply_markup=_stop_kb(),
            )
        except Exception:
            pass

    async def on_done(uid, error):
        try:
            msg_id = _progress_msg_ids.pop(uid, None)
            _progress_last_edit.pop(uid, None)
            _campaign_start_times.pop(uid, None)

            if error == "free_limit":
                done_text = (
                    f"🚫 *Free Limit Reached!*\n\n"
                    f"{DIVIDER}\n"
                    f"You've used all {FREE_DM_LIMIT} free sends.\n"
                    "Upgrade to VIP Premium for unlimited sending! 👑"
                )
                kb = InlineKeyboardMarkup([[InlineKeyboardButton("👑 Go VIP Premium", callback_data="cb_premium")]])
                if msg_id:
                    await ctx.bot.edit_message_text(chat_id=uid, message_id=msg_id, text=done_text, parse_mode="Markdown", reply_markup=kb)
                else:
                    await ctx.bot.send_message(chat_id=uid, text=done_text, parse_mode="Markdown", reply_markup=kb)

            elif error == "stopped":
                camp = await db.get_campaign(uid)
                sent = camp["sent"] if camp else 0
                done_text = (
                    f"⛔ *Campaign Stopped*\n\n"
                    f"{DIVIDER}\n"
                    f"Messages sent before stopping: `{sent:,}`"
                )
                if msg_id:
                    await ctx.bot.edit_message_text(chat_id=uid, message_id=msg_id, text=done_text, parse_mode="Markdown", reply_markup=main_menu_kb())
                else:
                    await ctx.bot.send_message(chat_id=uid, text=done_text, parse_mode="Markdown", reply_markup=main_menu_kb())

            elif error:
                done_text = f"❌ *Campaign Error*\n\n`{error}`"
                if msg_id:
                    await ctx.bot.edit_message_text(chat_id=uid, message_id=msg_id, text=done_text, parse_mode="Markdown", reply_markup=main_menu_kb())
                else:
                    await ctx.bot.send_message(chat_id=uid, text=done_text, parse_mode="Markdown", reply_markup=main_menu_kb())

            else:
                camp = await db.get_campaign(uid)
                total = camp["total"] if camp else 0
                sent = camp["sent"] if camp else 0
                bar = _build_progress_bar(sent, total)
                done_text = (
                    f"✅ *Campaign Complete!*\n\n"
                    f"{DIVIDER}\n"
                    f"`[{bar}]` 100%\n"
                    f"📨 Sent to *{sent:,}* DMs\n"
                    f"🎯 Out of *{total:,}* total contacts\n"
                    f"{DIVIDER}\n\n"
                    "Great job! 🚀 Start another campaign anytime."
                )
                if msg_id:
                    await ctx.bot.edit_message_text(chat_id=uid, message_id=msg_id, text=done_text, parse_mode="Markdown", reply_markup=main_menu_kb())
                else:
                    await ctx.bot.send_message(chat_id=uid, text=done_text, parse_mode="Markdown", reply_markup=main_menu_kb())
        except Exception:
            pass

    await userbot.start_campaign(user_id, msgs, on_progress, on_done)


# ── Stop Campaign ─────────────────────────────────────────────────────────────
async def cb_stop_campaign(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    await q.answer("Stopping…", show_alert=False)
    user_id = update.effective_user.id
    await userbot.cancel_campaign(user_id)
    msg_id = _progress_msg_ids.pop(user_id, None)
    _progress_last_edit.pop(user_id, None)
    camp = await db.get_campaign(user_id)
    sent = camp["sent"] if camp else 0
    text = (
        f"⛔ *Campaign Stopped*\n\n"
        f"{DIVIDER}\n"
        f"📨 Messages sent before stopping: `{sent:,}`"
    )
    try:
        if msg_id:
            await q.message.edit_text(text, parse_mode="Markdown", reply_markup=main_menu_kb())
        else:
            await q.message.reply_text(text, parse_mode="Markdown", reply_markup=main_menu_kb())
    except Exception:
        pass


# ── Set Message conversation ──────────────────────────────────────────────────
async def cb_setmsg(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    await q.answer()

    if not await ensure_account(update):
        return

    ctx.user_data["msg_count"] = 0
    user_id = update.effective_user.id
    await db.clear_messages(user_id)

    await q.message.reply_text(
        f"✉️ *COMPOSE CAMPAIGN MESSAGE*\n"
        f"{DIVIDER}\n\n"
        "Send your *text*, *link*, or *image* now.\n\n"
        "💡 *Tips:*\n"
        "• You can add multiple messages — each gets sent separately\n"
        "• Mix text and images freely\n"
        "• Keep it concise for better response rates\n\n"
        f"{DIVIDER}\n"
        "Send your first message 👇",
        parse_mode="Markdown",
        reply_markup=ReplyKeyboardRemove(),
    )
    return SET_MSG_COLLECT


async def handle_set_msg(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    count = ctx.user_data.get("msg_count", 0) + 1
    ctx.user_data["msg_count"] = count

    msg = update.message
    if msg.photo:
        photo = msg.photo[-1]
        file = await ctx.bot.get_file(photo.file_id)
        path = os.path.join("data", f"media_{user_id}_{count}.jpg")
        await file.download_to_drive(path)
        await db.add_message(user_id, content=msg.caption or "", media_path=path, media_type="photo")
        type_label = "📸 Image"
    elif msg.document:
        file = await ctx.bot.get_file(msg.document.file_id)
        path = os.path.join("data", f"media_{user_id}_{count}_{msg.document.file_name}")
        await file.download_to_drive(path)
        await db.add_message(user_id, content=msg.caption or "", media_path=path, media_type="document")
        type_label = "📎 File"
    else:
        await db.add_message(user_id, content=msg.text or "")
        type_label = "💬 Text"

    await update.message.reply_text(
        f"✅ *{type_label} saved! ({count} total)*\n\n"
        "Send another message to add more,\n"
        "or tap *Done* to finish.",
        parse_mode="Markdown",
        reply_markup=done_kb(count),
    )
    return SET_MSG_COLLECT


async def handle_msg_done(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    await q.answer()
    count = ctx.user_data.get("msg_count", 0)
    await q.message.reply_text(
        f"🎯 *{count} message(s) ready!*\n\n"
        f"{DIVIDER}\n"
        "Your campaign message is set.\n\n"
        "Tap *Start Mass DM Campaign* to send them to all your contacts! 🚀",
        parse_mode="Markdown",
        reply_markup=InlineKeyboardMarkup([
            [InlineKeyboardButton("🚀 Start Campaign Now", callback_data="cb_campaign")],
            [InlineKeyboardButton("📋 Preview Messages", callback_data="cb_previewmsg")],
            [InlineKeyboardButton("🔙 Back to Menu", callback_data="cb_back")],
        ]),
    )
    ctx.user_data["msg_count"] = 0
    return ConversationHandler.END


async def cancel_setmsg(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    await update.effective_message.reply_text("Cancelled.", reply_markup=main_menu_kb())
    return ConversationHandler.END


# ── Add Account conversation ──────────────────────────────────────────────────
async def cb_addaccount(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    await q.answer()
    user_id = update.effective_user.id
    acc = await db.get_account(user_id)
    if acc:
        await q.message.reply_text(
            f"✅ *Account Already Linked*\n\n"
            f"{DIVIDER}\n"
            f"📱 Phone: `{acc['phone']}`\n\n"
            "Use *Remove Account* first if you want to switch accounts.",
            parse_mode="Markdown",
            reply_markup=back_kb(),
        )
        return ConversationHandler.END

    await q.message.reply_text(
        f"➕ *ADD YOUR TELEGRAM ACCOUNT*\n"
        f"{DIVIDER}\n\n"
        "*Step 1 of 3 — Phone Number*\n\n"
        "Enter your phone number with country code:\n"
        "Example: `+91XXXXXXXXXX`\n\n"
        "🔒 _Your account is only used to send DMs — we never access personal data._",
        parse_mode="Markdown",
        reply_markup=ReplyKeyboardRemove(),
    )
    return ADD_PHONE


async def handle_add_phone(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    phone = update.message.text.strip()
    user_id = update.effective_user.id

    if not phone.startswith("+"):
        await update.message.reply_text(
            "⚠️ Include country code. Example: `+91XXXXXXXXXX`",
            parse_mode="Markdown",
        )
        return ADD_PHONE

    await update.message.reply_text(
        f"📲 *Sending OTP to {phone}…*\n\n"
        "_Please wait a moment…_",
        parse_mode="Markdown",
    )
    try:
        phone_code_hash = await userbot.send_code(user_id, phone)
    except Exception as ex:
        await update.message.reply_text(
            f"❌ *Failed to Send OTP*\n\n"
            f"{DIVIDER}\n"
            f"Error: `{ex}`\n\n"
            "Please double-check your number and try again.\n"
            "Make sure your API credentials are correct.",
            parse_mode="Markdown",
            reply_markup=main_menu_kb(),
        )
        return ConversationHandler.END

    ctx.user_data["phone"] = phone
    ctx.user_data["phone_code_hash"] = phone_code_hash
    await db.upsert_user(user_id, phone=phone, phone_code_hash=phone_code_hash, state="code")

    await update.message.reply_text(
        f"✅ *OTP Sent to {phone}!*\n\n"
        f"{DIVIDER}\n"
        "*Step 2 of 3 — Enter OTP*\n\n"
        "Check your Telegram app for the code.\n"
        "Enter it below (with or without spaces):\n"
        "Example: `1 2 3 4 5` or `12345`",
        parse_mode="Markdown",
    )
    return ADD_CODE


async def handle_add_code(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    code = update.message.text.strip().replace(" ", "")
    user_id = update.effective_user.id
    phone = ctx.user_data.get("phone")
    phone_code_hash = ctx.user_data.get("phone_code_hash")

    try:
        await userbot.sign_in(user_id, phone, code, phone_code_hash)
        await db.add_account(user_id, phone)
        await db.upsert_user(user_id, state="idle")
        stats = await db.get_stats(user_id) or {}
        await update.message.reply_text(
            f"🎉 *Account Added Successfully!*\n\n"
            f"{DIVIDER}\n"
            f"📱 Phone: `{phone}`\n"
            f"🆓 Free sends available: *{FREE_DM_LIMIT}*\n"
            f"{DIVIDER}\n\n"
            "You're all set! Tap *Set Message* to compose your first campaign. 🚀",
            parse_mode="Markdown",
            reply_markup=main_menu_kb(),
        )
        return ConversationHandler.END
    except Exception as ex:
        if "password" in str(ex).lower() or "2fa" in str(ex).lower() or "SessionPasswordNeeded" in str(ex):
            ctx.user_data["code"] = code
            await update.message.reply_text(
                f"🔐 *2FA Password Required*\n\n"
                f"{DIVIDER}\n"
                "*Step 3 of 3 — Two-Factor Authentication*\n\n"
                "Your account has 2FA enabled.\n"
                "Enter your Telegram 2FA password:",
                parse_mode="Markdown",
            )
            return ADD_2FA
        await update.message.reply_text(
            f"❌ *Invalid OTP*\n\n"
            f"{DIVIDER}\n"
            f"Error: `{ex}`\n\n"
            "Please try again with the correct code.",
            parse_mode="Markdown",
            reply_markup=main_menu_kb(),
        )
        return ConversationHandler.END


async def handle_add_2fa(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    password = update.message.text.strip()
    user_id = update.effective_user.id
    phone = ctx.user_data.get("phone")

    try:
        await userbot.sign_in_2fa(user_id, password)
        await db.add_account(user_id, phone)
        await db.upsert_user(user_id, state="idle")
        await update.message.reply_text(
            f"🎉 *Account Added Successfully!*\n\n"
            f"{DIVIDER}\n"
            f"📱 Phone: `{phone}`\n"
            f"🔐 2FA: ✅ Verified\n"
            f"🆓 Free sends: *{FREE_DM_LIMIT}*\n"
            f"{DIVIDER}\n\n"
            "You're all set! 🚀",
            parse_mode="Markdown",
            reply_markup=main_menu_kb(),
        )
    except Exception as ex:
        await update.message.reply_text(
            f"❌ *Wrong 2FA Password*\n\n"
            f"Error: `{ex}`\n\n"
            "Please try again.",
            parse_mode="Markdown",
            reply_markup=main_menu_kb(),
        )
    return ConversationHandler.END


# ── Gift Code ─────────────────────────────────────────────────────────────────
async def cb_giftcode(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    await q.answer()
    await q.message.reply_text(
        f"🎁 *REDEEM GIFT CODE*\n"
        f"{DIVIDER}\n\n"
        "Enter your gift code below:\n"
        "Example: `A1B2C3D4`\n\n"
        "_Gift codes grant free premium days instantly._",
        parse_mode="Markdown",
        reply_markup=ReplyKeyboardRemove(),
    )
    return GIFT_CODE_INPUT


async def handle_gift_code_input(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    code = update.message.text.strip().upper()

    row = await db.use_gift_code(code, user_id)
    if not row:
        await update.message.reply_text(
            f"❌ *Invalid or Fully Used Code*\n\n"
            f"{DIVIDER}\n"
            f"Code: `{code}`\n\n"
            "This code is either invalid or has reached its maximum number of uses.",
            parse_mode="Markdown",
            reply_markup=InlineKeyboardMarkup([
                [InlineKeyboardButton("🔄 Try Again", callback_data="cb_giftcode")],
                [InlineKeyboardButton("🔙 Back to Menu", callback_data="cb_back")],
            ]),
        )
        return ConversationHandler.END

    days = row["days"]
    label = "Unlimited (Lifetime)" if days >= 999 else f"{days} day(s)"
    await db.set_premium(user_id, f"gift_{days}d", days)
    await db.increment_plans(user_id)

    await update.message.reply_text(
        f"🎉 *Gift Code Redeemed!*\n\n"
        f"{DIVIDER}\n"
        f"✅ Code: `{code}`\n"
        f"👑 Premium: *{label}*\n"
        f"{DIVIDER}\n\n"
        "Your premium is now active. Enjoy unlimited DMs! 🚀",
        parse_mode="Markdown",
        reply_markup=main_menu_kb(),
    )
    return ConversationHandler.END


async def cancel_giftcode(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    await update.effective_message.reply_text("Cancelled.", reply_markup=main_menu_kb())
    return ConversationHandler.END


# ── Accept Pending Join Requests ──────────────────────────────────────────────
async def cb_acceptpending(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    await q.answer()

    if not await ensure_account(update):
        return
    if not await ensure_not_banned(update):
        return

    user_id = update.effective_user.id
    is_premium = await db.check_premium_active(user_id)
    limit_text = "Unlimited" if is_premium else f"{FREE_ACCEPT_LIMIT}"

    await q.message.reply_text(
        f"✅ *ACCEPT PENDING JOIN REQUESTS*\n\n"
        f"{DIVIDER}\n"
        f"💎 Your limit: *{limit_text} requests per use*\n"
        f"{DIVIDER}\n\n"
        "Send the channel @username or t.me link:\n"
        "Example: `@MyChannel` or `https://t.me/MyChannel`",
        parse_mode="Markdown",
        reply_markup=InlineKeyboardMarkup([
            [InlineKeyboardButton("🔙 Cancel", callback_data="cb_back")]
        ]),
    )
    return AP_CHANNEL_INPUT


async def handle_ap_channel(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    text = update.message.text.strip()

    # Normalise to @username
    channel = text
    if "t.me/" in text:
        channel = "@" + text.split("t.me/")[-1].rstrip("/").lstrip("+")
    elif not text.startswith("@"):
        channel = "@" + text

    ctx.user_data["ap_channel"] = channel

    wait_msg = await update.message.reply_text(
        f"⏳ Fetching pending requests for `{channel}`…",
        parse_mode="Markdown",
    )

    try:
        users, total = await userbot.get_pending_join_requests(user_id, channel)
    except Exception as ex:
        await wait_msg.edit_text(
            f"❌ *Could Not Fetch Requests*\n\n"
            f"{DIVIDER}\n"
            f"Error: `{ex}`\n\n"
            "Make sure:\n"
            "• The channel username is correct\n"
            "• Your linked account is an admin of that channel\n"
            "• Join requests are enabled in the channel settings",
            parse_mode="Markdown",
            reply_markup=back_kb(),
        )
        return ConversationHandler.END

    if total == 0:
        await wait_msg.edit_text(
            f"ℹ️ *No Pending Requests*\n\n"
            f"{DIVIDER}\n"
            f"Channel: `{channel}`\n"
            f"Pending: *0*\n\n"
            "There are no pending join requests to accept right now.",
            parse_mode="Markdown",
            reply_markup=back_kb(),
        )
        return ConversationHandler.END

    is_premium = await db.check_premium_active(user_id)
    max_allowed = 999_999 if is_premium else FREE_ACCEPT_LIMIT
    ctx.user_data["ap_total"] = total
    ctx.user_data["ap_max"] = max_allowed

    cap = min(total, max_allowed)
    plan_note = (
        ""
        if is_premium
        else f"\n\n⚠️ Free plan: max *{FREE_ACCEPT_LIMIT}* per use. Upgrade for unlimited 👑"
    )

    await wait_msg.edit_text(
        f"📋 *Pending Requests Found!*\n\n"
        f"{DIVIDER}\n"
        f"📣 Channel: `{channel}`\n"
        f"👥 Total Pending: *{total:,}*\n"
        f"💎 Your Limit: *{'Unlimited' if is_premium else FREE_ACCEPT_LIMIT}*\n"
        f"{DIVIDER}\n\n"
        f"How many requests do you want to accept?\n"
        f"Send a number between 1 and {cap:,}:{plan_note}",
        parse_mode="Markdown",
        reply_markup=InlineKeyboardMarkup([
            [InlineKeyboardButton("🔙 Cancel", callback_data="cb_back")]
        ]),
    )
    return AP_COUNT_INPUT


async def handle_ap_count(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    text = update.message.text.strip()
    channel = ctx.user_data.get("ap_channel", "")
    total = ctx.user_data.get("ap_total", 0)
    max_allowed = ctx.user_data.get("ap_max", FREE_ACCEPT_LIMIT)

    try:
        count = int(text)
        if count <= 0:
            raise ValueError
    except ValueError:
        await update.message.reply_text(
            "⚠️ Please send a valid number, e.g. `50`.",
            parse_mode="Markdown",
        )
        return AP_COUNT_INPUT

    is_premium = await db.check_premium_active(user_id)

    if count > max_allowed and not is_premium:
        await update.message.reply_text(
            f"🚫 *Free Plan Limit*\n\n"
            f"{DIVIDER}\n"
            f"You can accept up to *{FREE_ACCEPT_LIMIT}* requests on the free plan.\n\n"
            "Upgrade to *VIP Premium* for unlimited! 👑",
            parse_mode="Markdown",
            reply_markup=InlineKeyboardMarkup([
                [InlineKeyboardButton("👑 Go VIP Premium", callback_data="cb_premium")],
                [InlineKeyboardButton("🔙 Back to Menu", callback_data="cb_back")],
            ]),
        )
        return ConversationHandler.END

    count = min(count, total, max_allowed)

    wait_msg = await update.message.reply_text(
        f"⏳ *Accepting {count:,} requests…*\n\n"
        "_Please wait, this may take a moment._",
        parse_mode="Markdown",
    )

    try:
        accepted, _ = await userbot.accept_join_requests(user_id, channel, count)
    except Exception as ex:
        await wait_msg.edit_text(
            f"❌ *Error*\n\n"
            f"{DIVIDER}\n"
            f"`{ex}`",
            parse_mode="Markdown",
            reply_markup=back_kb(),
        )
        return ConversationHandler.END

    skipped = total - count
    await wait_msg.edit_text(
        f"✅ *Done — Requests Accepted!*\n\n"
        f"{DIVIDER}\n"
        f"📣 Channel: `{channel}`\n"
        f"✅ Accepted: *{accepted:,}*\n"
        f"⏭ Skipped: *{skipped:,}*\n"
        f"👥 Total Pending Was: *{total:,}*\n"
        f"{DIVIDER}\n\n"
        "All done! 🚀",
        parse_mode="Markdown",
        reply_markup=main_menu_kb(),
    )
    return ConversationHandler.END


async def cancel_acceptpending(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    await update.effective_message.reply_text("Cancelled.", reply_markup=main_menu_kb())
    return ConversationHandler.END


# ── Remove Account ────────────────────────────────────────────────────────────
async def cb_removeaccount(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    await q.answer()
    user_id = update.effective_user.id
    acc = await db.get_account(user_id)
    if not acc:
        await q.message.reply_text(
            "ℹ️ No account linked to remove.",
            reply_markup=back_kb(),
        )
        return

    await q.message.reply_text(
        f"⚠️ *Remove Account*\n\n"
        f"{DIVIDER}\n"
        f"📱 Phone: `{acc['phone']}`\n\n"
        "This will log out your Telegram account from this bot.\n"
        "Your session file will be deleted.",
        parse_mode="Markdown",
        reply_markup=InlineKeyboardMarkup([
            [InlineKeyboardButton("🗑 Yes, Remove Account", callback_data="cb_removeaccount_confirm")],
            [InlineKeyboardButton("🔙 Cancel", callback_data="cb_back")],
        ]),
    )


async def cb_removeaccount_confirm(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    await q.answer()
    user_id = update.effective_user.id
    await userbot.logout_user(user_id)
    await db.remove_account(user_id)
    await q.message.reply_text(
        f"✅ *Account Removed*\n\n"
        f"{DIVIDER}\n"
        "Your Telegram account has been unlinked.\n"
        "Tap *Add Account* to link a different account.",
        parse_mode="Markdown",
        reply_markup=main_menu_kb(),
    )


# ── App setup ─────────────────────────────────────────────────────────────────
def build_app():
    app = Application.builder().token(BOT_TOKEN).build()

    add_acc_conv = ConversationHandler(
        entry_points=[CallbackQueryHandler(cb_addaccount, pattern="^cb_addaccount$")],
        states={
            ADD_PHONE: [MessageHandler(filters.TEXT & ~filters.COMMAND, handle_add_phone)],
            ADD_CODE:  [MessageHandler(filters.TEXT & ~filters.COMMAND, handle_add_code)],
            ADD_2FA:   [MessageHandler(filters.TEXT & ~filters.COMMAND, handle_add_2fa)],
        },
        fallbacks=[CommandHandler("cancel", cancel_addaccount)],
        allow_reentry=True, per_message=False,
    )
    setmsg_conv = ConversationHandler(
        entry_points=[CallbackQueryHandler(cb_setmsg, pattern="^cb_setmsg$")],
        states={
            SET_MSG_COLLECT: [
                CallbackQueryHandler(handle_msg_done, pattern="^msg_done$"),
                CallbackQueryHandler(cb_back, pattern="^cb_back$"),
                MessageHandler(filters.ALL & ~filters.COMMAND, handle_set_msg),
            ],
        },
        fallbacks=[CommandHandler("cancel", cancel_setmsg)],
        allow_reentry=True, per_message=False,
    )
    payment_conv = ConversationHandler(
        entry_points=[CallbackQueryHandler(cb_ipaid, pattern="^ipaid_(?!auto_)")],
        states={
            PAY_UTR: [MessageHandler(filters.TEXT & ~filters.COMMAND, handle_utr)],
        },
        fallbacks=[CommandHandler("cancel", cancel_addaccount)],
        allow_reentry=True, per_message=False,
    )
    payment_auto_conv = ConversationHandler(
        entry_points=[CallbackQueryHandler(cb_ipaid_auto, pattern="^ipaid_auto_")],
        states={
            PAY_UTR_AUTO: [MessageHandler(filters.TEXT & ~filters.COMMAND, handle_utr_auto)],
        },
        fallbacks=[CommandHandler("cancel", cancel_autopay)],
        allow_reentry=True, per_message=False,
    )
    giftcode_conv = ConversationHandler(
        entry_points=[CallbackQueryHandler(cb_giftcode, pattern="^cb_giftcode$")],
        states={
            GIFT_CODE_INPUT: [MessageHandler(filters.TEXT & ~filters.COMMAND, handle_gift_code_input)],
        },
        fallbacks=[
            CommandHandler("cancel", cancel_giftcode),
            CallbackQueryHandler(cancel_giftcode, pattern="^cb_back$"),
        ],
        allow_reentry=True, per_message=False,
    )

    accept_pending_conv = ConversationHandler(
        entry_points=[CallbackQueryHandler(cb_acceptpending, pattern="^cb_acceptpending$")],
        states={
            AP_CHANNEL_INPUT: [MessageHandler(filters.TEXT & ~filters.COMMAND, handle_ap_channel)],
            AP_COUNT_INPUT:   [MessageHandler(filters.TEXT & ~filters.COMMAND, handle_ap_count)],
        },
        fallbacks=[
            CommandHandler("cancel", cancel_acceptpending),
            CallbackQueryHandler(cancel_acceptpending, pattern="^cb_back$"),
        ],
        allow_reentry=True, per_message=False,
    )

    app.add_handler(CommandHandler("start", cmd_start))
    app.add_handler(add_acc_conv)
    app.add_handler(setmsg_conv)
    app.add_handler(payment_conv)
    app.add_handler(payment_auto_conv)
    app.add_handler(giftcode_conv)
    app.add_handler(accept_pending_conv)
    app.add_handler(CallbackQueryHandler(cb_back, pattern="^cb_back$"))
    app.add_handler(CallbackQueryHandler(cb_tutorial, pattern="^cb_tutorial$"))
    app.add_handler(CallbackQueryHandler(cb_myaccount, pattern="^cb_myaccount$"))
    app.add_handler(CallbackQueryHandler(cb_stats, pattern="^cb_stats$"))
    app.add_handler(CallbackQueryHandler(cb_previewmsg, pattern="^cb_previewmsg$"))
    app.add_handler(CallbackQueryHandler(cb_premium, pattern="^cb_premium$"))
    app.add_handler(CallbackQueryHandler(cb_plan, pattern="^plan_"))
    app.add_handler(CallbackQueryHandler(cb_paymethod_admin, pattern="^paymethod_admin_"))
    app.add_handler(CallbackQueryHandler(cb_paymethod_auto, pattern="^paymethod_auto_"))
    app.add_handler(CallbackQueryHandler(cb_autopay_retry, pattern="^autopay_retry_"))
    app.add_handler(CallbackQueryHandler(cb_check_joined, pattern="^cb_check_joined$"))
    app.add_handler(CallbackQueryHandler(cb_campaign, pattern="^cb_campaign$"))
    app.add_handler(CallbackQueryHandler(cb_stop_campaign, pattern="^cb_stop_campaign$"))
    app.add_handler(CallbackQueryHandler(cb_removeaccount, pattern="^cb_removeaccount$"))
    app.add_handler(CallbackQueryHandler(cb_removeaccount_confirm, pattern="^cb_removeaccount_confirm$"))

    return app
