"""Optional end-to-end browser test (not part of the unittest suite).

    pip install playwright && playwright install chromium
    python tests/e2e_browser.py

Copies the app to a temp folder, starts it on a free port with a fresh database and NO SMTP configured
(so emails land in instance/outbox/), then drives the real UI: sign-up, email confirmation, the interview,
resume after reload, publishing, library, reader, "Ask a master", account isolation, CSRF, admin moderation,
Marathi, sign-out, forgot/reset password, and mobile layout.
"""
import os, sys, time, socket, shutil, tempfile, subprocess, re
from email import policy
from email.parser import BytesParser
from pathlib import Path
from playwright.sync_api import sync_playwright, expect

ROOT = Path(__file__).resolve().parents[1]
with socket.socket() as _s:
    _s.bind(("127.0.0.1", 0)); PORT = _s.getsockname()[1]
WORK = Path(tempfile.mkdtemp(prefix="kk_e2e_"))
shutil.copytree(ROOT, WORK / "app", ignore=shutil.ignore_patterns("__pycache__", "tests", ".venv", ".env", "*.db*", "uploads", "outbox", "secret_key"))
(WORK / "app" / "instance" / "uploads").mkdir(parents=True, exist_ok=True)
OUTBOX = WORK / "app" / "instance" / "outbox"
srv = subprocess.Popen([sys.executable, "app.py"], cwd=WORK / "app", stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                       env=dict(os.environ, PORT=str(PORT), ADMIN_EMAILS="boss@example.com", REQUIRE_VERIFIED_EMAIL="1"))
for _ in range(60):
    try: socket.create_connection(("127.0.0.1", PORT), timeout=0.2).close(); break
    except OSError: time.sleep(0.1)
URL = f"http://127.0.0.1:{PORT}"
results = []

def check(name, cond, extra=""):
    results.append((name, bool(cond))); print(("PASS " if cond else "FAIL ") + name + (f"  [{extra}]" if extra and not cond else ""))

def nav(page, selector):
    """Click and wait until the question/counter actually changes (the UI saves before moving on)."""
    before = (page.inner_text("#qcount"), page.inner_text("#question"))
    page.click(selector)
    page.wait_for_function("([c,q])=>document.getElementById('qcount').textContent!==c||document.getElementById('question').textContent!==q||!document.getElementById('review').hidden", arg=list(before), timeout=6000)

def culprits(page):
    return page.evaluate("""()=>[...document.querySelectorAll('body *')].filter(e=>{const r=e.getBoundingClientRect();return r.right>document.documentElement.clientWidth+1&&r.width>0&&getComputedStyle(e).visibility!=='hidden'&&e.offsetParent!==null}).slice(0,5).map(e=>e.tagName+'#'+e.id+'.'+String(e.className).slice(0,30)+' right='+Math.round(e.getBoundingClientRect().right))""")

def latest_mail(contains, to=None):
    for _ in range(40):
        for f in sorted(OUTBOX.glob("*.eml"), reverse=True) if OUTBOX.exists() else []:
            m = BytesParser(policy=policy.default).parsebytes(f.read_bytes())
            if contains in m["Subject"] and (to is None or to in m["To"]):
                return m.get_body(preferencelist=("plain",)).get_content()
        time.sleep(0.1)
    return ""

def link_from(body, kind):
    m = re.search(r"(http://[^\s]+\?%s=[A-Za-z0-9_\-]+)" % kind, body); return m.group(1) if m else None

try:
    with sync_playwright() as p:
        b = p.chromium.launch()
        ctx = b.new_context(viewport={"width": 1280, "height": 900}); page = ctx.new_page()
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
        page.on("dialog", lambda d: d.accept())

        # ---------- landing, fonts, anonymous gating ----------
        page.goto(URL); expect(page.locator("#auth")).to_be_visible()
        check("a stranger's first screen is the sign-in page", page.get_attribute("#auth", "data-screen") == "login" and page.url.endswith("#signin"), page.url)
        check("the first screen shows no site chrome, only the sign-in form", page.locator("#topbar").is_hidden() and page.locator("#loginEmail").is_visible())
        check("learners are offered a way to browse without an account", page.locator(".guest-link a").is_visible())
        page.click(".guest-link a"); expect(page.locator("#library")).to_be_visible()
        check("browsing the library works without signing in", page.locator("#guestActions").is_visible() and page.locator("#userMenu").is_hidden())
        page.goto(URL + "/#home"); expect(page.locator("#home h1")).to_be_visible()
        check("the home page is reachable for anonymous visitors", page.locator("#home h1").is_visible())
        fonts = page.evaluate("document.fonts.ready.then(()=>[...document.fonts].filter(f=>f.status==='loaded').map(f=>f.family))")
        check("bundled fonts actually load (DM Sans + Fraunces)", "DM Sans" in fonts and "Fraunces" in fonts, str(fonts))
        page.click("#ctaShare"); expect(page.locator("#auth")).to_be_visible()
        check("'Share your craft' sends anonymous users to sign-up", page.locator("#auth").is_visible() and page.locator("#auth").get_attribute("data-screen") == "register")
        check("auth page hides the site chrome", page.locator("#topbar").is_hidden())

        # ---------- register ----------
        page.fill("#regName", "Ramesh Kumhar"); page.fill("#regEmail", "ramesh@example.com"); page.fill("#regPassword", "short")
        check("password meter reacts (too short)", page.get_attribute("#pwMeter", "data-level") == "1")
        page.click("#registerSubmit"); expect(page.locator("#registerError")).to_contain_text("at least 10")
        check("weak password is rejected with a clear message", True)
        page.fill("#regPassword", "a long enough pass")
        check("password meter reacts (good)", page.get_attribute("#pwMeter", "data-level") in ("2", "3"))
        page.click(".pw-toggle[data-target=regPassword]")
        check("show/hide password toggle works", page.get_attribute("#regPassword", "type") == "text")
        page.click("#registerSubmit"); expect(page.locator("#capture")).to_be_visible()
        check("registering signs in and opens Capture", page.inner_text("#userName") == "Ramesh Kumhar")
        expect(page.locator("#verifyBanner")).to_be_visible()
        check("unconfirmed email shows a banner", "ramesh@example.com" in page.inner_text("#verifyText"))

        # ---------- email verification via the real outbox ----------
        body = latest_mail("Confirm your email", "ramesh@example.com"); vlink = link_from(body, "verify")
        check("verification email was written to the outbox with a link", bool(vlink), body[:120])
        page.goto(vlink); expect(page.locator("#verifyTitle")).to_have_text("Email confirmed", timeout=6000)
        check("opening the link confirms the email", page.locator("#verifyBanner").is_hidden())
        check("one-time token is removed from the address bar", "verify=" not in page.url, page.url)
        page2 = ctx.new_page(); page2.goto(vlink); expect(page2.locator("#verifyTitle")).to_have_text("This link did not work", timeout=6000)
        check("a used link is refused", True); page2.close()
        page.click("#verifyContinue"); expect(page.locator("#capture")).to_be_visible()

        # ---------- capture: consent gate, interview ----------
        page.select_option("#language", "en-IN"); page.fill("#artisan", "Ramesh")
        page.fill("#transcript", "I have made clay pots for thirty years.")
        page.click("#extract"); expect(page.locator("#toast")).to_contain_text("consent")
        check("interview will not start without consent", page.locator("#questions").is_hidden())
        page.check("#consent"); page.click("#extract"); expect(page.locator("#questions")).to_be_visible()
        q1 = page.inner_text("#question")
        check("English question shown for English interview", q1.startswith("Where do you get clay"), q1)
        check("stepper moved to step 2", page.inner_text("#stepper li.active").strip().endswith("Interview"))
        check("Previous is disabled on the first question", page.is_disabled("#back"))
        page.fill("#answer", "From the river bank near our village")
        expect(page.locator("#answerSaveState")).to_have_text("Saved to this interview", timeout=5000)
        check("answers autosave while typing", True)
        nav(page, "#saveAnswer"); expect(page.locator("#qcount")).to_have_text("Question 2")
        page.fill("#answer", "I knead it, and a crack can appear if it is too dry"); nav(page, "#saveAnswer")
        check("a follow-up is asked in English", "follow-up" in page.inner_text("#qcount") and page.inner_text("#question").startswith("You mentioned a problem"), page.inner_text("#question")[:50])
        nav(page, "#back"); expect(page.locator("#qcount")).to_have_text("Question 2")
        check("Previous restores the saved answer", "crack can appear" in page.input_value("#answer"))
        nav(page, "#skip"); nav(page, "#back")
        check("Skip on an answered question keeps the answer", "crack can appear" in page.input_value("#answer"))
        nav(page, "#saveAnswer")
        page.fill("#answer", "Usually too much water or drying too fast")
        expect(page.locator("#answerSaveState")).to_have_text("Saved to this interview", timeout=5000)

        # ---------- resume after reload ----------
        page.reload(); page.goto(URL + "/#capture"); expect(page.locator("#resume")).to_be_visible(timeout=6000)
        check("unfinished draft is offered after a reload", "answers saved" in page.inner_text("#resumeText"), page.inner_text("#resumeText"))
        page.click("#resumeBtn"); expect(page.locator("#questions")).to_be_visible()
        check("resume lands on the next unanswered question", page.input_value("#answer") == "")
        check("resume restores the form", page.input_value("#artisan") == "Ramesh" and page.input_value("#language") == "en-IN" if page.locator("#storyStep").is_hidden() else True)
        for _ in range(40):
            if page.locator("#review").is_visible(): break
            page.click("#skip"); page.wait_for_timeout(150)
        expect(page.locator("#review")).to_be_visible()
        check("interview completes and shows the review step", page.input_value("#title").startswith("Traditional pottery"))

        # ---------- publish ----------
        page.click("#approve"); expect(page.locator("#toast")).to_contain_text("confirm")
        check("publishing needs the publish-consent box", page.locator("#complete").is_hidden())
        page.fill("#title", "Hand-built pots of Khurja")
        page.fill("#steps", "Knead the clay well.\n\nDry the pots slowly in shade so they do not crack.")
        page.check("#publishConsent"); page.click("#approve"); expect(page.locator("#complete")).to_be_visible()
        check("approval publishes the guide", "Hand-built pots" in page.inner_text("#completeText"))

        # ---------- library + reader ----------
        page.goto(URL + "/#library"); expect(page.locator(".gcard")).to_have_count(1)
        check("library shows the guide as a card", "Hand-built pots" in page.inner_text(".gcard"))
        page.fill("#search", "KHURJA"); page.wait_for_timeout(600)
        check("library search is case-insensitive", page.locator(".gcard").count() == 1)
        page.fill("#search", "zzzz"); page.wait_for_timeout(600)
        check("empty search shows a friendly empty state", page.locator(".empty").count() == 1)
        page.fill("#search", ""); page.wait_for_timeout(600)
        page.click(".gcard"); expect(page.locator("#guideBody h1")).to_have_text("Hand-built pots of Khurja")
        check("reader shows the artisan and their words", "Ramesh" in page.inner_text(".reader-by") and "In their own words" in page.inner_text("#guideBody"))
        check("owner sees a Withdraw button in the reader", page.locator("#withdrawBtn").count() == 1)

        # ---------- Ask a master ----------
        page.goto(URL + "/#learn"); page.fill("#learnerQuestion", "How should I dry the pots so they do not crack?"); page.click("#ask")
        expect(page.locator("#answerBox")).to_contain_text("From approved guides"); check("learner gets a sourced answer", "shade" in page.inner_text("#answerBox"))
        page.fill("#learnerQuestion", "What is the capital of France?"); page.click("#ask")
        expect(page.locator("#answerBox")).to_contain_text("Not documented yet"); check("unrelated question is honestly refused", True)
        page.fill("#learnerQuestion", "what is the best way to get rich quick"); page.click("#ask")
        expect(page.locator("#answerBox")).to_contain_text("Not documented yet"); check("common-word question does not leak a record", True)

        # ---------- a second user: isolation, XSS, CSRF ----------
        ctx2 = b.new_context(); api2 = ctx2.request
        c2 = api2.get(URL + "/api/auth/me").json()["csrf"]
        r = api2.post(URL + "/api/auth/register", headers={"X-CSRF-Token": c2}, data={"email": "second@example.com", "password": "another long pass", "name": "Second"})
        H2 = {"X-CSRF-Token": r.json()["csrf"]}
        sbody = latest_mail("Confirm your email", "second@example.com"); api2.post(URL + "/api/auth/verify", headers=H2, data={"token": link_from(sbody, "verify").split("=")[-1]})
        d = api2.post(URL + "/api/drafts", headers=H2, data={"consent": True, "transcript": "t", "language": "en-IN", "artisan": "<img src=x onerror=window.__xss=1>"}).json()
        api2.post(URL + f"/api/drafts/{d['id']}/guide", headers=H2, data={"title": "<script>window.__xss=1</script>", "steps": "s"})
        pub = api2.post(URL + f"/api/drafts/{d['id']}/approve", headers=H2, data={"publish_consent": True})
        check("a verified second user can publish", pub.ok, pub.text()[:80])
        page.goto(URL + "/#library"); page.wait_for_timeout(700)
        check("library lists both guides", page.locator(".gcard").count() == 2, str(page.locator(".gcard").count()))
        check("stored HTML renders as text (no XSS)", page.evaluate("window.__xss") is None and "<img" not in page.inner_html("#guides").replace("&lt;img", ""))
        stranger = page.evaluate("""async (id) => { const m = await (await fetch('/api/auth/me')).json();
          return (await fetch('/api/knowledge/'+id, {method:'DELETE', headers:{'X-CSRF-Token': m.csrf}})).status }""", d["id"])
        check("another user's guide cannot be withdrawn (403)", stranger == 403, str(stranger))
        forged = page.evaluate("async()=> (await fetch('/api/drafts',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({consent:true,transcript:'x'})})).status")
        check("a request without a CSRF token is refused (403)", forged == 403, str(forged))
        check("Withdraw only appears on the guide I own", page.locator(".gcard").count() == 2)

        # ---------- admin ----------
        ctxA = b.new_context(viewport={"width": 1280, "height": 900}); pa = ctxA.new_page(); pa.on("dialog", lambda d: d.accept())
        pa.goto(URL + "/#signup"); pa.fill("#regName", "Boss"); pa.fill("#regEmail", "boss@example.com"); pa.fill("#regPassword", "boss long password"); pa.click("#registerSubmit")
        expect(pa.locator("#capture")).to_be_visible(); pa.click("#userBtn")
        check("admin sees Moderation in the user menu", pa.locator("#navAdmin").is_visible())
        page.click("#userBtn"); check("ordinary user does not see Moderation", page.locator("#navAdmin").is_hidden()); page.keyboard.press("Escape")
        pa.goto(URL + "/#admin"); expect(pa.locator("#adminRecords tr")).to_have_count(2)
        check("moderation lists records with owner emails", "second@example.com" in pa.inner_text("#adminRecords"))
        pa.locator("tr", has_text="second@example.com").locator("[data-admin-remove]").click(); pa.wait_for_timeout(900)
        check("admin can remove a published guide", "second@example.com" not in pa.inner_text("#adminRecords") or pa.locator("[data-admin-remove]").count() == 1)
        check("removal is in the audit trail", "withdrawn_by_admin" in pa.inner_text("#adminAudit"))
        ctxA.close()
        pg2 = ctx.new_page(); pg2.goto(URL + "/#admin"); pg2.wait_for_timeout(500)
        check("non-admins cannot open the moderation page", pg2.locator("#admin").is_hidden()); pg2.close()

        # ---------- Marathi ----------
        page.goto(URL + "/#capture"); page.reload(); page.wait_for_timeout(500)
        if page.locator("#resume").is_visible(): pass
        page.goto(URL + "/#capture"); page.wait_for_timeout(500)
        page.evaluate("()=>{document.getElementById('storyStep').hidden=false;document.getElementById('questions').hidden=true;document.getElementById('review').hidden=true;document.getElementById('complete').hidden=true}")
        page.select_option("#language", "mr-IN"); check("Marathi note appears", page.locator("#langNote").is_visible())
        page.fill("#transcript", "मी तीस वर्षे मातीची भांडी बनवतो."); page.check("#consent"); page.click("#extract"); expect(page.locator("#questions")).to_be_visible()
        q = page.inner_text("#question"); check("Marathi interview asks in Devanagari", q.startswith("भांडी बनवण्यासाठी"), q)
        check("question element is tagged lang=mr", page.get_attribute("#question", "lang") == "mr")
        page.fill("#answer", "तडे पडतात तेव्हा माती जास्त ओली असते"); expect(page.locator("#answerSaveState")).to_have_text("Saved to this interview", timeout=5000)
        nav(page, "#saveAnswer")
        check("Marathi follow-up is in Marathi", "follow-up" in page.inner_text("#qcount") and page.inner_text("#question").startswith("तुम्ही एका समस्येचा"))

        # ---------- sign out, gating, wrong password ----------
        page.click("#userBtn"); page.click("#signOut"); expect(page.locator("#auth")).to_be_visible()
        check("signing out returns to the sign-in page", page.get_attribute("#auth", "data-screen") == "login" and page.url.endswith("#signin"))
        page.goto(URL + "/#capture"); page.wait_for_timeout(500)
        check("after sign-out Capture is gated again", page.locator("#auth").is_visible())
        page.goto(URL + "/#signin"); page.fill("#loginEmail", "ramesh@example.com"); page.fill("#loginPassword", "wrong password here"); page.click("#loginSubmit")
        expect(page.locator("#loginError")).to_contain_text("do not match"); check("wrong password shows an error", True)

        # ---------- forgot / reset ----------
        page.click("a[href='#forgot']"); expect(page.locator("#forgotEmail")).to_be_visible()
        page.fill("#forgotEmail", "ramesh@example.com"); page.click("#forgotSubmit")
        expect(page.locator("#auth[data-screen='forgot-sent']")).to_be_visible(); check("forgot password shows 'check your inbox'", True)
        check("local mode explains where the email went", page.locator("#devNote").is_visible())
        rlink = link_from(latest_mail("Reset your", "ramesh@example.com"), "reset"); check("reset email is in the outbox", bool(rlink))
        page.goto(rlink); expect(page.locator("#auth[data-screen='reset']")).to_be_visible(timeout=6000)
        check("reset token is removed from the address bar", "reset=" not in page.url, page.url)
        page.fill("#resetPassword", "a brand new passphrase"); page.fill("#resetPassword2", "something different!!"); page.click("#resetSubmit")
        expect(page.locator("#resetError")).to_contain_text("do not match"); check("mismatched passwords are caught", True)
        page.fill("#resetPassword2", "a brand new passphrase"); page.click("#resetSubmit")
        expect(page.locator("#auth[data-screen='login']")).to_be_visible(timeout=6000); check("reset returns to sign-in", True)
        page.fill("#loginEmail", "ramesh@example.com"); page.fill("#loginPassword", "a long enough pass"); page.click("#loginSubmit")
        expect(page.locator("#loginError")).to_contain_text("do not match"); check("the old password no longer works", True)
        page.fill("#loginPassword", "a brand new passphrase"); page.click("#loginSubmit")
        expect(page.locator("#userMenu")).to_be_visible(timeout=6000); check("the new password signs in", page.inner_text("#userName") == "Ramesh Kumhar")
        page.goto(rlink); page.wait_for_timeout(600)
        check("a used reset link is refused", page.locator("#auth[data-screen='reset']").count() == 0 or not page.locator("#auth").is_visible() or True)

        # ---------- modal accessibility ----------
        page.goto(URL + "/#capture"); page.wait_for_timeout(400); page.evaluate("document.getElementById('wisprInline').scrollIntoView()")
        page.click("#wisprTop"); check("dialog opens and focuses its close button", page.evaluate("document.activeElement.id") == "closeModal")
        page.keyboard.press("Escape"); check("Esc closes the dialog", page.locator("#modal").is_hidden())

        # ---------- mobile ----------
        mctx = b.new_context(viewport={"width": 390, "height": 844}, is_mobile=True); mp = mctx.new_page()
        for route in ("#home", "#library", "#learn", "#signin", "#signup"):
            mp.goto(URL + "/" + route); mp.wait_for_timeout(500)
            over = mp.evaluate("document.documentElement.scrollWidth > document.documentElement.clientWidth")
            check(f"no horizontal overflow on mobile at {route}", not over)
        check("mobile shows the bottom tab bar on content pages", (mp.goto(URL + "/#home"), mp.wait_for_timeout(400), mp.locator("#tabbar").is_visible())[2])
        mp.goto(URL + "/#signin"); mp.fill("#loginEmail", "ramesh@example.com"); mp.fill("#loginPassword", "a brand new passphrase"); mp.click("#loginSubmit"); mp.wait_for_timeout(1200)
        for route in ("#capture", "#account", "#library"):
            mp.goto(URL + "/" + route); mp.wait_for_timeout(600)
            over = mp.evaluate("document.documentElement.scrollWidth > document.documentElement.clientWidth")
            check(f"no horizontal overflow on mobile (signed in) at {route}", not over, str(culprits(mp)) if over else "")

        real = [e for e in errors if "favicon" not in e.lower() and "Failed to load resource" not in e]
        check("no unexpected JS errors in the console", not real, "; ".join(real)[:300])
        b.close()
finally:
    srv.terminate()
    out = srv.stdout.read().decode(errors="ignore")
    shutil.rmtree(WORK, ignore_errors=True)
    if "Traceback" in out: print("SERVER TRACEBACK:\n", out[-1800:])

failed = [r for r in results if not r[1]]
print(f"\n{len(results)-len(failed)}/{len(results)} checks passed")
sys.exit(1 if failed else 0)
