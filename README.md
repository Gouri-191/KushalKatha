# KaushalKatha 3.1 — adaptive artisan interview

A warm, mobile-first Flask prototype for preserving traditional craft knowledge. An artisan tells their
story, answers a guided interview, reviews the result, and approves it. Learners then search **only
approved** knowledge; if nothing matches, the app says it isn't documented.

## Where the data lives
- **Database: SQLite**, one file at `instance/kaushalkatha.db` (WAL mode). Tables: `knowledge` (drafts and approved guides), `users`, `auth_tokens` (confirmation and reset links, stored hashed) and `audit`.
- **Audio** is stored as ordinary files in `instance/uploads/`, named after the record, and deleted when a guide is withdrawn or a draft discarded.
- **Backups:** stop the app and copy the whole `instance/` folder, or run `sqlite3 instance/kaushalkatha.db ".backup backup.db"` while it is running, and copy `uploads/` too. Mounting `./instance` as a volume (as `docker-compose.yml` does) keeps data across container rebuilds.
- **Fits:** one server, a prototype or a small community archive. **Outgrown when:** you need several app servers behind a load balancer, or heavy concurrent writing. At that point move to PostgreSQL (the queries are plain SQL and live in `app.py`) and object storage for audio.

## What changed in 3.4 (look and first impression)
- **The first screen is the sign-in page.** A signed-out visitor who opens the site lands on it. People with a direct link (`#library`, a guide, `#learn`) still get that page, and the sign-in page offers "Browse the library" so learners are never forced to register. To make sign-in mandatory for everything, change the first line of `route()` in `static/app.js`.
- **A calmer, related palette:** clay and ink-indigo (near-complements) plus warm paper, with saffron kept as a small accent and sage meaning "ok". Library cards use one tonal family instead of five unrelated colours.
- **Subtle glass:** bars, cards, menus, dialogs and the sign-in card are frosted surfaces over a soft ambient glow. Text always sits on a surface that is at least 62% opaque, form fields stay almost solid, and browsers without `backdrop-filter` fall back to plain fills. The glow is a fixed layer rather than `background-attachment: fixed`, which iPhones handle badly.

## What changed in 3.3 (email, polish, a new look)

**Email verification and password reset**
- New accounts get a confirmation email. Until it is confirmed the person can sign in and draft, but **cannot publish** (this is what keeps throwaway sign-ups out of the public library). Controlled by `REQUIRE_VERIFIED_EMAIL`.
- "Forgot password?" sends a one-hour reset link. It always answers the same way, so it cannot be used to find out who has an account.
- Links are single-use, stored only as hashes, expire (24 hours to confirm, 1 hour to reset), and a newer link replaces an older one. A weak new password does not use up the link.
- Resetting or changing a password **signs out every other device**. Resetting also confirms the email.
- Links in emails come from `APP_BASE_URL`, never from the request's Host header, so a forged Host header cannot poison a reset link. With real email on and no `APP_BASE_URL`, nothing is sent rather than trusting the header.
- It uses plain SMTP, so any provider works. With no SMTP configured, each email is saved as a file in `instance/outbox/` and the app tells you so, which means the whole flow can be tried on a laptop.
- Sending happens in the background, and a mail failure never breaks sign-up.

**A new look**
- A proper split-screen sign-in page (sign in, create account, forgot, reset, confirm-email states), a landing page, a guide reader, library with filters and loading states, a stepper through the recording flow with a live progress bar, an answer card that cites its sources, account and moderation pages, and a mobile tab bar.
- Fonts now actually load. The old CSS named Inter but never loaded it, so everyone saw their operating system's default font. DM Sans (text) and Fraunces (headings) are now **bundled in `static/fonts/`** (SIL Open Font License; licence files included), so they work offline and nothing is requested from Google.
- Hindi and Marathi use the device's own Devanagari font (Nirmala UI on Windows, Noto on Android and ChromeOS, Kohinoor on Apple devices). They are good fonts, but they are not bundled. To bundle one, put a `.woff2` of Noto Sans Devanagari in `static/fonts/`, add an `@font-face` for it in `style.css`, and list it in `--font-body`.
- Accessible by default: skip link, visible focus rings, labelled controls, keyboard-friendly menus and dialogs, reduced-motion support.

## What changed in 3.2 (accounts and Marathi)

**Accounts and roles**
- Email + password accounts. Passwords are hashed (scrypt) and never stored or returned in clear text; minimum 10 characters.
- Sessions use a signed, HttpOnly, SameSite=Lax cookie that is rotated on sign-in, sign-out and password change. Set `COOKIE_SECURE=1` behind HTTPS.
- Every state-changing request needs a CSRF token; a request without it is refused.
- Roles: **artisan** (default) and **admin**. Artisans own their drafts and guides; only the owner can read a draft, edit it, approve it, discard it or withdraw it. Learners need no account.
- Admins (emails in `ADMIN_EMAILS`, or `flask --app app make-admin`) see a **Moderation** page: record metadata and an audit trail, and they can remove a published guide. They cannot read private drafts or transcripts.
- Sign-in is throttled per IP and per account, and gives the same message for a wrong password and an unknown email.
- An audit trail records sign-ins, failed sign-ins, draft creation, approval, discarding, withdrawal and admin removals.
- The browser-token ownership from 3.1 is gone. If this browser still holds old tokens, they are attached to your account the first time you sign in (once).

**Marathi**
- Full Marathi (Devanagari) question banks for all five crafts, Marathi follow-ups, and Marathi cue words so follow-ups trigger from Marathi answers. Learner search understands Marathi stopwords.
- This is a **first draft**. Please have a native Marathi speaker review the wording before real use.

## What changed in 3.1 (review fixes)

**Privacy and consent**
- The public library and learner endpoints never expose the raw transcript or the audio filename on disk. Only the reviewed guide, the non-empty interview answers and an audio link are public.
- Audio is served only for **approved** guides, and it is deleted when a guide is withdrawn or a draft discarded.
- Publishing has its own consent checkbox on the review screen (saving is not publishing). The server enforces it.
- Audio is stored with the draft as soon as the interview starts.

**Interview**
- Questions in Hindi (Roman script), English and (3.2) Marathi. Follow-ups use the interview language, whole-word matching, no stray craft prefix.
- The next question is derived from saved answers, so retries, edits, Back and resume are safe; the server (not the client) decides what is a follow-up.
- Previous button, resume after reload, opt-in read-aloud, skipping an answered question no longer erases it, dictation now autosaves.

**Learner answers**
- Whole-word search with stopword removal and Hinglish/Devanagari-aware matching; unrelated questions are refused. Answers return only the relevant passages with their source.

**Robustness and deployment**
- Input validation and size limits, security headers/CSP, rate limiting, transactional answer saves, SQLite WAL, type-checked Ollama output, in-place upgrade of 3.0/3.1 databases, a working Dockerfile.

## Windows PowerShell setup
```powershell
py -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
Copy-Item .env.example .env
python app.py
```
Open http://127.0.0.1:5000, create an account, and you can start recording. To get the Moderation page, put your email in
`ADMIN_EMAILS` in `.env` before you register (or run `$env:ADMIN_TARGET="you@example.com"; flask --app app make-admin`).
If PowerShell blocks activation:
`Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass`

## Docker
```bash
docker compose up --build
```
Open http://localhost:3000 (container port 5000). Data persists in `./instance`. The image runs gunicorn with one worker
(the rate limiter is per-process and SQLite prefers a single writer).

## Run without Ollama
Nothing else is required. Interview, saving, review, library and learner search need no model or API key.

## Optional Ollama enhancement
Uncomment these in `.env` only if Ollama is installed and running:
```env
OLLAMA_BASE_URL=http://127.0.0.1:11434
OLLAMA_MODEL=qwen3.5:4b
OLLAMA_TIMEOUT=45
```
On the review panel click **Try local AI enhancement (optional)**. The interview never calls Ollama. If it fails or times out, your saved answers are untouched. Nothing is sent to a remote or paid API.

## Wispr Flow dictation
Use **Focus for Wispr Flow** beside the transcript, interview answer or learner question, then activate Flow with its own shortcut.
Flow types into the focused field and interview answers autosave. KaushalKatha does not launch Flow or receive its audio.
Use the Record button to keep the original microphone audio. Browser speech recognition remains a separate fallback.

## Accounts, ownership and migration
- A record belongs to the account that created it. Nobody else can read, change or withdraw it; admins can only remove published guides.
- Upgrading from 3.0: approved guides keep working for learners but have no owner. Only an admin can remove them (Moderation page). 3.0 drafts cannot be claimed.
- Upgrading from 3.1: drafts and guides made in a browser are attached to your account the first time you sign in on that browser.
- Approved guides are public to anyone who can reach the server. Put the app behind HTTPS (`COOKIE_SECURE=1`) before sharing it.
- Forgotten passwords are reset by email (see above).

## Known limitations
- The Marathi (and English) question banks need review by native speakers; Marathi is brand new.
- Anyone can register unless you set `ALLOW_REGISTRATION=0`. Email confirmation gates publishing, not browsing or drafting.
- Email delivery has been tested against a mocked SMTP server and the local outbox, but not against a real provider from this environment. Send yourself a test registration after configuring SMTP.
- The rate limiter is in memory and per process; use a reverse proxy or a shared store if you run several workers.
- Browser text-to-speech reads Roman-script Hindi poorly. Learner search is keyword-based, not semantic.
- Still needed before real artisan data at scale: encrypted/backed-up storage, community permission processes, a data-retention policy, and a security review.
- The Docker setup has not been built in the review environment; the gunicorn entrypoint is `app:app`.

## Checks
```powershell
python -m unittest discover -s tests -v          # 76 fast API tests
pip install playwright; playwright install chromium
python tests/e2e_browser.py                      # 80 real-browser checks (optional)
```
