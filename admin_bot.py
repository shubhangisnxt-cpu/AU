"""
Admin bot — fully advanced dashboard, settings panel, and management tools.
"""
import asyncio
import logging
import secrets
import warnings
from datetime import datetime, timezone

warnings.filterwarnings("ignore", category=UserWarning)

from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import (
    Application, CallbackQueryHandler, CommandHandler,
    MessageHandler, ContextTypes, ConversationHandler, filters,
)

import database as db
import bot as user_bot_module
from config import ADMIN_BOT_TOKEN, ADMIN_TG_ID, PLANS, ADMIN_USERNAME, UPI_ID

logger = logging.getLogger(__name__)

DIVIDER = "─" * 22

# ── States ────────────────────────────────────────────────────────────────────
(
    BAN_INPUT, UNBAN_INPUT,
    GIFT_DAYS_INPUT, GIFT_CODE_INPUT,
    BROADCAST_INPUT,
    MAINTENANCE_INPUT,
    EDIT_CHANNEL_ADD_INPUT,
    EDIT_SUPPORT_INPUT,
    EDIT_UPI_INPUT,
    EDIT_ADMIN_ADD_INPUT,
    EDIT_ADMIN_REMOVE_INPUT,
    EDIT_WELCOME_INPUT,
    USER_SEARCH_INPUT,
    GIFT_MAXUSES_INPUT,
    CUSTOM_BTN_LABEL_INPUT,
    CUSTOM_BTN_URL_INPUT,
) = range(16)


# ── Auth ──────────────────────────────────────────────────────────────────────
def is_primary_admin(user_id: int) -> bool:
    return ADMIN_TG_ID != 0 and user_id == ADMIN_TG_ID


async def admin_only(update: Update) -> bool:
    uid = update.effective_user.id
    if is_primary_admin(uid):
        return True
    if await db.is_extra_admin(uid):
        return True
    await update.effective_message.reply_text("🚫 *Unauthorised access.*", parse_mode="Markdown")
    return False


# ── Dashboard builder ─────────────────────────────────────────────────────────
async def _build_dashboard() -> str:
    users = await db.get_all_users()
    payments = await db.get_all_payments()
    approved = [p for p in payments if p["status"] == "approved"]
    pending = [p for p in payments if p["status"] == "pending"]
    banned = [u for u in users if u.get("is_banned")]
    revenue = sum(p["amount"] for p in approved)
    channels = await db.get_force_join_channels()
    admins = await db.get_extra_admins()

    alert = ""
    if pending:
        alert = f"\n🔔 *{len(pending)} payment(s) need your review!*"

    return (
        f"🛠 *ADMIN DASHBOARD*\n"
        f"{DIVIDER}\n"
        f"👥 Total Users: *{len(users)}*\n"
        f"🚫 Banned: *{len(banned)}*\n"
        f"👑 Extra Admins: *{len(admins)}*\n\n"
        f"💰 *PAYMENTS*\n"
        f"{DIVIDER}\n"
        f"✅ Approved: *{len(approved)}*\n"
        f"⏳ Pending: *{len(pending)}*\n"
        f"💵 Total Revenue: *₹{revenue:,}*\n\n"
        f"⚙️ *SETTINGS*\n"
        f"{DIVIDER}\n"
        f"📣 Force Channels: *{len(channels)}*\n"
        f"{alert}"
    )


# ── Keyboards ─────────────────────────────────────────────────────────────────
def admin_menu_kb():
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("👥 All Users", callback_data="a_users"),
         InlineKeyboardButton("🔍 Search User", callback_data="a_search")],
        [InlineKeyboardButton("🚫 Ban User", callback_data="a_ban"),
         InlineKeyboardButton("✅ Unban User", callback_data="a_unban")],
        [InlineKeyboardButton("🎁 Gift Code", callback_data="a_gift"),
         InlineKeyboardButton("📊 Revenue Stats", callback_data="a_revenue")],
        [InlineKeyboardButton("⏳ Pending Payments", callback_data="a_pending"),
         InlineKeyboardButton("💰 All Payments", callback_data="a_allpayments")],
        [InlineKeyboardButton("📢 Broadcast", callback_data="a_broadcast")],
        [InlineKeyboardButton("🔧 Maintenance Notice", callback_data="a_maintenance")],
        [InlineKeyboardButton("🔗 Custom Buttons", callback_data="a_custom_buttons")],
        [InlineKeyboardButton("⚙️ Edit / Settings", callback_data="a_edit")],
        [InlineKeyboardButton("🔄 Refresh Dashboard", callback_data="a_refresh")],
    ])


def back_kb():
    return InlineKeyboardMarkup([[InlineKeyboardButton("🔙 Back to Dashboard", callback_data="a_back")]])


def edit_menu_kb():
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("📣 Force Join Channels", callback_data="ae_channels")],
        [InlineKeyboardButton("👤 Support Username", callback_data="ae_support"),
         InlineKeyboardButton("💳 UPI ID", callback_data="ae_upi")],
        [InlineKeyboardButton("👑 Add Admin", callback_data="ae_admin_add"),
         InlineKeyboardButton("🗑 Remove Admin", callback_data="ae_admin_remove")],
        [InlineKeyboardButton("📋 View All Admins", callback_data="ae_admin_list")],
        [InlineKeyboardButton("📝 Edit Welcome Text", callback_data="ae_welcome")],
        [InlineKeyboardButton("🔙 Back", callback_data="a_back")],
    ])


def channels_menu_kb():
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("➕ Add Channel", callback_data="ae_channel_add")],
        [InlineKeyboardButton("➖ Remove Channel", callback_data="ae_channel_remove")],
        [InlineKeyboardButton("🔙 Back", callback_data="a_edit")],
    ])


def gift_days_kb():
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("⚡ 1 Day", callback_data="giftday_1"),
         InlineKeyboardButton("🔥 3 Days", callback_data="giftday_3")],
        [InlineKeyboardButton("💎 7 Days", callback_data="giftday_7"),
         InlineKeyboardButton("🏆 15 Days", callback_data="giftday_15")],
        [InlineKeyboardButton("👑 1 Month", callback_data="giftday_30"),
         InlineKeyboardButton("♾️ Unlimited", callback_data="giftday_999")],
        [InlineKeyboardButton("🔙 Cancel", callback_data="a_back")],
    ])


def payment_action_kb(payment_id):
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("✅ Approve", callback_data=f"pay_approve_{payment_id}"),
         InlineKeyboardButton("❌ Reject", callback_data=f"pay_reject_{payment_id}")],
        [InlineKeyboardButton("🔙 Back", callback_data="a_back")],
    ])


# ── /start — Live Dashboard ───────────────────────────────────────────────────
async def cmd_start(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if not await admin_only(update):
        return
    dash = await _build_dashboard()
    await update.message.reply_text(
        dash, parse_mode="Markdown", reply_markup=admin_menu_kb())


async def cb_back(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    await q.answer()
    dash = await _build_dashboard()
    await q.message.reply_text(
        dash, parse_mode="Markdown", reply_markup=admin_menu_kb())


async def cb_refresh(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    await q.answer("Refreshing…")
    if not await admin_only(update):
        return
    dash = await _build_dashboard()
    try:
        await q.message.edit_text(dash, parse_mode="Markdown", reply_markup=admin_menu_kb())
    except Exception:
        await q.message.reply_text(dash, parse_mode="Markdown", reply_markup=admin_menu_kb())


# ── Edit / Settings ───────────────────────────────────────────────────────────
async def cb_edit(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    await q.answer()
    if not await admin_only(update):
        return
    support = await db.get_setting("support_username", ADMIN_USERNAME)
    upi = await db.get_setting("upi_id", UPI_ID)
    channels = await db.get_force_join_channels()
    ch_text = ", ".join(f"@{c}" for c in channels) or "None"
    await q.message.reply_text(
        f"⚙️ *SETTINGS PANEL*\n"
        f"{DIVIDER}\n"
        f"📣 Force Channels: `{ch_text}`\n"
        f"👤 Support: @{support}\n"
        f"💳 UPI ID: `{upi}`\n"
        f"{DIVIDER}\n\n"
        "Select what to edit 👇",
        parse_mode="Markdown",
        reply_markup=edit_menu_kb(),
    )


# ── Force Join Channels ───────────────────────────────────────────────────────
async def cb_edit_channels(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    await q.answer()
    if not await admin_only(update):
        return
    channels = await db.get_force_join_channels()
    ch_text = "\n".join(f"  • @{c}" for c in channels) or "  None set yet."
    await q.message.reply_text(
        f"📣 *FORCE JOIN CHANNELS*\n"
        f"{DIVIDER}\n"
        f"Users must join these channels before using the bot:\n\n"
        f"{ch_text}\n\n"
        "Choose an action 👇",
        parse_mode="Markdown",
        reply_markup=channels_menu_kb(),
    )


async def cb_channel_add(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    await q.answer()
    if not await admin_only(update):
        return
    await q.message.reply_text(
        f"➕ *Add Force Join Channel*\n\n"
        f"{DIVIDER}\n"
        "Send the channel username (with or without @):\n"
        "Example: `MyChannel`\n\n"
        "⚠️ The bot must be an admin of the channel for membership checks to work.",
        parse_mode="Markdown",
        reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("🔙 Cancel", callback_data="ae_channels")]]),
    )
    return EDIT_CHANNEL_ADD_INPUT


async def handle_channel_add(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if not await admin_only(update):
        return ConversationHandler.END
    channel = update.message.text.strip().lstrip("@")
    channels = await db.add_force_join_channel(channel)
    ch_text = ", ".join(f"@{c}" for c in channels)
    await update.message.reply_text(
        f"✅ *@{channel} added!*\n\n"
        f"Current channels: `{ch_text}`",
        parse_mode="Markdown",
        reply_markup=edit_menu_kb(),
    )
    return ConversationHandler.END


async def cb_channel_remove(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    await q.answer()
    if not await admin_only(update):
        return
    channels = await db.get_force_join_channels()
    if not channels:
        await q.message.reply_text("No channels to remove.", reply_markup=channels_menu_kb())
        return
    rows = [[InlineKeyboardButton(f"🗑 @{c}", callback_data=f"ae_rmch_{c}")] for c in channels]
    rows.append([InlineKeyboardButton("🔙 Cancel", callback_data="ae_channels")])
    await q.message.reply_text(
        "➖ *Remove a Channel*\n\nTap to remove:",
        parse_mode="Markdown",
        reply_markup=InlineKeyboardMarkup(rows),
    )


async def cb_channel_remove_confirm(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    await q.answer()
    if not await admin_only(update):
        return
    channel = q.data.replace("ae_rmch_", "")
    channels = await db.remove_force_join_channel(channel)
    ch_text = ", ".join(f"@{c}" for c in channels) or "None"
    await q.message.reply_text(
        f"✅ *@{channel} removed.*\n\nRemaining: `{ch_text}`",
        parse_mode="Markdown", reply_markup=edit_menu_kb(),
    )


# ── Support Username ──────────────────────────────────────────────────────────
async def cb_edit_support(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    await q.answer()
    if not await admin_only(update):
        return
    current = await db.get_setting("support_username", ADMIN_USERNAME)
    await q.message.reply_text(
        f"👤 *Change Support Username*\n\n"
        f"Current: @{current}\n\n"
        "Send the new username (with or without @):",
        parse_mode="Markdown",
        reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("🔙 Cancel", callback_data="a_edit")]]),
    )
    return EDIT_SUPPORT_INPUT


async def handle_support_input(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if not await admin_only(update):
        return ConversationHandler.END
    username = update.message.text.strip().lstrip("@")
    await db.set_setting("support_username", username)
    await update.message.reply_text(
        f"✅ Support username → @{username}", parse_mode="Markdown", reply_markup=edit_menu_kb())
    return ConversationHandler.END


# ── UPI ID ────────────────────────────────────────────────────────────────────
async def cb_edit_upi(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    await q.answer()
    if not await admin_only(update):
        return
    current = await db.get_setting("upi_id", UPI_ID)
    await q.message.reply_text(
        f"💳 *Change UPI ID*\n\nCurrent: `{current}`\n\nSend the new UPI ID:",
        parse_mode="Markdown",
        reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("🔙 Cancel", callback_data="a_edit")]]),
    )
    return EDIT_UPI_INPUT


async def handle_upi_input(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if not await admin_only(update):
        return ConversationHandler.END
    upi = update.message.text.strip()
    await db.set_setting("upi_id", upi)
    await update.message.reply_text(
        f"✅ UPI ID → `{upi}`", parse_mode="Markdown", reply_markup=edit_menu_kb())
    return ConversationHandler.END


# ── Add Admin ─────────────────────────────────────────────────────────────────
async def cb_edit_admin_add(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    await q.answer()
    if not await admin_only(update):
        return
    await q.message.reply_text(
        f"👑 *Add New Admin*\n\n"
        f"{DIVIDER}\n"
        "Send the Telegram *User ID* of the new admin.\n"
        "Example: `123456789`",
        parse_mode="Markdown",
        reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("🔙 Cancel", callback_data="a_edit")]]),
    )
    return EDIT_ADMIN_ADD_INPUT


async def handle_admin_add(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if not await admin_only(update):
        return ConversationHandler.END
    try:
        new_id = int(update.message.text.strip())
    except ValueError:
        await update.message.reply_text("⚠️ Invalid user ID.", reply_markup=edit_menu_kb())
        return ConversationHandler.END
    if new_id == ADMIN_TG_ID:
        await update.message.reply_text("⚠️ That's already the primary admin.", reply_markup=edit_menu_kb())
        return ConversationHandler.END
    await db.add_extra_admin(new_id, update.effective_user.id)
    try:
        await ctx.bot.send_message(chat_id=new_id,
            text="🎉 *You've been made an admin* of Auto DMs Bot!\n\nYou now have full admin access.",
            parse_mode="Markdown")
    except Exception:
        pass
    await update.message.reply_text(
        f"✅ *Admin added!*\nUser ID `{new_id}` now has admin access.",
        parse_mode="Markdown", reply_markup=edit_menu_kb())
    return ConversationHandler.END


# ── Remove Admin ──────────────────────────────────────────────────────────────
async def cb_edit_admin_remove(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    await q.answer()
    if not await admin_only(update):
        return
    admins = await db.get_extra_admins()
    if not admins:
        await q.message.reply_text("No extra admins to remove.", reply_markup=edit_menu_kb())
        return
    rows = [[InlineKeyboardButton(f"🗑 ID: {a['user_id']}", callback_data=f"ae_rmadmin_{a['user_id']}")] for a in admins]
    rows.append([InlineKeyboardButton("🔙 Cancel", callback_data="a_edit")])
    await q.message.reply_text("🗑 *Remove Admin*\n\nTap to remove:", parse_mode="Markdown",
                               reply_markup=InlineKeyboardMarkup(rows))


async def cb_admin_remove_confirm(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    await q.answer()
    if not await admin_only(update):
        return
    admin_id = int(q.data.replace("ae_rmadmin_", ""))
    await db.remove_extra_admin(admin_id)
    try:
        await ctx.bot.send_message(chat_id=admin_id, text="ℹ️ Your admin access has been removed.")
    except Exception:
        pass
    await q.message.reply_text(
        f"✅ Admin `{admin_id}` removed.", parse_mode="Markdown", reply_markup=edit_menu_kb())


async def cb_admin_list(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    await q.answer()
    if not await admin_only(update):
        return
    admins = await db.get_extra_admins()
    lines = [f"👑 *Primary:* `{ADMIN_TG_ID}`"]
    for a in admins:
        lines.append(f"🔑 `{a['user_id']}` — added {str(a['added_at'])[:10]}")
    await q.message.reply_text(
        f"📋 *ALL ADMINS*\n{DIVIDER}\n" + "\n".join(lines),
        parse_mode="Markdown", reply_markup=edit_menu_kb())


# ── Welcome Text ──────────────────────────────────────────────────────────────
async def cb_edit_welcome(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    await q.answer()
    if not await admin_only(update):
        return
    current = await db.get_setting("welcome_text", "")
    preview = (current[:150] + "…") if len(current) > 150 else (current or "_default_")
    await q.message.reply_text(
        f"📝 *Edit Welcome Text*\n\n"
        f"Current:\n_{preview}_\n\n"
        "Send the new welcome message:",
        parse_mode="Markdown",
        reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("🔙 Cancel", callback_data="a_edit")]]),
    )
    return EDIT_WELCOME_INPUT


async def handle_welcome_input(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if not await admin_only(update):
        return ConversationHandler.END
    await db.set_setting("welcome_text", update.message.text.strip())
    await update.message.reply_text("✅ Welcome text updated!", reply_markup=edit_menu_kb())
    return ConversationHandler.END


# ── All Users ─────────────────────────────────────────────────────────────────
async def cb_users(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    await q.answer()
    if not await admin_only(update):
        return
    users = await db.get_all_users()
    if not users:
        await q.message.reply_text("No users yet.", reply_markup=back_kb())
        return

    chunks = []
    chunk = f"👥 *ALL USERS ({len(users)} total)*\n{DIVIDER}\n"
    for u in users:
        status = "🚫" if u.get("is_banned") else "✅"
        line = (
            f"{status} `{u['user_id']}` | @{u.get('username') or 'N/A'} | "
            f"📱 {u.get('phone') or 'N/A'} | "
            f"🗓 {str(u.get('created_at', ''))[:10]}\n"
        )
        if len(chunk) + len(line) > 3800:
            chunks.append(chunk)
            chunk = ""
        chunk += line
    if chunk:
        chunks.append(chunk)
    for c in chunks:
        await q.message.reply_text(c, parse_mode="Markdown", reply_markup=back_kb())


# ── Search User ───────────────────────────────────────────────────────────────
async def cb_search(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    await q.answer()
    if not await admin_only(update):
        return
    await q.message.reply_text(
        f"🔍 *Search User*\n\n{DIVIDER}\n"
        "Enter a *User ID* or *@username* to look up:",
        parse_mode="Markdown",
        reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("🔙 Cancel", callback_data="a_back")]]),
    )
    return USER_SEARCH_INPUT


async def handle_user_search(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if not await admin_only(update):
        return ConversationHandler.END
    target = update.message.text.strip().lstrip("@")
    users = await db.get_all_users()
    found = next((u for u in users if str(u["user_id"]) == target or u.get("username") == target), None)
    if not found:
        await update.message.reply_text(
            "❌ User not found.", reply_markup=back_kb())
        return ConversationHandler.END

    uid = found["user_id"]
    stats = await db.get_stats(uid) or {}
    prem = await db.get_premium(uid)
    is_active = await db.check_premium_active(uid)
    camp = await db.get_campaign(uid)

    if is_active and prem:
        plan_line = f"👑 Premium — {prem['plan_key']} (expires {prem['expires_at'][:10]})"
    else:
        plan_line = "🆓 Free Plan"

    last_camp = "None"
    if camp:
        last_camp = f"{camp['status']} — {camp['sent']}/{camp['total']}"

    msg = (
        f"👤 *USER DETAILS*\n"
        f"{DIVIDER}\n"
        f"🆔 User ID: `{uid}`\n"
        f"👤 Username: @{found.get('username') or 'N/A'}\n"
        f"📱 Phone: `{found.get('phone') or 'N/A'}`\n"
        f"📅 Joined: `{str(found.get('created_at', ''))[:10]}`\n"
        f"🚫 Banned: {'Yes' if found.get('is_banned') else 'No'}\n\n"
        f"💎 *PLAN*\n{DIVIDER}\n{plan_line}\n\n"
        f"📊 *STATS*\n{DIVIDER}\n"
        f"📨 Total Sent: *{stats.get('total_sent', 0):,}*\n"
        f"💰 Plans Bought: *{stats.get('plans_bought', 0)}*\n"
        f"🎯 Last Campaign: {last_camp}\n"
    )
    ban_label = "✅ Unban" if found.get("is_banned") else "🚫 Ban"
    ban_cb = f"a_quickunban_{uid}" if found.get("is_banned") else f"a_quickban_{uid}"
    await update.message.reply_text(
        msg, parse_mode="Markdown",
        reply_markup=InlineKeyboardMarkup([
            [InlineKeyboardButton(ban_label, callback_data=ban_cb),
             InlineKeyboardButton("🎁 Gift Premium", callback_data=f"a_giftuser_{uid}")],
            [InlineKeyboardButton("🔙 Back", callback_data="a_back")],
        ]),
    )
    return ConversationHandler.END


async def cb_quickban(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    await q.answer()
    if not await admin_only(update):
        return
    uid = int(q.data.replace("a_quickban_", ""))
    await db.ban_user(uid, True)
    await q.message.reply_text(f"🚫 User `{uid}` *banned*.", parse_mode="Markdown", reply_markup=back_kb())


async def cb_quickunban(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    await q.answer()
    if not await admin_only(update):
        return
    uid = int(q.data.replace("a_quickunban_", ""))
    await db.ban_user(uid, False)
    await q.message.reply_text(f"✅ User `{uid}` *unbanned*.", parse_mode="Markdown", reply_markup=back_kb())


async def cb_giftuser(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    await q.answer()
    if not await admin_only(update):
        return
    uid = int(q.data.replace("a_giftuser_", ""))
    ctx.user_data["gift_target_uid"] = uid
    await q.message.reply_text(
        f"🎁 *Gift Premium to User `{uid}`*\n\n"
        "How many days to gift? (enter a number):",
        parse_mode="Markdown",
    )
    return GIFT_DAYS_INPUT


# ── Ban / Unban ───────────────────────────────────────────────────────────────
async def cb_ban(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    await q.answer()
    if not await admin_only(update):
        return
    await q.message.reply_text(
        f"🚫 *Ban User*\n\n{DIVIDER}\n"
        "Enter User ID or @username:",
        parse_mode="Markdown")
    return BAN_INPUT


async def handle_ban(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if not await admin_only(update):
        return ConversationHandler.END
    target = update.message.text.strip().lstrip("@")
    users = await db.get_all_users()
    found = next((u for u in users if str(u["user_id"]) == target or u.get("username") == target), None)
    if not found:
        await update.message.reply_text("❌ User not found.", reply_markup=back_kb())
        return ConversationHandler.END
    await db.ban_user(found["user_id"], True)
    await update.message.reply_text(
        f"🚫 *Banned:* @{found.get('username') or found['user_id']} (`{found['user_id']}`)",
        parse_mode="Markdown", reply_markup=admin_menu_kb())
    try:
        await ctx.bot.send_message(chat_id=found["user_id"],
            text="🚫 *You have been banned from this bot.*\n\nContact support if you think this is a mistake.",
            parse_mode="Markdown")
    except Exception:
        pass
    return ConversationHandler.END


async def cb_unban(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    await q.answer()
    if not await admin_only(update):
        return
    await q.message.reply_text(
        f"✅ *Unban User*\n\n{DIVIDER}\n"
        "Enter User ID or @username:",
        parse_mode="Markdown")
    return UNBAN_INPUT


async def handle_unban(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if not await admin_only(update):
        return ConversationHandler.END
    target = update.message.text.strip().lstrip("@")
    users = await db.get_all_users()
    found = next((u for u in users if str(u["user_id"]) == target or u.get("username") == target), None)
    if not found:
        await update.message.reply_text("❌ User not found.", reply_markup=back_kb())
        return ConversationHandler.END
    await db.ban_user(found["user_id"], False)
    await update.message.reply_text(
        f"✅ *Unbanned:* @{found.get('username') or found['user_id']}",
        parse_mode="Markdown", reply_markup=admin_menu_kb())
    try:
        await ctx.bot.send_message(chat_id=found["user_id"],
            text="✅ *Your ban has been lifted.* You can use the bot again.",
            parse_mode="Markdown")
    except Exception:
        pass
    return ConversationHandler.END


# ── Gift Codes ────────────────────────────────────────────────────────────────
async def cb_gift(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    await q.answer()
    if not await admin_only(update):
        return
    ctx.user_data.pop("gift_target_uid", None)
    ctx.user_data.pop("gift_code_text", None)
    ctx.user_data.pop("gift_days", None)
    await q.message.reply_text(
        f"🎁 *Create Gift Code*\n\n"
        f"{DIVIDER}\n"
        f"*Step 1 of 3 — Type your custom code:*\n\n"
        "Letters and numbers only, no spaces.\n"
        "Examples: `WELCOME2024`, `VIP50OFF`, `PROMO99`",
        parse_mode="Markdown",
        reply_markup=InlineKeyboardMarkup(
            [[InlineKeyboardButton("🔙 Cancel", callback_data="a_back")]]
        ),
    )
    return GIFT_CODE_INPUT


async def handle_gift_code_text(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if not await admin_only(update):
        return ConversationHandler.END
    code = update.message.text.strip().upper().replace(" ", "")
    if not code.isalnum() or len(code) < 3:
        await update.message.reply_text(
            "⚠️ Code must be at least 3 characters and contain only letters/numbers. Try again:"
        )
        return GIFT_CODE_INPUT
    ctx.user_data["gift_code_text"] = code
    await update.message.reply_text(
        f"✅ Code set: `{code}`\n\n"
        f"*Step 2 of 3 — Select the plan duration:*",
        parse_mode="Markdown",
        reply_markup=gift_days_kb(),
    )
    return GIFT_DAYS_INPUT


async def handle_gift_days_btn(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    await q.answer()
    if not await admin_only(update):
        return ConversationHandler.END
    days = int(q.data.replace("giftday_", ""))
    ctx.user_data["gift_days"] = days
    label = "Unlimited (Lifetime)" if days >= 999 else f"{days} day(s)"
    await q.message.reply_text(
        f"✅ Duration set: *{label}*\n\n"
        f"*Step 3 of 3 — How many users can use this code?*\n\n"
        "Enter a number:\n"
        "`1` = single use   `10` = 10 users   `999` = unlimited",
        parse_mode="Markdown",
    )
    return GIFT_MAXUSES_INPUT


async def handle_gift_maxuses(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if not await admin_only(update):
        return ConversationHandler.END
    try:
        max_uses = int(update.message.text.strip())
        if max_uses < 1:
            raise ValueError
    except ValueError:
        await update.message.reply_text("⚠️ Enter a valid number (minimum 1):")
        return GIFT_MAXUSES_INPUT

    code = ctx.user_data.pop("gift_code_text", None)
    days = ctx.user_data.pop("gift_days", None)
    if not code or days is None:
        await update.message.reply_text(
            "⚠️ Something went wrong. Please start over.",
            reply_markup=admin_menu_kb()
        )
        return ConversationHandler.END

    await db.create_gift_code(code, days, max_uses)
    label = "Unlimited (Lifetime)" if days >= 999 else f"{days} day(s)"
    uses_label = "Unlimited uses" if max_uses >= 999 else f"{max_uses} user(s)"
    await update.message.reply_text(
        f"✅ *Gift Code Created!*\n\n"
        f"{DIVIDER}\n"
        f"🎁 Code: `{code}`\n"
        f"⏳ Duration: *{label}*\n"
        f"👥 Max Uses: *{uses_label}*\n"
        f"{DIVIDER}\n\n"
        "Share this code with your users.\n"
        "They redeem it via 🎁 Redeem Code button.",
        parse_mode="Markdown",
        reply_markup=admin_menu_kb(),
    )
    return ConversationHandler.END


async def handle_gift_days_text(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    """Handles direct gifting to a specific user (from Search User → Gift Premium)."""
    if not await admin_only(update):
        return ConversationHandler.END
    try:
        days = int(update.message.text.strip())
        if days < 1:
            raise ValueError
    except ValueError:
        await update.message.reply_text("⚠️ Enter a valid number.")
        return GIFT_DAYS_INPUT

    target_uid = ctx.user_data.pop("gift_target_uid", None)
    if not target_uid:
        await update.message.reply_text("⚠️ No target user. Please start over.", reply_markup=admin_menu_kb())
        return ConversationHandler.END

    await db.set_premium(target_uid, f"gift_{days}d", days)
    await db.increment_plans(target_uid)
    label = "Unlimited (Lifetime)" if days >= 999 else f"{days} day(s)"
    try:
        await ctx.bot.send_message(
            chat_id=target_uid,
            text=(
                f"🎁 *You've received a Premium Gift!*\n\n"
                f"👑 Premium activated for *{label}*\n"
                "Enjoy unlimited DMs! 🚀"
            ),
            parse_mode="Markdown",
        )
    except Exception:
        pass
    await update.message.reply_text(
        f"✅ *{label} premium gifted to user `{target_uid}`!*",
        parse_mode="Markdown",
        reply_markup=admin_menu_kb(),
    )
    return ConversationHandler.END


# ── Revenue Stats ─────────────────────────────────────────────────────────────
async def cb_revenue(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    await q.answer()
    if not await admin_only(update):
        return

    payments = await db.get_all_payments()
    approved = [p for p in payments if p["status"] == "approved"]
    pending = [p for p in payments if p["status"] == "pending"]
    rejected = [p for p in payments if p["status"] == "rejected"]

    total_rev = sum(p["amount"] for p in approved)

    # Per-plan breakdown
    plan_counts: dict = {}
    for p in approved:
        pk = p["plan_key"]
        plan_counts[pk] = plan_counts.get(pk, {"count": 0, "rev": 0})
        plan_counts[pk]["count"] += 1
        plan_counts[pk]["rev"] += p["amount"]

    plan_lines = ""
    for pk, data in sorted(plan_counts.items(), key=lambda x: -x[1]["rev"]):
        plan = PLANS.get(pk, {})
        plan_lines += f"  {plan.get('label', pk)}: *{data['count']}x* = ₹{data['rev']}\n"

    msg = (
        f"📊 *REVENUE ANALYTICS*\n"
        f"{DIVIDER}\n"
        f"💵 Total Revenue: *₹{total_rev:,}*\n"
        f"✅ Approved: *{len(approved)}*\n"
        f"⏳ Pending: *{len(pending)}*\n"
        f"❌ Rejected: *{len(rejected)}*\n\n"
        f"📦 *BREAKDOWN BY PLAN*\n"
        f"{DIVIDER}\n"
        f"{plan_lines or '  No approved payments yet.'}"
    )
    await q.message.reply_text(msg, parse_mode="Markdown", reply_markup=back_kb())


# ── Pending Payments ──────────────────────────────────────────────────────────
async def cb_pending(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    await q.answer()
    if not await admin_only(update):
        return
    payments = await db.get_pending_payments()
    if not payments:
        await q.message.reply_text(
            f"✅ *No Pending Payments*\n\n{DIVIDER}\nAll clear!", parse_mode="Markdown", reply_markup=back_kb())
        return
    for p in payments:
        plan = PLANS.get(p["plan_key"], {})
        msg = (
            f"⏳ *PAYMENT #{p['id']}*\n"
            f"{DIVIDER}\n"
            f"👤 @{p.get('username') or 'N/A'} | `{p['user_id']}`\n"
            f"📦 Plan: *{plan.get('label', p['plan_key'])}* — ₹{p['amount']}\n"
            f"🔖 UTR: `{p.get('utr') or 'N/A'}`\n"
            f"📅 Date: `{str(p['created_at'])[:16]}`"
        )
        await q.message.reply_text(msg, parse_mode="Markdown", reply_markup=payment_action_kb(p["id"]))


async def cb_approve(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    await q.answer("Approving…")
    if not await admin_only(update):
        return
    payment_id = int(q.data.replace("pay_approve_", ""))
    payment = await db.get_payment(payment_id)
    if not payment:
        await q.message.reply_text("Payment not found.")
        return
    plan = PLANS.get(payment["plan_key"], {})
    days = plan.get("days", 1)
    await db.set_premium(payment["user_id"], payment["plan_key"], days)
    await db.update_payment(payment_id, status="approved", reviewed_at="CURRENT_TIMESTAMP")
    await db.increment_plans(payment["user_id"])
    await q.message.edit_reply_markup(reply_markup=None)
    await q.message.reply_text(
        f"✅ *Payment #{payment_id} Approved!*\n\n"
        f"User `{payment['user_id']}` → *{plan.get('label')}* ({days}d)",
        parse_mode="Markdown", reply_markup=admin_menu_kb())
    try:
        await ctx.bot.send_message(
            chat_id=payment["user_id"],
            text=(
                f"🎉 *Your payment has been approved!*\n\n"
                f"{DIVIDER}\n"
                f"📦 Plan: *{plan.get('label', payment['plan_key'])}*\n"
                f"⏳ Duration: *{days} day(s)*\n"
                f"{DIVIDER}\n\n"
                "You now have *unlimited* DM sending. Let's go! 🚀"
            ),
            parse_mode="Markdown",
        )
    except Exception as ex:
        logger.warning(f"Could not notify user {payment['user_id']}: {ex}")


async def cb_reject(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    await q.answer("Rejecting…")
    if not await admin_only(update):
        return
    payment_id = int(q.data.replace("pay_reject_", ""))
    payment = await db.get_payment(payment_id)
    if not payment:
        await q.message.reply_text("Payment not found.")
        return
    await db.update_payment(payment_id, status="rejected", reviewed_at="CURRENT_TIMESTAMP")
    await q.message.edit_reply_markup(reply_markup=None)
    await q.message.reply_text(
        f"❌ *Payment #{payment_id} Rejected.*",
        parse_mode="Markdown", reply_markup=admin_menu_kb())
    support = await db.get_setting("support_username", ADMIN_USERNAME)
    try:
        await ctx.bot.send_message(
            chat_id=payment["user_id"],
            text=(
                f"❌ *Your payment was rejected.*\n\n"
                f"{DIVIDER}\n"
                "This may be due to an invalid UTR or payment not received.\n\n"
                f"Please contact support: @{support}"
            ),
            parse_mode="Markdown",
        )
    except Exception as ex:
        logger.warning(f"Could not notify user {payment['user_id']}: {ex}")


# ── All Payments ──────────────────────────────────────────────────────────────
async def cb_allpayments(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    await q.answer()
    if not await admin_only(update):
        return
    payments = await db.get_all_payments()
    if not payments:
        await q.message.reply_text("No payments yet.", reply_markup=back_kb())
        return
    chunks = []
    chunk = f"💰 *ALL PAYMENTS ({len(payments)} total)*\n{DIVIDER}\n"
    for p in payments:
        plan = PLANS.get(p["plan_key"], {})
        icon = {"approved": "✅", "rejected": "❌", "pending": "⏳"}.get(p["status"], "❓")
        line = (
            f"{icon} `{p['user_id']}` @{p.get('username') or 'N/A'} | "
            f"{plan.get('label', p['plan_key'])} ₹{p['amount']} | "
            f"UTR:`{p.get('utr') or 'N/A'}` | {str(p['created_at'])[:10]}\n"
        )
        if len(chunk) + len(line) > 3800:
            chunks.append(chunk)
            chunk = ""
        chunk += line
    if chunk:
        chunks.append(chunk)
    for c in chunks:
        await q.message.reply_text(c, parse_mode="Markdown", reply_markup=back_kb())


# ── Broadcast ─────────────────────────────────────────────────────────────────
async def cb_broadcast(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    await q.answer()
    if not await admin_only(update):
        return
    users = await db.get_all_users()
    await q.message.reply_text(
        f"📢 *Broadcast to {len(users)} Users*\n\n{DIVIDER}\n"
        "Send the message to broadcast (text or photo):",
        parse_mode="Markdown")
    return BROADCAST_INPUT


async def handle_broadcast(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if not await admin_only(update):
        return ConversationHandler.END
    users = await db.get_all_users()
    sent = 0
    failed = 0
    status_msg = await update.message.reply_text(f"📢 Broadcasting… 0/{len(users)}")
    for i, u in enumerate(users):
        try:
            if update.message.text:
                await ctx.bot.send_message(chat_id=u["user_id"], text=update.message.text)
            elif update.message.photo:
                await ctx.bot.send_photo(
                    chat_id=u["user_id"],
                    photo=update.message.photo[-1].file_id,
                    caption=update.message.caption or "",
                )
            sent += 1
        except Exception:
            failed += 1
        if (i + 1) % 10 == 0:
            try:
                await status_msg.edit_text(f"📢 Broadcasting… {i+1}/{len(users)}")
            except Exception:
                pass
        await asyncio.sleep(0.05)
    await status_msg.edit_text(
        f"✅ *Broadcast Complete!*\n\n"
        f"📤 Sent: *{sent}*\n❌ Failed: *{failed}*",
        parse_mode="Markdown")
    await update.message.reply_text("Back to dashboard:", reply_markup=admin_menu_kb())
    return ConversationHandler.END


# ── Maintenance ───────────────────────────────────────────────────────────────
async def cb_maintenance(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    await q.answer()
    if not await admin_only(update):
        return
    users = await db.get_all_users()
    await q.message.reply_text(
        f"🔧 *Maintenance Notice to {len(users)} Users*\n\n{DIVIDER}\n"
        "Send the maintenance message:",
        parse_mode="Markdown", reply_markup=back_kb())
    return MAINTENANCE_INPUT


async def handle_maintenance(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if not await admin_only(update):
        return ConversationHandler.END
    users = await db.get_all_users()
    sent = 0
    for u in users:
        try:
            await ctx.bot.send_message(
                chat_id=u["user_id"],
                text=f"🔧 *Maintenance Notice*\n\n{update.message.text}",
                parse_mode="Markdown")
            sent += 1
            await asyncio.sleep(0.05)
        except Exception:
            pass
    await update.message.reply_text(
        f"✅ Maintenance notice sent to *{sent}* users.",
        parse_mode="Markdown", reply_markup=admin_menu_kb())
    return ConversationHandler.END


async def cancel_conv(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    await update.effective_message.reply_text("Cancelled.", reply_markup=admin_menu_kb())
    return ConversationHandler.END


# ── /stats command ────────────────────────────────────────────────────────────
async def cmd_stats(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if not await admin_only(update):
        return
    dash = await _build_dashboard()
    await update.message.reply_text(dash, parse_mode="Markdown", reply_markup=admin_menu_kb())


# ── App setup ─────────────────────────────────────────────────────────────────
# ── Custom Buttons (user bot menu) ────────────────────────────────────────────
async def cb_custom_buttons(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    await q.answer()
    if not await admin_only(update):
        return
    buttons = await db.get_custom_buttons()
    lines = "\n".join(f"  {i+1}. *{b['label']}* → `{b['url']}`" for i, b in enumerate(buttons)) or "  _None added yet._"
    await q.message.reply_text(
        f"🔗 *CUSTOM BUTTONS*\n"
        f"{DIVIDER}\n"
        f"These buttons appear in the user bot's main menu.\n\n"
        f"{lines}\n\n"
        "Choose an action 👇",
        parse_mode="Markdown",
        reply_markup=InlineKeyboardMarkup([
            [InlineKeyboardButton("➕ Add Button", callback_data="acb_add")],
            [InlineKeyboardButton("➖ Remove Button", callback_data="acb_remove")],
            [InlineKeyboardButton("🔙 Back to Dashboard", callback_data="a_back")],
        ]),
    )


async def cb_custom_btn_add(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    await q.answer()
    if not await admin_only(update):
        return
    await q.message.reply_text(
        f"➕ *Add Custom Button*\n\n"
        f"{DIVIDER}\n"
        f"*Step 1 of 2 — Button Label*\n\n"
        "Type the text that will appear on the button.\n"
        "Examples: `📺 YouTube`, `💬 Join Channel`, `🤖 Our Bot`",
        parse_mode="Markdown",
        reply_markup=InlineKeyboardMarkup(
            [[InlineKeyboardButton("🔙 Cancel", callback_data="a_custom_buttons")]]
        ),
    )
    return CUSTOM_BTN_LABEL_INPUT


async def handle_custom_btn_label(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if not await admin_only(update):
        return ConversationHandler.END
    label = update.message.text.strip()
    if not label:
        await update.message.reply_text("⚠️ Label cannot be empty. Try again:")
        return CUSTOM_BTN_LABEL_INPUT
    ctx.user_data["custom_btn_label"] = label
    await update.message.reply_text(
        f"✅ Label set: *{label}*\n\n"
        f"*Step 2 of 2 — Button URL*\n\n"
        "Paste the link this button should open.\n\n"
        "Works with anything:\n"
        "• Telegram: `https://t.me/username`\n"
        "• YouTube: `https://youtu.be/xxxxx`\n"
        "• Instagram, Twitter, any website…",
        parse_mode="Markdown",
        reply_markup=InlineKeyboardMarkup(
            [[InlineKeyboardButton("🔙 Cancel", callback_data="a_custom_buttons")]]
        ),
    )
    return CUSTOM_BTN_URL_INPUT


async def handle_custom_btn_url(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if not await admin_only(update):
        return ConversationHandler.END
    url = update.message.text.strip()
    if not (url.startswith("http://") or url.startswith("https://") or url.startswith("tg://")):
        await update.message.reply_text(
            "⚠️ URL must start with `http://`, `https://`, or `tg://`\n\n"
            "For Telegram links use: `https://t.me/username`\n\nTry again:",
            parse_mode="Markdown",
        )
        return CUSTOM_BTN_URL_INPUT

    label = ctx.user_data.pop("custom_btn_label", "Button")
    await db.add_custom_button(label, url)
    await user_bot_module.reload_custom_buttons()

    buttons = await db.get_custom_buttons()
    await update.message.reply_text(
        f"✅ *Button Added!*\n\n"
        f"{DIVIDER}\n"
        f"🔗 Label: *{label}*\n"
        f"🌐 URL: `{url}`\n\n"
        f"Total custom buttons: *{len(buttons)}*\n\n"
        "The button is now live in the user bot's main menu!",
        parse_mode="Markdown",
        reply_markup=InlineKeyboardMarkup([
            [InlineKeyboardButton("➕ Add Another", callback_data="acb_add")],
            [InlineKeyboardButton("🔗 View All", callback_data="a_custom_buttons")],
            [InlineKeyboardButton("🔙 Dashboard", callback_data="a_back")],
        ]),
    )
    return ConversationHandler.END


async def cb_custom_btn_remove(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    await q.answer()
    if not await admin_only(update):
        return
    buttons = await db.get_custom_buttons()
    if not buttons:
        await q.message.reply_text(
            "No custom buttons to remove.", reply_markup=back_kb())
        return
    rows = [
        [InlineKeyboardButton(f"🗑 {b['label']}", callback_data=f"acb_del_{b['id']}")]
        for b in buttons
    ]
    rows.append([InlineKeyboardButton("🔙 Cancel", callback_data="a_custom_buttons")])
    await q.message.reply_text(
        "➖ *Remove a Custom Button*\n\nTap to remove:",
        parse_mode="Markdown",
        reply_markup=InlineKeyboardMarkup(rows),
    )


async def cb_custom_btn_remove_confirm(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    await q.answer()
    if not await admin_only(update):
        return
    btn_id = int(q.data.replace("acb_del_", ""))
    await db.remove_custom_button(btn_id)
    await user_bot_module.reload_custom_buttons()
    remaining = await db.get_custom_buttons()
    await q.message.reply_text(
        f"✅ *Button removed.*\n\nRemaining custom buttons: *{len(remaining)}*",
        parse_mode="Markdown",
        reply_markup=InlineKeyboardMarkup([
            [InlineKeyboardButton("🔗 View All", callback_data="a_custom_buttons")],
            [InlineKeyboardButton("🔙 Dashboard", callback_data="a_back")],
        ]),
    )


def build_app():
    app = Application.builder().token(ADMIN_BOT_TOKEN).build()

    def conv(entry_cb, entry_pattern, state_id, handler_fn):
        return ConversationHandler(
            entry_points=[CallbackQueryHandler(entry_cb, pattern=f"^{entry_pattern}$")],
            states={state_id: [MessageHandler(filters.ALL & ~filters.COMMAND, handler_fn)]},
            fallbacks=[CommandHandler("cancel", cancel_conv)],
            allow_reentry=True, per_message=False,
        )

    ban_conv = ConversationHandler(
        entry_points=[CallbackQueryHandler(cb_ban, pattern="^a_ban$")],
        states={BAN_INPUT: [MessageHandler(filters.TEXT & ~filters.COMMAND, handle_ban)]},
        fallbacks=[CommandHandler("cancel", cancel_conv)],
        allow_reentry=True, per_message=False,
    )
    unban_conv = ConversationHandler(
        entry_points=[CallbackQueryHandler(cb_unban, pattern="^a_unban$")],
        states={UNBAN_INPUT: [MessageHandler(filters.TEXT & ~filters.COMMAND, handle_unban)]},
        fallbacks=[CommandHandler("cancel", cancel_conv)],
        allow_reentry=True, per_message=False,
    )
    gift_conv = ConversationHandler(
        entry_points=[
            CallbackQueryHandler(cb_gift, pattern="^a_gift$"),
            CallbackQueryHandler(cb_giftuser, pattern="^a_giftuser_"),
        ],
        states={
            GIFT_CODE_INPUT: [
                MessageHandler(filters.TEXT & ~filters.COMMAND, handle_gift_code_text),
            ],
            GIFT_DAYS_INPUT: [
                CallbackQueryHandler(handle_gift_days_btn, pattern="^giftday_"),
                MessageHandler(filters.TEXT & ~filters.COMMAND, handle_gift_days_text),
            ],
            GIFT_MAXUSES_INPUT: [
                MessageHandler(filters.TEXT & ~filters.COMMAND, handle_gift_maxuses),
            ],
        },
        fallbacks=[CommandHandler("cancel", cancel_conv)],
        allow_reentry=True, per_message=False,
    )
    broadcast_conv = ConversationHandler(
        entry_points=[CallbackQueryHandler(cb_broadcast, pattern="^a_broadcast$")],
        states={BROADCAST_INPUT: [MessageHandler(filters.ALL & ~filters.COMMAND, handle_broadcast)]},
        fallbacks=[CommandHandler("cancel", cancel_conv)],
        allow_reentry=True, per_message=False,
    )
    maintenance_conv = ConversationHandler(
        entry_points=[CallbackQueryHandler(cb_maintenance, pattern="^a_maintenance$")],
        states={MAINTENANCE_INPUT: [MessageHandler(filters.TEXT & ~filters.COMMAND, handle_maintenance)]},
        fallbacks=[CommandHandler("cancel", cancel_conv)],
        allow_reentry=True, per_message=False,
    )
    channel_add_conv = ConversationHandler(
        entry_points=[CallbackQueryHandler(cb_channel_add, pattern="^ae_channel_add$")],
        states={EDIT_CHANNEL_ADD_INPUT: [MessageHandler(filters.TEXT & ~filters.COMMAND, handle_channel_add)]},
        fallbacks=[CommandHandler("cancel", cancel_conv)],
        allow_reentry=True, per_message=False,
    )
    support_conv = ConversationHandler(
        entry_points=[CallbackQueryHandler(cb_edit_support, pattern="^ae_support$")],
        states={EDIT_SUPPORT_INPUT: [MessageHandler(filters.TEXT & ~filters.COMMAND, handle_support_input)]},
        fallbacks=[CommandHandler("cancel", cancel_conv)],
        allow_reentry=True, per_message=False,
    )
    upi_conv = ConversationHandler(
        entry_points=[CallbackQueryHandler(cb_edit_upi, pattern="^ae_upi$")],
        states={EDIT_UPI_INPUT: [MessageHandler(filters.TEXT & ~filters.COMMAND, handle_upi_input)]},
        fallbacks=[CommandHandler("cancel", cancel_conv)],
        allow_reentry=True, per_message=False,
    )
    admin_add_conv = ConversationHandler(
        entry_points=[CallbackQueryHandler(cb_edit_admin_add, pattern="^ae_admin_add$")],
        states={EDIT_ADMIN_ADD_INPUT: [MessageHandler(filters.TEXT & ~filters.COMMAND, handle_admin_add)]},
        fallbacks=[CommandHandler("cancel", cancel_conv)],
        allow_reentry=True, per_message=False,
    )
    welcome_conv = ConversationHandler(
        entry_points=[CallbackQueryHandler(cb_edit_welcome, pattern="^ae_welcome$")],
        states={EDIT_WELCOME_INPUT: [MessageHandler(filters.TEXT & ~filters.COMMAND, handle_welcome_input)]},
        fallbacks=[CommandHandler("cancel", cancel_conv)],
        allow_reentry=True, per_message=False,
    )
    search_conv = ConversationHandler(
        entry_points=[CallbackQueryHandler(cb_search, pattern="^a_search$")],
        states={USER_SEARCH_INPUT: [MessageHandler(filters.TEXT & ~filters.COMMAND, handle_user_search)]},
        fallbacks=[CommandHandler("cancel", cancel_conv)],
        allow_reentry=True, per_message=False,
    )

    app.add_handler(CommandHandler("start", cmd_start))
    app.add_handler(CommandHandler("stats", cmd_stats))
    app.add_handler(ban_conv)
    app.add_handler(unban_conv)
    app.add_handler(gift_conv)
    app.add_handler(broadcast_conv)
    app.add_handler(maintenance_conv)
    app.add_handler(channel_add_conv)
    app.add_handler(support_conv)
    app.add_handler(upi_conv)
    app.add_handler(admin_add_conv)
    app.add_handler(welcome_conv)
    custom_btn_conv = ConversationHandler(
        entry_points=[CallbackQueryHandler(cb_custom_btn_add, pattern="^acb_add$")],
        states={
            CUSTOM_BTN_LABEL_INPUT: [MessageHandler(filters.TEXT & ~filters.COMMAND, handle_custom_btn_label)],
            CUSTOM_BTN_URL_INPUT: [MessageHandler(filters.TEXT & ~filters.COMMAND, handle_custom_btn_url)],
        },
        fallbacks=[CommandHandler("cancel", cancel_conv)],
        allow_reentry=True, per_message=False,
    )

    app.add_handler(search_conv)
    app.add_handler(custom_btn_conv)
    app.add_handler(CallbackQueryHandler(cb_back, pattern="^a_back$"))
    app.add_handler(CallbackQueryHandler(cb_refresh, pattern="^a_refresh$"))
    app.add_handler(CallbackQueryHandler(cb_edit, pattern="^a_edit$"))
    app.add_handler(CallbackQueryHandler(cb_edit_channels, pattern="^ae_channels$"))
    app.add_handler(CallbackQueryHandler(cb_channel_remove, pattern="^ae_channel_remove$"))
    app.add_handler(CallbackQueryHandler(cb_channel_remove_confirm, pattern="^ae_rmch_"))
    app.add_handler(CallbackQueryHandler(cb_edit_admin_remove, pattern="^ae_admin_remove$"))
    app.add_handler(CallbackQueryHandler(cb_admin_remove_confirm, pattern="^ae_rmadmin_"))
    app.add_handler(CallbackQueryHandler(cb_admin_list, pattern="^ae_admin_list$"))
    app.add_handler(CallbackQueryHandler(cb_users, pattern="^a_users$"))
    app.add_handler(CallbackQueryHandler(cb_revenue, pattern="^a_revenue$"))
    app.add_handler(CallbackQueryHandler(cb_pending, pattern="^a_pending$"))
    app.add_handler(CallbackQueryHandler(cb_allpayments, pattern="^a_allpayments$"))
    app.add_handler(CallbackQueryHandler(cb_approve, pattern="^pay_approve_"))
    app.add_handler(CallbackQueryHandler(cb_reject, pattern="^pay_reject_"))
    app.add_handler(CallbackQueryHandler(cb_quickban, pattern="^a_quickban_"))
    app.add_handler(CallbackQueryHandler(cb_quickunban, pattern="^a_quickunban_"))
    app.add_handler(CallbackQueryHandler(cb_custom_buttons, pattern="^a_custom_buttons$"))
    app.add_handler(CallbackQueryHandler(cb_custom_btn_remove, pattern="^acb_remove$"))
    app.add_handler(CallbackQueryHandler(cb_custom_btn_remove_confirm, pattern="^acb_del_"))

    return app
