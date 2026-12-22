#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
BIVO ALL-IN-ONE BOT v8.0 — Render Ready
Single file: Telegram bot + Flask mini app + neonize WhatsApp pairing
Gracefully degrades if neonize fails to import.
"""

import os, sys, io, re, json, time, base64, random, string, html, threading
from datetime import datetime

import requests
from flask import Flask, request, jsonify
import telebot
from telebot.types import (
    InlineKeyboardMarkup, InlineKeyboardButton,
    ReplyKeyboardMarkup, KeyboardButton, WebAppInfo,
)

# ══════════════════════════════════════════════════════════════════════
#  ENV
# ══════════════════════════════════════════════════════════════════════
BOT_TOKEN   = os.getenv("BOT_TOKEN", "").strip()
ADMIN_ID    = int(os.getenv("ADMIN_ID", "0") or 0)
API_KEY     = os.getenv("API_KEY", "bivo-secret-key").strip()
SESSION_DIR = os.getenv("SESSION_DIR", "./sessions").strip()
PORT        = int(os.getenv("PORT", "10000"))
PUBLIC_URL  = (os.getenv("PUBLIC_URL") or "").strip().rstrip("/")
if not PUBLIC_URL:
    _dom = os.getenv("RAILWAY_PUBLIC_DOMAIN", "").strip()
    if _dom: PUBLIC_URL = f"https://{_dom}"

DEFAULT_GEMINI_KEYS = [k.strip() for k in os.getenv("GEMINI_KEYS", "").split(",") if k.strip()]
DEFAULT_PROXY_LIST  = [p.strip() for p in os.getenv("PROXIES", "").split(",") if p.strip()]

os.makedirs(SESSION_DIR, exist_ok=True)

if not BOT_TOKEN or ":" not in BOT_TOKEN:
    print("❌ BOT_TOKEN missing or invalid", flush=True)
    sys.exit(1)
if not ADMIN_ID:
    print("❌ ADMIN_ID missing", flush=True)
    sys.exit(1)

bot = telebot.TeleBot(BOT_TOKEN, parse_mode="HTML")

def safe_html(v): return html.escape(str(v), quote=False)

# ══════════════════════════════════════════════════════════════════════
#  PERSISTENCE
# ══════════════════════════════════════════════════════════════════════
CONFIG_FILE   = os.path.join(os.getcwd(), "config.json")
ACCOUNTS_FILE = os.path.join(os.getcwd(), "bivo_accounts.txt")
LOCK       = threading.RLock()
AI_LOCK    = threading.Lock()
PROXY_LOCK = threading.Lock()
WA_LOCK    = threading.Lock()
UPTIME     = time.time()

CONFIG_DEFAULT = {
    "invite_id":     "6675492",
    "time_zone":     "Asia/Kolkata",
    "gemini_keys":   list(DEFAULT_GEMINI_KEYS),
    "gemini_delay":  5,
    "max_retries":   3,
    "proxy_list":    list(DEFAULT_PROXY_LIST),
    "proxy_enabled": bool(DEFAULT_PROXY_LIST),
    "proxy_mode":    "rotate",
    "proxy_scheme":  "http",
    "admin_ids":     [ADMIN_ID],
    "auto_mode":     False,
    "wa_poll_timeout": 180,
}

def _load(p, d):
    try:
        with open(p, "r", encoding="utf-8") as f: return json.load(f)
    except Exception: return d

def _save(p, data):
    with LOCK:
        try:
            with open(p, "w", encoding="utf-8") as f:
                json.dump(data, f, indent=2, ensure_ascii=False)
        except Exception as e: print("save err", p, e, flush=True)

def load_config():
    cfg = _load(CONFIG_FILE, {})
    out = dict(CONFIG_DEFAULT); out.update(cfg)
    if ADMIN_ID not in out["admin_ids"]: out["admin_ids"].append(ADMIN_ID)
    if not out.get("gemini_keys"): out["gemini_keys"] = list(DEFAULT_GEMINI_KEYS)
    if not out.get("proxy_list"): out["proxy_list"] = list(DEFAULT_PROXY_LIST)
    return out

CONFIG = load_config()
def save_config(): _save(CONFIG_FILE, CONFIG)
def is_admin(uid): return uid in CONFIG.get("admin_ids", [])

def count_accounts():
    if not os.path.exists(ACCOUNTS_FILE): return 0
    try:
        with open(ACCOUNTS_FILE, "r", encoding="utf-8") as f: return sum(1 for _ in f)
    except Exception: return 0

def append_account(email, pwd, uid=None, token=None):
    with LOCK:
        try:
            line = f"{email}:{pwd}"
            if uid: line += f"|{uid}"
            if token: line += f"|{token}"
            with open(ACCOUNTS_FILE, "a", encoding="utf-8") as f: f.write(line + "\n")
        except Exception: pass

def get_last_account():
    if not os.path.exists(ACCOUNTS_FILE): return None
    try:
        with open(ACCOUNTS_FILE, "r", encoding="utf-8") as f:
            lines = [l.strip() for l in f if l.strip()]
        if not lines: return None
        h = lines[-1].split("|")[0]
        if ":" in h: return tuple(h.split(":", 1))
    except Exception: pass
    return None

# ══════════════════════════════════════════════════════════════════════
#  PROXY
# ══════════════════════════════════════════════════════════════════════
_pidx = 0

def parse_proxy(s, scheme="http"):
    if not s: return None
    s = s.strip()
    if "://" in s: return s
    p = s.split(":")
    if len(p) == 4: return f"{scheme}://{p[2]}:{p[3]}@{p[0]}:{p[1]}"
    if len(p) == 2: return f"{scheme}://{p[0]}:{p[1]}"
    return s

def mask_proxy(s):
    if not s: return "-"
    p = s.split(":")
    if len(p) == 4: return f"{p[0]}:{p[1]}:{p[2]}:{p[3][:6]}***"
    return s

def next_proxy():
    global _pidx
    if not CONFIG.get("proxy_enabled"): return None
    pl = CONFIG.get("proxy_list") or []
    if not pl: return None
    sch  = CONFIG.get("proxy_scheme", "http")
    mode = CONFIG.get("proxy_mode", "rotate")
    if mode == "single": return parse_proxy(pl[0], sch)
    if mode == "random": return parse_proxy(random.choice(pl), sch)
    with PROXY_LOCK: _pidx = (_pidx + 1) % len(pl); c = pl[_pidx]
    return parse_proxy(c, sch)

def req(method, url, proxy=None, **kw):
    kw.setdefault("timeout", 30)
    if proxy:
        return requests.request(method, url,
            proxies={"http": proxy, "https": proxy}, **kw)
    return requests.request(method, url, **kw)

# ══════════════════════════════════════════════════════════════════════
#  DATA GEN
# ══════════════════════════════════════════════════════════════════════
EMAIL_DOMAINS = ["gmail.com", "outlook.com", "yahoo.com", "proton.me", "mail.com"]
def rnd(n, a=string.ascii_lowercase + string.digits): return "".join(random.choice(a) for _ in range(n))
def gen_email(): return f"{rnd(random.randint(8,14))}@{random.choice(EMAIL_DOMAINS)}"
def gen_password(): return rnd(6, string.ascii_letters) + rnd(4, string.digits)

# ══════════════════════════════════════════════════════════════════════
#  BIVO API
# ══════════════════════════════════════════════════════════════════════
BASE         = "https://web.bivo99.com"
CAPTCHA_URL  = f"{BASE}/api/app/auth/captcha"
REGISTER_URL = f"{BASE}/api/app/auth/register"
LOGIN_URL    = f"{BASE}/api/app/auth/login"

HEADERS = {
    "accept": "application/json",
    "content-type": "application/json",
    "origin": BASE,
    "referer": f"{BASE}/{CONFIG['invite_id']}",
    "user-agent": "Mozilla/5.0 (Linux; Android 10; K) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/158.0.0.0 Mobile Safari/537.36",
    "x-requested-with": "mark.via.gp",
}

def bivo_captcha(proxy=None):
    r = req("GET", CAPTCHA_URL, proxy=proxy, headers=HEADERS, timeout=30)
    j = r.json()
    if j.get("code") != 0: raise Exception(j.get("msg", "captcha err"))
    d = j.get("data") or {}
    return d["id"], d["image"]

def bivo_register(email, pwd, cid, code, invite, tz, proxy=None):
    payload = {"email": email, "password": pwd,
               "captcha": code, "captchaId": cid,
               "invite": invite, "time_zone": tz}
    r = req("POST", REGISTER_URL, proxy=proxy, headers=HEADERS, json=payload, timeout=30)
    try: b = r.json()
    except ValueError: b = {"_raw": r.text[:200]}
    return (r.status_code == 200 and b.get("code") == 0), b

def bivo_login(email, password, proxy=None):
    payload = {"phone": email, "password": password}
    r = req("POST", LOGIN_URL, proxy=proxy, headers=HEADERS, json=payload, timeout=30)
    try: b = r.json()
    except ValueError: b = {"_raw": r.text[:200]}
    return (r.status_code == 200 and b.get("code") == 0), b

# ══════════════════════════════════════════════════════════════════════
#  GEMINI
# ══════════════════════════════════════════════════════════════════════
KEY_STATE = {}; MODEL_CACHE = []; AI_TS = 0.0
CODE_RE = re.compile(r"^[A-Za-z0-9]{4,8}$")

def ks(k): return KEY_STATE.setdefault(k, {"cd": 0, "reqs": 0})

def pick_key(keys):
    now = time.time()
    for k in keys:
        if k and ks(k)["cd"] <= now: return k
    return None

def rate_wait():
    global AI_TS
    d = max(0.0, float(CONFIG.get("gemini_delay", 5)))
    while True:
        with AI_LOCK:
            w = AI_TS + d - time.time()
            if w <= 0: AI_TS = time.time(); return
        time.sleep(min(w, 1.5))

def discover(key):
    global MODEL_CACHE
    try:
        r = requests.get(
            f"https://generativelanguage.googleapis.com/v1beta/models?key={key}",
            timeout=20)
        models = [m["name"].replace("models/", "") for m in r.json().get("models", [])
                  if "generateContent" in m.get("supportedGenerationMethods", [])
                  and "flash" in m["name"].lower()]
        models.sort(key=lambda x: (0 if "3-flash" in x else 1 if "flash-latest" in x else 2, x))
        MODEL_CACHE = models[:5] or ["gemini-flash-latest"]
    except Exception: MODEL_CACHE = ["gemini-flash-latest"]

def extract_code(data):
    try:
        c = (data.get("candidates") or [{}])[0].get("content") or {}
        parts = c.get("parts") or []
        txt = "".join(p.get("text", "") for p in parts if not p.get("thought"))
        t = txt.strip().split("\n")[0].strip()
        for p in ("captcha:", "answer:", "code:", "text:"):
            if t.lower().startswith(p): t = t[len(p):].strip()
        return t.replace(" ", "").replace("`", "") or None
    except Exception: return None

def gemini_call(key, model, b64, thinking=True):
    gc = {"temperature": 0, "maxOutputTokens": 256}
    if thinking: gc["thinkingConfig"] = {"thinkingBudget": 0}
    payload = {"contents": [{"parts": [
        {"text": "Read the CAPTCHA text in this image. Reply with ONLY the characters."},
        {"inline_data": {"mime_type": "image/png", "data": b64}}
    ]}], "generationConfig": gc}
    r = requests.post(
        f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={key}",
        json=payload, timeout=60)
    try: return r.status_code, r.json()
    except ValueError: return r.status_code, {}

def gemini_solve(img_url, keys=None):
    kl = [k for k in (keys or CONFIG.get("gemini_keys", [])) if k]
    if not kl: return None, "no_keys"
    b64 = img_url.split(",", 1)[1]
    for _ in range(max(1, int(CONFIG.get("max_retries", 3)))):
        k = pick_key(kl)
        if not k: return None, "quota"
        if not MODEL_CACHE: discover(k)
        for model in list(MODEL_CACHE)[:5]:
            rate_wait(); ks(k)["reqs"] += 1
            try:
                s, d = gemini_call(k, model, b64, True)
                if s == 400: s, d = gemini_call(k, model, b64, False)
                if s == 200:
                    code = extract_code(d)
                    if code and CODE_RE.match(code): return code, None
                e = (d.get("error") or {}).get("code", 0) or s
                if s == 404 or e == 404:
                    if model in MODEL_CACHE: MODEL_CACHE.remove(model)
                    continue
                if s in (429, 403) or e in (429, 403):
                    ks(k)["cd"] = time.time() + 300; break
                if s in (500, 503): time.sleep(5)
            except Exception: continue
        time.sleep(4)
    return None, "failed"

# ══════════════════════════════════════════════════════════════════════
#  NEONIZE (WhatsApp)
# ══════════════════════════════════════════════════════════════════════
NEONIZE_OK = False
NEONIZE_ERR = ""
try:
    from neonize.client import NewClient
    from neonize.events import ConnectedEv
    try:
        from neonize.events import PairCodeEv
    except Exception:
        PairCodeEv = None
    NEONIZE_OK = True
    print("✅ neonize imported", flush=True)
except Exception as _e:
    NEONIZE_ERR = str(_e)
    print(f"⚠️ neonize import failed: {NEONIZE_ERR}", flush=True)
    NewClient = None; ConnectedEv = None; PairCodeEv = None

WA_INST = {}

def wa_new_id(): return "".join(random.choices(string.ascii_lowercase + string.digits, k=10))

def wa_create(phone):
    if not NEONIZE_OK: raise Exception("neonize unavailable: " + NEONIZE_ERR)
    wid = wa_new_id()
    spath = os.path.join(SESSION_DIR, f"{wid}.sqlite3")
    try:
        client = NewClient(spath)
    except Exception as e:
        raise Exception(f"NewClient init: {e}")

    inst = {"id": wid, "client": client, "phone": phone,
            "status": "connecting", "code": None, "error": None,
            "created": time.time(), "lock": threading.Lock()}
    with WA_LOCK: WA_INST[wid] = inst
    print(f"[WA {wid}] creating for {phone}", flush=True)

    try:
        @client.event(ConnectedEv)
        def _conn(c, m):
            with inst["lock"]:
                inst["status"] = "connected"; inst["code"] = None
            print(f"[WA {wid}] CONNECTED", flush=True)
    except Exception as e:
        print(f"[WA {wid}] ConnectedEv setup: {e}", flush=True)

    if PairCodeEv is not None:
        try:
            @client.event(PairCodeEv)
            def _code_ev(c, ev):
                code = (getattr(ev, "code", None)
                        or getattr(ev, "pair_code", None)
                        or getattr(ev, "pairing_code", None))
                if code:
                    with inst["lock"]:
                        inst["code"] = str(code); inst["status"] = "pairing"
                    print(f"[WA {wid}] CODE(ev): {code}", flush=True)
        except Exception as e:
            print(f"[WA {wid}] PairCodeEv setup: {e}", flush=True)

    def _run():
        try:
            client.connect()
            code = None
            for attr in ("pair_phone", "pair_code", "pairphone", "request_pair_code", "PairPhone"):
                if hasattr(client, attr):
                    try:
                        code = getattr(client, attr)(phone)
                        if code: break
                    except Exception as e:
                        print(f"[WA {wid}] {attr} err: {e}", flush=True)
            if code:
                with inst["lock"]:
                    inst["code"] = str(code); inst["status"] = "pairing"
                print(f"[WA {wid}] CODE: {code}", flush=True)
            client.idle()
        except Exception as e:
            with inst["lock"]:
                inst["status"] = "error"; inst["error"] = str(e)
            print(f"[WA {wid}] ERR: {e}", flush=True)

    threading.Thread(target=_run, daemon=True).start()
    return inst

def wa_wait_code(inst, timeout=25):
    t0 = time.time()
    while time.time() - t0 < timeout:
        if inst["code"]: return inst["code"]
        if inst["error"]: return None
        time.sleep(0.4)
    return inst["code"]

def wa_get(wid):
    with WA_LOCK: return WA_INST.get(wid)

def wa_cleanup_loop():
    while True:
        try:
            now = time.time()
            with WA_LOCK:
                for wid, inst in list(WA_INST.items()):
                    if now - inst["created"] > 1800 and inst["status"] in ("pairing", "error"):
                        WA_INST.pop(wid, None)
        except Exception: pass
        time.sleep(120)

# ══════════════════════════════════════════════════════════════════════
#  FLASK / MINI APP
# ══════════════════════════════════════════════════════════════════════
app = Flask(__name__)

def _auth():
    k = request.headers.get("x-api-key") or request.args.get("k")
    return k == API_KEY

MINI_APP_HTML = r"""<!DOCTYPE html>
<html><head>
<meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1,maximum-scale=1">
<title>WhatsApp Link</title>
<script src="https://telegram.org/js/telegram-web-app.js"></script>
<style>
*{box-sizing:border-box;margin:0;padding:0;font-family:-apple-system,Roboto,sans-serif}
body{background:#1a1a1a;color:#fff;padding:18px;font-size:16px}
h1{font-size:22px;margin-bottom:14px;text-align:center}
.card{background:#252525;border-radius:14px;padding:18px;margin-bottom:14px}
label{display:block;font-size:13px;opacity:.7;margin-bottom:8px}
input{width:100%;padding:14px;border-radius:10px;border:1px solid #444;background:#181818;color:#fff;font-size:16px}
button{width:100%;padding:14px;border-radius:10px;border:none;background:#25D366;color:#fff;font-size:16px;font-weight:600;margin-top:10px;cursor:pointer}
button:disabled{opacity:.5}
.code{font-size:32px;font-weight:800;letter-spacing:4px;text-align:center;margin:16px 0;color:#25D366}
.steps{font-size:14px;line-height:1.9;opacity:.88}
.status{text-align:center;font-size:14px;padding:12px;border-radius:10px;margin-top:12px;background:#333}
.status.connected{background:#25D366}
.status.error{background:#8b0000}
.hidden{display:none}
</style></head><body>
<h1>📱 WhatsApp Link</h1>
<div class="card" id="inputCard">
  <label>Phone (with country code)</label>
  <input id="phone" type="tel" placeholder="919876543210"/>
  <button id="submitBtn" onclick="startPair()">Get Pair Code</button>
</div>
<div class="card hidden" id="codeCard">
  <label>Your Pair Code</label>
  <div class="code" id="code">------</div>
  <div class="steps">
    1. WhatsApp → Settings → Linked Devices<br>
    2. Link a device → Link with phone number<br>
    3. Enter the code above
  </div>
  <div class="status" id="status">⏳ Waiting...</div>
</div>
<script>
const tg = window.Telegram.WebApp; try{tg.expand()}catch(e){}
const API = window.location.origin;
const KEY = new URLSearchParams(location.search).get('k') || '';
let poll = null;
async function startPair(){
  const phone = (document.getElementById('phone').value||'').replace(/\D/g,'');
  if(phone.length<10){alert('Invalid phone');return}
  const b=document.getElementById('submitBtn'); b.disabled=true; b.textContent='Generating...';
  try{
    const r = await fetch(API+'/wa/pair',{method:'POST',
      headers:{'Content-Type':'application/json','x-api-key':KEY},
      body:JSON.stringify({phone})});
    const d = await r.json();
    if(!d.ok){alert('Error: '+(d.error||'?')); b.disabled=false; b.textContent='Get Pair Code'; return}
    document.getElementById('inputCard').classList.add('hidden');
    document.getElementById('codeCard').classList.remove('hidden');
    document.getElementById('code').textContent = d.code || '------';
    poll = setInterval(()=>check(d.id), 3000);
    check(d.id);
  }catch(e){alert('Network: '+e.message); b.disabled=false; b.textContent='Get Pair Code'}
}
async function check(wid){
  try{
    const r = await fetch(API+'/wa/status/'+wid,{headers:{'x-api-key':KEY}});
    const d = await r.json();
    const st = document.getElementById('status');
    if(d.status==='connected'){st.className='status connected';st.textContent='✅ Linked!';clearInterval(poll);setTimeout(()=>{try{tg.close()}catch(e){}},2000)}
    else if(d.status==='error'){st.className='status error';st.textContent='❌ '+(d.error||'failed');clearInterval(poll)}
  }catch(e){}
}
</script></body></html>"""

@app.route("/health")
def h_health():
    return jsonify({"ok": True, "ts": time.time(), "neonize": NEONIZE_OK,
                    "neonize_err": NEONIZE_ERR if not NEONIZE_OK else None,
                    "public_url": PUBLIC_URL or None})

@app.route("/wa/app")
def h_wa_app():
    return MINI_APP_HTML, 200, {"Content-Type": "text/html; charset=utf-8"}

@app.route("/wa/pair", methods=["POST"])
def h_wa_pair():
    if not _auth(): return jsonify({"ok": False, "error": "unauthorized"}), 401
    if not NEONIZE_OK:
        return jsonify({"ok": False, "error": f"neonize unavailable: {NEONIZE_ERR}"}), 500
    body  = request.get_json(silent=True) or {}
    phone = "".join(c for c in str(body.get("phone", "")) if c.isdigit())
    if len(phone) < 10: return jsonify({"ok": False, "error": "invalid phone"}), 400
    for inst in list(WA_INST.values()):
        if inst["phone"] == phone and inst["code"] and inst["status"] == "pairing":
            return jsonify({"ok": True, "id": inst["id"],
                            "code": inst["code"], "status": inst["status"]})
    try:
        inst = wa_create(phone)
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 500
    code = wa_wait_code(inst, timeout=25)
    if inst["error"]:
        return jsonify({"ok": False, "error": inst["error"], "id": inst["id"]}), 500
    if not code:
        return jsonify({"ok": False, "error": "timeout waiting for code", "id": inst["id"]}), 500
    return jsonify({"ok": True, "id": inst["id"], "code": code, "status": inst["status"]})

@app.route("/wa/status/<wid>")
def h_wa_status(wid):
    if not _auth(): return jsonify({"ok": False, "error": "unauthorized"}), 401
    inst = wa_get(wid)
    if not inst: return jsonify({"ok": True, "status": "unknown"})
    return jsonify({"ok": True, "id": wid, "status": inst["status"],
                    "phone": inst["phone"], "code": inst["code"],
                    "error": inst.get("error")})

# ══════════════════════════════════════════════════════════════════════
#  BOT SESSIONS
# ══════════════════════════════════════════════════════════════════════
SESS = {}

def gs(uid):
    with LOCK:
        if uid not in SESS:
            SESS[uid] = {
                "state": "idle",
                "captcha_id": None, "captcha_image": None,
                "email": None, "pwd": None, "proxy": None,
                "waiting": None, "last_reg": 0,
                "token": None, "logged_email": None, "logged_uid": None,
                "wa_linked_phone": None, "bc_text": None,
                "stats": {"ok": 0, "fail": 0},
            }
        return SESS[uid]

# ══════════════════════════════════════════════════════════════════════
#  UI
# ══════════════════════════════════════════════════════════════════════
def main_kb(uid):
    kb = ReplyKeyboardMarkup(resize_keyboard=True, row_width=2)
    kb.row(KeyboardButton("📝 Register"), KeyboardButton("🔐 Login"))
    kb.row(KeyboardButton("📱 WhatsApp Link"), KeyboardButton("🚪 Logout"))
    kb.row(KeyboardButton("⚙️ Settings"), KeyboardButton("📁 Accounts"))
    if is_admin(uid):
        kb.row(KeyboardButton("🛡 Admin"))
    return kb

def cap_kb():
    kb = InlineKeyboardMarkup(row_width=2)
    kb.row(InlineKeyboardButton("🤖 Auto Solve", callback_data="cap_auto"),
           InlineKeyboardButton("⌨️ Manual", callback_data="cap_manual"))
    kb.row(InlineKeyboardButton("🔄 New Captcha", callback_data="cap_new"),
           InlineKeyboardButton("👤 New Email", callback_data="cap_newuser"))
    kb.row(InlineKeyboardButton("❌ Cancel", callback_data="cap_cancel"))
    return kb

def settings_kb():
    kb = InlineKeyboardMarkup(row_width=1)
    kb.row(InlineKeyboardButton(f"Invite: {CONFIG['invite_id']}", callback_data="s_inv"))
    kb.row(InlineKeyboardButton(f"Timezone: {CONFIG['time_zone']}", callback_data="s_tz"))
    kb.row(InlineKeyboardButton(f"Gemini Keys: {len(CONFIG.get('gemini_keys', []))}", callback_data="s_keys"))
    kb.row(InlineKeyboardButton(f"Proxy: {'ON' if CONFIG.get('proxy_enabled') else 'OFF'}", callback_data="s_proxy"))
    kb.row(InlineKeyboardButton(f"Auto Mode: {'ON' if CONFIG.get('auto_mode') else 'OFF'}", callback_data="s_auto"))
    return kb

def edit_or_send(cid, mid, text, kb=None):
    if mid:
        try:
            bot.edit_message_text(text, chat_id=cid, message_id=mid, reply_markup=kb)
            return mid
        except Exception as e:
            if "not modified" in str(e).lower(): return mid
    m = bot.send_message(cid, text, reply_markup=kb)
    return m.message_id

# ══════════════════════════════════════════════════════════════════════
#  COMMANDS
# ══════════════════════════════════════════════════════════════════════
@bot.message_handler(commands=["start"])
def c_start(m):
    uid = m.from_user.id
    s = gs(uid)
    logged = "✅" if s.get("token") else "❌"
    txt = (
        "🚀 <b>BIVO ALL-IN-ONE BOT v8.0</b>\n"
        f"<blockquote>🆔 UID: <code>{uid}</code>\n"
        f"🔐 Session: {logged}\n"
        f"📁 Accounts: <code>{count_accounts()}</code>\n"
        f"🌐 Public URL: <code>{'SET' if PUBLIC_URL else 'NOT SET'}</code>\n"
        f"📱 WA Engine: <code>{'ON' if NEONIZE_OK else 'OFF'}</code>"
        f"</blockquote>"
    )
    bot.send_message(uid, txt, reply_markup=main_kb(uid))

@bot.message_handler(commands=["cancel"])
def c_cancel(m):
    uid = m.from_user.id; s = gs(uid)
    s["state"] = "idle"; s["waiting"] = None
    bot.reply_to(m, "❌ Cancelled.")

@bot.message_handler(commands=["logout"])
def c_logout(m):
    uid = m.from_user.id; s = gs(uid)
    s["token"] = None; s["logged_email"] = None
    s["logged_uid"] = None; s["wa_linked_phone"] = None
    bot.reply_to(m, "✅ Logged out.")

@bot.message_handler(commands=["debug"])
def c_debug(m):
    if not is_admin(m.from_user.id): return
    txt = (f"🔧 <b>DEBUG</b>\n<blockquote>"
           f"neonize: <code>{NEONIZE_OK}</code>\n"
           f"neonize_err: <code>{safe_html(NEONIZE_ERR[:150])}</code>\n"
           f"PUBLIC_URL: <code>{safe_html(PUBLIC_URL or 'NOT SET')}</code>\n"
           f"API_KEY: <code>{safe_html(API_KEY[:6])}...</code>\n"
           f"PORT: <code>{PORT}</code>\n"
           f"accounts: <code>{count_accounts()}</code>\n"
           f"WA instances: <code>{len(WA_INST)}</code>\n"
           f"uptime: <code>{int(time.time()-UPTIME)}s</code>"
           f"</blockquote>")
    bot.reply_to(m, txt)

# ══════════════════════════════════════════════════════════════════════
#  REGISTRATION
# ══════════════════════════════════════════════════════════════════════
def start_reg(uid, cid, regen=True):
    s = gs(uid)
    now = time.time()
    if now - s["last_reg"] < 2:
        bot.send_message(cid, "⏳ Wait 2s"); return
    s["last_reg"] = now
    if regen or not s["email"]:
        s["email"] = gen_email(); s["pwd"] = gen_password()
    s["proxy"] = next_proxy()
    try:
        cap_id, img = bivo_captcha(proxy=s["proxy"])
    except Exception as e:
        bot.send_message(cid, f"❌ Captcha fail: <code>{safe_html(str(e)[:150])}</code>"); return
    s["captcha_id"] = cap_id; s["captcha_image"] = img
    s["state"] = "waiting_code"; s["waiting"] = "manual"
    raw = base64.b64decode(img.split(",", 1)[1])
    bio = io.BytesIO(raw); bio.name = "captcha.png"
    cap = (f"🧩 <b>CAPTCHA</b>\n<blockquote>"
           f"📧 <code>{safe_html(s['email'])}</code>\n"
           f"🔐 <code>{safe_html(s['pwd'])}</code>\n"
           f"🌐 <code>{safe_html(mask_proxy(s['proxy'] or 'direct'))}</code>"
           f"</blockquote>\nReply code or Auto Solve.")
    bot.send_photo(cid, bio, caption=cap, reply_markup=cap_kb())

def do_register(uid, cid, code, mid=None):
    s = gs(uid)
    if not s["captcha_id"]:
        bot.send_message(cid, "❌ No captcha."); return
    try:
        ok, body = bivo_register(s["email"], s["pwd"], s["captcha_id"], code,
                                 CONFIG["invite_id"], CONFIG["time_zone"],
                                 proxy=s["proxy"])
    except Exception as e:
        s["stats"]["fail"] += 1
        bot.send_message(cid, f"❌ Net error: <code>{safe_html(str(e)[:150])}</code>"); return
    if ok:
        d = body.get("data") or {}; w = d.get("worker") or {}
        s["stats"]["ok"] += 1
        s["token"] = d.get("accessToken") or ""
        s["logged_email"] = s["email"]; s["logged_uid"] = w.get("id")
        append_account(s["email"], s["pwd"], w.get("id"), s["token"])
        card = (f"✅ <b>REGISTERED</b>\n<blockquote>"
                f"🆔 <code>{safe_html(w.get('id'))}</code>\n"
                f"📧 <code>{safe_html(s['email'])}</code>\n"
                f"🔐 <code>{safe_html(s['pwd'])}</code>\n"
                f"💰 <code>{safe_html(w.get('balance', 0))}</code>"
                f"</blockquote>")
        kb = InlineKeyboardMarkup()
        kb.row(InlineKeyboardButton("📱 WhatsApp Link", callback_data="wa_open"))
        bot.send_message(cid, card, reply_markup=kb)
        if CONFIG.get("auto_mode"):
            threading.Timer(2.0, lambda: start_reg(uid, cid, True)).start()
    else:
        s["stats"]["fail"] += 1
        msg = body.get("msg") or str(body)[:150]
        bot.send_message(cid, f"❌ Fail: <code>{safe_html(str(msg)[:200])}</code>")

# ══════════════════════════════════════════════════════════════════════
#  LOGIN
# ══════════════════════════════════════════════════════════════════════
def do_login(uid, cid, email, pwd):
    s = gs(uid)
    proxy = next_proxy()
    try:
        ok, body = bivo_login(email, pwd, proxy=proxy)
    except Exception as e:
        bot.send_message(cid, f"❌ Net: <code>{safe_html(str(e)[:150])}</code>"); return
    if ok:
        d = body.get("data") or {}; w = d.get("worker") or {}
        s["token"] = d.get("accessToken") or ""
        s["logged_email"] = email; s["logged_uid"] = w.get("id")
        card = (f"✅ <b>LOGGED IN</b>\n<blockquote>"
                f"🆔 <code>{safe_html(w.get('id'))}</code>\n"
                f"📧 <code>{safe_html(email)}</code>\n"
                f"💰 <code>{safe_html(w.get('balance', 0))}</code>"
                f"</blockquote>")
        kb = InlineKeyboardMarkup()
        kb.row(InlineKeyboardButton("📱 WhatsApp Link", callback_data="wa_open"))
        bot.send_message(cid, card, reply_markup=kb)
    else:
        msg = body.get("msg") or "failed"
        bot.send_message(cid, f"❌ Login fail: <code>{safe_html(str(msg)[:200])}</code>")

# ══════════════════════════════════════════════════════════════════════
#  WA LINK
# ══════════════════════════════════════════════════════════════════════
def prompt_wa(uid, cid, message=None):
    s = gs(uid)
    if not s.get("token"):
        txt = "❌ Pehle <b>Login/Register</b> karo."
        if message: bot.reply_to(message, txt)
        else: bot.send_message(cid, txt)
        return
    if not NEONIZE_OK:
        bot.send_message(cid, f"❌ WA engine off: <code>{safe_html(NEONIZE_ERR[:150])}</code>")
        return
    if PUBLIC_URL:
        url = f"{PUBLIC_URL}/wa/app?k={API_KEY}&u={uid}"
        kb = InlineKeyboardMarkup()
        kb.row(InlineKeyboardButton("📱 Open WhatsApp Link", web_app=WebAppInfo(url=url)))
        txt = (f"📱 <b>WhatsApp Link</b>\n<blockquote>"
               f"Button dabao → mini app khulega →\n"
               f"phone daalo → pair code → WhatsApp me enter karo → done."
               f"</blockquote>")
        if message: bot.reply_to(message, txt, reply_markup=kb)
        else: bot.send_message(cid, txt, reply_markup=kb)
    else:
        s["waiting"] = "wa_phone"
        txt = ("📱 <b>WhatsApp Link</b>\n<blockquote>"
               "PUBLIC_URL set nahi hai, text flow use hoga.\n"
               "Phone with country code bhejo (e.g. <code>919876543210</code>)"
               "</blockquote>")
        if message: bot.reply_to(message, txt)
        else: bot.send_message(cid, txt)

def wa_text_flow(uid, cid, phone):
    if not NEONIZE_OK:
        bot.send_message(cid, "❌ WA engine off."); return
    phone = "".join(c for c in phone if c.isdigit())
    if len(phone) < 10:
        bot.send_message(cid, "❌ Invalid number."); return
    try:
        inst = wa_create(phone)
    except Exception as e:
        bot.send_message(cid, f"❌ WA: <code>{safe_html(str(e)[:150])}</code>"); return
    bot.send_message(cid, "⏳ Generating pair code...")
    code = wa_wait_code(inst, timeout=25)
    if inst["error"]:
        bot.send_message(cid, f"❌ WA error: <code>{safe_html(str(inst['error'])[:200])}</code>"); return
    if not code:
        bot.send_message(cid, "❌ Pair code nahi mila (timeout)."); return
    card = (f"📱 <b>WHATSAPP PAIR CODE</b>\n<blockquote>"
            f"📞 <code>{safe_html(phone)}</code>\n"
            f"🔑 <code>{safe_html(code)}</code>\n\n"
            f"1️⃣ WhatsApp → Settings → Linked Devices\n"
            f"2️⃣ Link a device → Link with phone number\n"
            f"3️⃣ Code enter karo</blockquote>")
    bot.send_message(cid, card)
    threading.Thread(target=wa_poll_text, args=(uid, cid, inst["id"], phone), daemon=True).start()

def wa_poll_text(uid, cid, wid, phone):
    s = gs(uid)
    deadline = time.time() + int(CONFIG.get("wa_poll_timeout", 180))
    while time.time() < deadline:
        time.sleep(5)
        inst = wa_get(wid)
        if not inst: return
        if inst["status"] == "connected":
            s["wa_linked_phone"] = phone
            bot.send_message(cid, "✅ <b>WHATSAPP LINKED</b>")
            return
        if inst["status"] == "error":
            bot.send_message(cid, f"❌ WA error: <code>{safe_html(str(inst.get('error'))[:150])}</code>")
            return
    bot.send_message(cid, "⏱ Pair timeout. Try again.")

# ══════════════════════════════════════════════════════════════════════
#  TEXT HANDLER
# ══════════════════════════════════════════════════════════════════════
@bot.message_handler(content_types=["text"])
def h_text(m):
    uid = m.from_user.id; cid = m.chat.id; txt = (m.text or "").strip()
    s = gs(uid); w = s.get("waiting")

    if txt == "📝 Register":
        s["state"] = "idle"; s["waiting"] = None
        start_reg(uid, cid, True); return
    if txt == "🔐 Login":
        s["waiting"] = "login"
        bot.reply_to(m, "Send <code>email password</code> or <code>last</code>:"); return
    if txt == "📱 WhatsApp Link":
        s["state"] = "idle"; s["waiting"] = None
        prompt_wa(uid, cid, m); return
    if txt == "🚪 Logout":
        s["token"] = None; s["logged_email"] = None
        s["logged_uid"] = None; s["wa_linked_phone"] = None
        bot.reply_to(m, "✅ Logged out."); return
    if txt == "⚙️ Settings":
        edit_or_send(cid, None,
            f"⚙️ <b>SETTINGS</b>\n<blockquote>"
            f"📧 Invite: <code>{safe_html(CONFIG['invite_id'])}</code>\n"
            f"🌍 TZ: <code>{safe_html(CONFIG['time_zone'])}</code>\n"
            f"🔑 Gemini: <code>{len(CONFIG.get('gemini_keys', []))}</code>\n"
            f"🌐 Proxy: <code>{'ON' if CONFIG.get('proxy_enabled') else 'OFF'}</code>\n"
            f"🔁 Auto: <code>{'ON' if CONFIG.get('auto_mode') else 'OFF'}</code>"
            f"</blockquote>", settings_kb()); return
    if txt == "📁 Accounts":
        n = count_accounts()
        bot.reply_to(m, f"📁 <b>Accounts</b>\n<blockquote>Total: <code>{n}</code></blockquote>")
        if os.path.exists(ACCOUNTS_FILE) and n:
            with open(ACCOUNTS_FILE, "rb") as f:
                bot.send_document(cid, f, visible_file_name="bivo_accounts.txt")
        return
    if txt == "🛡 Admin" and is_admin(uid):
        show_admin(uid, cid); return

    if w == "login":
        s["waiting"] = None
        if txt.lower() in ("last", "auto"):
            acc = get_last_account()
            if not acc: bot.reply_to(m, "❌ No saved."); return
            e, p = acc
        else:
            parts = txt.split()
            if len(parts) < 2: bot.reply_to(m, "Format: email password"); return
            e, p = parts[0], " ".join(parts[1:])
        threading.Thread(target=do_login, args=(uid, cid, e, p), daemon=True).start(); return

    if w == "wa_phone":
        s["waiting"] = None
        threading.Thread(target=wa_text_flow, args=(uid, cid, txt), daemon=True).start(); return

    if w == "s_inv":
        CONFIG["invite_id"] = txt; save_config(); s["waiting"] = None
        bot.reply_to(m, f"✅ Invite: <code>{safe_html(txt)}</code>"); return

    if w == "s_tz":
        CONFIG["time_zone"] = txt; save_config(); s["waiting"] = None
        bot.reply_to(m, f"✅ TZ: <code>{safe_html(txt)}</code>"); return

    if w == "s_key":
        if txt and txt not in CONFIG["gemini_keys"]:
            CONFIG["gemini_keys"].append(txt); save_config()
            bot.reply_to(m, "✅ Key added.")
        else:
            bot.reply_to(m, "❌ Empty/duplicate.")
        s["waiting"] = None; return

    if w == "s_proxy":
        if txt and txt not in CONFIG["proxy_list"]:
            CONFIG["proxy_list"].append(txt)
            CONFIG["proxy_enabled"] = True; save_config()
            bot.reply_to(m, f"✅ Added: <code>{safe_html(mask_proxy(txt))}</code>")
        s["waiting"] = None; return

    if w == "ad_bc":
        s["bc_text"] = txt; s["waiting"] = None
        kb = InlineKeyboardMarkup()
        kb.row(InlineKeyboardButton("✅ Send", callback_data="ad_bc_send"),
               InlineKeyboardButton("❌ Cancel", callback_data="ad_bc_cancel"))
        bot.reply_to(m, f"📢 <b>Confirm Broadcast</b>\n<pre>{safe_html(txt[:1500])}</pre>", reply_markup=kb)
        return

    if s.get("state") == "waiting_code":
        code = txt.replace(" ", "").strip()
        if re.fullmatch(r"[A-Za-z0-9]{4,8}", code):
            threading.Thread(target=do_register, args=(uid, cid, code), daemon=True).start()
        else:
            bot.reply_to(m, "❌ Invalid code.")
        return

    bot.reply_to(m, "💡 Use buttons or /start.")

# ══════════════════════════════════════════════════════════════════════
#  CALLBACKS
# ══════════════════════════════════════════════════════════════════════
@bot.callback_query_handler(func=lambda c: True)
def on_cb(c):
    uid = c.from_user.id; cid = c.message.chat.id; mid = c.message.message_id
    d = c.data or ""; s = gs(uid)

    if d == "cap_cancel":
        s["state"] = "idle"; s["waiting"] = None
        try: bot.edit_message_caption("❌ Cancelled.", chat_id=cid, message_id=mid)
        except Exception: pass
        bot.answer_callback_query(c.id); return
    if d == "cap_new":
        bot.answer_callback_query(c.id, "New captcha"); start_reg(uid, cid, False); return
    if d == "cap_newuser":
        bot.answer_callback_query(c.id, "New email"); start_reg(uid, cid, True); return
    if d == "cap_manual":
        s["state"] = "waiting_code"; s["waiting"] = "manual"
        bot.answer_callback_query(c.id, "Reply code"); return
    if d == "cap_auto":
        if not s.get("captcha_image"):
            bot.answer_callback_query(c.id, "No captcha", show_alert=True); return
        bot.answer_callback_query(c.id, "Solving...")
        try: bot.edit_message_caption("⏳ Solving...", chat_id=cid, message_id=mid)
        except Exception: pass
        def worker():
            code, err = gemini_solve(s["captcha_image"])
            if code: do_register(uid, cid, code, mid)
            else:
                bot.send_message(cid, f"❌ AI fail: <code>{safe_html(str(err))}</code>")
                try: bot.edit_message_caption("❌ AI failed", chat_id=cid, message_id=mid)
                except Exception: pass
        threading.Thread(target=worker, daemon=True).start(); return

    if d == "wa_open":
        bot.answer_callback_query(c.id); prompt_wa(uid, cid); return

    if d == "s_inv":
        s["waiting"] = "s_inv"; bot.answer_callback_query(c.id)
        bot.send_message(cid, "Send Invite ID:"); return
    if d == "s_tz":
        s["waiting"] = "s_tz"; bot.answer_callback_query(c.id)
        bot.send_message(cid, "Send timezone:"); return
    if d == "s_keys":
        s["waiting"] = "s_key"; bot.answer_callback_query(c.id)
        bot.send_message(cid, "Send Gemini API key:"); return
    if d == "s_proxy":
        s["waiting"] = "s_proxy"; bot.answer_callback_query(c.id)
        bot.send_message(cid, "Send proxy (host:port:user:pass):"); return
    if d == "s_auto":
        CONFIG["auto_mode"] = not CONFIG["auto_mode"]; save_config()
        bot.answer_callback_query(c.id, f"Auto: {'ON' if CONFIG['auto_mode'] else 'OFF'}"); return

    # Admin callbacks
    if d.startswith("ad_"):
        if not is_admin(uid):
            bot.answer_callback_query(c.id, "Not admin", show_alert=True); return
        bot.answer_callback_query(c.id)
        if d == "ad_file":
            if os.path.exists(ACCOUNTS_FILE):
                with open(ACCOUNTS_FILE, "rb") as f:
                    bot.send_document(cid, f, visible_file_name="bivo_accounts.txt")
            else: bot.send_message(cid, "❌ No file.")
        elif d == "ad_clear":
            with LOCK: open(ACCOUNTS_FILE, "w").close()
            bot.send_message(cid, "✅ Cleared.")
        elif d == "ad_wa":
            lines = [f"• {i['id']} {i['phone']} [{i['status']}]" for i in WA_INST.values()]
            bot.send_message(cid, "🌐 <b>WA Sessions</b>\n<pre>" + safe_html("\n".join(lines) or "None") + "</pre>")
        elif d == "ad_bc":
            s["waiting"] = "ad_bc"
            bot.send_message(cid, "Broadcast text bhejo:")
        elif d == "ad_bc_send":
            bc = s.get("bc_text") or ""
            s["bc_text"] = None
            if not bc: bot.send_message(cid, "Nothing to send."); return
            # simple broadcast: send to chat_id list? We only have admin. Send to all admins.
            sent = 0
            for a in CONFIG.get("admin_ids", []):
                try:
                    bot.send_message(a, f"📢 <b>Broadcast</b>\n\n{bc}")
                    sent += 1
                except Exception: pass
            bot.send_message(cid, f"✅ Sent to {sent} admin(s).")
        elif d == "ad_bc_cancel":
            s["bc_text"] = None
            bot.send_message(cid, "❌ Cancelled.")
        return

    bot.answer_callback_query(c.id)

# ══════════════════════════════════════════════════════════════════════
#  ADMIN
# ══════════════════════════════════════════════════════════════════════
def show_admin(uid, cid):
    kb = InlineKeyboardMarkup()
    kb.row(InlineKeyboardButton("📁 Accounts File", callback_data="ad_file"),
           InlineKeyboardButton("🌐 WA Sessions", callback_data="ad_wa"))
    kb.row(InlineKeyboardButton("🗑 Clear Accounts", callback_data="ad_clear"))
    kb.row(InlineKeyboardButton("📢 Broadcast", callback_data="ad_bc"))
    txt = (f"🛡 <b>ADMIN</b>\n<blockquote>"
           f"👥 Active WA sessions: <code>{len(WA_INST)}</code>\n"
           f"📁 Accounts file: <code>{count_accounts()}</code>\n"
           f"⏱ Uptime: <code>{int(time.time()-UPTIME)}s</code>\n"
           f"🌐 Public URL: <code>{safe_html(PUBLIC_URL or 'NOT SET')}</code>"
           f"</blockquote>")
    bot.send_message(cid, txt, reply_markup=kb)

# ══════════════════════════════════════════════════════════════════════
#  RUN
# ══════════════════════════════════════════════════════════════════════
def run_bot():
    while True:
        try:
            print("🚀 Bot polling starting...", flush=True)
            bot.infinity_polling(skip_pending=True, timeout=60, long_polling_timeout=60)
        except Exception as e:
            print(f"❌ Bot polling err: {e}", flush=True)
            time.sleep(5)

def run_cleanup():
    wa_cleanup_loop()

if __name__ == "__main__":
    print("=" * 62, flush=True)
    print(f"  BIVO BOT v8.0", flush=True)
    print(f"  PORT={PORT}  PUBLIC_URL={PUBLIC_URL or 'NOT SET'}", flush=True)
    print(f"  API_KEY={API_KEY[:6]}...  neonize={'ON' if NEONIZE_OK else 'OFF'}", flush=True)
    if not PUBLIC_URL:
        print("  ⚠️ PUBLIC_URL not set — mini app button won't work; text flow will.", flush=True)
        print("     After deploy, add env PUBLIC_URL=https://<your-domain>", flush=True)
    print("=" * 62, flush=True)

    threading.Thread(target=run_bot, daemon=True).start()
    threading.Thread(target=run_cleanup, daemon=True).start()

    app.run(host="0.0.0.0", port=PORT, threaded=True, use_reloader=False)
