import aiosqlite
import json
import os
from config import DATA_DIR

DB_PATH = os.path.join(DATA_DIR, "bot.db")


async def init_db():
    async with aiosqlite.connect(DB_PATH) as db:
        await db.executescript("""
            CREATE TABLE IF NOT EXISTS users (
                user_id     INTEGER PRIMARY KEY,
                username    TEXT,
                phone       TEXT,
                state       TEXT DEFAULT 'idle',
                phone_code_hash TEXT,
                is_banned   INTEGER DEFAULT 0,
                created_at  TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            );

            CREATE TABLE IF NOT EXISTS accounts (
                user_id     INTEGER PRIMARY KEY,
                phone       TEXT NOT NULL,
                added_at    TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            );

            CREATE TABLE IF NOT EXISTS messages (
                id          INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id     INTEGER NOT NULL,
                content     TEXT,
                media_path  TEXT,
                media_type  TEXT,
                created_at  TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            );

            CREATE TABLE IF NOT EXISTS campaigns (
                id          INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id     INTEGER NOT NULL,
                status      TEXT DEFAULT 'idle',
                total       INTEGER DEFAULT 0,
                sent        INTEGER DEFAULT 0,
                started_at  TIMESTAMP,
                updated_at  TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            );

            CREATE TABLE IF NOT EXISTS premium (
                user_id     INTEGER PRIMARY KEY,
                plan_key    TEXT,
                days        INTEGER,
                starts_at   TIMESTAMP,
                expires_at  TIMESTAMP,
                is_active   INTEGER DEFAULT 0
            );

            CREATE TABLE IF NOT EXISTS payments (
                id          INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id     INTEGER NOT NULL,
                plan_key    TEXT NOT NULL,
                amount      INTEGER NOT NULL,
                utr         TEXT,
                status      TEXT DEFAULT 'pending',
                created_at  TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                reviewed_at TIMESTAMP
            );

            CREATE TABLE IF NOT EXISTS gift_codes (
                code        TEXT PRIMARY KEY,
                days        INTEGER NOT NULL,
                max_uses    INTEGER DEFAULT 1,
                used        INTEGER DEFAULT 0,
                used_by     INTEGER,
                created_at  TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            );

            CREATE TABLE IF NOT EXISTS stats (
                user_id     INTEGER PRIMARY KEY,
                total_sent  INTEGER DEFAULT 0,
                plans_bought INTEGER DEFAULT 0
            );

            CREATE TABLE IF NOT EXISTS settings (
                key         TEXT PRIMARY KEY,
                value       TEXT
            );

            CREATE TABLE IF NOT EXISTS admins (
                user_id     INTEGER PRIMARY KEY,
                added_by    INTEGER,
                added_at    TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            );

            CREATE TABLE IF NOT EXISTS custom_buttons (
                id          INTEGER PRIMARY KEY AUTOINCREMENT,
                label       TEXT NOT NULL,
                url         TEXT NOT NULL,
                position    INTEGER DEFAULT 0,
                created_at  TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            );
        """)
        await db.commit()
        # Migration: add max_uses column to existing gift_codes tables
        try:
            await db.execute("ALTER TABLE gift_codes ADD COLUMN max_uses INTEGER DEFAULT 1")
            await db.commit()
        except Exception:
            pass


async def _fetchone(query, params=()):
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute(query, params) as cur:
            row = await cur.fetchone()
            return dict(row) if row else None


async def _fetchall(query, params=()):
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute(query, params) as cur:
            rows = await cur.fetchall()
            return [dict(r) for r in rows]


async def _execute(query, params=()):
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(query, params)
        await db.commit()


# ── Users ─────────────────────────────────────────────────────────────────────
async def get_user(user_id):
    return await _fetchone("SELECT * FROM users WHERE user_id=?", (user_id,))


async def upsert_user(user_id, **fields):
    existing = await get_user(user_id)
    if existing:
        if not fields:
            return
        set_clause = ", ".join(f"{k}=?" for k in fields)
        await _execute(f"UPDATE users SET {set_clause} WHERE user_id=?",
                       list(fields.values()) + [user_id])
    else:
        fields["user_id"] = user_id
        cols = ", ".join(fields.keys())
        ph = ", ".join("?" for _ in fields)
        await _execute(f"INSERT INTO users ({cols}) VALUES ({ph})", list(fields.values()))


async def get_all_users():
    return await _fetchall("SELECT * FROM users ORDER BY created_at DESC")


async def ban_user(user_id, banned=True):
    await _execute("UPDATE users SET is_banned=? WHERE user_id=?", (1 if banned else 0, user_id))


# ── Accounts ──────────────────────────────────────────────────────────────────
async def get_account(user_id):
    return await _fetchone("SELECT * FROM accounts WHERE user_id=?", (user_id,))


async def add_account(user_id, phone):
    existing = await get_account(user_id)
    if existing:
        await _execute("UPDATE accounts SET phone=?, added_at=CURRENT_TIMESTAMP WHERE user_id=?",
                       (phone, user_id))
    else:
        await _execute("INSERT INTO accounts (user_id, phone) VALUES (?,?)", (user_id, phone))


async def remove_account(user_id):
    await _execute("DELETE FROM accounts WHERE user_id=?", (user_id,))


# ── Messages ──────────────────────────────────────────────────────────────────
async def get_user_messages(user_id):
    return await _fetchall("SELECT * FROM messages WHERE user_id=? ORDER BY id", (user_id,))


async def add_message(user_id, content=None, media_path=None, media_type=None):
    await _execute(
        "INSERT INTO messages (user_id, content, media_path, media_type) VALUES (?,?,?,?)",
        (user_id, content, media_path, media_type)
    )


async def clear_messages(user_id):
    await _execute("DELETE FROM messages WHERE user_id=?", (user_id,))


# ── Campaigns ─────────────────────────────────────────────────────────────────
async def get_campaign(user_id):
    return await _fetchone(
        "SELECT * FROM campaigns WHERE user_id=? ORDER BY id DESC LIMIT 1", (user_id,))


async def create_campaign(user_id):
    await _execute(
        "INSERT INTO campaigns (user_id, status, started_at) VALUES (?,?,CURRENT_TIMESTAMP)",
        (user_id, "running"))
    return await get_campaign(user_id)


async def update_campaign(user_id, **fields):
    camp = await get_campaign(user_id)
    if not camp:
        return
    set_clause = ", ".join(f"{k}=?" for k in fields)
    await _execute(
        f"UPDATE campaigns SET {set_clause}, updated_at=CURRENT_TIMESTAMP WHERE id=?",
        list(fields.values()) + [camp["id"]])


# ── Premium ───────────────────────────────────────────────────────────────────
async def get_premium(user_id):
    return await _fetchone("SELECT * FROM premium WHERE user_id=?", (user_id,))


async def set_premium(user_id, plan_key, days):
    await _execute("""
        INSERT INTO premium (user_id, plan_key, days, starts_at, expires_at, is_active)
        VALUES (?, ?, ?,
            CURRENT_TIMESTAMP,
            datetime(CURRENT_TIMESTAMP, '+' || ? || ' days'),
            1)
        ON CONFLICT(user_id) DO UPDATE SET
            plan_key=excluded.plan_key,
            days=excluded.days,
            starts_at=excluded.starts_at,
            expires_at=excluded.expires_at,
            is_active=1
    """, (user_id, plan_key, days, days))


async def check_premium_active(user_id):
    row = await _fetchone(
        "SELECT * FROM premium WHERE user_id=? AND is_active=1 AND expires_at > CURRENT_TIMESTAMP",
        (user_id,))
    return row is not None


# ── Payments ──────────────────────────────────────────────────────────────────
async def create_payment(user_id, plan_key, amount):
    await _execute(
        "INSERT INTO payments (user_id, plan_key, amount) VALUES (?,?,?)",
        (user_id, plan_key, amount))
    return await _fetchone(
        "SELECT * FROM payments WHERE user_id=? ORDER BY id DESC LIMIT 1", (user_id,))


async def update_payment(payment_id, **fields):
    set_clause = ", ".join(f"{k}=?" for k in fields)
    await _execute(
        f"UPDATE payments SET {set_clause} WHERE id=?",
        list(fields.values()) + [payment_id])


async def get_pending_payments():
    return await _fetchall(
        "SELECT p.*, u.username FROM payments p LEFT JOIN users u ON p.user_id=u.user_id "
        "WHERE p.status='pending' ORDER BY p.created_at")


async def get_all_payments():
    return await _fetchall(
        "SELECT p.*, u.username FROM payments p LEFT JOIN users u ON p.user_id=u.user_id "
        "ORDER BY p.created_at DESC")


async def get_payment(payment_id):
    return await _fetchone("SELECT * FROM payments WHERE id=?", (payment_id,))


# ── Stats ─────────────────────────────────────────────────────────────────────
async def get_stats(user_id):
    return await _fetchone("SELECT * FROM stats WHERE user_id=?", (user_id,))


async def increment_sent(user_id, count=1):
    existing = await get_stats(user_id)
    if existing:
        await _execute("UPDATE stats SET total_sent=total_sent+? WHERE user_id=?", (count, user_id))
    else:
        await _execute("INSERT INTO stats (user_id, total_sent) VALUES (?,?)", (user_id, count))


async def increment_plans(user_id):
    existing = await get_stats(user_id)
    if existing:
        await _execute("UPDATE stats SET plans_bought=plans_bought+1 WHERE user_id=?", (user_id,))
    else:
        await _execute("INSERT INTO stats (user_id, plans_bought) VALUES (?,1)", (user_id,))


# ── Gift codes ────────────────────────────────────────────────────────────────
async def create_gift_code(code, days, max_uses=1):
    await _execute(
        "INSERT INTO gift_codes (code, days, max_uses) VALUES (?,?,?)",
        (code, days, max_uses)
    )


async def use_gift_code(code, user_id):
    row = await _fetchone(
        "SELECT * FROM gift_codes WHERE code=? AND used < max_uses", (code,))
    if not row:
        return None
    await _execute(
        "UPDATE gift_codes SET used=used+1, used_by=? WHERE code=?", (user_id, code))
    return row


# ── Custom Buttons ────────────────────────────────────────────────────────────
async def get_custom_buttons() -> list:
    return await _fetchall(
        "SELECT * FROM custom_buttons ORDER BY position ASC, id ASC")


async def add_custom_button(label: str, url: str) -> dict:
    await _execute(
        "INSERT INTO custom_buttons (label, url, position) VALUES (?,?,?)",
        (label, url, int(1e9))
    )
    return await _fetchone(
        "SELECT * FROM custom_buttons ORDER BY id DESC LIMIT 1")


async def remove_custom_button(button_id: int):
    await _execute("DELETE FROM custom_buttons WHERE id=?", (button_id,))


# ── Settings ──────────────────────────────────────────────────────────────────
async def get_setting(key: str, default=None):
    row = await _fetchone("SELECT value FROM settings WHERE key=?", (key,))
    return row["value"] if row else default


async def set_setting(key: str, value: str):
    await _execute("""
        INSERT INTO settings (key, value) VALUES (?, ?)
        ON CONFLICT(key) DO UPDATE SET value=excluded.value
    """, (key, value))


async def get_force_join_channels() -> list:
    raw = await get_setting("force_join_channels", "[]")
    try:
        return json.loads(raw)
    except Exception:
        return []


async def add_force_join_channel(channel: str):
    channel = channel.lstrip("@").strip()
    channels = await get_force_join_channels()
    if channel and channel not in channels:
        channels.append(channel)
        await set_setting("force_join_channels", json.dumps(channels))
    return channels


async def remove_force_join_channel(channel: str):
    channel = channel.lstrip("@").strip()
    channels = await get_force_join_channels()
    channels = [c for c in channels if c.lower() != channel.lower()]
    await set_setting("force_join_channels", json.dumps(channels))
    return channels


# ── Admins ────────────────────────────────────────────────────────────────────
async def get_extra_admins() -> list:
    rows = await _fetchall("SELECT user_id, added_at FROM admins ORDER BY added_at")
    return rows


async def add_extra_admin(user_id: int, added_by: int):
    await _execute("""
        INSERT INTO admins (user_id, added_by) VALUES (?, ?)
        ON CONFLICT(user_id) DO NOTHING
    """, (user_id, added_by))


async def remove_extra_admin(user_id: int):
    await _execute("DELETE FROM admins WHERE user_id=?", (user_id,))


async def is_extra_admin(user_id: int) -> bool:
    row = await _fetchone("SELECT 1 FROM admins WHERE user_id=?", (user_id,))
    return row is not None
