# Improved LoveSense AI - integrated: trial, premium, admin panel, logs, orders, Flask API
import os, asyncio, json, time, requests, logging, datetime
from aiogram import Bot, Dispatcher, types
from aiogram.filters import Command
from aiogram.types import InlineKeyboardMarkup, InlineKeyboardButton, FSInputFile
from flask import Flask, jsonify, request as flask_request
from threading import Thread

from aiogram.types import ReplyKeyboardMarkup, KeyboardButton

bottom_menu = ReplyKeyboardMarkup(
    keyboard=[
        [KeyboardButton(text="🏠 Меню")],
        [KeyboardButton(text="⬅ Назад")],
    ],
    resize_keyboard=True
)


# --- Config ---
TELEGRAM_TOKEN = os.getenv('TELEGRAM_TOKEN') or os.getenv('BOT_TOKEN')
ADMIN_ID = int(os.getenv('ADMIN_ID') or 935939738)
SERVER_PORT = int(os.getenv('PORT', 8080))
DATA_DIR = os.getenv('DATA_DIR', 'data')
LOGS_DIR = os.getenv('LOGS_DIR', 'logs')

USERS_FILE = os.path.join(DATA_DIR, 'users.json')
ORDERS_FILE = os.path.join(DATA_DIR, 'orders.json')
ACTIONS_LOG = os.path.join(LOGS_DIR, 'actions.log')
ERRORS_LOG = os.path.join(LOGS_DIR, 'errors.log')

CARD_NUMBER = "4400 4302 7114 7016"
CARD_OWNER = "Andrey.G"
PRICE_STR = "2500 ₸ / месяц"

# --- Ensure directories ---
os.makedirs(DATA_DIR, exist_ok=True)
os.makedirs(LOGS_DIR, exist_ok=True)

# --- Logging ---
logging.basicConfig(level=logging.INFO, filename=ERRORS_LOG, format='%(asctime)s %(levelname)s: %(message)s')
action_logger = logging.getLogger('actions')
action_logger.setLevel(logging.INFO)
ah = logging.FileHandler(ACTIONS_LOG, encoding='utf-8')
ah.setFormatter(logging.Formatter('%(asctime)s %(message)s'))
action_logger.addHandler(ah)

# --- I18n ---
LANGS = {'en':'🇬🇧 English','ru':'🇷🇺 Русский','kz':'🇰🇿 Қазақша'}
DEFAULT_LANG = 'ru'
I18N = {
  'welcome':{'en':'Welcome to LoveSense AI — press a button to start.','ru':'Добро пожаловать в LoveSense AI — нажмите кнопку, чтобы начать.','kz':'LoveSense AI-ге қош келіңіз — бастау үшін батырманы басыңыз.'},
  'choose_lang':{'en':'Choose language','ru':'Выберите язык','kz':'Тілді таңдаңыз'},
  'mini':{'en':'Generating mini-analysis...','ru':'Генерируется мини-анализ...','kz':'Мини-талдау жасалып жатыр...'},
  'premium_active':{'en':'You have Premium ✅','ru':'У вас есть Premium ✅','kz':'Сізде Premium бар ✅'},
  'no_premium':{'en':'No active Premium. Buy to unlock.','ru':'Нет активного Premium. Купите, чтобы разблокировать.','kz':'Premium белсенді емес. Сатып алыңыз'}
}

# --- Helpers for JSON files ---
def read_json(path):
    try:
        with open(path,'r',encoding='utf-8') as f: return json.load(f)
    except Exception:
        return {} if path.endswith('.json') and os.path.basename(path)!='orders.json' else []

def write_json(path,obj):
    with open(path,'w',encoding='utf-8') as f:
        json.dump(obj,f,ensure_ascii=False,indent=2)

# Initialize files if missing
if not os.path.exists(USERS_FILE):
    write_json(USERS_FILE, {})
if not os.path.exists(ORDERS_FILE):
    write_json(ORDERS_FILE, [])

# --- Bot init ---
if not TELEGRAM_TOKEN:
    print('TELEGRAM_TOKEN is not set. Set environment variable and restart.')
    raise SystemExit(1)

bot = Bot(token=TELEGRAM_TOKEN)
dp = Dispatcher()

# --- Utilities ---
def get_user(tid):
    users = read_json(USERS_FILE)
    return users.get(str(tid), {"trial_left":2, "premium": False, "premium_until":0, "lang": DEFAULT_LANG, "requests": 0})

def save_user(tid, info):
    users = read_json(USERS_FILE)
    users = users or {}
    users[str(tid)] = users.get(str(tid), {})
    users[str(tid)].update(info)
    write_json(USERS_FILE, users)


def push_stack(tid, screen):
    users = read_json(USERS_FILE) or {}
    u = users.get(str(tid), {})
    stack = u.get('stack', [])
    # don't duplicate consecutive
    if not stack or stack[-1] != screen:
        stack.append(screen)
    u['stack'] = stack
    users[str(tid)] = u
    write_json(USERS_FILE, users)

def pop_stack(tid):
    users = read_json(USERS_FILE) or {}
    u = users.get(str(tid), {})
    stack = u.get('stack', [])
    if not stack:
        return None
    # pop current
    stack.pop()
    prev = stack[-1] if stack else None
    u['stack'] = stack
    users[str(tid)] = u
    write_json(USERS_FILE, users)
    return prev

def clear_stack(tid):
    users = read_json(USERS_FILE) or {}
    u = users.get(str(tid), {})
    u['stack'] = []
    users[str(tid)] = u
    write_json(USERS_FILE, users)

def check_premium(tid):
    u = get_user(tid)
    until = u.get('premium_until', 0)
    if until and int(time.time()) < int(until):
        return True
    return u.get('premium', False)

def grant_premium(tid, days=30):
    u = get_user(tid)
    u['premium'] = True
    u['premium_until'] = int(time.time()) + days*24*3600
    save_user(tid, u)
    action_logger.info(f"grant_premium {tid} days={days} by_admin")

def revoke_premium(tid):
    u = get_user(tid)
    u['premium'] = False
    u['premium_until'] = 0
    save_user(tid, u)
    action_logger.info(f"revoke_premium {tid} by_admin")

def add_order_manual(tid):
    orders = read_json(ORDERS_FILE) or []
    entry = {"id": f"man_{int(time.time())}", "telegram_id": str(tid), "timestamp": int(time.time()), "status": "pending"}
    orders.append(entry)
    write_json(ORDERS_FILE, orders)
    action_logger.info(f"manual_order {tid}")
    return entry

def list_pending_orders():
    orders = read_json(ORDERS_FILE) or []
    return [o for o in orders if o.get('status')=='pending']

def update_order_status(order_id, status):
    orders = read_json(ORDERS_FILE) or []
    for o in orders:
        if o.get('id') == order_id:
            o['status'] = status
    write_json(ORDERS_FILE, orders)

def hf_request(prompt):
    HF = os.getenv('HF_API_URL','https://api-inference.huggingface.co/models/Qwen/Qwen2.5-7B-Instruct')
    KEY = os.getenv('HF_API_KEY')
    if not KEY: return "AI not configured. Ask admin to set HF_API_KEY."
    try:
        r = requests.post(HF, headers={'Authorization':f'Bearer {KEY}'}, json={'inputs':prompt,'parameters':{'max_new_tokens':300}}, timeout=25)
        j = r.json()
        if isinstance(j, list) and 'generated_text' in j[0]: return j[0]['generated_text']
        if isinstance(j, dict) and 'generated_text' in j: return j['generated_text']
        return str(j)
    except Exception as e:
        logging.exception('hf_request')
        return f"AI error: {e}"


def lovesense_format(title, body):
    # Returns a styled Markdown message for LoveSense theme
    sep = "━━━━━━━━━━"
    return (f"💞 *{title}*\n"
            f"{sep}\n"
            f"{body}\n"
            f"{sep}")
# --- Keyboards ---
def main_kb(user_id, lang):
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [
            InlineKeyboardButton(text={'en':'🧠 Mini personality','ru':'🧠 Мини-анализ','kz':'🧠 Мини-талдау'}[lang], callback_data='mini'),
            InlineKeyboardButton(text={'en':'❤️ Compatibility','ru':'❤️ Совместимость','kz':'❤️ Сәйкестік'}[lang], callback_data='compat')
        ],
        [
            InlineKeyboardButton(text={'en':'🔮 AI Advice','ru':'🔮 Совет AI','kz':'🔮 AI кеңес'}[lang], callback_data='advice'),
            InlineKeyboardButton(text={'en':'💎 Premium analysis','ru':'💎 Премиум анализ','kz':'💎 Премиум талдау'}[lang], callback_data='premium')
        ],
        [
            InlineKeyboardButton(text={'en':'💳 Buy Premium','ru':'💳 Купить Premium','kz':'💳 Premium сатып алу'}[lang], callback_data='buy'),
            InlineKeyboardButton(text={'en':'📊 My status','ru':'📊 Мой статус','kz':'📊 Жағдайым'}[lang], callback_data='status')
        ],
        [
            InlineKeyboardButton(text={'en':'🌐 Language','ru':'🌐 Язык','kz':'🌐 Тіл'}[lang], callback_data='lang')
        ]
    ])
    if user_id == ADMIN_ID:
        kb.inline_keyboard.append([InlineKeyboardButton(text='🛠 Admin panel', callback_data='admin_panel')])
    return kb


def lang_kb():
    kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text=LANGS[k], callback_data=f"set_lang_{k}") for k in LANGS]])
    return kb

def admin_main_kb():
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text='📊 Статистика', callback_data='adm_stats'), InlineKeyboardButton(text='👤 Пользователи', callback_data='adm_users')],
        [InlineKeyboardButton(text='💳 Заявки', callback_data='adm_orders'), InlineKeyboardButton(text='📝 Логи', callback_data='adm_logs')],
        [InlineKeyboardButton(text='⭐ Управлять Premium', callback_data='adm_manage'), InlineKeyboardButton(text='⬅️ Назад', callback_data='adm_back')],
    ])
    return kb

# --- Bot handlers (based on your original bot.py) ---
@dp.message(Command(commands=['start']))
async def start(m: types.Message):
    tid = m.from_user.id
    users = read_json(USERS_FILE) or {}
    if str(tid) not in users:
        users[str(tid)] = {"trial_left":2, "premium": False, "premium_until":0, "lang": DEFAULT_LANG, "requests":0}
        write_json(USERS_FILE, users)
    lang = users[str(tid)].get('lang', DEFAULT_LANG)
    await m.answer(I18N['welcome'][lang], reply_markup=main_kb(tid, lang))
    await m.answer('.', reply_markup=bottom_menu)
    await m.answer('.', reply_markup=bottom_menu)
    await m.answer('.', reply_markup=bottom_menu)
    action_logger.info(f"start {tid}")

@dp.callback_query(lambda c: c.data and c.data.startswith('set_lang_'))
async def set_lang_cb(c: types.CallbackQuery):
    lang = c.data.split('_')[2]
    users = read_json(USERS_FILE) or {}
    u = users.get(str(c.from_user.id), {})
    u['lang'] = lang
    users[str(c.from_user.id)] = u
    write_json(USERS_FILE, users)
    await c.answer("Language set ✅", show_alert=False)
    await c.message.delete()
    await c.message.answer(I18N['welcome'][lang], reply_markup=main_kb(c.from_user.id, lang))

@dp.callback_query(lambda c: c.data == 'lang')
async def lang_menu(c: types.CallbackQuery):
    await c.answer()
    await c.message.answer("Choose language / Выберите язык / Тілді таңдаңыз", reply_markup=lang_kb())

# Free AI handlers with trial handling
async def _use_trial_or_premium(user_id, increment_request=True):
    users = read_json(USERS_FILE) or {}
    u = users.get(str(user_id), {"trial_left":2, "premium": False, "premium_until":0, "lang": DEFAULT_LANG, "requests":0})
    now = int(time.time())
    # check premium by expiry
    if u.get('premium_until',0) and now < int(u.get('premium_until')):
        premium = True
    else:
        premium = u.get('premium', False)
    if increment_request:
        u['requests'] = u.get('requests',0) + 1
    if not premium:
        # trial management
        u['trial_left'] = max(0, u.get('trial_left',2))
        if u['trial_left'] <= 0:
            users[str(user_id)] = u
            write_json(USERS_FILE, users)
            return False, u
        else:
            u['trial_left'] = u.get('trial_left',2) - 1
    users[str(user_id)] = u
    write_json(USERS_FILE, users)
    return True, u


@dp.callback_query(lambda c: c.data == 'mini')
async def mini_cb(c: types.CallbackQuery):
    tid = c.from_user.id
    lang = get_user(tid).get('lang', DEFAULT_LANG)
    allowed, u = await _use_trial_or_premium(tid)
    if not allowed:
        await c.answer("Trial exhausted. Buy Premium to continue.", show_alert=True)
        await c.message.answer("Your trial is over. Please buy Premium.", reply_markup=main_kb(tid, lang))
        return
    # typing animation
    await bot.send_chat_action(tid, types.ChatActions.TYPING)
    await asyncio.sleep(0.6)
    await c.answer()  # remove loading on button
    prompt = f"Short 3-sentence mini analysis for: {c.from_user.full_name} (language: {lang})"
    res = hf_request(prompt)
    
    msg = lovesense_format("LoveSense Mini Analysis", "• " + body)
    await c.message.answer(msg, parse_mode='Markdown', reply_markup=bottom_menu)
    action_logger.info(f"mini {tid}")



@dp.callback_query(lambda c: c.data == 'compat')
async def compat_cb(c: types.CallbackQuery):
    tid = c.from_user.id
    lang = get_user(tid).get('lang', DEFAULT_LANG)
    allowed, u = await _use_trial_or_premium(tid)
    if not allowed:
        await c.answer("Trial exhausted. Buy Premium to continue.", show_alert=True)
        await c.message.answer("Your trial is over. Please buy Premium.", reply_markup=main_kb(tid, lang))
        return
    await bot.send_chat_action(tid, types.ChatActions.TYPING)
    await asyncio.sleep(0.8)
    await c.answer()
    prompt = f"Short compatibility analysis for: {c.from_user.full_name} (lang:{lang})"
    res = hf_request(prompt)
    
    msg = lovesense_format("Compatibility Analysis", "• " + body)
    await c.message.answer(msg, parse_mode='Markdown', reply_markup=bottom_menu)
    action_logger.info(f"compat {tid}")



@dp.callback_query(lambda c: c.data == 'advice')
async def advice_cb(c: types.CallbackQuery):
    tid = c.from_user.id
    lang = get_user(tid).get('lang', DEFAULT_LANG)
    allowed, u = await _use_trial_or_premium(tid)
    if not allowed:
        await c.answer("Trial exhausted. Buy Premium to continue.", show_alert=True)
        await c.message.answer("Your trial is over. Please buy Premium.", reply_markup=main_kb(tid, lang))
        return
    await bot.send_chat_action(tid, types.ChatActions.TYPING)
    await asyncio.sleep(0.5)
    await c.answer()
    prompt = f"Give a short actionable advice for: {c.from_user.full_name} (lang:{lang})"
    res = hf_request(prompt)
    
    msg = lovesense_format("LoveSense AI Advice", "• " + body)
    await c.message.answer(msg, parse_mode='Markdown', reply_markup=bottom_menu)
    action_logger.info(f"advice {tid}")


@dp.callback_query(lambda c: c.data == 'buy')

@dp.callback_query(lambda c: c.data == 'gift')
async def gift_cb(c: types.CallbackQuery):
    tid = c.from_user.id
    lang = get_user(tid).get('lang', DEFAULT_LANG)
    # mark user as awaiting gift input
    users = read_json(USERS_FILE) or {}
    u = users.get(str(tid), {})
    u['awaiting_gift'] = True
    users[str(tid)] = u
    write_json(USERS_FILE, users)
    kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text={'en':'Back','ru':'Назад','kz':'Артқа'}[lang], callback_data='back')]])
    await c.message.answer('🎁 Подарить PremiumВведите ID или @username друга:', reply_markup=kb)
    await c.answer()


async def buy_cb(c: types.CallbackQuery):
    await c.answer()
    lang = get_user(c.from_user.id).get('lang', DEFAULT_LANG)
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=f"Перевести на карту: {CARD_NUMBER}", callback_data='copy_card')],
        [InlineKeyboardButton(text="Я оплатил", callback_data='i_paid')],
        [InlineKeyboardButton(text={'en':'Back','ru':'Назад','kz':'Артқа'}[lang], callback_data='back')],
    ])
    await c.message.answer(f"{PRICE_STR}Переведите на карту: {CARD_NUMBER}Имя: {CARD_OWNER}", reply_markup=kb)

@dp.callback_query(lambda c: c.data == 'copy_card')
async def copy_card_cb(c: types.CallbackQuery):
    await c.answer('Скопировано (вставьте в приложение банка).', show_alert=True)

@dp.callback_query(lambda c: c.data == 'i_paid')
async def i_paid_cb(c: types.CallbackQuery):
    tid = c.from_user.id
    add_order_manual(tid)
    await c.answer('Thanks, awaiting verification. Admin notified.')
    try:
        await bot.send_message(ADMIN_ID, f"Поступила заявка на проверку оплаты от @{c.from_user.username or c.from_user.full_name} (ID: {tid}).", reply_markup=InlineKeyboardMarkup(inline_keyboard=[
                [InlineKeyboardButton(text='✔ Grant Premium', callback_data=f'admin_grant:{tid}')],
                [InlineKeyboardButton(text='✖ Reject', callback_data=f'admin_reject:{tid}')],
            ]))
    except Exception as e:
        logging.exception('notify admin failed')

@dp.callback_query(lambda c: c.data and c.data.startswith('admin_grant:'))
async def admin_grant_cb(c: types.CallbackQuery):
    if c.from_user.id != ADMIN_ID: await c.answer('Unauthorized', show_alert=True); return
    tid = c.data.split(':')[1]
    grant_premium(tid)
    await c.answer('Premium granted ✅', show_alert=True)
    await c.message.edit_text(f'Premium granted for user {tid} ✅')

@dp.callback_query(lambda c: c.data and c.data.startswith('admin_reject:'))
async def admin_reject_cb(c: types.CallbackQuery):
    if c.from_user.id != ADMIN_ID: await c.answer('Unauthorized', show_alert=True); return
    tid = c.data.split(':')[1]
    # remove pending orders
    orders = read_json(ORDERS_FILE) or []
    orders = [o for o in orders if o.get('telegram_id') != str(tid)]
    write_json(ORDERS_FILE, orders)
    await c.answer('Payment rejected', show_alert=True)
    await c.message.edit_text(f'Payment rejected for user {tid} ❌')

@dp.callback_query(lambda c: c.data == 'premium')
async def premium_menu(c: types.CallbackQuery):
    tid = c.from_user.id
    lang = get_user(tid).get('lang', DEFAULT_LANG)
    if check_premium(tid):
        push_stack(tid, 'premium')
        await c.answer(I18N['premium_active'][lang])
        kb = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text={'en':'🧠 Deep portrait','ru':'🧠 Глубокий портрет','kz':'🧠 Терең портрет'}[lang], callback_data='deep_portrait')],
            [InlineKeyboardButton(text={'en':'❤️ Relationship PRO','ru':'❤️ Relationship PRO','kz':'❤️ Relationship PRO'}[lang], callback_data='relationship_pro')],
            [InlineKeyboardButton(text={'en':'🔍 Partner analysis','ru':'🔍 Разбор партнёра','kz':'🔍 Серіктес талдауы'}[lang], callback_data='partner')],
            [InlineKeyboardButton(text='🎁 Подарить Premium', callback_data='gift')],
            [InlineKeyboardButton(text={'en':'🔁 Back','ru':'🔁 Назад','kz':'🔁 Артқа'}[lang], callback_data='back')],
        ])
        await c.message.answer('Premium menu:', reply_markup=kb); await c.message.answer('.', reply_markup=bottom_menu)
    else:
        await c.answer(I18N['no_premium'][lang])


@dp.callback_query(lambda c: c.data == 'deep_portrait')
async def deep_portrait_cb(c: types.CallbackQuery):
    tid = c.from_user.id
    await bot.send_chat_action(tid, types.ChatActions.TYPING)
    await asyncio.sleep(1.2)
    await c.answer()
    prompt = f"Detailed psychological portrait for: {c.from_user.full_name}"
    res = hf_request(prompt)
    msg = lovesense_format("Deep Psychological Portrait", res)
    await c.message.answer(msg, parse_mode='Markdown', reply_markup=bottom_menu)



@dp.callback_query(lambda c: c.data == 'relationship_pro')
async def relpro_cb(c: types.CallbackQuery):
    tid = c.from_user.id
    await bot.send_chat_action(tid, types.ChatActions.TYPING)
    await asyncio.sleep(1.0)
    await c.answer()
    prompt = f"Detailed relationship analysis for: {c.from_user.full_name}"
    res = hf_request(prompt)
    msg = lovesense_format("Relationship PRO", res)
    await c.message.answer(msg, parse_mode='Markdown', reply_markup=bottom_menu)



@dp.callback_query(lambda c: c.data == 'partner')
async def partner_cb(c: types.CallbackQuery):
    tid = c.from_user.id
    await bot.send_chat_action(tid, types.ChatActions.TYPING)
    await asyncio.sleep(0.9)
    await c.answer()
    prompt = f"Analyze partner behavior for: {c.from_user.full_name}"
    res = hf_request(prompt)
    msg = lovesense_format("Partner Analysis", res)
    await c.message.answer(msg, parse_mode='Markdown', reply_markup=bottom_menu)


@dp.callback_query(lambda c: c.data == 'status')
async def status_cb(c: types.CallbackQuery):
    u = get_user(c.from_user.id)
    if check_premium(c.from_user.id):
        await c.answer('You have Premium ✅')
        await c.message.answer('Ваш Premium активен ✅')
    else:
        await c.answer('No Premium')
        await c.message.answer('У вас нет Premium. Купите, чтобы получить доступ.')

@dp.callback_query(lambda c: c.data == 'back')
async def back_cb(c: types.CallbackQuery):
    tid = c.from_user.id
    prev = pop_stack(tid)
    lang = get_user(tid).get('lang', DEFAULT_LANG)
    if prev is None or prev == 'main':
        try:
            await c.message.edit_text(I18N['welcome'][lang], reply_markup=main_kb(tid, lang))
        except Exception:
            await c.message.answer(I18N['welcome'][lang], reply_markup=main_kb(tid, lang))
        try:
            await bot.send_message(tid, '.', reply_markup=bottom_menu)
        except Exception:
            pass
        return
    # handle some known prev screens
    if prev == 'premium':
        # reuse premium_menu logic: send premium keyboard
        if check_premium(tid):
            kb = InlineKeyboardMarkup(inline_keyboard=[
                [InlineKeyboardButton(text={'en':'🧠 Deep portrait','ru':'🧠 Глубокий портрет','kz':'🧠 Терең портрет'}[lang], callback_data='deep_portrait')],
                [InlineKeyboardButton(text={'en':'❤️ Relationship PRO','ru':'❤️ Relationship PRO','kz':'❤️ Relationship PRO'}[lang], callback_data='relationship_pro')],
                [InlineKeyboardButton(text={'en':'🔍 Partner analysis','ru':'🔍 Разбор партнёра','kz':'🔍 Серіктес талдауы'}[lang], callback_data='partner')],
                [InlineKeyboardButton(text='🎁 Подарить Premium', callback_data='gift')],
                [InlineKeyboardButton(text={'en':'🔁 Back','ru':'🔁 Назад','kz':'🔁 Артқа'}[lang], callback_data='back')],
            ])
            try:
                await c.message.edit_text('Premium menu:', reply_markup=kb)
            except Exception:
                await c.message.answer('Premium menu:', reply_markup=kb)
            try:
                await bot.send_message(tid, '.', reply_markup=bottom_menu)
            except Exception:
                pass
            return
    # fallback to main
    try:
        await c.message.edit_text(I18N['welcome'][lang], reply_markup=main_kb(tid, lang))
    except Exception:
        await c.message.answer(I18N['welcome'][lang], reply_markup=main_kb(tid, lang))
    try:
        await bot.send_message(tid, '.', reply_markup=bottom_menu)
    except Exception:
        pass
    return


# --- Admin panel callbacks ---
@dp.callback_query(lambda c: c.data == 'admin_panel')
async def admin_panel_cb(c: types.CallbackQuery):
    if c.from_user.id != ADMIN_ID:
        await c.answer('Unauthorized', show_alert=True); return
    await c.answer(); await c.message.answer('Admin panel', reply_markup=admin_main_kb())

@dp.callback_query(lambda c: c.data and c.data.startswith('adm_'))
async def adm_cb(c: types.CallbackQuery):
    if c.from_user.id != ADMIN_ID:
        await c.answer('Unauthorized', show_alert=True); return
    cmd = c.data
    if cmd == 'adm_stats':
        users = read_json(USERS_FILE) or {}
        total = len(users)
        premium = sum(1 for u in users.values() if u.get('premium_until',0) and int(time.time()) < int(u.get('premium_until')))
        trials = sum(1 for u in users.values() if u.get('trial_left',0) > 0)
        text = f"📊 СтатистикаВсего пользователей: {total}Premium активны: {premium}Триал остался у: {trials}"
        await c.message.edit_text(text, reply_markup=admin_main_kb()); await c.answer()
    elif cmd == 'adm_users':
        users = read_json(USERS_FILE) or {}
        lines = []
        for uid,u in list(users.items())[:100]:
            pu = "Да" if u.get('premium_until',0) and int(time.time()) < int(u.get('premium_until')) else "Нет"
            lines.append(f"{uid} | premium:{pu} | trial_left:{u.get('trial_left',0)}")
        await c.message.edit_text("👥 Пользователи:" + ("".join(lines) if lines else "Нет пользователей"), reply_markup=admin_main_kb()); await c.answer()
    elif cmd == 'adm_orders':
        orders = read_json(ORDERS_FILE) or []
        lines = []
        for o in orders[::-1][:50]:
            ts = datetime.datetime.fromtimestamp(o.get('timestamp',0)).strftime("%Y-%m-%d %H:%M")
            lines.append(f"{o.get('telegram_id')} | {ts} | {o.get('status')} | {o.get('id')}")
        await c.message.edit_text("💳 Заявки:" + ("".join(lines) if lines else "Нет заявок"), reply_markup=admin_main_kb()); await c.answer()
    elif cmd == 'adm_logs':
        if os.path.exists(ACTIONS_LOG):
            await c.message.answer_document(FSInputFile(ACTIONS_LOG))
        else:
            await c.message.answer("Логов нет."); await c.answer()
    elif cmd == 'adm_manage':
        kb = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text='Выдать Premium (ID)', callback_data='adm_grant_prompt')],
            [InlineKeyboardButton(text='Забрать Premium (ID)', callback_data='adm_revoke_prompt')],
            [InlineKeyboardButton(text='⬅️ Назад', callback_data='adm_back')],
        ])
        await c.message.edit_text("⭐ Управление Premium", reply_markup=kb); await c.answer()
    elif cmd == 'adm_grant_prompt':
        await c.message.answer("Отправь: grant:<user_id>"); await c.answer()
    elif cmd == 'adm_revoke_prompt':
        await c.message.answer("Отправь: revoke:<user_id>"); await c.answer()
    elif cmd == 'adm_back':
        await c.message.edit_text("Admin panel", reply_markup=admin_main_kb()); await c.answer()

@dp.message(lambda m: m.from_user.id == ADMIN_ID and m.text and (m.text.startswith('grant:') or m.text.startswith('revoke:')))
async def admin_text_actions(message: types.Message):
    parts = message.text.split(':',1)
    if len(parts)<2: return
    action, uid = parts[0], parts[1].strip()
    if action == 'grant':
        grant_premium(uid)
        await message.reply(f"✅ Premium выдан пользователю {uid}")
    elif action == 'revoke':
        revoke_premium(uid)
        await message.reply(f"❌ Premium отозван у {uid}")


@dp.message(lambda m: m.text == "🏠 Меню")
async def go_menu(m: types.Message):
    tid = m.from_user.id
    lang = get_user(tid).get('lang', DEFAULT_LANG)
    await m.answer(I18N['welcome'][lang], reply_markup=main_kb(tid, lang))
    await m.answer('.', reply_markup=bottom_menu)
    await m.answer('.', reply_markup=bottom_menu)

@dp.message(lambda m: m.text == "⬅ Назад")
async def go_back(m: types.Message):
    tid = m.from_user.id
    lang = get_user(tid).get('lang', DEFAULT_LANG)
    await m.answer(I18N['welcome'][lang], reply_markup=main_kb(tid, lang))
    await m.answer('.', reply_markup=bottom_menu)
    await m.answer('.', reply_markup=bottom_menu)



# --- General message handler: save username, auto-welcome new users, handle gift flow ---
@dp.message()
async def general_message_handler(m: types.Message):
    tid = m.from_user.id
    users = read_json(USERS_FILE) or {}
    first_time = str(tid) not in users
    # ensure user record exists and save username/name
    u = users.get(str(tid), {})
    u.setdefault('trial_left', 2)
    u.setdefault('premium', False)
    u.setdefault('premium_until', 0)
    u.setdefault('lang', DEFAULT_LANG)
    u.setdefault('requests', 0)
    # update username and name
    u['username'] = m.from_user.username or u.get('username','')
    u['name'] = m.from_user.full_name or u.get('name','')
    users[str(tid)] = u
    write_json(USERS_FILE, users)

    # Auto-welcome on first contact
    if first_time:
        lang = u.get('lang', DEFAULT_LANG)
        welcome_msg = "💞 Добро пожаловать в LoveSense AI━━━━━━━━━━✨ Личный анализ❤️ Совместимость🔮 Советы для отношений━━━━━━━━━━Выбери, что хочешь узнать ⬇️"
        await m.answer(welcome_msg, reply_markup=main_kb(tid, lang))
        # ensure bottom menu exists
        try:
            await m.answer('.', reply_markup=bottom_menu)
        except Exception:
            pass
        push_stack(tid, 'main')
        return

    # Handle gift flow if user previously initiated gift (flag stored in user record)
    if u.get('awaiting_gift'):
        txt = m.text.strip()
        uid = None
        users_map = users
        # if digits -> id
        if txt.isdigit():
            uid = txt
        elif txt.startswith('@'):
            uname = txt[1:]
            for user_id, data in users_map.items():
                if data.get('username') == uname:
                    uid = user_id
                    break
        else:
            await m.answer("❌ Введите корректный ID или @username.")
            return
        if uid is None or str(uid) not in users_map:
            await m.answer("❌ Пользователь не найден.")
            u['awaiting_gift'] = False
            users[str(tid)] = u
            write_json(USERS_FILE, users)
            return
        # gift premium for 30 days
        import time
        month = 30 * 24 * 3600
        target = users_map[str(uid)]
        target['premium'] = True
        target['premium_until'] = int(time.time()) + month
        users_map[str(uid)] = target
        # clear awaiting
        u['awaiting_gift'] = False
        users[str(tid)] = u
        write_json(USERS_FILE, users_map)
        await m.answer(f"🎁 Готово! Премиум подарен пользователю {target.get('name','')} (ID: {uid}) на 30 дней.")
        return

    # otherwise ignore (other handlers will process callbacks/messages)
    return

# --- Flask API (for Replit web) ---
app = Flask('lovesense_api')

@app.route('/user_status/<uid>', methods=['GET'])
def api_user_status(uid):
    users = read_json(USERS_FILE) or {}
    return jsonify(users.get(str(uid), {}))

@app.route('/orders', methods=['GET'])
def api_orders():
    return jsonify(read_json(ORDERS_FILE) or [])

@app.route('/admin/grant', methods=['POST'])
def api_admin_grant():
    data = flask_request.get_json() or {}
    if str(data.get('admin_id')) != str(ADMIN_ID): return jsonify({'error':'unauthorized'}), 403
    uid = data.get('uid')
    grant_premium(uid)
    return jsonify({'ok':True})

@app.route('/admin/revoke', methods=['POST'])
def api_admin_revoke():
    data = flask_request.get_json() or {}
    if str(data.get('admin_id')) != str(ADMIN_ID): return jsonify({'error':'unauthorized'}), 403
    uid = data.get('uid')
    revoke_premium(uid)
    return jsonify({'ok':True})

def run_flask():
    app.run(host='0.0.0.0', port=SERVER_PORT)

# --- Runner ---
def start_bot():
    asyncio.run(dp.start_polling(bot))

if __name__ == '__main__':
    # run flask in background thread for Replit
    t = Thread(target=run_flask, daemon=True)
    t.start()
    print("Starting bot...")
    start_bot()

# [KZ LEAK & BREACH MODULE INSERTED HERE]



# ===== KZ DATABASE INSIGHT & LEAK/BREACH MODULE (appended) =====
# This module adds OSINT, paste/repo searches, reverse-image (local hash),
# and Pwned Passwords (k-anonymity) checks. It uses only public sources.

import re, hashlib, time, json, logging, io
from bs4 import BeautifulSoup
from PIL import Image

# Simple HTTP GET helper reusing requests (already imported in original file)
def http_get(url, params=None, headers=None, timeout=10):
    try:
        h = {'User-Agent': 'Mozilla/5.0 (compatible; KZ-Insight/1.0)'}
        if headers: h.update(headers)
        r = requests.get(url, params=params, headers=h, timeout=timeout)
        if r.status_code == 200:
            return r.text
        return ''
    except Exception:
        logging.exception('http_get error')
        return ''

# --------- Image hash helper ---------
def image_hash_bytes(img_bytes):
    try:
        im = Image.open(io.BytesIO(img_bytes)).convert('L')
        im = im.resize((64,64))
        return hashlib.md5(im.tobytes()).hexdigest()
    except Exception:
        return hashlib.md5(img_bytes).hexdigest()

# --------- Basic scrapers for Kazakhstan marketplaces ---------
def scrape_olx_by_phone(phone):
    results = []
    try:
        q = phone
        url = f"https://www.olx.kz/list/q-{q}/"
        html = http_get(url)
        if not html:
            return results
        soup = BeautifulSoup(html, 'html.parser')
        # heuristic anchors
        for a in soup.select('a[href*="/item/"]')[:12]:
            title = a.get_text(strip=True)[:120]
            href = a.get('href')
            if href and href.startswith('/'):
                href = "https://www.olx.kz" + href
            results.append({"site":"olx","title": title, "url": href})
    except Exception:
        logging.exception('scrape_olx_by_phone')
    return results

def scrape_kaspi_by_phone(phone):
    results = []
    try:
        url = f"https://kaspi.kz/search/?q={phone}"
        html = http_get(url)
        if not html:
            return results
        soup = BeautifulSoup(html, 'html.parser')
        for a in soup.select('a[href*="/shop/"]')[:8]:
            title = a.get_text(strip=True)[:120]
            href = a.get('href')
            if href and href.startswith('/'):
                href = "https://kaspi.kz" + href
            results.append({"site":"kaspi","title": title, "url": href})
    except Exception:
        logging.exception('scrape_kaspi_by_phone')
    return results

# --------- Username existence check across public hosts ---------
USERNAME_SITES = [
    "https://t.me/{}",
    "https://www.instagram.com/{}",
    "https://www.reddit.com/user/{}",
    "https://twitter.com/{}",
    "https://www.facebook.com/{}",
    "https://github.com/{}",
    "https://www.tiktok.com/@{}",
]

def search_username_multi(username):
    found = []
    u = username.lstrip('@')
    for tmpl in USERNAME_SITES:
        url = tmpl.format(u)
        try:
            html = http_get(url, timeout=6)
            if html and len(html) > 200:
                found.append({"site": url, "snippet": html[:200]})
        except Exception:
            continue
    return found

# --------- Ad text analyzer (heuristics for scammy language) ---------
SCAM_PATTERNS = [
    r"предоплат", r"перевод", r"низкая цена", r"срочно продам", r"без доставки", r"наложенн", r"обмен на",
]

def analyze_ad_text(text):
    text_l = text.lower()
    flags = []
    for p in SCAM_PATTERNS:
        if re.search(p, text_l):
            flags.append(p)
    price_mentions = len(re.findall(r'\d{4,}', text))
    suspicious = len(flags) > 0 or price_mentions > 3
    return {
        "suspicious": suspicious,
        "flags": flags,
        "price_mentions": price_mentions,
        "summary": f"Найдено {len(flags)} потенциальных флагов; цифр в тексте: {price_mentions}"
    }

# --------- OSINT phone report aggregator ---------
def osint_phone_report(phone):
    olx = scrape_olx_by_phone(phone)
    kaspi = scrape_kaspi_by_phone(phone)
    total = len(olx) + len(kaspi)
    suspicious = total > 2
    return {
        "phone": phone,
        "olx_hits": olx,
        "kaspi_hits": kaspi,
        "total_hits": total,
        "suspicious": suspicious,
        "note": "Собрано базовых открытых совпадений. Для глубокой проверки используйте фото/переписку."
    }

# --------- Build risk prompt for HF model ---------
def build_risk_prompt(osint_summary):
    prompt = f"У пользователя/номер: {osint_summary.get('phone')}\n"
    prompt += f"Total hits: {osint_summary.get('total_hits')}\n"
    prompt += "OLX hits:\n"
    for it in osint_summary.get('olx_hits',[])[:6]:
        prompt += f"- {it.get('title')} {it.get('url')}\n"
    prompt += "\nKaspi hits:\n"
    for it in osint_summary.get('kaspi_hits',[])[:6]:
        prompt += f"- {it.get('title')} {it.get('url')}\n"
    prompt += "\nДай краткий анализ (на русском):\n1) Уровень риска 0-100\n2) Вероятность мошенничества (низкая/средняя/высокая)\n3) Три главных красных флага\n4) Что рекомендуешь пользователю делать\nОтвет в формате JSON с полями risk, probability, flags, advice.\n"
    return prompt

def run_risk_ai(osint_summary):
    prompt = build_risk_prompt(osint_summary)
    res = hf_request(prompt)
    try:
        j = json.loads(res)
        return j
    except Exception:
        return {"raw_text": res}

# --------- Pwned Passwords (k-anonymity) ---------
def sha1_hex(s: str) -> str:
    return hashlib.sha1(s.encode('utf-8')).hexdigest().upper()

def check_password_pwned(password: str) -> dict:
    try:
        h = sha1_hex(password)
        prefix = h[:5]
        tail = h[5:]
        url = f"https://api.pwnedpasswords.com/range/{prefix}"
        txt = http_get(url, timeout=10)
        if not txt:
            return {"error": "no response"}
        for line in txt.splitlines():
            if ':' not in line: continue
            t, cnt = line.split(':',1)
            if t.strip().upper() == tail.upper():
                return {"count": int(cnt.strip()), "matched_tail": t.strip(), "prefix": prefix}
        return {"count": 0, "matched_tail": None, "prefix": prefix}
    except Exception:
        logging.exception('check_password_pwned')
        return {"error": "exception"}

# --------- Pastebin, GitHub code/gists HTML scrapers ---------
from urllib.parse import quote_plus
def search_pastebin(query):
    out = []
    try:
        q = quote_plus(query)
        url = f"https://pastebin.com/search?q={q}"
        html = http_get(url, timeout=8)
        if not html:
            return out
        soup = BeautifulSoup(html, 'html.parser')
        for a in soup.select('a'):
            href = a.get('href') or ''
            if href.startswith('/') and ('/p/' in href or '/raw/' in href):
                u = "https://pastebin.com" + href
                out.append({"site":"pastebin","url":u, "title": a.get_text(strip=True)[:120]})
        uniq = {x['url']:x for x in out}
        return list(uniq.values())[:12]
    except Exception:
        logging.exception('search_pastebin')
        return out

def search_github_code(query):
    out = []
    try:
        q = quote_plus(query)
        url = f"https://github.com/search?q={q}&type=code"
        html = http_get(url, timeout=8)
        if not html:
            return out
        soup = BeautifulSoup(html, 'html.parser')
        for a in soup.select('a[href*="/blob/"]')[:12]:
            href = a.get('href')
            title = a.get_text(strip=True)
            u = "https://github.com" + href
            snippet_tag = a.find_next('div')
            snippet = snippet_tag.get_text(strip=True)[:200] if snippet_tag else ""
            out.append({"site":"github_code","url":u,"title":title,"snippet":snippet})
        return out
    except Exception:
        logging.exception('search_github_code')
        return out

def search_gists(query):
    out = []
    try:
        q = quote_plus(query)
        url = f"https://gist.github.com/search?q={q}"
        html = http_get(url, timeout=8)
        if not html:
            return out
        soup = BeautifulSoup(html,'html.parser')
        for a in soup.select('a[href*="/gist/"]')[:12]:
            href = a.get('href')
            u = "https://gist.github.com" + href
            out.append({"site":"gist","url":u,"title":a.get_text(strip=True)[:120]})
        return out
    except Exception:
        logging.exception('search_gists')
        return out

# --------- Unified full leak/breach scan pipeline ---------
def search_phone_everywhere(phone):
    res = {}
    try:
        res['olx'] = scrape_olx_by_phone(phone)
        res['kaspi'] = scrape_kaspi_by_phone(phone)
    except Exception:
        logging.exception('search_phone_everywhere')
    return res

def full_leak_scan(target_type, target_value):
    report = {"target_type": target_type, "target": target_value, "sources": {}, "summary": {}}
    try:
        if target_type == 'password':
            report['sources']['pwned_passwords'] = check_password_pwned(target_value)
            cnt = report['sources']['pwned_passwords'].get('count', 0) if isinstance(report['sources']['pwned_passwords'], dict) else 0
            report['summary']['leaked'] = cnt > 0
            report['summary']['leak_count'] = cnt
            report['summary']['advice'] = ("Поменяй немедленно — найдено в утечках." if cnt>0 else "Не найдено в базе Pwned Passwords (но это не гарантия).")
            return report

        if target_type in ('email','username'):
            q = target_value
            report['sources']['pastebin'] = search_pastebin(q)
            report['sources']['github_code'] = search_github_code(q)
            report['sources']['gists'] = search_gists(q)
            report['summary']['leaked'] = any(report['sources'].get(k) for k in ('pastebin','github_code','gists') if report['sources'].get(k))
            report['summary']['advice'] = "Если найдены совпадения — считайте, что данные в публичном доступе. Меняйте пароли, включите 2FA."
            return report

        if target_type == 'phone':
            report['sources'] = search_phone_everywhere(target_value)
            total = sum(len(v) for v in report['sources'].values()) if isinstance(report['sources'], dict) else 0
            report['summary']['leaked'] = total>0
            report['summary']['advice'] = "Номер найден в объявлениях/листингах: учти риск мошенничества."
            return report
    except Exception:
        logging.exception('full_leak_scan')
        return {"error": "exception"}
    return report

# --------- Telegram handlers integration: leak check submenu and handlers ---------
# We'll hook into existing dp and bot from the main file. The callbacks below use existing helper functions (read_json, write_json, _use_trial_or_premium, action_logger, bottom_menu, main_kb).

@dp.callback_query(lambda c: c.data == 'leak_check_menu')
async def leak_check_menu_cb(c: types.CallbackQuery):
    lang = get_user(c.from_user.id).get('lang', DEFAULT_LANG)
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text='📧 Проверить email', callback_data='leak_email')],
        [InlineKeyboardButton(text='📱 Проверить телефон', callback_data='leak_phone')],
        [InlineKeyboardButton(text='🔑 Проверить пароль', callback_data='leak_password')],
        [InlineKeyboardButton(text='🔎 Проверить ник', callback_data='leak_username')],
        [InlineKeyboardButton(text={'en':'Back','ru':'Назад','kz':'Артқа'}[lang], callback_data='back')],
    ])
    await c.answer(); await c.message.answer("Выберите тип проверки утечки:", reply_markup=kb)

@dp.callback_query(lambda c: c.data == 'leak_password')
async def leak_password_init(c: types.CallbackQuery):
    tid = c.from_user.id
    users = read_json(USERS_FILE) or {}
    u = users.get(str(tid), {})
    u['awaiting_leak_password'] = True
    users[str(tid)] = u
    write_json(USERS_FILE, users)
    await c.message.answer("Введите пароль (внимание: пароль отправляется в бота; для приватности удаляйте после результата):")
    await c.answer()

@dp.message(lambda m: read_json(USERS_FILE).get(str(m.from_user.id), {}).get('awaiting_leak_password'))
async def leak_password_run(m: types.Message):
    tid = m.from_user.id
    users = read_json(USERS_FILE) or {}
    u = users.get(str(tid), {})
    u.pop('awaiting_leak_password', None)
    write_json(USERS_FILE, users)
    pw = m.text.strip()
    action_logger.info(f"leak_password_check {tid} length={len(pw)}")
    res = check_password_pwned(pw)
    if 'error' in res:
        await m.answer("Ошибка при проверке пароля.")
    else:
        cnt = res.get('count',0)
        if cnt>0:
            await m.answer(f"⚠️ Пароль найден в утечках! Совпадений: {cnt}. СРОЧНО смените пароль и включите 2FA.", reply_markup=bottom_menu)
        else:
            await m.answer("✅ Пароль не найден в Pwned Passwords (но это не гарантия полной безопасности).", reply_markup=bottom_menu)
    action_logger.info(f"leak_password_result {tid} count={res.get('count',0)}")

@dp.callback_query(lambda c: c.data == 'leak_email')
async def leak_email_init(c: types.CallbackQuery):
    tid = c.from_user.id
    users = read_json(USERS_FILE) or {}
    u = users.get(str(tid), {})
    u['awaiting_leak_email'] = True
    users[str(tid)] = u
    write_json(USERS_FILE, users)
    await c.message.answer("Введите email для проверки (например user@mail.com):")
    await c.answer()

@dp.message(lambda m: read_json(USERS_FILE).get(str(m.from_user.id), {}).get('awaiting_leak_email'))
async def leak_email_run(m: types.Message):
    tid = m.from_user.id
    users = read_json(USERS_FILE) or {}
    u = users.get(str(tid), {})
    u.pop('awaiting_leak_email', None)
    write_json(USERS_FILE, users)
    email = m.text.strip()
    action_logger.info(f"leak_email_check {tid} {email}")
    report = full_leak_scan('email', email)
    leaked = report.get('summary',{}).get('leaked', False)
    msg = f"🔎 Результат проверки email: {email}\nНайдено публичных совпадений: {leaked}\nИсточников:\n"
    for k,v in report.get('sources',{}).items():
        msg += f"- {k}: {len(v) if isinstance(v,list) else 1}\n"
    msg += "\nСовет: " + report.get('summary',{}).get('advice','—')
    await m.answer(msg, reply_markup=bottom_menu)
    action_logger.info(f"leak_email_result {tid} leaked={leaked}")

@dp.callback_query(lambda c: c.data == 'leak_phone')
async def leak_phone_init(c: types.CallbackQuery):
    tid = c.from_user.id
    users = read_json(USERS_FILE) or {}
    u = users.get(str(tid), {})
    u['awaiting_leak_phone'] = True
    users[str(tid)] = u
    write_json(USERS_FILE, users)
    await c.message.answer("Введите телефон (например 8701xxxxxxx):")
    await c.answer()

@dp.message(lambda m: read_json(USERS_FILE).get(str(m.from_user.id), {}).get('awaiting_leak_phone'))
async def leak_phone_run(m: types.Message):
    tid = m.from_user.id
    users = read_json(USERS_FILE) or {}
    u = users.get(str(tid), {})
    u.pop('awaiting_leak_phone', None)
    write_json(USERS_FILE, users)
    phone = re.sub(r'[^0-9]', '', m.text.strip())
    action_logger.info(f"leak_phone_check {tid} {phone}")
    report = full_leak_scan('phone', phone)
    leaked = report.get('summary',{}).get('leaked', False)
    msg = f"🔎 Результат проверки телефона: {phone}\nНайдено совпадений: {leaked}\nДетали:\n"
    for k,v in report.get('sources',{}).items():
        msg += f"- {k}: {len(v)}\n"
    msg += "\nСовет: " + report.get('summary',{}).get('advice','—')
    await m.answer(msg, reply_markup=bottom_menu)
    action_logger.info(f"leak_phone_result {tid} leaked={leaked}")

@dp.callback_query(lambda c: c.data == 'leak_username')
async def leak_username_init(c: types.CallbackQuery):
    tid = c.from_user.id
    users = read_json(USERS_FILE) or {}
    u = users.get(str(tid), {})
    u['awaiting_leak_username'] = True
    users[str(tid)] = u
    write_json(USERS_FILE, users)
    await c.message.answer("Введите ник (например @username):")
    await c.answer()

@dp.message(lambda m: read_json(USERS_FILE).get(str(m.from_user.id), {}).get('awaiting_leak_username'))
async def leak_username_run(m: types.Message):
    tid = m.from_user.id
    users = read_json(USERS_FILE) or {}
    u = users.get(str(tid), {})
    u.pop('awaiting_leak_username', None)
    write_json(USERS_FILE, users)
    nick = m.text.strip()
    action_logger.info(f"leak_username_check {tid} {nick}")
    report = full_leak_scan('username', nick)
    leaked = report.get('summary',{}).get('leaked', False)
    msg = f"🔎 Результат проверки ника: {nick}\nНайдено публичных совпадений: {leaked}\nИсточники:\n"
    for k,v in report.get('sources',{}).items():
        msg += f"- {k}: {len(v) if isinstance(v,list) else 0}\n"
    msg += "\nСовет: " + report.get('summary',{}).get('advice','—')
    await m.answer(msg, reply_markup=bottom_menu)
    action_logger.info(f"leak_username_result {tid} leaked={leaked}")

# End of appended module




# ===== KZ GETCONTACT-LITE MODULE =====
# Community-sourced tags for phone numbers (legal, uses only public tags provided by users)
# Data stored in data/tags.json

TAGS_FILE = os.path.join(DATA_DIR, 'tags.json')

def ensure_tags_file():
    if not os.path.exists(TAGS_FILE):
        write_json(TAGS_FILE, {})

def get_tags(phone):
    ensure_tags_file()
    tags_db = read_json(TAGS_FILE) or {}
    entry = tags_db.get(str(phone), {})
    # entry structure: {"tags": {"tag_text": {"count":int, "users":[uid,...]}}}
    tags = entry.get('tags', {}) if entry else {}
    # produce sorted list by count
    sorted_tags = sorted([{"tag": t, "count": v.get('count',0)} for t,v in tags.items()], key=lambda x: -x['count'])
    return sorted_tags

def add_tag(phone, tag, user_id):
    ensure_tags_file()
    tags_db = read_json(TAGS_FILE) or {}
    entry = tags_db.get(str(phone), {"tags":{}})
    tags = entry.get('tags', {})
    t = tag.strip()[:80]
    ulist = tags.get(t, {}).get('users', [])
    if str(user_id) in ulist:
        return False, "Вы уже добавляли этот тег."
    # increment
    cnt = tags.get(t, {}).get('count', 0) + 1
    ulist.append(str(user_id))
    tags[t] = {"count": cnt, "users": ulist}
    entry['tags'] = tags
    tags_db[str(phone)] = entry
    write_json(TAGS_FILE, tags_db)
    action_logger.info(f"tag_added phone={phone} tag={t} by={user_id}")
    return True, "Тег добавлен."

# ---- Telegram flow: getcontact ----
@dp.callback_query(lambda c: c.data == 'getcontact')
async def getcontact_init(c: types.CallbackQuery):
    tid = c.from_user.id
    users = read_json(USERS_FILE) or {}
    u = users.get(str(tid), {})
    u['awaiting_getcontact'] = True
    users[str(tid)] = u
    write_json(USERS_FILE, users)
    await c.message.answer("Введите номер телефона для проверки (например 8701xxxxxxx):")
    await c.answer()

@dp.message(lambda m: read_json(USERS_FILE).get(str(m.from_user.id), {}).get('awaiting_getcontact'))
async def getcontact_run(m: types.Message):
    tid = m.from_user.id
    users = read_json(USERS_FILE) or {}
    u = users.get(str(tid), {})
    u.pop('awaiting_getcontact', None)
    write_json(USERS_FILE, users)
    phone = re.sub(r'[^0-9]', '', m.text.strip())
    if not phone:
        await m.answer("Неверный номер.")
        return

    # run osint phone report (existing function)
    osint = osint_phone_report(phone)
    tags = get_tags(phone)

    # build message
    lines = []
    lines.append(f"🔎 GetContact-lite: данные по номеру {phone}")
    if osint.get('total_hits',0):
        lines.append(f"Найдено совпадений в объявлениях: {osint.get('total_hits')} (OLX/Kaspi)")
    else:
        lines.append("Совпадений в объявлениях не найдено.")
    if tags:
        lines.append("Теги от сообщества:")
        for t in tags[:8]:
            lines.append(f"- {t['tag']} (голосов: {t['count']})")
    else:
        lines.append("Тегов от сообщества пока нет. Вы можете добавить свой.")
    msg = "\\n".join(lines)

    # keyboard: add tag
    lang = get_user(tid).get('lang', DEFAULT_LANG)
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text={'en':'Add tag','ru':'Добавить тег','kz':'Тег қосу'}[lang], callback_data=f'gc_add:{phone}')],
        [InlineKeyboardButton(text={'en':'Back','ru':'Назад','kz':'Артқа'}[lang], callback_data='back')],
    ])
    await m.answer(msg, reply_markup=kb)

@dp.callback_query(lambda c: c.data and c.data.startswith('gc_add:'))
async def gc_add_cb(c: types.CallbackQuery):
    tid = c.from_user.id
    phone = c.data.split(':',1)[1]
    users = read_json(USERS_FILE) or {}
    u = users.get(str(tid), {})
    u['awaiting_gc_add'] = phone
    users[str(tid)] = u
    write_json(USERS_FILE, users)
    await c.answer("Отправьте текст тега (коротко, 1-5 слов).", show_alert=False)

@dp.message(lambda m: read_json(USERS_FILE).get(str(m.from_user.id), {}).get('awaiting_gc_add'))
async def gc_add_run(m: types.Message):
    tid = m.from_user.id
    users = read_json(USERS_FILE) or {}
    u = users.get(str(tid), {})
    phone = u.get('awaiting_gc_add')
    if not phone:
        await m.answer("Ошибка. Повторите попытку.")
        return
    tag_text = m.text.strip()
    if not tag_text or len(tag_text) > 80:
        await m.answer("Неверный тег. Попробуйте короткий текст (до 80 символов).")
        return
    # Anti-abuse: limit additions per user per day
    added_today = u.get('gc_added_today', {})
    count_today = added_today.get(phone, 0)
    if count_today >= 3:
        await m.answer("Превышен лимит добавлений тегов для этого номера (3 в день).")
        u.pop('awaiting_gc_add', None)
        users[str(tid)] = u
        write_json(USERS_FILE, users)
        return

    ok, msg = add_tag(phone, tag_text, tid)
    # update user counter
    added_today[phone] = count_today + (1 if ok else 0)
    u['gc_added_today'] = added_today
    u.pop('awaiting_gc_add', None)
    users[str(tid)] = u
    write_json(USERS_FILE, users)

    await m.answer(msg, reply_markup=bottom_menu)



# --- Keep-alive endpoint ---
try:
    @app.route('/ping', methods=['GET'])
    def ping():
        return 'ok'
except Exception:
    pass

# Optionally a route to health-check
try:
    @app.route('/healthz', methods=['GET'])
    def healthz():
        return jsonify({'status':'ok','time':int(time.time())})
except Exception:
    pass




# --- Admin: manage tags ---
@dp.callback_query(lambda c: c.data == 'adm_tags')
async def adm_tags_cb(c: types.CallbackQuery):
    if c.from_user.id != ADMIN_ID:
        await c.answer('Unauthorized', show_alert=True); return
    ensure_tags_file()
    tags_db = read_json(TAGS_FILE) or {}
    lines = []
    for phone, entry in list(tags_db.items())[:200]:
        top = entry.get('tags', {})
        top_list = sorted([(t, v.get('count',0)) for t,v in top.items()], key=lambda x:-x[1])[:3]
        tops = ', '.join([f'{t}({cnt})' for t,cnt in top_list])
        lines.append(f'{phone}: {tops}\\n')
    text = 'Tags DB:\\n' + (''.join(lines) if lines else 'empty')
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text='🗑 Delete tag (admin)', callback_data='adm_delete_tag_prompt')],
        [InlineKeyboardButton(text='⬅ Back', callback_data='adm_back')],
    ])
    await c.message.answer(text, reply_markup=kb)
    await c.answer()

@dp.callback_query(lambda c: c.data == 'adm_delete_tag_prompt')
async def adm_delete_tag_prompt(c: types.CallbackQuery):
    if c.from_user.id != ADMIN_ID:
        await c.answer('Unauthorized', show_alert=True); return
    await c.message.answer('Send: delete_tag:<phone>:<tag> (example delete_tag:87011234567:Мошенник)')
    await c.answer()

@dp.message(lambda m: m.from_user.id == ADMIN_ID and m.text and m.text.startswith('delete_tag:'))
async def adm_delete_tag_action(m: types.Message):
    parts = m.text.split(':',2)
    if len(parts) < 3:
        await m.reply('Invalid format. Use delete_tag:PHONE:TAG')
        return
    phone = re.sub(r'[^0-9]', '', parts[1])
    tag = parts[2].strip()
    ensure_tags_file()
    tags_db = read_json(TAGS_FILE) or {}
    entry = tags_db.get(str(phone), {})
    tags = entry.get('tags', {})
    if tag in tags:
        del tags[tag]
        entry['tags'] = tags
        tags_db[str(phone)] = entry
        write_json(TAGS_FILE, tags_db)
        await m.reply(f'Deleted tag {tag} for {phone}')
        action_logger.info(f"admin_deleted_tag {phone} {tag} by {m.from_user.id}")
    else:
        await m.reply('Tag not found.')





# --- Background: auto-update tags with OSINT findings (lightweight) ---
def auto_update_tags(interval_hours=24):
    try:
        while True:
            ensure_tags_file()
            tags_db = read_json(TAGS_FILE) or {}
            changed = False
            for phone, entry in list(tags_db.items()):
                # run quick osint check to see if phone has marketplace hits
                try:
                    rpt = osint_phone_report(phone)
                    if rpt.get('total_hits',0) > 0:
                        meta = entry.get('meta', {})
                        meta['market_hits'] = rpt.get('total_hits',0)
                        entry['meta'] = meta
                        tags_db[phone] = entry
                        changed = True
                except Exception:
                    continue
            if changed:
                write_json(TAGS_FILE, tags_db)
                action_logger.info('auto_update_tags: updated tags metadata')
            time.sleep(interval_hours * 3600)
    except Exception:
        logging.exception('auto_update_tags thread stopped')

# start background thread (daemon)
try:
    t = threading.Thread(target=auto_update_tags, kwargs={'interval_hours':24}, daemon=True)
    t.start()
except Exception:
    pass
