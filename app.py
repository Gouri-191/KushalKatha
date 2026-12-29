import os, re, json, uuid, hashlib, secrets, sqlite3, threading, time, smtplib, ssl, html as htmllib, urllib.request, urllib.error
from contextlib import closing
from email.message import EmailMessage
from pathlib import Path
from datetime import datetime, timezone, timedelta
from flask import Flask, render_template, request, jsonify, send_from_directory, g, has_app_context, session
from werkzeug.security import generate_password_hash, check_password_hash
try:
    from dotenv import load_dotenv
except ImportError:  # The app remains usable with process environment variables alone.
    def load_dotenv():
        return False

load_dotenv()
ROOT = Path(__file__).resolve().parent
DATA = ROOT / "instance"
UPLOADS = DATA / "uploads"
DATA.mkdir(exist_ok=True)
UPLOADS.mkdir(exist_ok=True)
DB = DATA / "kaushalkatha.db"

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 100 * 1024 * 1024   # audio uploads

def load_secret_key():
    """SECRET_KEY from the environment, else a random key generated once and kept in instance/."""
    env = os.getenv("SECRET_KEY")
    if env:
        return env
    f = DATA / "secret_key"
    if not f.exists():
        f.write_text(secrets.token_hex(32))
        try:
            f.chmod(0o600)
        except OSError:
            pass
    return f.read_text().strip()

app.config.update(
    SECRET_KEY=load_secret_key(),
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",
    SESSION_COOKIE_SECURE=os.getenv("COOKIE_SECURE", "0") == "1",   # set COOKIE_SECURE=1 behind HTTPS
    PERMANENT_SESSION_LIFETIME=timedelta(days=14),
)
ALLOW_REGISTRATION = os.getenv("ALLOW_REGISTRATION", "1") == "1"
ADMIN_EMAILS = {e.strip().lower() for e in os.getenv("ADMIN_EMAILS", "").split(",") if e.strip()}
MIN_PASSWORD = 10

# ---- email (plain SMTP, so any provider works: Gmail, Zoho, Brevo, SendGrid, Amazon SES, your own server)
SMTP_HOST = os.getenv("SMTP_HOST", "").strip()
SMTP_PORT = int(os.getenv("SMTP_PORT", "587") or 587)
SMTP_USER = os.getenv("SMTP_USER", "").strip()
SMTP_PASSWORD = os.getenv("SMTP_PASSWORD", "")
SMTP_SECURITY = os.getenv("SMTP_SECURITY", "starttls").strip().lower()      # starttls | ssl | none
MAIL_FROM = os.getenv("MAIL_FROM", "").strip() or (f"KaushalKatha <{SMTP_USER}>" if SMTP_USER else "KaushalKatha <no-reply@localhost>")
APP_BASE_URL = os.getenv("APP_BASE_URL", "").strip().rstrip("/")
MAIL_ENABLED = bool(SMTP_HOST)
MAIL_ASYNC = True
OUTBOX = DATA / "outbox"
REQUIRE_VERIFIED = os.getenv("REQUIRE_VERIFIED_EMAIL", "1" if MAIL_ENABLED else "0") == "1"
VERIFY_TTL = timedelta(hours=24)
RESET_TTL = timedelta(hours=1)
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]{2,}$")
MAX_JSON_BYTES = 1_000_000
MAX_ANSWER = 5_000
MAX_TRANSCRIPT = 20_000
MAX_FIELD = 20_000
MAX_SHORT = 200
AUDIO_EXT = {"webm", "wav", "mp3", "m4a", "ogg", "mp4"}
MAX_FOLLOWUPS = 3

# ---------------------------------------------------------------- question banks
# Hindi (Roman script) is the original bank. English is provided for en-IN.
# Marathi has no bank yet and falls back to Hindi (the UI tells the artisan).
QUESTION_BANK_HI = {
    "Traditional pottery": [
        "Aap bartan banane ke liye mitti kahan se laate hain, aur achhi mitti ko kaise pehchante hain?",
        "Mitti ko istemal ke liye taiyar karne ke liye aap kaun-kaun se kaam karte hain?",
        "Aap kaise jaanchte hain ki mitti mein paani ya nami sahi matra mein hai?",
        "Chak par bartan banana shuru karte waqt sabse pehle aap kya karte hain?",
        "Bartan ko sahi aakar aur motai dene ke liye aap kin baaton ka dhyan rakhte hain?",
        "Bartan ko sukhane ka sahi tareeka aur samay aap kaise tay karte hain?",
        "Bhatthi mein pakane se pehle aap bartan aur bhatthi ko kaise taiyar karte hain?",
        "Pakane ke dauran aap kin sanketon se samajhte hain ki bartan theek se pak raha hai?",
        "Aam taur par kaun si galtiyan ya kharabiyaan hoti hain, aur aap unhe kaise pehchante hain?",
        "Aapke anubhav se ek naya kumhar sabse zaroori kaunsi baat seekhe?",
    ],
    "Handloom weaving": [
        "Aap is bunai ke liye dhaga ya resha kaise chunte hain?",
        "Kargha taiyar karne ke liye sabse pehle kya karna hota hai?",
        "Dhage ka tanav sahi hai ya nahi, aap kaise pehchante hain?",
        "Bunai ke dauran design aur naap ko sahi kaise rakhte hain?",
        "Dhaga tootne ya pattern bigadne par aap kya karte hain?",
        "Taiyar kapde ki quality aap kin baaton se jaanchte hain?",
    ],
    "Traditional carpentry": [
        "Aap kaam ke liye lakdi kaise chunte hain?",
        "Lakdi mein nami, daraar ya doosre defects kaise pehchante hain?",
        "Lakdi ko naapne aur kaatne se pehle aap kya taiyari karte hain?",
        "Joints ko mazboot aur seedha banane ke liye aapki technique kya hai?",
        "Kaam ke dauran aam galtiyan kya hoti hain aur unhe kaise sudharte hain?",
        "Taiyar kaam ki mazbooti aur finishing kaise jaanchte hain?",
    ],
    "Metalworking": [
        "Aap kaam ke liye dhatu ya metal kaise chunte hain?",
        "Metal ko garam karne ke liye sahi sthiti kaise pehchante hain?",
        "Aap kaun se auzar istemal karte hain aur unka chunav kaise karte hain?",
        "Shape dene ke dauran kin sanketon par dhyan dete hain?",
        "Aam defects kaise pehchante aur sudharte hain?",
        "Taiyar vastu ki quality kaise jaanchte hain?",
    ],
    "Other traditional skill": [
        "Aap is kaushal mein istemal hone wali mukhya samagri kaise chunte hain?",
        "Kaam shuru karne se pehle aap kya taiyari karte hain?",
        "Kaise pehchante hain ki pehla step sahi hua hai?",
        "Kaam ke beech kaun se faisle aap apne anubhav se lete hain?",
        "Aam galtiyan kya hoti hain aur aap unhe kaise sudharte hain?",
        "Naye seekhne wale ko aap kya salah denge?",
    ],
}
QUESTION_BANK_EN = {
    "Traditional pottery": [
        "Where do you get clay for making pots, and how do you recognise good clay?",
        "What work do you do to prepare the clay before using it?",
        "How do you check that the clay has the right amount of water or moisture?",
        "What do you do first when you start shaping a pot on the wheel?",
        "What do you pay attention to so the pot gets the right shape and thickness?",
        "How do you decide the right way and the right time to dry the pots?",
        "How do you prepare the pots and the kiln before firing?",
        "During firing, what signs tell you the pots are baking properly?",
        "What mistakes or defects commonly happen, and how do you recognise them?",
        "From your experience, what is the most important thing a new potter should learn?",
    ],
    "Handloom weaving": [
        "How do you choose the thread or fibre for this weave?",
        "What is the first thing you do to set up the loom?",
        "How do you tell whether the thread tension is right?",
        "How do you keep the design and measurements correct while weaving?",
        "What do you do when a thread breaks or the pattern goes wrong?",
        "How do you judge the quality of the finished cloth?",
    ],
    "Traditional carpentry": [
        "How do you choose wood for a job?",
        "How do you spot dampness, cracks or other defects in wood?",
        "What do you prepare before measuring and cutting the wood?",
        "What is your technique for making joints strong and straight?",
        "What common mistakes happen during the work, and how do you correct them?",
        "How do you check the strength and finish of completed work?",
    ],
    "Metalworking": [
        "How do you choose the metal for a job?",
        "How do you recognise the right condition for heating the metal?",
        "Which tools do you use, and how do you choose them?",
        "What signs do you watch while shaping the metal?",
        "How do you recognise and correct common defects?",
        "How do you check the quality of the finished piece?",
    ],
    "Other traditional skill": [
        "How do you choose the main materials used in this skill?",
        "What do you prepare before starting the work?",
        "How do you know the first step has gone right?",
        "Which decisions in the work do you make from experience?",
        "What are common mistakes, and how do you correct them?",
        "What advice would you give a new learner?",
    ],
}

# Marathi (Devanagari). First draft: a native speaker should review every line before real use.
QUESTION_BANK_MR = {
    "Traditional pottery": [
        "भांडी बनवण्यासाठी तुम्ही माती कुठून आणता, आणि चांगली माती कशी ओळखता?",
        "माती वापरण्यासाठी तयार करताना तुम्ही कोणकोणती कामे करता?",
        "मातीत पाणी किंवा ओलावा योग्य प्रमाणात आहे का, हे तुम्ही कसे तपासता?",
        "चाकावर भांडे बनवायला सुरुवात करताना तुम्ही सर्वात आधी काय करता?",
        "भांड्याला योग्य आकार आणि जाडी देण्यासाठी तुम्ही कोणत्या गोष्टींकडे लक्ष देता?",
        "भांडी सुकवण्याची योग्य पद्धत आणि वेळ तुम्ही कसे ठरवता?",
        "भट्टीत भाजण्यापूर्वी तुम्ही भांडी आणि भट्टी कशी तयार करता?",
        "भाजताना भांडी नीट भाजली जात आहेत हे तुम्हाला कोणत्या खुणांवरून समजते?",
        "सहसा कोणत्या चुका किंवा दोष होतात, आणि ते तुम्ही कसे ओळखता?",
        "तुमच्या अनुभवावरून, नवीन कुंभाराने सर्वात महत्त्वाची कोणती गोष्ट शिकावी?",
    ],
    "Handloom weaving": [
        "या विणकामासाठी तुम्ही धागा किंवा तंतू कसा निवडता?",
        "मागावर विणकाम सुरू करण्यासाठी सर्वात आधी काय करावे लागते?",
        "धाग्याचा ताण योग्य आहे की नाही, हे तुम्ही कसे ओळखता?",
        "विणताना नक्षी आणि मोजमाप योग्य कसे ठेवता?",
        "धागा तुटला किंवा नक्षी बिघडली तर तुम्ही काय करता?",
        "तयार कापडाची गुणवत्ता तुम्ही कोणत्या गोष्टींवरून तपासता?",
    ],
    "Traditional carpentry": [
        "कामासाठी तुम्ही लाकूड कसे निवडता?",
        "लाकडातील ओलावा, तडे किंवा इतर दोष तुम्ही कसे ओळखता?",
        "लाकूड मोजण्यापूर्वी आणि कापण्यापूर्वी तुम्ही कोणती तयारी करता?",
        "सांधे मजबूत आणि सरळ बनवण्यासाठी तुमचे तंत्र कोणते आहे?",
        "कामादरम्यान सामान्य चुका कोणत्या होतात आणि त्या तुम्ही कशा सुधारता?",
        "तयार कामाची मजबुती आणि फिनिशिंग तुम्ही कशी तपासता?",
    ],
    "Metalworking": [
        "कामासाठी तुम्ही धातू कसा निवडता?",
        "धातू तापवण्यासाठी योग्य स्थिती तुम्ही कशी ओळखता?",
        "तुम्ही कोणती अवजारे वापरता आणि त्यांची निवड कशी करता?",
        "आकार देताना तुम्ही कोणत्या खुणांकडे लक्ष देता?",
        "सामान्य दोष तुम्ही कसे ओळखता आणि सुधारता?",
        "तयार वस्तूची गुणवत्ता तुम्ही कशी तपासता?",
    ],
    "Other traditional skill": [
        "या कौशल्यात वापरले जाणारे मुख्य साहित्य तुम्ही कसे निवडता?",
        "काम सुरू करण्यापूर्वी तुम्ही कोणती तयारी करता?",
        "पहिली पायरी बरोबर झाली आहे हे कसे ओळखता?",
        "कामादरम्यान कोणते निर्णय तुम्ही अनुभवावरून घेता?",
        "सामान्य चुका कोणत्या आहेत आणि तुम्ही त्या कशा सुधारता?",
        "नवीन शिकणाऱ्याला तुम्ही कोणता सल्ला द्याल?",
    ],
}
DEFAULT_CRAFT = "Other traditional skill"

FOLLOWUPS = {
    "mr": {
        "failure": "तुम्ही एका समस्येचा उल्लेख केलात. सहसा त्याचे कारण काय असते, ते सुरुवातीलाच कसे ओळखता, आणि तुम्ही ते कसे दुरुस्त करता?",
        "judgement": "तुम्ही खुणांवरून निर्णय घेण्याबद्दल सांगितले. नेमके काय पाहता, स्पर्शाने किंवा आवाजाने काय ओळखता, आणि खूण वेगळी दिसली तर काय करता?",
        "variation": "तुम्ही म्हणालात की काम बदलू शकते. अशा वेळी काय बदलते, आणि तुम्ही काय नेहमी सारखेच ठेवता?",
        "materials": "हे साहित्य निवडण्यासाठी किंवा तयार करण्यासाठी तुम्ही कोणत्या खुणांकडे लक्ष देता?",
        "process": "तुम्ही एक टप्पा सांगितला. त्याच्या अगदी आधी आणि नंतर तुम्ही काय करता, आणि पुढे जाण्यास तयार आहे हे कसे समजते?",
    },
    "hi": {
        "failure": "Aapne ek samasya ka zikr kiya. Aam taur par iska kaaran kya hota hai, ise shuru mein kaise pehchante hain, aur aap ise kaise theek karte hain?",
        "judgement": "Aapne sanketon se faisla karne ki baat ki. Aap theek-theek kya dekhte, chhoote ya sunte hain, aur sanket alag ho to kya karte hain?",
        "variation": "Aapne kaha ki kaam badal sakta hai. Us sthiti mein kya badalta hai, aur aap kya hamesha ek jaisa rakhte hain?",
        "materials": "Is samagri ko chunne ya taiyar karne ke liye aap kin sanketon par dhyan dete hain?",
        "process": "Aapne ek charan bataya. Usse theek pehle aur baad mein aap kya karte hain, aur kaise jaante hain ki aage badhna theek hai?",
    },
    "en": {
        "failure": "You mentioned a problem that can happen. What usually causes it, how do you recognise it early, and how do you correct it?",
        "judgement": "You mentioned judging the work by its signs. What exactly do you look, feel, or listen for, and what do you do when the sign is different?",
        "variation": "You mentioned that the work can vary. What changes in that situation, and what do you keep constant?",
        "materials": "What signs help you choose or prepare that material for this craft?",
        "process": "You described a step in your process. What do you do immediately before and after it, and how do you know it is ready to continue?",
    },
}

def _cue_regex(words):
    parts = [w[:-1] + r"\w*" if w.endswith("*") else w for w in words]
    return re.compile(r"(?<!\w)(?:" + "|".join(parts) + r")(?!\w)", re.I)

# Order matters: the most specific cue wins. Whole-word matching only, so "whenever"
# or "renewal" no longer trigger anything. "*" marks a stem for Hinglish inflections.
CUES = [
    ("failure", _cue_regex(["galti*", "problem*", "crack*", "toot*", "break*", "broke*", "kharab*",
                            "defect*", "fail*", "issue*", "daraar*", "bigad*", "damage*",
                            "चूक*", "चुका", "समस्या*", "तडा*", "तडे*", "फुट*", "बिघड*", "खराब*", "दोष*"])),
    ("judgement", _cue_regex(["when", "jab", "pehchan*", "sanket*", "temperature", "tapman", "nami",
                              "moisture", "feel*", "sound", "awaaz", "colou?r", "rang", "dekh*",
                              "chhu*", "touch*", "smell", "khushboo", "signs?",
                              "जेव्हा", "ओळख*", "खूण*", "खुणा*", "चिन्ह*", "तापमान*", "ओलावा*", "ओलसर*", "आवाज*", "रंग*", "पाहून", "स्पर्श*", "वास"])),
    ("variation", _cue_regex(["mausam", "weather", "season*", "alag", "different", "badal*",
                              "change*", "naya", "naye", "design", "pattern",
                              "हवामान*", "ऋतू*", "वेगळ*", "बदल*", "नक्षी*", "डिझाइन*"])),
    ("materials", _cue_regex(["mitti", "clay", "soil", "material*", "samagri", "dhaga", "dhage", "resha",
                              "lakdi", "wood", "metal", "loha", "dye", "thread", "yarn",
                              "माती*", "लाकू*", "लाकड*", "धातू*", "लोखंड*", "धागा*", "धाग्*", "सूत*", "साहित्य*"])),
    ("process", _cue_regex(["step*", "process", "phir", "then", "first", "pehle", "next",
                            "uske baad", "karne ke baad", "baad mein", "sabse pehle",
                            "पहिल*", "नंतर", "मग", "टप्प*", "पायरी*", "पायऱ्*"])),
]

def lang_key(language):
    language = language or ""
    return "en" if language.startswith("en") else "mr" if language.startswith("mr") else "hi"

BANKS = {"hi": QUESTION_BANK_HI, "en": QUESTION_BANK_EN, "mr": QUESTION_BANK_MR}

def base_questions(craft, language):
    bank = BANKS[lang_key(language)]
    return bank.get(craft, bank[DEFAULT_CRAFT])

def norm(text):
    return " ".join((text or "").casefold().split())

def classify_question(question, language):
    """Return (adaptive, topic). Decided by the server from the question text, never trusted from the client."""
    q = norm(question)
    for lk in ("hi", "en", "mr"):
        for topic, prompt in FOLLOWUPS[lk].items():
            if norm(prompt) == q:
                return True, topic
    return False, None

def detect_cue(text):
    for topic, rx in CUES:
        if rx.search(text or ""):
            return topic
    return None

def interview_next_question(craft, language, answers):
    """Stateless: derive the next question purely from the saved answers.

    1. A follow-up is owed if an answered base question contains a cue whose topic
       has not been asked yet (and fewer than MAX_FOLLOWUPS follow-ups were used).
    2. Otherwise the first base question that has no saved answer (skips count as saved).
    Because nothing depends on the order requests arrive in, editing an old answer,
    retrying a save, or resuming after a reload all behave correctly.
    """
    lk = lang_key(language)
    asked_topics = {a.get("topic") for a in answers if a.get("adaptive")}
    used = sum(1 for a in answers if a.get("adaptive"))
    if used < MAX_FOLLOWUPS:
        for a in answers:
            if a.get("adaptive") or not a.get("answer"):
                continue
            topic = detect_cue(a["answer"])
            if topic and topic not in asked_topics:
                return {"question": FOLLOWUPS[lk][topic], "adaptive": True, "topic": topic}
    answered = {norm(a.get("question")) for a in answers if not a.get("adaptive")}
    for q in base_questions(craft, language):
        if norm(q) not in answered:
            return {"question": q, "adaptive": False, "topic": None}
    return None

def interview_progress(craft, language, answers, nxt):
    """How far along the interview is. Follow-ups make the total grow, so it is an estimate that never shrinks below `done`."""
    adaptive = sum(1 for a in answers if a.get("adaptive"))
    total = len(base_questions(craft, language)) + adaptive + (1 if nxt and nxt["adaptive"] else 0)
    return {"done": len(answers), "total": max(total, len(answers))}

# ---------------------------------------------------------------- database
def conn():
    if has_app_context():
        if "db" not in g:
            g.db = sqlite3.connect(DB, timeout=10)
            g.db.row_factory = sqlite3.Row
        return g.db
    c = sqlite3.connect(DB, timeout=10)
    c.row_factory = sqlite3.Row
    return c

@app.teardown_appcontext
def close_db(_error=None):
    database = g.pop("db", None)
    if database is not None:
        database.close()

def now():
    return datetime.now(timezone.utc).isoformat()

NEW_COLUMNS = {"owner_hash": "TEXT", "unknowns": "TEXT DEFAULT ''", "publish_consent": "INTEGER DEFAULT 0", "owner_id": "TEXT"}

def init():
    with closing(conn()) as c, c:
        c.execute("""CREATE TABLE IF NOT EXISTS knowledge(
            id TEXT PRIMARY KEY, craft TEXT, artisan TEXT, experience TEXT, language TEXT,
            title TEXT, materials TEXT, steps TEXT, precautions TEXT, transcript TEXT,
            answers_json TEXT, audio_filename TEXT, status TEXT, consent INTEGER,
            created_at TEXT, approved_at TEXT
        )""")
        c.execute("""CREATE TABLE IF NOT EXISTS users(
            id TEXT PRIMARY KEY, email TEXT UNIQUE NOT NULL, name TEXT, password_hash TEXT NOT NULL,
            role TEXT NOT NULL DEFAULT 'artisan', created_at TEXT, last_login TEXT
        )""")
        c.execute("""CREATE TABLE IF NOT EXISTS audit(
            id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT, user_id TEXT, action TEXT, record_id TEXT, detail TEXT
        )""")
        c.execute("""CREATE TABLE IF NOT EXISTS auth_tokens(
            id TEXT PRIMARY KEY, user_id TEXT NOT NULL, purpose TEXT NOT NULL, token_hash TEXT UNIQUE NOT NULL,
            created_at TEXT, expires_at TEXT, used_at TEXT
        )""")
        ucols = {r["name"] for r in c.execute("PRAGMA table_info(users)")}
        for name, decl in (("email_verified", "INTEGER DEFAULT 0"), ("session_epoch", "INTEGER DEFAULT 0")):
            if name not in ucols:
                c.execute(f"ALTER TABLE users ADD COLUMN {name} {decl}")
        have = {r["name"] for r in c.execute("PRAGMA table_info(knowledge)")}
        for name, decl in NEW_COLUMNS.items():       # lightweight migration for 3.0 databases
            if name not in have:
                c.execute(f"ALTER TABLE knowledge ADD COLUMN {name} {decl}")
        try:
            c.execute("PRAGMA journal_mode=WAL")
        except sqlite3.DatabaseError:
            pass

# ---------------------------------------------------------------- helpers
class ApiError(Exception):
    def __init__(self, message, status=400):
        super().__init__(message)
        self.message, self.status = message, status

@app.errorhandler(ApiError)
def handle_api_error(e):
    return jsonify(error=e.message), e.status

@app.errorhandler(413)
def too_large(_e):
    return jsonify(error="That upload is too large."), 413

@app.errorhandler(404)
def not_found(_e):
    if request.path.startswith("/api/"):
        return jsonify(error="Not found."), 404
    return "Not found", 404

@app.errorhandler(405)
def bad_method(_e):
    return jsonify(error="Method not allowed."), 405

@app.errorhandler(Exception)
def unexpected(e):
    from werkzeug.exceptions import HTTPException
    if isinstance(e, HTTPException):
        return e
    app.logger.exception("Unhandled error")
    return jsonify(error="Something went wrong on the server. Your saved work is not affected."), 500

@app.after_request
def security_headers(resp):
    resp.headers.setdefault("X-Content-Type-Options", "nosniff")
    resp.headers.setdefault("Referrer-Policy", "same-origin")
    resp.headers.setdefault("X-Frame-Options", "DENY")
    resp.headers.setdefault("Content-Security-Policy",
        "default-src 'self'; img-src 'self' data:; media-src 'self' blob:; "
        "style-src 'self' 'unsafe-inline'; frame-ancestors 'none'; base-uri 'self'; form-action 'self'")
    if request.path.startswith("/api/"):
        resp.headers["Cache-Control"] = "no-store"
    return resp

def body():
    if request.content_length and request.content_length > MAX_JSON_BYTES:
        raise ApiError("Request is too large.", 413)
    d = request.get_json(silent=True)
    if not isinstance(d, dict):
        raise ApiError("Expected a JSON object.", 400)
    return d

def text_field(d, key, limit, default=""):
    v = d.get(key)
    if v is None:
        return default
    if not isinstance(v, str):
        raise ApiError(f"'{key}' must be text.", 400)
    v = v.strip()
    if len(v) > limit:
        raise ApiError(f"'{key}' is too long (limit {limit} characters).", 413)
    return v

_hits, _hits_lock = {}, threading.Lock()
def rate_limit(name, limit, window, who=None):
    """Small in-memory limiter (per process). Put a real limiter in front for production."""
    key = (name, who or request.remote_addr)
    t = time.monotonic()
    with _hits_lock:
        recent = [x for x in _hits.get(key, []) if t - x < window]
        if len(recent) >= limit:
            _hits[key] = recent
            raise ApiError("Too many requests. Please wait a moment and try again.", 429)
        recent.append(t)
        _hits[key] = recent

def audit(action, record_id=None, detail="", user_id=None):
    uid = user_id or (g.get("user") or {}).get("id")
    try:
        conn().execute("INSERT INTO audit(ts,user_id,action,record_id,detail) VALUES(?,?,?,?,?)",
                       (now(), uid, action, record_id, detail[:300]))
        conn().commit()
    except sqlite3.DatabaseError:
        app.logger.exception("audit write failed")

def current_user():
    if "user" in g:
        return g.user
    user = None
    uid = session.get("uid")
    if uid:
        row = conn().execute("SELECT id,email,name,role,email_verified,session_epoch FROM users WHERE id=?", (uid,)).fetchone()
        # A password change/reset bumps session_epoch, which signs out every older session.
        if row and session.get("ep", 0) == (row["session_epoch"] or 0):
            user = dict(row)
    g.user = user
    return user

def require_user():
    user = current_user()
    if not user:
        raise ApiError("Please sign in to continue.", 401)
    return user

def is_admin(user):
    return bool(user) and user["role"] == "admin"

def public_user(user):
    return {"id": user["id"], "email": user["email"], "name": user["name"], "role": user["role"],
            "email_verified": bool(user["email_verified"])} if user else None

def ensure_csrf():
    if "csrf" not in session:
        session["csrf"] = secrets.token_urlsafe(32)
    return session["csrf"]

@app.before_request
def csrf_protect():
    """Cookie sessions need CSRF protection: every state-changing API call must echo the session's token."""
    if request.method in ("POST", "PUT", "PATCH", "DELETE") and request.path.startswith("/api/"):
        sent, expected = request.headers.get("X-CSRF-Token", ""), session.get("csrf", "")
        if not expected or not secrets.compare_digest(sent, expected):
            return jsonify(error="Your session expired. Please reload the page and try again."), 403

def start_session(user_id):
    row = conn().execute("SELECT session_epoch FROM users WHERE id=?", (user_id,)).fetchone()
    session.clear()
    session.permanent = True
    session["uid"] = user_id
    session["ep"] = (row["session_epoch"] if row else 0) or 0
    session["csrf"] = secrets.token_urlsafe(32)

def sync_admin_role(user_id, email):
    if email.lower() in ADMIN_EMAILS:
        conn().execute("UPDATE users SET role='admin' WHERE id=?", (user_id,))
        conn().commit()

def hash_token(token):
    return hashlib.sha256((token or "").encode()).hexdigest()

def get_row(kid, status=None):
    sql, args = "SELECT * FROM knowledge WHERE id=?", [kid]
    if status:
        sql += " AND status=?"; args.append(status)
    return conn().execute(sql, args).fetchone()

def owner_row(kid, status=None, allow_admin=False):
    """Return the row only if the signed-in user owns it (or is an admin where that is allowed)."""
    user = require_user()
    row = get_row(kid, status)
    if not row:
        raise ApiError("Not found.", 404)
    if row["owner_id"] == user["id"] or (allow_admin and is_admin(user)):
        return row
    raise ApiError("You do not have permission to change this record.", 403)

def load_answers(row):
    return json.loads(row["answers_json"] or "[]")

def private_dict(row):
    d = dict(row)
    d["answers"] = load_answers(row)
    for k in ("answers_json", "owner_hash", "owner_id"):
        d.pop(k, None)
    return d

def public_dict(row, viewer=None):
    """What learners and the open library may see: reviewed guide + non-empty interview answers.
    Never the raw transcript, the audio filename on disk, or ownership data. `can_manage` is only a UI hint;
    the server re-checks permission on every change."""
    answers = [{"question": a["question"], "answer": a["answer"], "adaptive": bool(a.get("adaptive"))}
               for a in load_answers(row) if a.get("answer")]
    has_audio = bool(row["audio_filename"])
    return {
        "id": row["id"], "craft": row["craft"], "artisan": row["artisan"], "experience": row["experience"],
        "language": row["language"], "title": row["title"], "materials": row["materials"],
        "steps": row["steps"], "precautions": row["precautions"], "unknowns": row["unknowns"] or "",
        "answers": answers, "approved_at": row["approved_at"],
        "has_audio": has_audio, "audio_url": f"/media/{row['audio_filename']}" if has_audio else None,
        "mine": bool(viewer) and row["owner_id"] == viewer["id"],
        "can_manage": bool(viewer) and (row["owner_id"] == viewer["id"] or is_admin(viewer)),
    }

def fallback_guide(craft, transcript, answers):
    qa = "\n".join(f"Q: {x['question']}\nA: {x['answer']}" for x in answers if x.get("answer"))
    combined = transcript + (("\n\nArtisan interview:\n" + qa) if qa else "")
    return {
        "title": f"{craft}: artisan knowledge",
        "materials": "Not separately identified. Review and enter only materials named by the artisan.",
        "steps": combined,
        "precautions": "Not documented. Ask the artisan before adding precautions or safety instructions.",
        "unknowns": ["Materials and tools need artisan review.",
                     "Any unstated measurements, timings or safety precautions remain undocumented."],
    }

def as_text(v):
    if v is None:
        return ""
    if isinstance(v, (list, tuple)):
        return "\n".join(as_text(x) for x in v if x not in (None, ""))
    if isinstance(v, dict):
        return "\n".join(f"{k}: {as_text(x)}" for k, x in v.items())
    return str(v)

def ollama_extract(craft, language, transcript, answers):
    """Optional local enhancement. The interview itself never waits for this call."""
    model = os.getenv("OLLAMA_MODEL", "qwen3.5:4b")
    base = os.getenv("OLLAMA_BASE_URL", "http://127.0.0.1:11434").rstrip("/")
    if not base.startswith(("http://", "https://")):
        raise ValueError("OLLAMA_BASE_URL must start with http:// or https://")
    payload = {
        "model": model, "stream": False, "think": False,
        "options": {"temperature": 0.1, "num_predict": 700}, "format": "json",
        "messages": [
            {"role": "system", "content": (
                "You organize only the artisan's supplied statements. Do not invent steps, "
                "measurements, tools, safety advice, or traditional methods. If absent, write "
                "'Not documented'. Return JSON with title, materials, steps, precautions, unknowns.")},
            {"role": "user", "content": json.dumps(
                {"craft": craft, "language": language, "transcript": transcript, "answers": answers},
                ensure_ascii=False)},
        ],
    }
    req = urllib.request.Request(base + "/api/chat", data=json.dumps(payload).encode("utf-8"),
                                 headers={"Content-Type": "application/json"}, method="POST")
    with urllib.request.urlopen(req, timeout=int(os.getenv("OLLAMA_TIMEOUT", "45"))) as res:
        result = json.loads(res.read().decode("utf-8"))
    parsed = json.loads(result.get("message", {}).get("content", ""))
    required = {"title", "materials", "steps", "precautions", "unknowns"}
    if not isinstance(parsed, dict) or not required.issubset(parsed):
        raise ValueError("Local model returned an incomplete guide.")
    unknowns = parsed["unknowns"]
    unknowns = [as_text(u) for u in unknowns] if isinstance(unknowns, list) else [as_text(unknowns)]
    return {"title": as_text(parsed["title"]), "materials": as_text(parsed["materials"]),
            "steps": as_text(parsed["steps"]), "precautions": as_text(parsed["precautions"]),
            "unknowns": [u for u in unknowns if u.strip()]}

# ---------------------------------------------------------------- pages / health
@app.get("/")
def home():
    return render_template("index.html")

@app.get("/api/health")
def health():
    # Health checks stay local and fast; never probe or wait for an Ollama server here.
    ollama_configured = bool(os.getenv("OLLAMA_BASE_URL"))
    return jsonify(ok=True, ai_configured=ollama_configured,
                   ai_provider="Ollama optional" if ollama_configured else "Deterministic interview mode",
                   interview_mode="adaptive guided", message="Interview questions are local and do not wait for AI.")

@app.get("/api/interview/questions")
def interview_questions():
    craft = request.args.get("craft", "Traditional pottery")
    language = request.args.get("language", "hi-IN")
    return jsonify(questions=base_questions(craft, language), language=lang_key(language), fallback=False)

# ---------------------------------------------------------------- email + one-time tokens
def _deliver(msg):
    """Send through SMTP when configured; otherwise save the message to instance/outbox/ for local development."""
    if MAIL_ENABLED:
        if SMTP_SECURITY == "ssl":
            server = smtplib.SMTP_SSL(SMTP_HOST, SMTP_PORT, timeout=20, context=ssl.create_default_context())
        else:
            server = smtplib.SMTP(SMTP_HOST, SMTP_PORT, timeout=20)
        with server:
            if SMTP_SECURITY == "starttls":
                server.starttls(context=ssl.create_default_context())
            if SMTP_USER:
                server.login(SMTP_USER, SMTP_PASSWORD)
            server.send_message(msg)
    else:
        OUTBOX.mkdir(parents=True, exist_ok=True)
        f = OUTBOX / f"{datetime.now(timezone.utc):%Y%m%d-%H%M%S}-{uuid.uuid4().hex[:6]}.eml"
        f.write_bytes(bytes(msg))
        app.logger.info("Email not sent (SMTP not configured). Saved to %s", f)

def send_email(to, subject, text, html=None):
    msg = EmailMessage()
    msg["To"], msg["From"], msg["Subject"] = to, MAIL_FROM, subject
    msg.set_content(text)
    if html:
        msg.add_alternative(html, subtype="html")

    def run():
        try:
            _deliver(msg)
        except Exception:                          # never let a mail problem break sign-up or reset
            app.logger.exception("Could not send email to %s", to)
    if MAIL_ENABLED and MAIL_ASYNC:
        threading.Thread(target=run, daemon=True).start()
    else:
        run()

def base_url():
    """Links in emails must not be built from the request's Host header (password-reset poisoning).
    With real email enabled we only trust APP_BASE_URL; in local outbox mode the request host is fine."""
    if APP_BASE_URL:
        return APP_BASE_URL
    if MAIL_ENABLED:
        return None
    return request.host_url.rstrip("/")

def email_shell(heading, intro, button, link, outro):
    e = htmllib.escape
    return f"""<!doctype html><html><body style="margin:0;background:#f6efe4;font-family:Segoe UI,Helvetica,Arial,sans-serif;color:#2b2118">
<table role="presentation" width="100%" cellpadding="0" cellspacing="0"><tr><td align="center" style="padding:32px 16px">
<table role="presentation" width="520" cellpadding="0" cellspacing="0" style="max-width:520px;background:#fffdf8;border-radius:16px;border:1px solid #eadfcd">
<tr><td style="padding:28px 32px 0;font-size:13px;letter-spacing:.14em;color:#a8482a;font-weight:700">KAUSHALKATHA</td></tr>
<tr><td style="padding:10px 32px 0;font-size:24px;font-weight:700;line-height:1.3">{e(heading)}</td></tr>
<tr><td style="padding:12px 32px 0;font-size:15px;line-height:1.6;color:#5b4c3e">{e(intro)}</td></tr>
<tr><td style="padding:24px 32px"><a href="{e(link)}" style="display:inline-block;background:#a8482a;color:#fff;text-decoration:none;font-weight:700;padding:13px 24px;border-radius:999px">{e(button)}</a></td></tr>
<tr><td style="padding:0 32px 8px;font-size:12px;line-height:1.6;color:#8a7a69">If the button does not work, copy this address into your browser:<br><span style="word-break:break-all">{e(link)}</span></td></tr>
<tr><td style="padding:8px 32px 28px;font-size:12px;line-height:1.6;color:#8a7a69">{e(outro)}</td></tr>
</table></td></tr></table></body></html>"""

def issue_token(user_id, purpose, ttl):
    """Create a single-use token (only its hash is stored) and retire older unused tokens of the same kind."""
    raw = secrets.token_urlsafe(32)
    c = conn()
    c.execute("UPDATE auth_tokens SET used_at=? WHERE user_id=? AND purpose=? AND used_at IS NULL", (now(), user_id, purpose))
    c.execute("INSERT INTO auth_tokens(id,user_id,purpose,token_hash,created_at,expires_at) VALUES(?,?,?,?,?,?)",
              (str(uuid.uuid4()), user_id, purpose, hash_token(raw), now(), (datetime.now(timezone.utc) + ttl).isoformat()))
    c.commit()
    return raw

def peek_token(raw, purpose):
    """Check a token without spending it (used to validate input before consuming the token)."""
    if not isinstance(raw, str) or not raw or len(raw) > 200:
        return None
    row = conn().execute("SELECT * FROM auth_tokens WHERE token_hash=? AND purpose=?", (hash_token(raw), purpose)).fetchone()
    if not row or row["used_at"] or datetime.fromisoformat(row["expires_at"]) < datetime.now(timezone.utc):
        return None
    return row["user_id"]

def consume_token(raw, purpose):
    """Return the user id if the token is valid, unused and unexpired, and mark it used (atomically)."""
    uid = peek_token(raw, purpose)
    if not uid:
        return None
    c = conn()
    changed = c.execute("UPDATE auth_tokens SET used_at=? WHERE token_hash=? AND purpose=? AND used_at IS NULL",
                        (now(), hash_token(raw), purpose)).rowcount
    c.commit()
    return uid if changed else None

def send_verification_email(user):
    base = base_url()
    if not base:
        app.logger.error("APP_BASE_URL is not set, so no verification email was sent. Set it to your public address.")
        return False
    link = f"{base}/?verify={issue_token(user['id'], 'verify', VERIFY_TTL)}"
    send_email(user["email"], "Confirm your email for KaushalKatha",
               f"Welcome to KaushalKatha, {user['name']}.\n\nConfirm your email address to publish guides:\n{link}\n\n"
               "This link works once and expires in 24 hours. If you did not create an account, ignore this email.",
               email_shell("Confirm your email", f"Welcome, {user['name']}. Confirm your address so you can publish your craft knowledge.",
                           "Confirm my email", link, "This link works once and expires in 24 hours. If you did not create an account, you can ignore this email."))
    return True

def send_reset_email(user):
    base = base_url()
    if not base:
        app.logger.error("APP_BASE_URL is not set, so no reset email was sent. Set it to your public address.")
        return False
    link = f"{base}/?reset={issue_token(user['id'], 'reset', RESET_TTL)}"
    send_email(user["email"], "Reset your KaushalKatha password",
               f"Someone asked to reset the password for this account.\n\nChoose a new password here:\n{link}\n\n"
               "This link works once and expires in 1 hour. If this was not you, ignore this email; your password is unchanged.",
               email_shell("Reset your password", "We received a request to reset your password. Choose a new one with the button below.",
                           "Choose a new password", link, "This link works once and expires in 1 hour. If you did not ask for this, you can ignore this email. Your password stays the same."))
    return True

# ---------------------------------------------------------------- accounts
def clean_email(d):
    email = text_field(d, "email", 254).lower()
    if not EMAIL_RE.match(email):
        raise ApiError("Please enter a valid email address.", 400)
    return email

def check_password(pw, email=""):
    if not isinstance(pw, str) or len(pw) < MIN_PASSWORD:
        raise ApiError(f"Choose a password of at least {MIN_PASSWORD} characters.", 400)
    if len(pw) > 200:
        raise ApiError("That password is too long.", 400)
    if pw.lower() == email:
        raise ApiError("The password must not be your email address.", 400)

DUMMY_HASH = generate_password_hash("not-a-real-password")

@app.get("/api/auth/me")
def auth_me():
    return jsonify(user=public_user(current_user()), csrf=ensure_csrf(), registration_open=ALLOW_REGISTRATION,
                   verification_required=REQUIRE_VERIFIED, email_enabled=MAIL_ENABLED)

@app.post("/api/auth/register")
def auth_register():
    if not ALLOW_REGISTRATION:
        raise ApiError("Registration is closed. Ask an administrator for an account.", 403)
    rate_limit("register", 10, 3600)
    d = body()
    email = clean_email(d)
    check_password(d.get("password"), email)
    name = text_field(d, "name", MAX_SHORT) or email.split("@")[0]
    uid = str(uuid.uuid4())
    try:
        with conn() as c:
            c.execute("INSERT INTO users(id,email,name,password_hash,role,created_at,last_login,email_verified,session_epoch) VALUES(?,?,?,?,?,?,?,?,?)",
                      (uid, email, name, generate_password_hash(d["password"]), "artisan", now(), now(), 0, 0))
    except sqlite3.IntegrityError:
        raise ApiError("An account with that email already exists. Try signing in.", 409)
    sync_admin_role(uid, email)
    start_session(uid)
    g.pop("user", None)
    audit("registered", user_id=uid)
    sent = send_verification_email(current_user())
    return jsonify(user=public_user(current_user()), csrf=session["csrf"], verification_sent=sent), 201

@app.post("/api/auth/login")
def auth_login():
    rate_limit("login", 10, 600)
    d = body()
    email = text_field(d, "email", 254).lower()
    rate_limit("login-account", 8, 600, who=email)       # slows guessing against one account from many IPs
    password = d.get("password") if isinstance(d.get("password"), str) else ""
    row = conn().execute("SELECT * FROM users WHERE email=?", (email,)).fetchone()
    ok = check_password_hash(row["password_hash"] if row else DUMMY_HASH, password)   # same work either way
    if not (row and ok):
        audit("login_failed", detail=email, user_id=row["id"] if row else None)
        raise ApiError("That email and password do not match.", 401)
    sync_admin_role(row["id"], email)
    conn().execute("UPDATE users SET last_login=? WHERE id=?", (now(), row["id"]))
    conn().commit()
    start_session(row["id"])
    g.pop("user", None)
    audit("login", user_id=row["id"])
    return jsonify(user=public_user(current_user()), csrf=session["csrf"])

@app.post("/api/auth/logout")
def auth_logout():
    audit("logout")
    session.clear()
    return jsonify(ok=True, csrf=ensure_csrf())

@app.post("/api/auth/password")
def auth_password():
    user = require_user()
    rate_limit("password", 10, 600)
    d = body()
    row = conn().execute("SELECT * FROM users WHERE id=?", (user["id"],)).fetchone()
    if not check_password_hash(row["password_hash"], d.get("current") if isinstance(d.get("current"), str) else ""):
        raise ApiError("Your current password is not correct.", 403)
    check_password(d.get("new"), user["email"])
    conn().execute("UPDATE users SET password_hash=?, session_epoch=COALESCE(session_epoch,0)+1 WHERE id=?",
                   (generate_password_hash(d["new"]), user["id"]))
    conn().commit()
    start_session(user["id"])           # every other device is signed out; this one gets a fresh session
    audit("password_changed", user_id=user["id"])
    return jsonify(ok=True, csrf=session["csrf"])

@app.post("/api/auth/verify")
def auth_verify():
    rate_limit("verify", 30, 600)
    uid = consume_token(body().get("token"), "verify")
    if not uid:
        raise ApiError("This confirmation link is invalid or has expired. Sign in and request a new one.", 400)
    conn().execute("UPDATE users SET email_verified=1 WHERE id=?", (uid,))
    conn().commit()
    audit("email_verified", user_id=uid)
    return jsonify(verified=True)

@app.post("/api/auth/resend")
def auth_resend():
    user = require_user()
    if user["email_verified"]:
        return jsonify(already_verified=True)
    rate_limit("resend", 3, 3600, who=user["id"])
    rate_limit("resend-ip", 10, 3600)
    return jsonify(sent=send_verification_email(user), email_enabled=MAIL_ENABLED)

@app.post("/api/auth/forgot")
def auth_forgot():
    """Always answers the same way, so it cannot be used to discover which emails have accounts."""
    rate_limit("forgot-ip", 10, 3600)
    email = text_field(body(), "email", 254).lower()
    rate_limit("forgot-account", 3, 3600, who=email)
    row = conn().execute("SELECT id,email,name FROM users WHERE email=?", (email,)).fetchone()
    if row:
        send_reset_email(dict(row))
        audit("reset_requested", user_id=row["id"])
    return jsonify(ok=True, email_enabled=MAIL_ENABLED)

@app.post("/api/auth/reset")
def auth_reset():
    rate_limit("reset", 15, 600)
    d = body()
    uid = peek_token(d.get("token"), "reset")
    if not uid:
        raise ApiError("This reset link is invalid or has expired. Request a new one.", 400)
    email = conn().execute("SELECT email FROM users WHERE id=?", (uid,)).fetchone()["email"]
    check_password(d.get("password"), email)          # a weak password is rejected without using up the link
    if consume_token(d.get("token"), "reset") != uid:
        raise ApiError("This reset link is invalid or has expired. Request a new one.", 400)
    conn().execute("UPDATE users SET password_hash=?, email_verified=1, session_epoch=COALESCE(session_epoch,0)+1 WHERE id=?",
                   (generate_password_hash(d["password"]), uid))
    conn().execute("UPDATE auth_tokens SET used_at=? WHERE user_id=? AND used_at IS NULL", (now(), uid))
    conn().commit()
    session.clear()
    audit("password_reset", user_id=uid)
    return jsonify(ok=True, csrf=ensure_csrf())

@app.get("/api/me/records")
def my_records():
    user = require_user()
    rows = conn().execute("SELECT * FROM knowledge WHERE owner_id=? ORDER BY created_at DESC", (user["id"],)).fetchall()
    return jsonify([{"id": r["id"], "title": r["title"], "craft": r["craft"], "status": r["status"],
                     "created_at": r["created_at"], "approved_at": r["approved_at"],
                     "answers": sum(1 for a in load_answers(r) if a.get("answer"))} for r in rows])

@app.post("/api/claim")
def claim_legacy():
    """Adopt a record created with a 3.1 browser owner token by attaching it to the signed-in account."""
    user = require_user()
    rate_limit("claim", 20, 600)
    d = body()
    kid, token = text_field(d, "id", 80), text_field(d, "token", 200)
    row = get_row(kid)
    if not row or row["owner_id"] or not row["owner_hash"] or not token or \
            not secrets.compare_digest(row["owner_hash"], hash_token(token)):
        raise ApiError("That record could not be claimed.", 403)
    conn().execute("UPDATE knowledge SET owner_id=? WHERE id=?", (user["id"], kid))
    conn().commit()
    audit("claimed", kid)
    return jsonify(claimed=True, status=row["status"])

@app.get("/api/admin/records")
def admin_records():
    """Moderation view: metadata only. Admins cannot read private drafts or transcripts."""
    if not is_admin(require_user()):
        raise ApiError("Administrators only.", 403)
    rows = conn().execute("""SELECT k.id,k.title,k.craft,k.artisan,k.status,k.created_at,k.approved_at,
                                    k.audio_filename IS NOT NULL AS has_audio, u.email AS owner_email
                             FROM knowledge k LEFT JOIN users u ON u.id=k.owner_id ORDER BY k.created_at DESC""").fetchall()
    return jsonify([dict(r) for r in rows])

@app.get("/api/admin/audit")
def admin_audit():
    if not is_admin(require_user()):
        raise ApiError("Administrators only.", 403)
    rows = conn().execute("""SELECT a.ts,a.action,a.record_id,a.detail,u.email FROM audit a
                             LEFT JOIN users u ON u.id=a.user_id ORDER BY a.id DESC LIMIT 200""").fetchall()
    return jsonify([dict(r) for r in rows])

@app.cli.command("make-admin")
def make_admin_cli():
    """flask --app app make-admin  (reads the email from the ADMIN_TARGET env var or prompts)"""
    import click
    email = (os.getenv("ADMIN_TARGET") or click.prompt("Email of the account to promote")).strip().lower()
    with conn() as c:
        n = c.execute("UPDATE users SET role='admin' WHERE email=?", (email,)).rowcount
    click.echo("Promoted." if n else "No account with that email.")

# ---------------------------------------------------------------- artisan: drafts
@app.post("/api/drafts")
def create_draft():
    user = require_user()
    rate_limit("create_draft", 30, 3600)
    d = body()
    if d.get("consent") is not True:
        raise ApiError("Explicit consent is required before saving a session.", 400)
    transcript = text_field(d, "transcript", MAX_TRANSCRIPT)
    if not transcript:
        raise ApiError("Add or dictate the artisan's opening story first.", 400)
    craft = text_field(d, "craft", MAX_SHORT, "Traditional pottery")
    if craft not in QUESTION_BANK_HI:
        craft = DEFAULT_CRAFT
    language = text_field(d, "language", 10, "hi-IN")
    if language not in ("hi-IN", "mr-IN", "en-IN"):
        language = "hi-IN"
    artisan = text_field(d, "artisan", MAX_SHORT) or user["name"] or "Anonymous artisan"
    experience = str(d.get("experience") or "")[:20]
    kid = str(uuid.uuid4())
    guide = fallback_guide(craft, transcript, [])
    with conn() as c:
        c.execute("""INSERT INTO knowledge(id,craft,artisan,experience,language,title,materials,steps,precautions,
                     transcript,answers_json,audio_filename,status,consent,created_at,approved_at,
                     owner_hash,unknowns,publish_consent,owner_id)
                     VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                  (kid, craft, artisan, experience, language, guide["title"], guide["materials"], guide["steps"],
                   guide["precautions"], transcript, "[]", None, "draft", 1, now(), None,
                   None, "\n".join(guide["unknowns"]), 0, user["id"]))
    audit("draft_created", kid)
    first = interview_next_question(craft, language, [])
    return jsonify(id=kid, status="draft", next=first, progress=interview_progress(craft, language, [], first),
                   guide={k: ("\n".join(v) if isinstance(v, list) else v) for k, v in guide.items()}), 201

@app.get("/api/drafts/<kid>")
def get_draft_state(kid):
    row = owner_row(kid)
    answers = load_answers(row)
    nxt = interview_next_question(row["craft"], row["language"], answers) if row["status"] == "draft" else None
    return jsonify(draft=private_dict(row), next=nxt, progress=interview_progress(row["craft"], row["language"], answers, nxt))

@app.post("/api/drafts/<kid>/answer")
def save_interview_answer(kid):
    d = body()
    question = text_field(d, "question", 1000)
    answer = text_field(d, "answer", MAX_ANSWER)
    if not question:
        raise ApiError("Question is missing.", 400)
    adaptive, topic = classify_question(question, None)
    owner_row(kid, "draft")
    c = conn()
    # Serialise the read-modify-write so two quick saves cannot overwrite each other.
    c.execute("BEGIN IMMEDIATE")
    try:
        row = c.execute("SELECT * FROM knowledge WHERE id=? AND status='draft'", (kid,)).fetchone()
        if not row:
            raise ApiError("Draft session not found.", 404)
        answers = load_answers(row)
        match = next((a for a in answers if norm(a.get("question")) == norm(question)), None)
        duplicate = False
        if match:
            duplicate = match.get("answer", "") == answer and bool(match.get("adaptive")) == adaptive
            if not duplicate:
                match.update({"answer": answer, "adaptive": adaptive, "topic": topic,
                              "saved_at": now(), "skipped": not bool(answer)})
        else:
            answers.append({"question": question, "answer": answer, "adaptive": adaptive, "topic": topic,
                            "saved_at": now(), "skipped": not bool(answer)})
        c.execute("UPDATE knowledge SET answers_json=? WHERE id=?", (json.dumps(answers, ensure_ascii=False), kid))
        c.commit()
    except BaseException:
        c.rollback()
        raise
    nxt = interview_next_question(row["craft"], row["language"], answers)
    return jsonify(saved=True, duplicate=duplicate, answer_count=len(answers), next=nxt,
                   progress=interview_progress(row["craft"], row["language"], answers, nxt))

@app.post("/api/drafts/<kid>/guide")
def update_draft_guide(kid):
    d = body()
    owner_row(kid, "draft")
    fields = {k: text_field(d, k, MAX_FIELD) for k in ("title", "materials", "steps", "precautions", "unknowns")}
    with conn() as c:
        c.execute("UPDATE knowledge SET title=?,materials=?,steps=?,precautions=?,unknowns=? WHERE id=? AND status='draft'",
                  (fields["title"], fields["materials"], fields["steps"], fields["precautions"], fields["unknowns"], kid))
    return jsonify(saved=True)

@app.post("/api/drafts/<kid>/audio")
def upload_audio(kid):
    """Audio is stored with the draft immediately, so closing the tab no longer loses it."""
    row = owner_row(kid, "draft")
    audio = request.files.get("audio")
    if not audio or not audio.filename:
        raise ApiError("No audio file received.", 400)
    ext = audio.filename.rsplit(".", 1)[-1].lower() if "." in audio.filename else ""
    if ext not in AUDIO_EXT:
        raise ApiError("Unsupported audio format.", 400)
    name = f"{kid}.{ext}"
    audio.save(UPLOADS / name)
    if (UPLOADS / name).stat().st_size == 0:
        (UPLOADS / name).unlink(missing_ok=True)
        raise ApiError("The audio file was empty.", 400)
    old = row["audio_filename"]
    if old and old != name:
        (UPLOADS / old).unlink(missing_ok=True)
    with conn() as c:
        c.execute("UPDATE knowledge SET audio_filename=? WHERE id=?", (name, kid))
    return jsonify(audio_saved=True)

@app.post("/api/drafts/<kid>/approve")
def approve_draft(kid):
    d = body()
    row = owner_row(kid, "draft")
    if REQUIRE_VERIFIED and not current_user()["email_verified"]:
        raise ApiError("Please confirm your email address before publishing. We sent you a link when you signed up.", 403)
    if d.get("publish_consent") is not True:
        raise ApiError("Please confirm that this guide may be shown to learners.", 400)
    if not (row["title"] or "").strip() or not (row["steps"] or "").strip():
        raise ApiError("A guide needs a title and some knowledge before it can be approved.", 400)
    with conn() as c:
        c.execute("UPDATE knowledge SET status='approved', approved_at=?, publish_consent=1 WHERE id=? AND status='draft'",
                  (now(), kid))
    audit("approved", kid)
    return jsonify(id=kid, status="approved", audio_saved=bool(row["audio_filename"]))

@app.delete("/api/drafts/<kid>")
def discard_draft(kid):
    row = owner_row(kid, "draft")
    if row["audio_filename"]:
        (UPLOADS / row["audio_filename"]).unlink(missing_ok=True)
    with conn() as c:
        c.execute("DELETE FROM knowledge WHERE id=? AND status='draft'", (kid,))
    audit("draft_discarded", kid)
    return jsonify(deleted=True)

@app.post("/api/drafts/<kid>/enhance")
def enhance(kid):
    rate_limit("enhance", 6, 60)
    row = owner_row(kid, "draft")
    answers = [a for a in load_answers(row) if a.get("answer")]
    try:
        result = ollama_extract(row["craft"], row["language"], row["transcript"], answers)
        return jsonify(result=result, mode="ollama_local")
    except Exception as e:
        app.logger.warning("Ollama enhancement unavailable: %s: %s", type(e).__name__, e)
        guide = fallback_guide(row["craft"], row["transcript"], answers)
        return jsonify(result=guide, mode="deterministic",
                       note="Local AI extraction unavailable or timed out. The transcript and answers are preserved verbatim.")

# ---------------------------------------------------------------- library / learner
@app.delete("/api/knowledge/<kid>")
def withdraw(kid):
    """Consent withdrawal: the owner (or an admin, for moderation) removes an approved guide and its audio."""
    row = owner_row(kid, "approved", allow_admin=True)
    if row["audio_filename"]:
        (UPLOADS / row["audio_filename"]).unlink(missing_ok=True)
    with conn() as c:
        c.execute("DELETE FROM knowledge WHERE id=? AND status='approved'", (kid,))
    by_admin = row["owner_id"] != current_user()["id"]
    audit("withdrawn_by_admin" if by_admin else "withdrawn", kid)
    return jsonify(deleted=True)

def approved_rows():
    return conn().execute("SELECT * FROM knowledge WHERE status='approved' ORDER BY approved_at DESC").fetchall()

@app.get("/api/knowledge")
def library():
    q = norm(request.args.get("q", ""))[:200]
    viewer = current_user()
    out = []
    for row in approved_rows():
        pub = public_dict(row, viewer)
        if q:
            hay = norm(" ".join([pub["craft"], pub["title"], pub["artisan"], pub["materials"], pub["steps"],
                                 pub["precautions"]] + [f"{a['question']} {a['answer']}" for a in pub["answers"]]))
            if q not in hay:
                continue
        out.append(pub)
    return jsonify(out)

@app.get("/api/knowledge/<kid>")
def get_guide(kid):
    row = get_row(kid, "approved")
    if not row:
        raise ApiError("Approved guide not found.", 404)
    return jsonify(public_dict(row, current_user()))

STOPWORDS = set("""a an the is are was were be been am do does did how what when where why who which whom whose
can could should would will shall may might must i me my we our you your he she it its they them their this that
these those of in on at to for from by with about as into over under and or but if then than so not no yes please
tell way best get got any some more most very just also there here
kya hai hain ho hoga hota hote hoti kaise kaun kab kahan kyun kyon aur ya par mein me se ko ka ki ke ek is us ye
yeh wo woh to bhi nahi nahin kar karna karte karta karti kare liye aap main mera meri hum tum
आहे आहेत काय कसे कसा कशी कोण कुठे केव्हा का आणि किंवा पण मी तुम्ही आपण हे ते या त्या ला ने चा ची चे मध्ये साठी करा करतो करता""".split())
TOKEN_RE = re.compile(r"[\w\u0900-\u0963\u0966-\u097F]+")   # keeps Devanagari matras together

def tokens(text):
    return TOKEN_RE.findall((text or "").casefold())

def query_terms(q):
    out, seen = [], set()
    for t in tokens(q):
        if t in STOPWORDS or t in seen:
            continue
        if len(t) < (3 if t.isascii() else 2):
            continue
        seen.add(t); out.append(t)
    return out

def term_matches(term, toks):
    """Whole-word match, or a close inflection (gundhte/gundhta, shape/shaping)."""
    for tok in toks:
        if tok == term:
            return True
        n = min(len(term), len(tok))
        if n >= 5:
            common = 0
            for x, y in zip(term, tok):
                if x != y:
                    break
                common += 1
            if common >= max(4, n - 2):
                return True
    return False

def knowledge_units(pub):
    """Smallest self-contained pieces of an approved record that can answer a question.
    Each unit: (text shown as plain text, text searched, structured snippet)."""
    units = []
    for a in pub["answers"]:
        units.append((f"{a['question']}\n{a['answer']}", f"{a['question']} {a['answer']}",
                      {"kind": "qa", "question": a["question"], "text": a["answer"], "label": None}))
    for label, key in (("Materials & tools", "materials"), ("Knowledge", "steps"), ("Precautions", "precautions")):
        for para in re.split(r"\n\s*\n|\n", pub[key] or ""):
            para = para.strip()
            if len(para) < 3 or para.lower().startswith("not documented") or para.lower().startswith("not separately"):
                continue
            units.append((f"{label}: {para}" if label != "Knowledge" else para, para,
                          {"kind": "text", "question": None, "text": para, "label": None if label == "Knowledge" else label}))
    return units

NOT_DOCUMENTED = "This information has not been documented in the approved artisan library. I won't invent an answer."

@app.post("/api/ask")
def ask():
    rate_limit("ask", 60, 60)
    q = text_field(body(), "question", 1000)
    if not q:
        raise ApiError("Question required.", 400)
    docs = [public_dict(r) for r in approved_rows()]
    if not docs:
        return jsonify(answer=NOT_DOCUMENTED, sources=[], mode="no_data")
    terms = query_terms(q)
    if not terms:
        return jsonify(answer="Please ask about a specific material, step or problem so I can look it up.", sources=[], mode="no_match")
    needed = 1 if len(terms) <= 2 else 2
    hits = []
    for doc in docs:
        for shown, searchable, snippet in knowledge_units(doc):
            toks = tokens(searchable)
            score = sum(1 for t in terms if term_matches(t, toks))
            if score >= needed:
                hits.append((score, doc, shown, snippet))
    if not hits:
        return jsonify(answer=NOT_DOCUMENTED, sources=[], mode="no_match")
    hits.sort(key=lambda h: h[0], reverse=True)
    top, seen_text, parts, sources, snippets = hits[:4], set(), [], {}, []
    for _, doc, shown, snippet in top:
        if shown in seen_text:
            continue
        seen_text.add(shown)
        parts.append(f"{shown}\n— {doc['artisan']}")
        snippets.append({**snippet, "artisan": doc["artisan"], "guide_id": doc["id"], "guide_title": doc["title"]})
        sources[doc["id"]] = {"id": doc["id"], "title": doc["title"], "artisan": doc["artisan"]}
    return jsonify(answer="\n\n".join(parts), snippets=snippets, sources=list(sources.values()), mode="approved_record_match")

@app.get("/media/<filename>")
def media(filename):
    """Audio is only served for approved guides whose artisan agreed to publish."""
    row = conn().execute("SELECT 1 FROM knowledge WHERE audio_filename=? AND status='approved'", (filename,)).fetchone()
    if not row:
        return "Not found", 404
    return send_from_directory(UPLOADS, filename)

init()
if __name__ == "__main__":
    app.run(host=os.getenv("HOST", "127.0.0.1"), port=int(os.getenv("PORT", "5000")),
            debug=os.getenv("FLASK_DEBUG", "0") == "1")
