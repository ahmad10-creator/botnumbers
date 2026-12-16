import asyncio
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import json
import os
import random
import re
import string
from http.server import BaseHTTPRequestHandler, HTTPServer
import io
import threading
import time
import telebot
from telebot.types import InlineKeyboardMarkup, InlineKeyboardButton
from telethon import TelegramClient
from telethon.errors import SessionPasswordNeededError
from telethon.sessions import StringSession

# ==========================================
# إعدادات البوت والادمن و API
# ==========================================
BOT_TOKEN = "9090751943:AAEMnchQNRIU8DUTjGrZPcug1-OW_SYappA"
ADMIN_ID = 8229338360
OWNER_USERNAME = "@X6_N9"
OWNER_URL = "https://t.me/X6_N9"
API_ID = 31798464
API_HASH = "3f59e5d6645252fca7276a25670007de"
DEFAULT_PRICE = 3
TELEGRAM_AUTH_SENDER_ID = 777000

# ملصقات تيليجرام المميزة (Custom Emoji / Premium Stickers)
# ضع sticker_id الحقيقي لأي ملصق مميز من تيليجرام أو custom_emoji_id لإظهار الإيموجي المميز في HTML
PREMIUM_STICKERS = {
    "welcome": {
        "pack_name": "tg_premium_pack",
        "sticker_id": "",
        "custom_emoji_id": "5368324170671202286",
        "fallback_emoji": "✨"
    },
    "numbers_section": {
        "pack_name": "tg_premium_numbers",
        "sticker_id": "",
        "custom_emoji_id": "5427009714745517609",
        "fallback_emoji": "📲"
    },
    "points_section": {
        "pack_name": "tg_premium_points",
        "sticker_id": "",
        "custom_emoji_id": "5258093637401193765",
        "fallback_emoji": "💎"
    },
    "broadcast_section": {
        "pack_name": "tg_premium_broadcast",
        "sticker_id": "",
        "custom_emoji_id": "5445284980978172316",
        "fallback_emoji": "📡"
    },
    "mods_section": {
        "pack_name": "tg_premium_mods",
        "sticker_id": "",
        "custom_emoji_id": "5377510185360257778",
        "fallback_emoji": "👑"
    },
    "success_code": {
        "pack_name": "tg_premium_success",
        "sticker_id": "",
        "custom_emoji_id": "5206607081334906820",
        "fallback_emoji": "⚡"
    }
}

bot = telebot.TeleBot(BOT_TOKEN, threaded=True, num_threads=24)
DB_FILE = "bot_data.json"
BACKUP_TAG = "#BOT_DB_BACKUP_V1"
admin_states = {}
_db_lock = threading.RLock()
_state_lock = threading.RLock()
_db_cache = None
_backup_dirty = False
_backup_last_sent = 0.0
_backup_msg_id = None

PERM_LABELS = {
    "broadcast": "نشر إذاعة",
    "add_num": "إضافة رقم",
    "publish_num": "نشر رقم",
    "edit_num": "تعديل وحذف رقم",
    "edit_points": "تعديل نقاط"
}

# حلقة asyncio مستقلة لتشغيل جلسات Telethon بأمان وسرعة
tg_loop = asyncio.new_event_loop()
threading.Thread(target=tg_loop.run_forever, daemon=True).start()
pending_logins = {}
_broadcast_executor = ThreadPoolExecutor(max_workers=20)

def run_async(coro, timeout=70):
    future = asyncio.run_coroutine_threadsafe(coro, tg_loop)
    return future.result(timeout=timeout)

def premium_emoji_html(key):
    meta = PREMIUM_STICKERS.get(key, {})
    fb = meta.get("fallback_emoji", "✨")
    eid = meta.get("custom_emoji_id")
    if eid:
        return f'<tg-emoji emoji-id="{eid}">{fb}</tg-emoji>'
    return fb

def send_premium_sticker(chat_id, key):
    meta = PREMIUM_STICKERS.get(key)
    if not meta:
        return
    sid = meta.get("sticker_id")
    if not sid:
        return
    try:
        bot.send_sticker(chat_id, sid)
    except Exception:
        pass

# ==========================================
# إدارة قاعدة البيانات (حفظ سحابي تلقائي على تيليجرام + ملف محلي)
# ==========================================
def _default_db():
    return {
        "users": {},
        "numbers": [],
        "next_num_id": 1,
        "admins": {},
        "pending_username_admins": {}
    }

def _normalize_db(data):
    if not isinstance(data, dict):
        return _default_db()
    data.setdefault("users", {})
    data.setdefault("numbers", [])
    data.setdefault("next_num_id", 1)
    data.setdefault("admins", {})
    data.setdefault("pending_username_admins", {})
    return data

def _restore_db_from_telegram():
    global _backup_msg_id
    try:
        chat = bot.get_chat(int(ADMIN_ID))
        pinned = getattr(chat, "pinned_message", None)
        if pinned and getattr(pinned, "document", None):
            cap = getattr(pinned, "caption", "") or ""
            if BACKUP_TAG in cap:
                file_info = bot.get_file(pinned.document.file_id)
                raw_bytes = bot.download_file(file_info.file_path)
                data = json.loads(raw_bytes.decode("utf-8"))
                _backup_msg_id = pinned.message_id
                print("✅ تم استرجاع النقاط والأرقام من النسخة المحفوظة في تيليجرام!")
                return _normalize_db(data)
    except Exception as exc:
        print(f"⚠️ ملاحظة أثناء فحص نسخة تيليجرام: {exc}")
    return None

def _push_backup_to_telegram(snapshot_json):
    global _backup_msg_id, _backup_last_sent
    try:
        bio = io.BytesIO(snapshot_json.encode("utf-8"))
        bio.name = "bot_data.json"
        caption = f"{BACKUP_TAG}\n💾 نسخة تلقائية للنقاط والأرقام ({datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M:%S')} UTC)"
        sent = bot.send_document(
            int(ADMIN_ID),
            bio,
            caption=caption,
            disable_notification=True
        )
        old_id = _backup_msg_id
        _backup_msg_id = sent.message_id
        _backup_last_sent = time.time()
        try:
            bot.pin_chat_message(int(ADMIN_ID), sent.message_id, disable_notification=True)
        except Exception:
            pass
        if old_id and old_id != sent.message_id:
            try:
                bot.delete_message(int(ADMIN_ID), old_id)
            except Exception:
                pass
    except Exception as exc:
        print(f"⚠️ تعذر رفع النسخة إلى تيليجرام: {exc}")

def _backup_worker():
    global _backup_dirty
    while True:
        time.sleep(2.5)
        snapshot = None
        with _db_lock:
            if _backup_dirty and _db_cache is not None:
                _backup_dirty = False
                snapshot = json.dumps(_db_cache, ensure_ascii=False, indent=2)
        if snapshot:
            _push_backup_to_telegram(snapshot)

threading.Thread(target=_backup_worker, daemon=True).start()

def load_db():
    global _db_cache
    with _db_lock:
        if _db_cache is not None:
            return _db_cache

        tg_data = _restore_db_from_telegram()
        if tg_data is not None:
            _db_cache = tg_data
            try:
                with open(DB_FILE, "w", encoding="utf-8") as f:
                    json.dump(_db_cache, f, ensure_ascii=False, indent=2)
            except Exception:
                pass
            return _db_cache

        if os.path.exists(DB_FILE):
            try:
                with open(DB_FILE, "r", encoding="utf-8") as f:
                    data = json.load(f)
                    _db_cache = _normalize_db(data)
                    return _db_cache
            except Exception:
                pass

        _db_cache = _default_db()
        return _db_cache

def save_db(data=None):
    global _db_cache, _backup_dirty
    with _db_lock:
        target = _normalize_db(data if data is not None else (_db_cache if _db_cache is not None else _default_db()))
        _db_cache = target
        _backup_dirty = True

        try:
            tmp_file = f"{DB_FILE}.tmp"
            with open(tmp_file, "w", encoding="utf-8") as f:
                json.dump(target, f, ensure_ascii=False, indent=2)
            os.replace(tmp_file, DB_FILE)
        except Exception:
            pass

def generate_ref_code(existing_codes):
    while True:
        code = "".join(random.choices(string.ascii_uppercase + string.digits, k=8))
        if code not in existing_codes:
            return code

def get_or_create_user(user_id, ref_arg=None, username=None):
    with _db_lock:
        db = load_db()
        uid = str(user_id)
        clean_uname = username.lstrip("@").lower() if username else None
        changed = False

        if uid not in db["users"]:
            existing_codes = {u.get("ref_code") for u in db["users"].values()}
            new_code = generate_ref_code(existing_codes)
            invited_by = None

            if ref_arg:
                for owner_id, udata in db["users"].items():
                    if udata.get("ref_code") == ref_arg and owner_id != uid:
                        invited_by = owner_id
                        cur_pts = round(float(db["users"][owner_id].get("points", 0)) + 0.001, 6)
                        db["users"][owner_id]["points"] = cur_pts
                        try:
                            bot.send_message(
                                int(owner_id),
                                f"🎉 دخل شخص جديد عبر رابط دعوتك!\n"
                                f"➕ تم إضافة 0.001 نقطة إلى رصيدك.\n"
                                f"💠 رصيدك الحالي: {cur_pts:g} نقطة."
                            )
                        except Exception:
                            pass
                        break

            db["users"][uid] = {
                "points": 0,
                "ref_code": new_code,
                "invited_by": invited_by,
                "username": clean_uname
            }
            changed = True
        else:
            if clean_uname and db["users"][uid].get("username") != clean_uname:
                db["users"][uid]["username"] = clean_uname
                changed = True

        if clean_uname and clean_uname in db.get("pending_username_admins", {}):
            pending_entry = db["pending_username_admins"].pop(clean_uname)
            db.setdefault("admins", {})[uid] = {
                "label": f"@{clean_uname}",
                "perms": pending_entry.get("perms", {})
            }
            changed = True

        if changed:
            save_db(db)
        return db["users"][uid]

# ==========================================
# التحقق من صلاحيات الأدمن والمشرفين
# ==========================================
def is_owner(user_id):
    return int(user_id) == int(ADMIN_ID)

def get_admin_perms(db, user_id):
    if is_owner(user_id):
        return {k: True for k in PERM_LABELS}
    admin_info = db.get("admins", {}).get(str(user_id))
    if not admin_info:
        return {}
    return admin_info.get("perms", {})

def is_staff(db, user_id):
    if is_owner(user_id):
        return True
    perms = get_admin_perms(db, user_id)
    return any(perms.values())

def has_perm(db, user_id, perm_key):
    if is_owner(user_id):
        return True
    return bool(get_admin_perms(db, user_id).get(perm_key, False))

# ==========================================
# دوال تسجيل الدخول ومراقبة رسائل تحقق تيليجرام (777000)
# ==========================================
def _msg_timestamp_utc(msg):
    dt = getattr(msg, "date", None)
    if not dt:
        return 0.0
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc).timestamp()

def _format_utc_time(ts):
    if not ts:
        return "غير متوفر"
    return datetime.fromtimestamp(float(ts), tz=timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")

async def _get_latest_auth_msg_id(client):
    try:
        msgs = await client.get_messages(TELEGRAM_AUTH_SENDER_ID, limit=1)
        if msgs and msgs[0]:
            return int(msgs[0].id)
    except Exception:
        pass
    return 0

async def _request_login_code(phone):
    client = TelegramClient(StringSession(), int(API_ID), str(API_HASH))
    await client.connect()
    sent = await client.send_code_request(phone)
    return client, sent.phone_code_hash

async def _complete_login_code(client, phone, code, phone_code_hash):
    clean_code = re.sub(r"\D", "", str(code or ""))
    if not clean_code:
        try:
            await client.disconnect()
        except Exception:
            pass
        return "error", None, 0, "رمز التحقق غير صالح"
    try:
        await client.sign_in(phone=phone, code=clean_code, phone_code_hash=phone_code_hash)
        last_id = await _get_latest_auth_msg_id(client)
        session_str = client.session.save()
        try:
            await client.disconnect()
        except Exception:
            pass
        return "ok", session_str, last_id, None
    except SessionPasswordNeededError:
        return "need_password", None, 0, None
    except Exception as exc:
        try:
            await client.disconnect()
        except Exception:
            pass
        return "error", None, 0, f"{type(exc).__name__}: {exc}"

async def _complete_login_password(client, password):
    try:
        await client.sign_in(password=password)
        last_id = await _get_latest_auth_msg_id(client)
        session_str = client.session.save()
        return True, session_str, last_id, None
    except Exception as exc:
        return False, None, 0, f"{type(exc).__name__}: {exc}"
    finally:
        try:
            await client.disconnect()
        except Exception:
            pass

def _extract_telegram_login_code(text):
    if not text:
        return None

    kw_match = re.search(
        r"(?:login\s*code|code|رمز(?:\s*الدخول)?|كود(?:\s*الدخول)?)[^\d]{0,20}(\d{5,8})",
        text,
        flags=re.IGNORECASE
    )
    if kw_match and kw_match.group(1) != str(TELEGRAM_AUTH_SENDER_ID):
        return kw_match.group(1)

    five_digit = [
        m for m in re.findall(r"(?<!\d)(\d{5})(?!\d)", text)
        if m != str(TELEGRAM_AUTH_SENDER_ID)
    ]
    if five_digit:
        return five_digit[0]

    other_codes = [
        m for m in re.findall(r"(?<!\d)(\d{5,8})(?!\d)", text)
        if m != str(TELEGRAM_AUTH_SENDER_ID)
    ]
    if other_codes:
        return other_codes[0]

    return None

async def _wait_for_new_telegram_auth_code(session_str, min_msg_id, used_codes, wait_seconds=55):
    client = TelegramClient(StringSession(session_str), int(API_ID), str(API_HASH))
    await client.connect()
    try:
        if not await client.is_user_authorized():
            return None, min_msg_id, 0.0, "", "الجلسة غير مفعلة"

        try:
            await client.get_dialogs(limit=10)
        except Exception:
            pass

        current_latest_id = await _get_latest_auth_msg_id(client)
        baseline_id = max(int(min_msg_id or 0), current_latest_id)
        last_seen_msg_text = ""

        deadline = time.time() + wait_seconds
        while time.time() < deadline:
            try:
                msgs = await client.get_messages(TELEGRAM_AUTH_SENDER_ID, limit=5)
            except Exception:
                msgs = []

            for msg in msgs:
                if not msg:
                    continue
                msg_id = int(msg.id)
                raw_txt = getattr(msg, "message", "") or ""
                if msg_id > baseline_id:
                    last_seen_msg_text = raw_txt
                    code = _extract_telegram_login_code(raw_txt)
                    if code and code not in used_codes:
                        msg_ts = _msg_timestamp_utc(msg)
                        return code, msg_id, msg_ts, raw_txt, None

            await asyncio.sleep(0.8)

        return None, baseline_id, 0.0, last_seen_msg_text, "لم يصل كود دخول جديد من تيليجرام خلال المهلة"
    finally:
        try:
            await client.disconnect()
        except Exception:
            pass

# ==========================================
# الأزرار والملصقات المميزة لكل قسم وداخله
# ==========================================
SECTION_BADGES = {
    "main_buy": "⚡",
    "main_points": "💠",
    "main_ref": "🔗",
    "main_topup": "🔋",
    "main_admin": "🛡️",
    "admin_nums": "📲",
    "admin_broadcast": "📡",
    "admin_points": "🪙",
    "admin_mods": "🟧",
    "nums_add": "📥",
    "nums_list": "🗂️",
    "nums_publish": "📣",
    "nums_unpublish": "🔕",
    "nums_delete": "🧨",
    "mods_add": "🟠",
    "mods_item": "🔸",
    "mods_pending": "⏳",
    "mods_perm_on": "🟠✅",
    "mods_perm_off": "🟠❌",
    "mods_save": "🔶",
    "back": "↩️"
}

def styled_button(text, callback_data=None, url=None, style="primary"):
    if url:
        return InlineKeyboardButton(text=text, url=url)
    return InlineKeyboardButton(text=text, callback_data=callback_data)

def main_menu_keyboard(user_id, db=None):
    if db is None:
        db = load_db()
    kb = InlineKeyboardMarkup()
    kb.row(styled_button(f"{SECTION_BADGES['main_buy']} شراء رقم", callback_data="buy_number", style="primary"))
    kb.row(
        styled_button(f"{SECTION_BADGES['main_points']} نقاطي", callback_data="my_points", style="primary"),
        styled_button(f"{SECTION_BADGES['main_ref']} رابط دعوة", callback_data="ref_link", style="primary")
    )
    kb.row(styled_button(f"{SECTION_BADGES['main_topup']} شحن النقاط", callback_data="topup_points", style="primary"))
    if is_staff(db, user_id):
        kb.row(styled_button(f"{SECTION_BADGES['main_admin']} لوحة الأدمن", callback_data="admin_panel", style="primary"))
    return kb

def topup_points_keyboard():
    kb = InlineKeyboardMarkup()
    kb.row(styled_button("🟢 المالك", callback_data="owner_account", style="success"))
    kb.row(styled_button(f"{SECTION_BADGES['back']} رجوع", callback_data="back_home", style="primary"))
    return kb

def admin_keyboard(user_id, db=None):
    if db is None:
        db = load_db()
    kb = InlineKeyboardMarkup()
    if has_perm(db, user_id, "add_num") or has_perm(db, user_id, "publish_num") or has_perm(db, user_id, "edit_num"):
        kb.row(styled_button(f"{SECTION_BADGES['admin_nums']} قسم الأرقام", callback_data="admin_nums_menu", style="primary"))
    if has_perm(db, user_id, "broadcast"):
        kb.row(styled_button(f"{SECTION_BADGES['admin_broadcast']} قسم الإذاعة", callback_data="admin_broadcast", style="primary"))
    if has_perm(db, user_id, "edit_points"):
        kb.row(styled_button(f"{SECTION_BADGES['admin_points']} تعديل نقاط مستخدم", callback_data="admin_edit_points", style="primary"))
    if is_owner(user_id):
        kb.row(styled_button(f"{SECTION_BADGES['admin_mods']} إضافة مشرفين", callback_data="admin_moderators_menu", style="warning"))
    kb.row(styled_button(f"{SECTION_BADGES['back']} رجوع للقائمة الرئيسية", callback_data="back_home", style="primary"))
    return kb

def admin_numbers_menu_keyboard(user_id, db=None):
    if db is None:
        db = load_db()
    kb = InlineKeyboardMarkup()
    if has_perm(db, user_id, "add_num"):
        kb.row(styled_button(f"{SECTION_BADGES['nums_add']} إضافة وتسجيل رقم", callback_data="admin_start_add_num", style="primary"))
    if has_perm(db, user_id, "publish_num") or has_perm(db, user_id, "edit_num"):
        kb.row(styled_button(f"{SECTION_BADGES['nums_list']} الأرقام المسجلة", callback_data="admin_manage_nums", style="primary"))
    kb.row(styled_button(f"{SECTION_BADGES['back']} رجوع للوحة الأدمن", callback_data="admin_panel", style="primary"))
    return kb

def registered_num_keyboard(num_id, user_id, db, is_published=False):
    kb = InlineKeyboardMarkup()
    if has_perm(db, user_id, "publish_num"):
        if is_published:
            kb.row(styled_button(f"{SECTION_BADGES['nums_unpublish']} إزالة من المنشور", callback_data=f"unpublish_num_{num_id}", style="primary"))
        else:
            kb.row(styled_button(f"{SECTION_BADGES['nums_publish']} نشر الرقم", callback_data=f"publish_num_{num_id}", style="primary"))

    bottom_row = [styled_button(f"{SECTION_BADGES['back']} رجوع", callback_data="admin_manage_nums", style="danger")]
    if has_perm(db, user_id, "edit_num"):
        bottom_row.append(styled_button(f"{SECTION_BADGES['nums_delete']} حذف الرقم", callback_data=f"del_num_{num_id}", style="danger"))
    kb.row(*bottom_row)
    return kb

def moderators_menu_keyboard(db):
    kb = InlineKeyboardMarkup()
    kb.row(styled_button(f"{SECTION_BADGES['mods_add']} إضافة مشرف جديد", callback_data="mod_add_start", style="warning"))

    for mod_id, info in db.get("admins", {}).items():
        lbl = info.get("label") or mod_id
        kb.row(styled_button(f"{SECTION_BADGES['mods_item']} {lbl} ({mod_id})", callback_data=f"mod_edit_existing_{mod_id}", style="warning"))

    for uname in db.get("pending_username_admins", {}):
        kb.row(styled_button(f"{SECTION_BADGES['mods_pending']} @{uname} (بانتظار الدخول)", callback_data=f"mod_del_pending_{uname}", style="warning"))

    kb.row(styled_button(f"{SECTION_BADGES['back']} رجوع للوحة الأدمن", callback_data="admin_panel", style="primary"))
    return kb

def moderator_perms_keyboard(perms, save_cb="mod_save_new", cancel_cb="admin_moderators_menu", delete_cb=None):
    kb = InlineKeyboardMarkup()
    for key, title in PERM_LABELS.items():
        badge = SECTION_BADGES["mods_perm_on"] if perms.get(key, False) else SECTION_BADGES["mods_perm_off"]
        kb.row(styled_button(f"{badge} {title}", callback_data=f"mod_toggle_{key}", style="warning"))
    kb.row(styled_button(f"{SECTION_BADGES['mods_save']} حفظ الصلاحيات", callback_data=save_cb, style="warning"))
    if delete_cb:
        kb.row(styled_button(f"{SECTION_BADGES['nums_delete']} إزالة المشرف", callback_data=delete_cb, style="danger"))
    kb.row(styled_button(f"{SECTION_BADGES['back']} رجوع", callback_data=cancel_cb, style="primary"))
    return kb

def back_keyboard(target="back_home"):
    kb = InlineKeyboardMarkup()
    kb.row(styled_button(f"{SECTION_BADGES['back']} رجوع", callback_data=target, style="primary"))
    return kb

def get_num_by_id(db, num_id):
    return next((n for n in db.get("numbers", []) if int(n["id"]) == int(num_id)), None)

def render_registered_numbers_list(db, user_id):
    nums = db.get("numbers", [])
    if not nums:
        return "📭 لا توجد أرقام مسجلة حالياً.", back_keyboard("admin_nums_menu")

    kb = InlineKeyboardMarkup()
    for item in nums:
        if item.get("published"):
            state_tag = "🟢 منشور"
        elif item.get("sold"):
            state_tag = "🟡 مباع"
        else:
            state_tag = "🔵 مسجل"
        kb.row(styled_button(f"📲 {item['number']} | {state_tag}", callback_data=f"open_num_{item['id']}", style="primary"))

    if has_perm(db, user_id, "edit_num"):
        kb.row(styled_button(f"{SECTION_BADGES['nums_delete']} حذف السجل بالكامل", callback_data="clear_all_nums", style="danger"))
    kb.row(styled_button(f"{SECTION_BADGES['back']} رجوع", callback_data="admin_nums_menu", style="danger"))
    return "🗂️ **الأرقام المسجلة:**\nاضغط على أي رقم للتحكم أو الحذف:", kb

# ==========================================
# إدارة الحالات بشكل آمن وسريع
# ==========================================
def set_admin_state(uid, state):
    with _state_lock:
        admin_states[uid] = state

def get_admin_state(uid):
    with _state_lock:
        return admin_states.get(uid)

def pop_admin_state(uid):
    with _state_lock:
        return admin_states.pop(uid, None)

# ==========================================
# أوامر البوت والتعامل مع الأزرار
# ==========================================
@bot.message_handler(commands=["start"])
def handle_start(message):
    pop_admin_state(message.from_user.id)
    with _state_lock:
        pending_logins.pop(message.from_user.id, None)
    parts = message.text.split(maxsplit=1)
    ref_arg = parts[1].strip() if len(parts) > 1 else None
    get_or_create_user(
        message.from_user.id,
        ref_arg=ref_arg,
        username=getattr(message.from_user, "username", None)
    )
    db = load_db()
    send_premium_sticker(message.chat.id, "welcome")

    bot.send_message(
        message.chat.id,
        f"{premium_emoji_html('welcome')} <b>أهلاً بك في بوت الأرقام!</b>\nاختر من الأزرار بالأسفل:",
        parse_mode="HTML",
        reply_markup=main_menu_keyboard(message.from_user.id, db)
    )

@bot.callback_query_handler(func=lambda call: True)
def handle_callbacks(call):
    uid = call.from_user.id
    user = get_or_create_user(uid, username=getattr(call.from_user, "username", None))
    db = load_db()

    if call.data == "back_home":
        pop_admin_state(uid)
        with _state_lock:
            pending_logins.pop(uid, None)
        bot.edit_message_text(
            f"{premium_emoji_html('welcome')} <b>أهلاً بك في بوت الأرقام!</b>\nاختر من الأزرار بالأسفل:",
            call.message.chat.id,
            call.message.message_id,
            parse_mode="HTML",
            reply_markup=main_menu_keyboard(uid, db)
        )

    elif call.data == "my_points":
        pts = f"{float(user.get('points', 0)):g}"
        bot.edit_message_text(
            f"{premium_emoji_html('points_section')} <b>نقاطك الحالية:</b> <code>{pts}</code> نقطة\n\n"
            f"اجمع النقاط عبر مشاركة رابط الدعوة الخاص بك (كل شخص = 1 نقطة).",
            call.message.chat.id,
            call.message.message_id,
            parse_mode="HTML",
            reply_markup=back_keyboard("back_home")
        )

    elif call.data == "ref_link":
        bot_username = bot.get_me().username
        link = f"https://t.me/{bot_username}?start={user['ref_code']}"
        bot.edit_message_text(
            f"🔗 <b>رابط الدعوة الخاص بك:</b>\n<code>{link}</code>\n\n"
            f"🎁 كل شخص يدخل البوت من رابطك تحصل على <b>0.001 نقطة</b> فوراً.",
            call.message.chat.id,
            call.message.message_id,
            parse_mode="HTML",
            reply_markup=back_keyboard("back_home")
        )

    elif call.data == "topup_points":
        bot.edit_message_text(
            f"🔋 إذا ردت تشحن نقاطك تواصل مع المالك\n{OWNER_USERNAME}",
            call.message.chat.id,
            call.message.message_id,
            reply_markup=topup_points_keyboard()
        )

    elif call.data == "owner_account":
        kb = InlineKeyboardMarkup()
        kb.row(styled_button("💬 فتح حساب المالك", url=OWNER_URL, style="success"))
        kb.row(styled_button(f"{SECTION_BADGES['back']} رجوع", callback_data="topup_points", style="primary"))
        bot.edit_message_text(
            f"{premium_emoji_html('mods_section')} <b>حساب المالك:</b>\n"
            f"• اليوزر: <code>{OWNER_USERNAME}</code>\n"
            f"• الآيدي: <code>{ADMIN_ID}</code>",
            call.message.chat.id,
            call.message.message_id,
            parse_mode="HTML",
            reply_markup=kb
        )

    elif call.data == "buy_number":
        with _db_lock:
            available = [n for n in db.get("numbers", []) if n.get("published") and not n.get("sold")]
        if not available:
            bot.edit_message_text(
                f"{premium_emoji_html('numbers_section')} ستتم إضافة أرقام قريباً.",
                call.message.chat.id,
                call.message.message_id,
                parse_mode="HTML",
                reply_markup=back_keyboard("back_home")
            )
            return

        kb = InlineKeyboardMarkup()
        for item in available:
            price = int(item.get("price", DEFAULT_PRICE))
            label = f"⚡ {item['number']} | {price} نقطة"
            kb.row(styled_button(label, callback_data=f"select_num_{item['id']}", style="primary"))
        kb.row(styled_button(f"{SECTION_BADGES['back']} رجوع", callback_data="back_home", style="primary"))

        bot.edit_message_text(
            f"{premium_emoji_html('numbers_section')} <b>اختر الرقم المطلوب للشراء:</b>",
            call.message.chat.id,
            call.message.message_id,
            parse_mode="HTML",
            reply_markup=kb
        )

    elif call.data.startswith("select_num_"):
        num_id = int(call.data.split("_")[-1])
        with _db_lock:
            selected = get_num_by_id(db, num_id)
            if not selected or not selected.get("published") or selected.get("sold"):
                bot.answer_callback_query(call.id, "❌ هذا الرقم غير متاح حالياً.", show_alert=True)
                return

            user_pts = float(db["users"][str(uid)].get("points", 0))
            price = float(selected.get("price", DEFAULT_PRICE))

            if user_pts < price:
                bot.answer_callback_query(
                    call.id,
                    f"❌ نقاطك غير كافية! تحتاج {price} نقطة ولديك {user_pts} نقطة.",
                    show_alert=True
                )
                return

            requested_utc_ts = datetime.now(timezone.utc).timestamp()
            db["users"][str(uid)]["points"] = round(user_pts - price, 6)
            selected["sold"] = True
            selected["published"] = False
            selected["buyer_id"] = uid
            save_db(db)

            selected_number = selected["number"]
            selected_session = selected.get("session")
            used_codes = set(selected.get("used_codes", []))
            min_msg_id = int(selected.get("last_msg_id", 0))

        bot.edit_message_text(
            f"{premium_emoji_html('success_code')} <b>تم حجز الرقم وصرف {price} نقطة!</b>\n\n"
            f"📲 <b>الرقم:</b> <code>{selected_number}</code>\n"
            f"🕒 <b>وقت الطلب:</b> <code>{_format_utc_time(requested_utc_ts)}</code>\n"
            f"⚡ <b>اطلب كود دخول تيليجرام الآن على الرقم...</b>",
            call.message.chat.id,
            call.message.message_id,
            parse_mode="HTML"
        )

        fetched_code = None
        new_last_id = min_msg_id
        msg_ts = 0.0
        raw_msg_text = ""
        err_reason = ""

        if selected_session:
            try:
                fetched_code, new_last_id, msg_ts, raw_msg_text, err_reason = run_async(
                    _wait_for_new_telegram_auth_code(
                        selected_session,
                        min_msg_id,
                        used_codes,
                        wait_seconds=55
                    ),
                    timeout=65
                )
            except Exception as exc:
                fetched_code = None
                err_reason = f"{type(exc).__name__}: {exc}"
        else:
            err_reason = "لا توجد جلسة مسجلة للرقم"

        with _db_lock:
            db = load_db()
            selected = get_num_by_id(db, num_id)
            if selected:
                selected["last_msg_id"] = max(int(selected.get("last_msg_id", 0)), int(new_last_id))
                if fetched_code:
                    used_codes.add(fetched_code)
                    selected["used_codes"] = list(used_codes)
                    selected["code"] = fetched_code
                else:
                    db["users"][str(uid)]["points"] = round(float(db["users"][str(uid)].get("points", 0)) + price, 6)
                    selected["sold"] = False
                    selected["published"] = True
                    selected["buyer_id"] = None
            save_db(db)
            remaining_pts = db["users"][str(uid)]["points"]

        if fetched_code:
            send_premium_sticker(call.message.chat.id, "success_code")
            bot.edit_message_text(
                f"{premium_emoji_html('success_code')} <b>تم استلام كود الدخول الجديد من تيليجرام!</b>\n\n"
                f"📲 <b>الرقم:</b> <code>{selected_number}</code>\n"
                f"🔑 <b>الكود:</b> <code>{fetched_code}</code>\n"
                f"🕒 <b>وقت وصول الرسالة:</b> <code>{_format_utc_time(msg_ts)}</code>\n"
                f"💠 <b>نقاطك المتبقية:</b> <code>{remaining_pts}</code> نقطة",
                call.message.chat.id,
                call.message.message_id,
                parse_mode="HTML",
                reply_markup=back_keyboard("back_home")
            )
            try:
                bot.send_message(
                    int(ADMIN_ID),
                    f"🛒 <b>تم تسليم كود دخول جديد من تيليجرام:</b>\n"
                    f"📲 الرقم: <code>{selected_number}</code>\n"
                    f"👤 المشتري: <code>{uid}</code>\n"
                    f"🔑 الكود: <code>{fetched_code}</code>\n"
                    f"🕒 وقت وصول الكود: <code>{_format_utc_time(msg_ts)}</code>\n"
                    f"📩 نص الرسالة:\n<code>{raw_msg_text[:400]}</code>",
                    parse_mode="HTML"
                )
            except Exception:
                pass
        else:
            bot.edit_message_text(
                f"⚠️ <b>لم يصل كود دخول جديد من تيليجرام خلال المهلة.</b>\n"
                f"💠 تم إرجاع <code>{price}</code> نقطة إلى رصيدك تلقائياً.",
                call.message.chat.id,
                call.message.message_id,
                parse_mode="HTML",
                reply_markup=back_keyboard("back_home")
            )
            try:
                bot.send_message(
                    int(ADMIN_ID),
                    f"⚠️ <b>تعذر جلب كود للرقم:</b> <code>{selected_number}</code>\n"
                    f"• السبب: <code>{err_reason}</code>\n"
                    f"• آخر رسالة التقطت: <code>{raw_msg_text[:250]}</code>",
                    parse_mode="HTML"
                )
            except Exception:
                pass

    # ==========================================
    # لوحة تحكم الأدمن والمشرفين
    # ==========================================
    elif call.data == "admin_panel":
        if not is_staff(db, uid):
            bot.answer_callback_query(call.id, "⛔ هذا القسم للأدمن والمشرفين فقط.", show_alert=True)
            return
        pop_admin_state(uid)
        bot.edit_message_text(
            f"{premium_emoji_html('mods_section')} <b>لوحة تحكم الأدمن</b>\nاختر القسم المطلوب:",
            call.message.chat.id,
            call.message.message_id,
            parse_mode="HTML",
            reply_markup=admin_keyboard(uid, db)
        )

    elif call.data == "admin_broadcast":
        if not has_perm(db, uid, "broadcast"):
            bot.answer_callback_query(call.id, "⛔ ليس لديك صلاحية نشر الإذاعة.", show_alert=True)
            return
        total_users = len(db.get("users", {}))
        set_admin_state(uid, {"step": "wait_broadcast"})
        bot.edit_message_text(
            f"{premium_emoji_html('broadcast_section')} <b>قسم الإذاعة</b>\n\n"
            f"👥 عدد مستخدمي البوت المسجلين: <code>{total_users}</code> شخص\n"
            f"أرسل رسالة الإذاعة الآن (نص، صورة، فيديو، أو ملف) وسيتم إرسالها بسرعة فائقة:",
            call.message.chat.id,
            call.message.message_id,
            parse_mode="HTML",
            reply_markup=back_keyboard("admin_panel")
        )

    elif call.data == "admin_moderators_menu":
        if not is_owner(uid):
            bot.answer_callback_query(call.id, "⛔ هذا القسم لمالك البوت فقط.", show_alert=True)
            return
        pop_admin_state(uid)
        bot.edit_message_text(
            f"{premium_emoji_html('mods_section')} <b>قسم إدارة المشرفين</b>\n"
            "يمكنك إضافة مشرف جديد أو تعديل صلاحيات المشرفين الحاليين:",
            call.message.chat.id,
            call.message.message_id,
            parse_mode="HTML",
            reply_markup=moderators_menu_keyboard(db)
        )

    elif call.data == "mod_add_start" and is_owner(uid):
        set_admin_state(uid, {"step": "wait_mod_target"})
        bot.edit_message_text(
            f"{premium_emoji_html('mods_section')} <b>إضافة مشرف جديد</b>\n\n"
            "أرسل آيدي الشخص أو يوزره مع <code>@</code> الآن:\n"
            "مثال: <code>8229338360</code> أو <code>@username</code>",
            call.message.chat.id,
            call.message.message_id,
            parse_mode="HTML",
            reply_markup=back_keyboard("admin_moderators_menu")
        )

    elif call.data.startswith("mod_toggle_") and is_owner(uid):
        perm_key = call.data.replace("mod_toggle_", "", 1)
        st = get_admin_state(uid)
        if not st or st.get("step") not in ("config_new_mod", "edit_existing_mod"):
            bot.answer_callback_query(call.id, "⚠️ انتهت الجلسة، أعد فتح المشرف.", show_alert=True)
            return

        perms = st.setdefault("perms", {k: False for k in PERM_LABELS})
        if perm_key in PERM_LABELS:
            perms[perm_key] = not perms.get(perm_key, False)

        is_existing = st.get("step") == "edit_existing_mod"
        save_cb = "mod_save_existing" if is_existing else "mod_save_new"
        del_cb = f"mod_remove_{st.get('target_id')}" if is_existing else None

        bot.edit_message_text(
            f"{premium_emoji_html('mods_section')} <b>اختر صلاحيات المشرف:</b> <code>{st.get('target_label')}</code>\n"
            f"اضغط على الصلاحية لتفعيلها (🟠✅) أو إلغائها (🟠❌):",
            call.message.chat.id,
            call.message.message_id,
            parse_mode="HTML",
            reply_markup=moderator_perms_keyboard(perms, save_cb=save_cb, delete_cb=del_cb)
        )

    elif call.data == "mod_save_new" and is_owner(uid):
        st = pop_admin_state(uid)
        if not st or st.get("step") != "config_new_mod":
            bot.answer_callback_query(call.id, "⚠️ لا توجد بيانات لحفظها.", show_alert=True)
            return

        perms = st.get("perms", {})
        target_id = st.get("target_id")
        target_username = st.get("target_username")
        target_label = st.get("target_label")

        with _db_lock:
            db = load_db()
            if target_id:
                db.setdefault("admins", {})[str(target_id)] = {
                    "label": target_label,
                    "perms": perms
                }
                save_db(db)
                try:
                    bot.send_message(
                        int(target_id),
                        f"{premium_emoji_html('mods_section')} <b>تمت ترقيتك كمشرف في البوت!</b>\nأرسل /start لإظهار لوحة الأدمن بصلاحياتك.",
                        parse_mode="HTML"
                    )
                except Exception:
                    pass
            elif target_username:
                db.setdefault("pending_username_admins", {})[target_username] = {
                    "perms": perms
                }
                save_db(db)

        bot.answer_callback_query(call.id, "✅ تم حفظ صلاحيات المشرف بنجاح!", show_alert=True)
        bot.edit_message_text(
            f"✅ <b>تم حفظ المشرف:</b> <code>{target_label}</code>\nاختر من القائمة بالأسفل:",
            call.message.chat.id,
            call.message.message_id,
            parse_mode="HTML",
            reply_markup=moderators_menu_keyboard(db)
        )

    elif call.data.startswith("mod_edit_existing_") and is_owner(uid):
        mod_id = call.data.replace("mod_edit_existing_", "", 1)
        info = db.get("admins", {}).get(mod_id)
        if not info:
            bot.answer_callback_query(call.id, "❌ المشرف غير موجود.", show_alert=True)
            return

        perms = {k: bool(info.get("perms", {}).get(k, False)) for k in PERM_LABELS}
        label = info.get("label") or mod_id
        set_admin_state(uid, {
            "step": "edit_existing_mod",
            "target_id": mod_id,
            "target_label": label,
            "perms": perms
        })
        bot.edit_message_text(
            f"{premium_emoji_html('mods_section')} <b>تعديل صلاحيات المشرف:</b> <code>{label}</code> (<code>{mod_id}</code>)\n"
            f"اضغط على الصلاحية لتفعيلها (🟠✅) أو إلغائها (🟠❌):",
            call.message.chat.id,
            call.message.message_id,
            parse_mode="HTML",
            reply_markup=moderator_perms_keyboard(
                perms,
                save_cb="mod_save_existing",
                delete_cb=f"mod_remove_{mod_id}"
            )
        )

    elif call.data == "mod_save_existing" and is_owner(uid):
        st = pop_admin_state(uid)
        if not st or st.get("step") != "edit_existing_mod":
            bot.answer_callback_query(call.id, "⚠️ انتهت الجلسة.", show_alert=True)
            return

        mod_id = str(st.get("target_id"))
        with _db_lock:
            db = load_db()
            if mod_id in db.get("admins", {}):
                db["admins"][mod_id]["perms"] = st.get("perms", {})
                save_db(db)

        bot.answer_callback_query(call.id, "✅ تم تحديث صلاحيات المشرف!", show_alert=True)
        bot.edit_message_text(
            f"{premium_emoji_html('mods_section')} <b>قسم إدارة المشرفين</b>\nتم تحديث الصلاحيات بنجاح:",
            call.message.chat.id,
            call.message.message_id,
            parse_mode="HTML",
            reply_markup=moderators_menu_keyboard(db)
        )

    elif call.data.startswith("mod_remove_") and is_owner(uid):
        mod_id = call.data.replace("mod_remove_", "", 1)
        pop_admin_state(uid)
        with _db_lock:
            db = load_db()
            db.get("admins", {}).pop(mod_id, None)
            save_db(db)
        bot.answer_callback_query(call.id, "🗑 تم إزالة المشرف.", show_alert=True)
        bot.edit_message_text(
            f"{premium_emoji_html('mods_section')} <b>قسم إدارة المشرفين</b>\nتمت إزالة المشرف:",
            call.message.chat.id,
            call.message.message_id,
            parse_mode="HTML",
            reply_markup=moderators_menu_keyboard(db)
        )

    elif call.data.startswith("mod_del_pending_") and is_owner(uid):
        uname = call.data.replace("mod_del_pending_", "", 1)
        with _db_lock:
            db = load_db()
            db.get("pending_username_admins", {}).pop(uname, None)
            save_db(db)
        bot.answer_callback_query(call.id, "🗑 تم إلغاء الدعوة المعلقة للمشرف.", show_alert=True)
        bot.edit_message_text(
            f"{premium_emoji_html('mods_section')} <b>قسم إدارة المشرفين</b>",
            call.message.chat.id,
            call.message.message_id,
            parse_mode="HTML",
            reply_markup=moderators_menu_keyboard(db)
        )

    elif call.data == "admin_nums_menu":
        if not (has_perm(db, uid, "add_num") or has_perm(db, uid, "publish_num") or has_perm(db, uid, "edit_num")):
            bot.answer_callback_query(call.id, "⛔ ليس لديك صلاحية الدخول لقسم الأرقام.", show_alert=True)
            return
        pop_admin_state(uid)
        bot.edit_message_text(
            f"{premium_emoji_html('numbers_section')} <b>قسم الأرقام</b>\nاختر من الأزرار بالأسفل:",
            call.message.chat.id,
            call.message.message_id,
            parse_mode="HTML",
            reply_markup=admin_numbers_menu_keyboard(uid, db)
        )

    elif call.data == "admin_start_add_num":
        if not has_perm(db, uid, "add_num"):
            bot.answer_callback_query(call.id, "⛔ ليس لديك صلاحية إضافة رقم.", show_alert=True)
            return
        set_admin_state(uid, {"step": "wait_phone"})
        bot.edit_message_text(
            f"{premium_emoji_html('numbers_section')} <b>إضافة وتسجيل رقم</b>\n\nأرسل الرقم مع علامة <code>+</code> الآن (مثال: <code>+9647700000000</code>):",
            call.message.chat.id,
            call.message.message_id,
            parse_mode="HTML",
            reply_markup=back_keyboard("admin_nums_menu")
        )

    elif call.data == "admin_manage_nums":
        if not (has_perm(db, uid, "publish_num") or has_perm(db, uid, "edit_num")):
            bot.answer_callback_query(call.id, "⛔ ليس لديك صلاحية إدارة الأرقام.", show_alert=True)
            return
        text_msg, kb_msg = render_registered_numbers_list(db, uid)
        bot.edit_message_text(
            text_msg,
            call.message.chat.id,
            call.message.message_id,
            parse_mode="Markdown",
            reply_markup=kb_msg
        )

    elif call.data == "clear_all_nums":
        if not has_perm(db, uid, "edit_num"):
            bot.answer_callback_query(call.id, "⛔ ليس لديك صلاحية حذف السجل.", show_alert=True)
            return
        with _db_lock:
            db = load_db()
            db["numbers"] = []
            save_db(db)
        bot.answer_callback_query(call.id, "🧨 تم حذف سجل الأرقام بالكامل.", show_alert=True)
        text_msg, kb_msg = render_registered_numbers_list(db, uid)
        bot.edit_message_text(
            text_msg,
            call.message.chat.id,
            call.message.message_id,
            parse_mode="Markdown",
            reply_markup=kb_msg
        )

    elif call.data.startswith("open_num_"):
        if not (has_perm(db, uid, "publish_num") or has_perm(db, uid, "edit_num")):
            bot.answer_callback_query(call.id, "⛔ ليس لديك صلاحية فتح الرقم.", show_alert=True)
            return
        num_id = int(call.data.split("_")[-1])
        item = get_num_by_id(db, num_id)
        if not item:
            bot.answer_callback_query(call.id, "❌ الرقم غير موجود.", show_alert=True)
            return

        is_pub = bool(item.get("published"))
        status_txt = "🟢 منشور في قسم شراء رقم" if is_pub else ("🟡 مباع" if item.get("sold") else "🔵 مسجل وجاهز للنشر")
        bot.edit_message_text(
            f"{premium_emoji_html('numbers_section')} <b>الرقم:</b> <code>{item['number']}</code>\n"
            f"📌 <b>الحالة:</b> {status_txt}",
            call.message.chat.id,
            call.message.message_id,
            parse_mode="HTML",
            reply_markup=registered_num_keyboard(item["id"], uid, db, is_published=is_pub)
        )

    elif call.data.startswith("publish_num_"):
        if not has_perm(db, uid, "publish_num"):
            bot.answer_callback_query(call.id, "⛔ ليس لديك صلاحية نشر الأرقام.", show_alert=True)
            return
        num_id = int(call.data.split("_")[-1])
        with _db_lock:
            db = load_db()
            item = get_num_by_id(db, num_id)
            if not item:
                bot.answer_callback_query(call.id, "❌ الرقم غير موجود.", show_alert=True)
                return
            item["published"] = True
            item["sold"] = False
            save_db(db)

        bot.answer_callback_query(call.id, "📣 تم نشر الرقم في قسم شراء رقم!", show_alert=True)
        bot.edit_message_text(
            f"{premium_emoji_html('numbers_section')} <b>تم نشر الرقم في قسم شراء رقم:</b>\n\n"
            f"📲 <b>الرقم:</b> <code>{item['number']}</code>\n"
            f"💠 <b>السعر:</b> <code>{item.get('price', DEFAULT_PRICE)}</code> نقطة",
            call.message.chat.id,
            call.message.message_id,
            parse_mode="HTML",
            reply_markup=registered_num_keyboard(item["id"], uid, db, is_published=True)
        )

    elif call.data.startswith("unpublish_num_"):
        if not has_perm(db, uid, "publish_num"):
            bot.answer_callback_query(call.id, "⛔ ليس لديك صلاحية إزالة نشر الأرقام.", show_alert=True)
            return
        num_id = int(call.data.split("_")[-1])
        with _db_lock:
            db = load_db()
            item = get_num_by_id(db, num_id)
            if not item:
                bot.answer_callback_query(call.id, "❌ الرقم غير موجود.", show_alert=True)
                return
            item["published"] = False
            save_db(db)

        bot.answer_callback_query(call.id, "🔕 تم إزالة الرقم من المنشور.", show_alert=True)
        bot.edit_message_text(
            f"🔕 <b>الرقم:</b> <code>{item['number']}</code>\n"
            f"📌 <b>الحالة:</b> غير منشور (تمت إزالته من قسم شراء رقم)",
            call.message.chat.id,
            call.message.message_id,
            parse_mode="HTML",
            reply_markup=registered_num_keyboard(item["id"], uid, db, is_published=False)
        )

    elif call.data.startswith("del_num_"):
        if not has_perm(db, uid, "edit_num"):
            bot.answer_callback_query(call.id, "⛔ ليس لديك صلاحية حذف الأرقام.", show_alert=True)
            return
        num_id = int(call.data.split("_")[-1])
        with _db_lock:
            db = load_db()
            db["numbers"] = [n for n in db.get("numbers", []) if int(n["id"]) != num_id]
            save_db(db)

        bot.answer_callback_query(call.id, "🧨 تم حذف الرقم نهائياً.", show_alert=True)
        text_msg, kb_msg = render_registered_numbers_list(db, uid)
        bot.edit_message_text(
            text_msg,
            call.message.chat.id,
            call.message.message_id,
            parse_mode="Markdown",
            reply_markup=kb_msg
        )

    elif call.data == "admin_edit_points":
        if not has_perm(db, uid, "edit_points"):
            bot.answer_callback_query(call.id, "⛔ ليس لديك صلاحية تعديل النقاط.", show_alert=True)
            return
        set_admin_state(uid, {"step": "edit_points"})
        bot.edit_message_text(
            f"{premium_emoji_html('points_section')} <b>تعديل نقاط مستخدم</b>\n\n"
            "أرسل آيدي المستخدم والعملية بهذا الشكل:\n"
            "• لتعيين رصيد محدد: <code>ID = 10</code>\n"
            "• لإضافة نقاط: <code>ID + 5</code>\n"
            "• لخصم نقاط: <code>ID - 2</code>\n\n"
            "مثال:\n<code>8229338360 + 10</code>",
            call.message.chat.id,
            call.message.message_id,
            parse_mode="HTML",
            reply_markup=back_keyboard("admin_panel")
        )

def _run_fast_broadcast(source_chat_id, source_msg_id, status_chat_id, status_msg_id, user_ids, uid):
    total_count = len(user_ids)
    start_time = time.perf_counter()

    def _send_one(target_id):
        try:
            bot.copy_message(
                chat_id=int(target_id),
                from_chat_id=source_chat_id,
                message_id=source_msg_id
            )
            return True
        except Exception:
            return False

    results = list(_broadcast_executor.map(_send_one, user_ids))
    sent_ok = sum(1 for r in results if r)
    sent_fail = total_count - sent_ok

    elapsed_sec = round(time.perf_counter() - start_time, 2)
    if elapsed_sec < 60:
        duration_str = f"{elapsed_sec} ثانية"
    else:
        mins = int(elapsed_sec // 60)
        secs = round(elapsed_sec % 60, 1)
        duration_str = f"{mins} دقيقة و {secs} ثانية"

    db = load_db()
    try:
        bot.edit_message_text(
            f"{premium_emoji_html('broadcast_section')} <b>تم إكمال الإذاعة بسرعة فائقة!</b>\n\n"
            f"👥 <b>إجمالي القائمة:</b> <code>{total_count}</code> شخص\n"
            f"📨 <b>وصلت الإذاعة إلى:</b> <code>{sent_ok}</code> شخص\n"
            f"❌ <b>تعذر الإرسال إلى:</b> <code>{sent_fail}</code> شخص\n"
            f"⏱ <b>مدة الإذاعة:</b> <code>{duration_str}</code>",
            status_chat_id,
            status_msg_id,
            parse_mode="HTML",
            reply_markup=admin_keyboard(uid, db)
        )
    except Exception:
        pass

# ==========================================
# استقبال مدخلات الأدمن والمشرفين (نص أو وسائط للإذاعة)
# ==========================================
@bot.message_handler(
    content_types=["text", "photo", "video", "document", "audio", "voice", "animation"],
    func=lambda m: get_admin_state(m.from_user.id) is not None
)
def handle_admin_inputs(message):
    uid = message.from_user.id
    db = load_db()
    if not is_staff(db, uid):
        pop_admin_state(uid)
        return

    state_data = get_admin_state(uid) or {}
    step = state_data.get("step")
    text = (message.text or "").strip()

    if step == "wait_broadcast":
        if not has_perm(db, uid, "broadcast"):
            pop_admin_state(uid)
            return

        pop_admin_state(uid)
        with _db_lock:
            user_ids = list(load_db().get("users", {}).keys())
        total_count = len(user_ids)

        if total_count == 0:
            bot.reply_to(
                message,
                "📭 لا يوجد مستخدمون مسجلون في البوت لإرسال الإذاعة لهم.",
                reply_markup=admin_keyboard(uid, db)
            )
            return

        status_msg = bot.reply_to(
            message,
            f"{premium_emoji_html('broadcast_section')} <b>جاري إرسال الإذاعة بسرعة فائقة...</b>\n👥 إجمالي المستهدفين: <code>{total_count}</code> شخص",
            parse_mode="HTML"
        )

        threading.Thread(
            target=_run_fast_broadcast,
            args=(message.chat.id, message.message_id, status_msg.chat.id, status_msg.message_id, user_ids, uid),
            daemon=True
        ).start()
        return

    if step == "wait_mod_target" and is_owner(uid):
        if not text:
            bot.reply_to(message, "❌ أرسل آيدي الشخص (أرقام) أو يوزره مع `@` (مثال: `@username`).")
            return

        target_id = None
        target_username = None
        target_label = text

        if text.isdigit():
            target_id = text
            uinfo = db.get("users", {}).get(target_id, {})
            if uinfo.get("username"):
                target_label = f"@{uinfo['username']} ({target_id})"
            else:
                target_label = target_id
        elif text.startswith("@") and len(text) > 1:
            clean_u = text[1:].strip().lower()
            target_username = clean_u
            target_label = f"@{clean_u}"
            for k_uid, k_info in db.get("users", {}).items():
                if (k_info.get("username") or "").lower() == clean_u:
                    target_id = k_uid
                    target_label = f"@{clean_u} ({k_uid})"
                    break
            if not target_id:
                try:
                    chat_obj = bot.get_chat(text)
                    if chat_obj and getattr(chat_obj, "id", None):
                        target_id = str(chat_obj.id)
                        target_label = f"@{clean_u} ({target_id})"
                except Exception:
                    pass
        else:
            bot.reply_to(message, "❌ صيغة غير صحيحة. أرسل آيدي الشخص أو يوزره مع `@` (مثال: `@X6_N9`).")
            return

        if target_id and str(target_id) == str(ADMIN_ID):
            bot.reply_to(message, "👑 هذا حساب المالك الأساسي ويمتلك جميع الصلاحيات تلقائياً.")
            return

        default_perms = {k: False for k in PERM_LABELS}
        set_admin_state(uid, {
            "step": "config_new_mod",
            "target_id": target_id,
            "target_username": target_username,
            "target_label": target_label,
            "perms": default_perms
        })

        note = ""
        if not target_id and target_username:
            note = "\n⚠️ ملاحظة: هذا اليوزر لم يدخل البوت بعد، ستُفعّل صلاحياته تلقائياً فور دخوله للبوت."

        bot.reply_to(
            message,
            f"{premium_emoji_html('mods_section')} <b>اختر صلاحيات المشرف:</b> <code>{target_label}</code>{note}\n"
            f"اضغط على الصلاحيات لتفعيلها (🟠✅) أو إلغائها (🟠❌) ثم اضغط حفظ:",
            parse_mode="HTML",
            reply_markup=moderator_perms_keyboard(default_perms, save_cb="mod_save_new")
        )
        return

    if step == "wait_phone":
        if not has_perm(db, uid, "add_num"):
            pop_admin_state(uid)
            return
        if not text.startswith("+") or not text[1:].isdigit():
            bot.reply_to(message, "❌ أرسل الرقم مع علامة `+` متبوعة بأرقام فقط (مثال: `+9647700000000`).")
            return

        bot.reply_to(message, f"⏳ جاري إرسال رمز التحقق للرقم `{text}`...", parse_mode="Markdown")
        try:
            client, code_hash = run_async(_request_login_code(text))
            with _state_lock:
                pending_logins[uid] = {
                    "phone": text,
                    "client": client,
                    "phone_code_hash": code_hash
                }
            set_admin_state(uid, {"step": "wait_login_code", "phone": text})
            bot.reply_to(
                message,
                f"📩 تم إرسال رمز التحقق للرقم `{text}`.\n"
                f"أرسل رمز التحقق الآن:",
                parse_mode="Markdown"
            )
        except Exception as exc:
            pop_admin_state(uid)
            bot.reply_to(message, f"❌ تعذر إرسال الرمز للرقم `{text}`:\n`{exc}`", parse_mode="Markdown")

    elif step == "wait_login_code":
        phone = state_data.get("phone")
        with _state_lock:
            login_ctx = pending_logins.get(uid)
        if not login_ctx:
            pop_admin_state(uid)
            bot.reply_to(message, "⚠️ انتهت مهلة الطلب، أعد المحاولة من قسم الأرقام.")
            return

        status, session_str, last_id, err = run_async(
            _complete_login_code(
                login_ctx["client"],
                login_ctx["phone"],
                text,
                login_ctx["phone_code_hash"]
            )
        )

        if status == "need_password":
            set_admin_state(uid, {"step": "wait_2fa_password", "phone": phone, "login_code": text})
            bot.reply_to(
                message,
                f"🔐 الحساب `{phone}` عليه تحقق بخطوتين.\n"
                f"أرسل رمز التحقق بخطوتين الآن:",
                parse_mode="Markdown"
            )
            return

        with _state_lock:
            pending_logins.pop(uid, None)
        if status != "ok":
            pop_admin_state(uid)
            bot.reply_to(message, f"❌ فشل تسجيل الدخول:\n`{err}`", parse_mode="Markdown")
            return

        clean_login_code = re.sub(r"\D", "", text)
        with _db_lock:
            db = load_db()
            new_id = db.get("next_num_id", 1)
            new_item = {
                "id": new_id,
                "number": phone,
                "code": None,
                "session": session_str,
                "last_msg_id": last_id,
                "used_codes": [clean_login_code] if clean_login_code else [],
                "price": DEFAULT_PRICE,
                "published": False,
                "sold": False
            }
            db["numbers"].append(new_item)
            db["next_num_id"] = new_id + 1
            save_db(db)
        pop_admin_state(uid)

        bot.reply_to(
            message,
            f"✅ تم تسجيل الدخول وحفظ الرقم `{phone}` بنجاح!",
            parse_mode="Markdown",
            reply_markup=admin_numbers_menu_keyboard(uid, db)
        )

    elif step == "wait_2fa_password":
        phone = state_data.get("phone")
        login_code = re.sub(r"\D", "", str(state_data.get("login_code", "")))
        with _state_lock:
            login_ctx = pending_logins.pop(uid, None)
        if not login_ctx:
            pop_admin_state(uid)
            bot.reply_to(message, "⚠️ انتهت مهلة الطلب، أعد المحاولة من قسم الأرقام.")
            return

        ok, session_str, last_id, err = run_async(
            _complete_login_password(login_ctx["client"], text)
        )
        pop_admin_state(uid)

        if not ok:
            bot.reply_to(message, f"❌ فشل تسجيل الدخول:\n`{err}`", parse_mode="Markdown")
            return

        with _db_lock:
            db = load_db()
            new_id = db.get("next_num_id", 1)
            new_item = {
                "id": new_id,
                "number": phone,
                "code": None,
                "session": session_str,
                "last_msg_id": last_id,
                "used_codes": [login_code] if login_code else [],
                "price": DEFAULT_PRICE,
                "published": False,
                "sold": False
            }
            db["numbers"].append(new_item)
            db["next_num_id"] = new_id + 1
            save_db(db)

        bot.reply_to(
            message,
            f"✅ تم تسجيل الدخول وحفظ الرقم `{phone}` بنجاح!",
            parse_mode="Markdown",
            reply_markup=admin_numbers_menu_keyboard(uid, db)
        )

    elif step == "edit_points":
        if not has_perm(db, uid, "edit_points"):
            pop_admin_state(uid)
            return
        op = None
        for symbol in ["+", "-", "="]:
            if symbol in text:
                op = symbol
                break
        if not op:
            bot.reply_to(message, "❌ استخدم `+` أو `-` أو `=` مثل:\n`123456789 + 5`", parse_mode="Markdown")
            return

        left, right = [x.strip() for x in text.split(op, 1)]
        try:
            val = float(right)
        except ValueError:
            val = None
        if not left.isdigit() or val is None:
            bot.reply_to(message, "❌ تأكد من كتابة الآيدي وعدد النقاط كأرقام صحيحة.")
            return

        target_uid = left
        with _db_lock:
            db = load_db()
            if target_uid not in db["users"]:
                db["users"][target_uid] = {
                    "points": 0,
                    "ref_code": generate_ref_code({u.get("ref_code") for u in db["users"].values()}),
                    "invited_by": None,
                    "username": None
                }

            cur = float(db["users"][target_uid].get("points", 0))
            if op == "+":
                db["users"][target_uid]["points"] = round(cur + val, 6)
            elif op == "-":
                db["users"][target_uid]["points"] = round(max(0.0, cur - val), 6)
            elif op == "=":
                db["users"][target_uid]["points"] = round(val, 6)

            save_db(db)
            new_pts = db["users"][target_uid]["points"]
        pop_admin_state(uid)

        bot.reply_to(
            message,
            f"✅ تم تعديل نقاط المستخدم `{target_uid}`.\n🪙 رصيده الجديد: `{new_pts}` نقطة.",
            parse_mode="Markdown",
            reply_markup=admin_keyboard(uid, db)
        )

class _HealthHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.end_headers()
        self.wfile.write(b"OK")

    def log_message(self, format, *args):
        return

def _start_health_server():
    port_str = os.environ.get("PORT", "").strip()
    if not port_str.isdigit():
        return
    port = int(port_str)
    server = HTTPServer(("0.0.0.0", port), _HealthHandler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    print(f"🌐 خادم الحالة يعمل على المنفذ {port}")

if __name__ == "__main__":
    load_db()
    _start_health_server()
    print("🤖 البوت يعمل الآن بسرعة فائقة...")
    bot.infinity_polling(skip_pending=True, timeout=20, long_polling_timeout=20)
