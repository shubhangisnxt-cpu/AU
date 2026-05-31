"""
Per-user Telethon client management and mass campaign logic.
"""
import asyncio
import logging
import os
from telethon import TelegramClient
from telethon.tl.types import User, Chat, Channel, InputUserEmpty
from telethon.tl.functions.messages import GetChatInviteImportersRequest, HideChatJoinRequestRequest
from telethon.errors import FloodWaitError, SessionPasswordNeededError, UserPrivacyRestrictedError

from config import API_ID, API_HASH, SESSIONS_DIR, FREE_DM_LIMIT
import database as db

logger = logging.getLogger(__name__)

_clients: dict[int, TelegramClient] = {}
_tasks: dict[int, asyncio.Task] = {}


def session_path(user_id: int) -> str:
    return os.path.join(SESSIONS_DIR, f"user_{user_id}")


def get_client(user_id: int):
    return _clients.get(user_id)


async def create_client(user_id: int) -> TelegramClient:
    client = TelegramClient(session_path(user_id), API_ID, API_HASH)
    await client.connect()
    _clients[user_id] = client
    return client


async def send_code(user_id: int, phone: str) -> str:
    client = await create_client(user_id)
    result = await client.send_code_request(phone)
    return result.phone_code_hash


async def sign_in(user_id: int, phone: str, code: str, phone_code_hash: str, password: str | None = None):
    client = _clients.get(user_id) or await create_client(user_id)
    try:
        user = await client.sign_in(phone=phone, code=code, phone_code_hash=phone_code_hash)
        return user
    except SessionPasswordNeededError:
        if not password:
            raise
        user = await client.sign_in(password=password)
        return user


async def sign_in_2fa(user_id: int, password: str):
    client = _clients.get(user_id)
    if not client:
        raise RuntimeError("No client found")
    user = await client.sign_in(password=password)
    return user


async def load_existing_session(user_id: int) -> bool:
    path = session_path(user_id) + ".session"
    if not os.path.exists(path):
        return False
    try:
        client = await create_client(user_id)
        if await client.is_user_authorized():
            return True
        await client.disconnect()
        del _clients[user_id]
    except Exception:
        pass
    return False


async def disconnect_client(user_id: int):
    client = _clients.pop(user_id, None)
    if client:
        try:
            await client.disconnect()
        except Exception:
            pass


async def logout_user(user_id: int):
    client = _clients.get(user_id)
    if client:
        try:
            await client.log_out()
        except Exception:
            pass
    await disconnect_client(user_id)
    import glob
    for f in glob.glob(session_path(user_id) + "*"):
        try:
            os.remove(f)
        except Exception:
            pass


async def start_campaign(user_id: int, messages: list[dict], progress_cb, done_cb):
    if user_id in _tasks and not _tasks[user_id].done():
        return False
    task = asyncio.create_task(_campaign_loop(user_id, messages, progress_cb, done_cb))
    _tasks[user_id] = task
    return True


async def cancel_campaign(user_id: int):
    task = _tasks.pop(user_id, None)
    if task and not task.done():
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass


async def get_pending_join_requests(user_id: int, channel: str) -> tuple[list, int]:
    """Return (list_of_ChatInviteImporter, total_count) of pending join requests."""
    client = _clients.get(user_id)
    if not client or not await client.is_user_authorized():
        raise RuntimeError("Not authorised. Please add your account first.")
    entity = await client.get_entity(channel)
    result = await client(GetChatInviteImportersRequest(
        peer=entity,
        offset_date=None,
        offset_user=InputUserEmpty(),
        limit=200,
        requested=True,
    ))
    return result.importers, result.count


async def accept_join_requests(user_id: int, channel: str, how_many: int) -> tuple[int, int]:
    """Accept up to how_many pending join requests. Returns (accepted, total_pending)."""
    client = _clients.get(user_id)
    if not client or not await client.is_user_authorized():
        raise RuntimeError("Not authorised. Please add your account first.")
    entity = await client.get_entity(channel)
    result = await client(GetChatInviteImportersRequest(
        peer=entity,
        offset_date=None,
        offset_user=InputUserEmpty(),
        limit=max(how_many, 200),
        requested=True,
    ))
    total = result.count
    to_accept = result.importers[:how_many]
    accepted = 0
    for importer in to_accept:
        input_user = None
        try:
            input_user = await client.get_input_entity(importer.user_id)
            await client(HideChatJoinRequestRequest(
                peer=entity,
                user_id=input_user,
                approved=True,
            ))
            accepted += 1
            await asyncio.sleep(0.05)
        except FloodWaitError as fw:
            await asyncio.sleep(fw.seconds + 2)
            try:
                await client(HideChatJoinRequestRequest(peer=entity, user_id=input_user, approved=True))
                accepted += 1
            except Exception:
                pass
        except Exception as ex:
            logger.warning(f"Accept join request failed for {importer.user_id}: {ex}")
    return accepted, total


async def _send_message_item(client, entity, msg: dict):
    """Send one message item (text or media) to entity."""
    if msg.get("media_path") and os.path.exists(msg["media_path"]):
        await client.send_file(entity, msg["media_path"], caption=msg.get("content") or "")
    elif msg.get("content"):
        await client.send_message(entity, msg["content"])


# Max concurrent sends — Telegram allows ~15–20 simultaneous requests
# before starting to rate-limit. Keep this at 15 for ultra-fast delivery.
_CONCURRENCY = 15


async def _campaign_loop(user_id: int, messages: list[dict], progress_cb, done_cb):
    client = _clients.get(user_id)
    if not client or not await client.is_user_authorized():
        await done_cb(user_id, "Not authorised. Please add your account first.")
        return

    is_premium = await db.check_premium_active(user_id)
    stats = await db.get_stats(user_id) or {}
    already_sent = stats.get("total_sent", 0)
    remaining_free = max(0, FREE_DM_LIMIT - already_sent) if not is_premium else 999_999

    try:
        dialogs = await client.get_dialogs()
        me = await client.get_me()
        targets = []
        for d in dialogs:
            e = d.entity
            if isinstance(e, User) and not e.bot and e.id != me.id:
                targets.append(e)

        total = len(targets)
        await db.create_campaign(user_id)
        await db.update_campaign(user_id, total=total, sent=0, status="running")
        await progress_cb(user_id, 0, total, None)

        # Shared mutable counters for concurrent workers
        sent_count = 0
        stopped = False
        semaphore = asyncio.Semaphore(_CONCURRENCY)

        async def send_to(entity):
            nonlocal sent_count, stopped
            if stopped:
                return
            if not is_premium and sent_count >= remaining_free:
                stopped = True
                return
            async with semaphore:
                try:
                    for msg in messages:
                        await _send_message_item(client, entity, msg)
                    sent_count += 1
                    await db.increment_sent(user_id, 1)
                    await db.update_campaign(user_id, sent=sent_count, status="running")
                    label = (
                        getattr(entity, "username", None)
                        or getattr(entity, "first_name", None)
                        or str(entity.id)
                    )
                    await progress_cb(user_id, sent_count, total, label)
                except FloodWaitError as fw:
                    logger.warning(f"FloodWait {fw.seconds}s for user {user_id}")
                    await asyncio.sleep(fw.seconds + 2)
                    # retry once after flood wait
                    try:
                        for msg in messages:
                            await _send_message_item(client, entity, msg)
                        sent_count += 1
                        await db.increment_sent(user_id, 1)
                    except Exception:
                        pass
                except UserPrivacyRestrictedError:
                    pass
                except Exception as ex:
                    logger.warning(f"Skip {entity.id}: {ex}")

        # Fire all sends concurrently in one gather call —
        # the semaphore keeps at most _CONCURRENCY running at once
        await asyncio.gather(*[send_to(e) for e in targets])

        if not is_premium and sent_count >= remaining_free:
            await done_cb(user_id, "free_limit")
        else:
            await db.update_campaign(user_id, status="done")
            await done_cb(user_id, None)

    except asyncio.CancelledError:
        await db.update_campaign(user_id, status="cancelled")
        raise
    except Exception as ex:
        logger.error(f"Campaign error for {user_id}: {ex}")
        await db.update_campaign(user_id, status="error")
        await done_cb(user_id, str(ex))
