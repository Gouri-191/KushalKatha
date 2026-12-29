"use strict";
const $ = id => document.getElementById(id);
const $$ = (sel, root = document) => [...root.querySelectorAll(sel)];
const esc = s => String(s ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const ico = (name, cls = "") => `<svg class="icon ${cls}" aria-hidden="true"><use href="#i-${name}"/></svg>`;
const jsonOpt = (method, obj) => ({ method, headers: { "Content-Type": "application/json" }, body: JSON.stringify(obj) });
const langOf = code => (code || "hi-IN").slice(0, 2);

// ---- state ----------------------------------------------------------------------------------------
let me = null, csrf = "", config = { registration_open: true, verification_required: false, email_enabled: false };
let recognition = null, recorder = null, stream = null, chunks = [], audioBlob = null, audioExt = "webm", recording = false, seconds = 0, timer = null;
let draftId = null, activeQuestion = null, asked = [], cursor = 0, saved = {}, lastProgress = { done: 0, total: 1 };
let autosaveTimer = null, autosavePromise = Promise.resolve(), autosaveRevision = 0, lastAnswerText = "";
let afterAuth = null, pendingReset = null, allGuides = [], craftFilter = "All";

// ---- network --------------------------------------------------------------------------------------
async function api(url, opt = {}) {
  const headers = { ...(opt.headers || {}) };
  if (csrf) headers["X-CSRF-Token"] = csrf;
  const r = await fetch(url, { ...opt, headers, credentials: "same-origin" });
  let d = {};
  try { d = await r.json(); } catch { /* non-JSON error page */ }
  if (!r.ok) {
    const e = Error(d.error || `Something went wrong (${r.status}).`); e.status = r.status;
    if (r.status === 401 && me) { me = null; renderUser(); }
    throw e;
  }
  return d;
}
function toast(msg) {
  const t = $("toast"); t.textContent = msg; t.classList.add("show");
  clearTimeout(toast.t); toast.t = setTimeout(() => t.classList.remove("show"), 3600);
}
function busy(btn, on) { btn.disabled = on; btn.classList.toggle("is-loading", on); }

// ---- routing ---------------------------------------------------------------------------------------
const AUTH_ROUTES = { signin: "login", signup: "register", forgot: "forgot" };
const TITLES = { home: "Keep every craft alive", capture: "Share your craft", library: "Library", guide: "Guide", learn: "Ask a master", account: "Your account", admin: "Moderation", auth: "Sign in" };

function showView(v) {
  $$(".view").forEach(x => x.classList.toggle("active", x.id === v));
  document.body.classList.toggle("is-auth", v === "auth");
  const nav = v === "guide" ? "library" : v;
  $$("[data-view]").forEach(a => { const on = a.dataset.view === nav; a.classList.toggle("active", on); on ? a.setAttribute("aria-current", "page") : a.removeAttribute("aria-current"); });
  document.title = `${TITLES[v] || "KaushalKatha"} · KaushalKatha`;
}
function needLogin(next, mode, why) { afterAuth = next; if (why) toast(why); location.replace("#" + mode); }
function route() {
  const [name, arg] = location.hash.replace(/^#\/?/, "").split("/");
  // The first thing a signed-out visitor sees is the sign-in page. Explicit links (#library, #learn) still work,
  // so a shared link to a guide opens for learners who have no account.
  if (!name && !me) return location.replace("#signin");
  const view = name || "home";
  if (AUTH_ROUTES[view]) { if (me) return location.replace("#home"); return showAuth(AUTH_ROUTES[view]); }
  if (view === "reset") { return pendingReset ? showAuth("reset") : location.replace("#home"); }
  if (view === "verify") { return $("auth").dataset.screen === "verify" ? showView("auth") : location.replace("#home"); }
  if (view === "capture" && !me) return needLogin("capture", "signup", "Create a free account to share your craft.");
  if (view === "account" && !me) return needLogin("account", "signin", "Please sign in to see your account.");
  if (view === "admin" && !(me && me.role === "admin")) return location.replace("#home");
  if (!["home", "capture", "library", "guide", "learn", "account", "admin"].includes(view)) return location.replace("#home");
  showView(view); window.scrollTo(0, 0);
  if (view === "home") stats();
  if (view === "library") loadLibrary();
  if (view === "guide") openGuide(arg);
  if (view === "learn") renderSuggestions();
  if (view === "account") renderAccount();
  if (view === "admin") loadAdmin();
  if (view === "capture") checkResume();
}
window.addEventListener("hashchange", route);

// ---- user chrome -----------------------------------------------------------------------------------
const initials = n => (n || "?").trim().split(/\s+/).slice(0, 2).map(w => w[0]).join("").toUpperCase() || "?";
function renderUser() {
  $("guestActions").hidden = !!me; $("userMenu").hidden = !me;
  if (me) { $("userName").textContent = me.name || me.email; $("userAvatar").textContent = initials(me.name || me.email); }
  $("navAdmin").hidden = !(me && me.role === "admin");
  const tab = $("tabAccount");
  tab.setAttribute("href", me ? "#account" : "#signin"); tab.querySelector("span").textContent = me ? "Account" : "Sign in";
  const showBanner = me && !me.email_verified;
  $("verifyBanner").hidden = !showBanner;
  if (showBanner) {
    $("verifyText").textContent = (config.verification_required
      ? `Confirm your email to publish guides. We sent a link to ${me.email}.`
      : `Please confirm your email address. We sent a link to ${me.email}.`)
      + (config.email_enabled ? "" : " Email is not set up on this server yet, so the link was saved to instance/outbox.");
  }
  if (location.hash === "#account") renderAccount();
}
async function refreshMe() {
  const d = await api("/api/auth/me");
  me = d.user; csrf = d.csrf;
  config = { registration_open: d.registration_open, verification_required: d.verification_required, email_enabled: d.email_enabled };
  renderUser();
}
$("userBtn").onclick = e => { e.stopPropagation(); const open = $("userDropdown").hidden; $("userDropdown").hidden = !open; $("userBtn").setAttribute("aria-expanded", String(open)); };
document.addEventListener("click", e => { if (!$("userDropdown").hidden && !e.target.closest("#userMenu")) { $("userDropdown").hidden = true; $("userBtn").setAttribute("aria-expanded", "false"); } });
$("userDropdown").addEventListener("click", () => { $("userDropdown").hidden = true; $("userBtn").setAttribute("aria-expanded", "false"); });
$("signOut").onclick = async () => {
  try { const d = await api("/api/auth/logout", { method: "POST" }); csrf = d.csrf; } catch { /* already signed out */ }
  me = null; draftId = null; resetInterviewUi(); setStep(1); renderUser(); location.hash = "#signin"; toast("You are signed out.");
};
$("resendBtn").onclick = async () => {
  const b = $("resendBtn"); busy(b, true);
  try {
    const d = await api("/api/auth/resend", { method: "POST" });
    toast(d.already_verified ? "Your email is already confirmed." : d.sent ? "Confirmation email sent." : "We could not send the email. Please try again later.");
    if (d.already_verified) await refreshMe();
  } catch (e) { toast(e.message); } finally { busy(b, false); }
};

// ---- auth screens ----------------------------------------------------------------------------------
function showAuth(screen) {
  $("auth").dataset.screen = screen; showView("auth");
  $$(".form-error").forEach(e => e.textContent = ""); window.scrollTo(0, 0);
  const first = $("auth").querySelector(`[data-for="${screen}"] input`); if (first) setTimeout(() => first.focus({ preventScroll: true }), 60);
}
$$(".pw-toggle").forEach(b => b.onclick = () => {
  const input = $(b.dataset.target), show = input.type === "password";
  input.type = show ? "text" : "password"; b.setAttribute("aria-label", show ? "Hide password" : "Show password");
  b.querySelector("use").setAttribute("href", show ? "#i-eye-off" : "#i-eye");
});
const level = p => !p ? 0 : p.length < 10 ? 1 : (p.length >= 14 || (/\d/.test(p) && /[a-zA-Z]/.test(p) && /[^a-zA-Z0-9]/.test(p))) ? 3 : 2;
function bindMeter(inputId, meterId, hintId) {
  $(inputId).addEventListener("input", () => {
    const l = level($(inputId).value); $(meterId).dataset.level = l;
    if (hintId) $(hintId).textContent = ["Use 10 or more characters. A short sentence works well.", "Too short. Use at least 10 characters.", "Good. Longer is stronger.", "Strong password."][l];
  });
}
bindMeter("regPassword", "pwMeter", "pwHint"); bindMeter("resetPassword", "resetMeter");

async function afterLogin(defaultTarget) {
  renderUser(); await adoptLegacyRecords();
  const target = afterAuth || defaultTarget; afterAuth = null;
  if (location.hash === "#" + target) route(); else location.hash = "#" + target;
}
$("loginForm").onsubmit = async e => {
  e.preventDefault(); const btn = $("loginSubmit"); $("loginError").textContent = "";
  if (!$("loginEmail").value.trim() || !$("loginPassword").value) { $("loginError").textContent = "Enter your email and password."; return; }
  busy(btn, true);
  try {
    const d = await api("/api/auth/login", jsonOpt("POST", { email: $("loginEmail").value.trim(), password: $("loginPassword").value }));
    me = d.user; csrf = d.csrf; $("loginPassword").value = ""; await refreshMe();
    toast(`Welcome back, ${(me.name || "").split(" ")[0] || "friend"}.`); await afterLogin("home");
  } catch (err) { $("loginError").textContent = err.message; } finally { busy(btn, false); }
};
$("registerForm").onsubmit = async e => {
  e.preventDefault(); const btn = $("registerSubmit"); $("registerError").textContent = "";
  const name = $("regName").value.trim(), email = $("regEmail").value.trim(), password = $("regPassword").value;
  if (!name || !email) { $("registerError").textContent = "Please enter your name and email."; return; }
  if (password.length < 10) { $("registerError").textContent = "Choose a password of at least 10 characters."; return; }
  busy(btn, true);
  try {
    const d = await api("/api/auth/register", jsonOpt("POST", { name, email, password }));
    me = d.user; csrf = d.csrf; $("regPassword").value = ""; await refreshMe();
    toast(d.verification_sent ? "Account created. Check your email to confirm it." : "Account created. Welcome!");
    await afterLogin("capture");
  } catch (err) { $("registerError").textContent = err.message; } finally { busy(btn, false); }
};
$("forgotForm").onsubmit = async e => {
  e.preventDefault(); const btn = $("forgotSubmit"); $("forgotError").textContent = "";
  const email = $("forgotEmail").value.trim();
  if (!email) { $("forgotError").textContent = "Enter the email you signed up with."; return; }
  busy(btn, true);
  try { const d = await api("/api/auth/forgot", jsonOpt("POST", { email })); $("devNote").hidden = !!d.email_enabled; showAuth("forgot-sent"); }
  catch (err) { $("forgotError").textContent = err.message; } finally { busy(btn, false); }
};
$("resetForm").onsubmit = async e => {
  e.preventDefault(); const btn = $("resetSubmit"); $("resetError").textContent = "";
  const p1 = $("resetPassword").value, p2 = $("resetPassword2").value;
  if (p1.length < 10) { $("resetError").textContent = "Choose a password of at least 10 characters."; return; }
  if (p1 !== p2) { $("resetError").textContent = "The two passwords do not match."; return; }
  busy(btn, true);
  try {
    const d = await api("/api/auth/reset", jsonOpt("POST", { token: pendingReset, password: p1 }));
    csrf = d.csrf; pendingReset = null; me = null; renderUser(); $("resetPassword").value = ""; $("resetPassword2").value = "";
    toast("Password updated. Sign in with your new password."); location.hash = "#signin";
  } catch (err) { $("resetError").textContent = err.message; } finally { busy(btn, false); }
};
function verifyUi(state, title, msg, btnText, btnHref) {
  const i = $("verifyIco"); i.className = "state-ico " + state;
  i.innerHTML = ico(state === "ok" ? "check" : state === "bad" ? "alert" : "mail");
  $("verifyTitle").textContent = title; $("verifyMsg").textContent = msg;
  const b = $("verifyContinue"); b.hidden = !btnText; if (btnText) { b.textContent = btnText; b.setAttribute("href", btnHref); }
}
async function runVerify(token) {
  $("auth").dataset.screen = "verify"; showView("auth"); history.replaceState(null, "", "#verify");
  verifyUi("spin", "Confirming your email…", "One moment please.");
  try {
    await api("/api/auth/verify", jsonOpt("POST", { token })); await refreshMe();
    verifyUi("ok", "Email confirmed", "Thank you. You can now publish your guides.", me ? "Continue" : "Sign in", me ? "#capture" : "#signin");
  } catch (err) { verifyUi("bad", "This link did not work", err.message, me ? "Go to your account" : "Sign in", me ? "#account" : "#signin"); }
}

// ---- Wispr dialog / tips ----------------------------------------------------------------------------
let lastFocus = null;
function openModal() { lastFocus = document.activeElement; $("modal").hidden = false; $("closeModal").focus(); }
function closeModal() { $("modal").hidden = true; lastFocus?.focus?.(); }
$("wisprTop").onclick = openModal; $("wisprInline").onclick = openModal; $("closeModal").onclick = closeModal;
$("modal").addEventListener("click", e => { if (e.target === $("modal")) closeModal(); });
document.addEventListener("keydown", e => {
  if (e.key === "Escape") { if (!$("modal").hidden) closeModal(); $("userDropdown").hidden = true; }
  if (e.key === "Tab" && !$("modal").hidden) {
    const f = $$("button,a[href]", $("modal")); if (!f.length) return;
    const first = f[0], last = f[f.length - 1];
    if (e.shiftKey && document.activeElement === first) { e.preventDefault(); last.focus(); }
    else if (!e.shiftKey && document.activeElement === last) { e.preventDefault(); first.focus(); }
  }
});
$$("[data-wispr-focus]").forEach(b => b.onclick = () => { $(b.dataset.wisprFocus)?.focus(); toast("Ready. Start Wispr Flow with its own shortcut to dictate here."); });

// ---- speech ------------------------------------------------------------------------------------------
function dictate(el, lang, continuous = false) {
  const SR = window.SpeechRecognition || window.webkitSpeechRecognition;
  if (!SR) { toast("Browser dictation is unavailable here. Try Wispr Flow, or type."); return; }
  try {
    recognition = new SR(); recognition.lang = lang; recognition.continuous = continuous; recognition.interimResults = true;
    let final = el.value;
    recognition.onresult = e => {
      let interim = "";
      for (let i = e.resultIndex; i < e.results.length; i++) {
        const t = e.results[i][0].transcript;
        if (e.results[i].isFinal) final += (final ? " " : "") + t; else interim += t;
      }
      el.value = (final + " " + interim).trim();
      el.dispatchEvent(new Event("input", { bubbles: true }));   // setting .value fires no event, so dictated answers would never autosave
    };
    recognition.onerror = e => toast("Speech issue: " + e.error + ". Please review or repeat.");
    recognition.start();
  } catch { toast("Could not start speech recognition."); }
}
function speak(t, lang) {
  if (!window.speechSynthesis || !t) return;
  speechSynthesis.cancel(); const u = new SpeechSynthesisUtterance(t); u.lang = lang || $("language").value || "hi-IN"; speechSynthesis.speak(u);
}
const fmt = s => String(Math.floor(s / 60)).padStart(2, "0") + ":" + String(s % 60).padStart(2, "0");
function applyLang() {
  const code = $("language").value, l = langOf(code);
  $("langNote").hidden = code !== "mr-IN";
  ["question", "answer", "transcript"].forEach(id => $(id).lang = l);
}
$("language").onchange = applyLang;

// ---- recording ----------------------------------------------------------------------------------------
function extFor(mime) {
  mime = (mime || "").toLowerCase();
  if (mime.includes("mp4") || mime.includes("m4a") || mime.includes("aac")) return "mp4";
  if (mime.includes("ogg")) return "ogg"; if (mime.includes("wav")) return "wav"; if (mime.includes("mpeg") || mime.includes("mp3")) return "mp3";
  return "webm";
}
function recUi(on) {
  $("record").classList.toggle("recording", on);
  $("record").innerHTML = ico(on ? "stop" : "mic"); $("record").setAttribute("aria-label", on ? "Stop recording" : "Start recording");
  $("recState").textContent = on ? "RECORDING" : "READY"; $("recState").className = "pill" + (on ? " pill-accent" : "");
}
async function startRecording() {
  if (!$("consent").checked) return toast("Please tick the consent box before recording.");
  if (!navigator.mediaDevices?.getUserMedia) return toast("Recording needs a secure page (https or localhost) and microphone access.");
  try {
    stream = await navigator.mediaDevices.getUserMedia({ audio: true }); chunks = []; audioBlob = null;
    recorder = new MediaRecorder(stream);
    recorder.ondataavailable = e => { if (e.data.size) chunks.push(e.data); };
    recorder.onstop = () => {
      const type = recorder.mimeType || "audio/webm";
      audioBlob = chunks.length ? new Blob(chunks, { type }) : null; audioExt = extFor(type);
      stream?.getTracks().forEach(t => t.stop());
    };
    recorder.start(); recording = true; seconds = 0; recUi(true);
    $("recTitle").textContent = "Listening to your story…"; $("recHint").textContent = "Speak naturally. Press stop when you have finished.";
    timer = setInterval(() => $("timer").textContent = fmt(++seconds), 1000);
    dictate($("transcript"), $("language").value, true);
  } catch { toast("Microphone permission is unavailable. You can type or use Wispr Flow instead."); }
}
function stopRecording() {
  return new Promise(resolve => {
    try { recognition?.stop(); } catch { /* already stopped */ }
    if (recorder && recorder.state !== "inactive") { recorder.addEventListener("stop", () => resolve(), { once: true }); recorder.stop(); } else resolve();
    recording = false; clearInterval(timer); recUi(false);
    $("recTitle").textContent = "Recording captured"; $("recHint").textContent = "Review and correct the transcript below before continuing.";
  });
}
$("record").onclick = () => recording ? stopRecording() : startRecording();
$("listen").onclick = () => speak($("transcript").value);

// ---- capture flow ---------------------------------------------------------------------------------------
function setStep(n) {
  $$("#stepper li").forEach(li => { const k = +li.dataset.step; li.classList.toggle("active", k === n); li.classList.toggle("done", k < n); });
  $("storyStep").hidden = n !== 1; $("questions").hidden = n !== 2; $("review").hidden = n !== 3; $("complete").hidden = n !== 4;
}
function fillGuide(g) {
  $("title").value = g.title || ""; $("materials").value = g.materials || ""; $("steps").value = g.steps || "";
  $("precautions").value = g.precautions || ""; $("unknowns").value = Array.isArray(g.unknowns) ? g.unknowns.join("\n") : (g.unknowns || "");
}
function resetInterviewUi() {
  asked = []; cursor = 0; saved = {}; activeQuestion = null;
  clearTimeout(autosaveTimer); autosavePromise = Promise.resolve(); $("resume").hidden = true;
}
async function beginInterview() {
  const transcript = $("transcript").value.trim();
  if (!transcript) return toast("Record or type your opening story first.");
  if (!$("consent").checked) return toast("Please tick the consent box to continue.");
  const btn = $("extract"); busy(btn, true);
  try {
    if (recording) await stopRecording();
    const d = await api("/api/drafts", jsonOpt("POST", { craft: $("craft").value, artisan: $("artisan").value, experience: $("experience").value, language: $("language").value, transcript, consent: true }));
    draftId = d.id; resetInterviewUi(); fillGuide(d.guide); lastProgress = d.progress;
    if (audioBlob) {
      const f = new FormData(); f.append("audio", audioBlob, `artisan-recording.${audioExt}`);
      try { await api(`/api/drafts/${draftId}/audio`, { method: "POST", body: f }); }
      catch (e) { toast("Your story is saved, but the audio could not be stored: " + e.message); }
    }
    present(d.next);
    toast(audioBlob ? "Interview started. Your story and recording are saved." : "Interview started. Your story is saved.");
  } catch (e) { toast(e.message); } finally { busy(btn, false); }
}
$("extract").onclick = beginInterview;

function present(q) {
  if (!q) return finishInterview();
  const i = asked.findIndex(x => x.question === q.question);
  if (i === -1) { asked.push(q); cursor = asked.length - 1; } else cursor = i;
  activeQuestion = asked[cursor]; setStep(2); applyLang();
  $("question").textContent = activeQuestion.question;
  $("answer").value = saved[activeQuestion.question] || "";
  $("answerSaveState").textContent = activeQuestion.question in saved ? "Saved earlier. Edit to change it." : "";
  $("back").disabled = cursor <= 0;
  $("qcount").textContent = `Question ${cursor + 1}` + (activeQuestion.adaptive ? " · follow-up" : "");
  $("qstatus").textContent = activeQuestion.adaptive ? "A follow-up based on your last answer" : "Your answer is saved before the next question";
  $("qprogress").style.width = Math.min(100, Math.round((lastProgress.done / Math.max(1, lastProgress.total)) * 100)) + "%";
  if ($("readAloud").checked) speak(activeQuestion.question);
  $("answer").focus({ preventScroll: true });
}
function finishInterview() { activeQuestion = null; setStep(3); $("qprogress").style.width = "100%"; window.scrollTo({ top: 0, behavior: "smooth" }); }
const persistAnswer = (current, answer) => api(`/api/drafts/${draftId}/answer`, jsonOpt("POST", { question: current.question, answer }));
$("answer").addEventListener("input", () => {
  clearTimeout(autosaveTimer);
  if (!draftId || !activeQuestion || !$("answer").value.trim()) { $("answerSaveState").textContent = ""; return; }
  $("answerSaveState").textContent = "Saving as you go…";
  autosaveTimer = setTimeout(() => {
    const current = activeQuestion, answer = $("answer").value.trim(), revision = ++autosaveRevision; if (!current) return;
    autosavePromise = autosavePromise.catch(() => { }).then(() => persistAnswer(current, answer)).then(() => {
      saved[current.question] = answer;
      if (revision === autosaveRevision && activeQuestion?.question === current.question) $("answerSaveState").textContent = "Saved to this interview";
    }).catch(e => { if (revision === autosaveRevision) $("answerSaveState").textContent = "Save paused: " + e.message + ". Keep this page open and try again."; });
  }, 700);
});
async function flushCurrent() {
  clearTimeout(autosaveTimer); await autosavePromise.catch(() => { });
  const q = activeQuestion, text = $("answer").value.trim();
  if (q && text && text !== saved[q.question]) { await persistAnswer(q, text); saved[q.question] = text; }
}
async function saveCurrentAnswer(skip = false) {
  if (!draftId) return toast("Start the interview first.");
  const current = activeQuestion; if (!current) return;
  const buttons = [$("saveAnswer"), $("skip"), $("back")]; buttons.forEach(b => b.disabled = true);
  try {
    clearTimeout(autosaveTimer); await autosavePromise.catch(() => { });
    const keep = skip && saved[current.question];            // skipping must never erase an answer that is already saved
    const answer = skip && !keep ? "" : (keep ? saved[current.question] : $("answer").value.trim());
    const result = await persistAnswer(current, answer);
    saved[current.question] = answer; lastProgress = result.progress || lastProgress;
    if (result.next) present(result.next); else if (cursor < asked.length - 1) present(asked[cursor + 1]); else finishInterview();
  } catch (e) { toast("Could not save this answer: " + e.message); }
  finally { buttons.forEach(b => b.disabled = false); $("back").disabled = cursor <= 0; }
}
$("back").onclick = async () => {
  if (cursor <= 0) return;
  const buttons = [$("saveAnswer"), $("skip"), $("back")]; buttons.forEach(b => b.disabled = true);
  try { await flushCurrent(); present(asked[cursor - 1]); }
  catch (e) { toast("Could not save before going back: " + e.message); }
  finally { buttons.forEach(b => b.disabled = false); $("back").disabled = cursor <= 0; }
};
$("answerMic").onclick = () => dictate($("answer"), $("language").value);
$("skip").onclick = () => saveCurrentAnswer(true);
$("saveAnswer").onclick = () => saveCurrentAnswer(false);
$("hearQuestion").onclick = () => activeQuestion && speak(activeQuestion.question);

// ---- resume / discard ----------------------------------------------------------------------------------------
async function checkResume() {
  if (!me || draftId) return;
  try {
    const mine = await api("/api/me/records"), d = mine.find(r => r.status === "draft"); if (!d) return;
    const state = await api(`/api/drafts/${d.id}`);
    if (state.draft.status === "draft") showResume(state);
  } catch { /* resume is a convenience; ignore failures */ }
}
function showResume(state) {
  const d = state.draft, n = d.answers.filter(a => a.answer).length;
  $("resumeText").textContent = `${d.craft} · ${n} answer${n === 1 ? "" : "s"} saved. Pick up right where you stopped.`;
  $("resume").hidden = false;
  $("resumeBtn").onclick = () => {
    draftId = d.id; resetInterviewUi();
    $("craft").value = d.craft; $("language").value = d.language; $("artisan").value = d.artisan === "Anonymous artisan" ? "" : d.artisan;
    $("experience").value = d.experience || ""; $("transcript").value = d.transcript; $("consent").checked = true;
    asked = d.answers.map(a => ({ question: a.question, adaptive: !!a.adaptive, topic: a.topic }));
    d.answers.forEach(a => { saved[a.question] = a.answer || ""; });
    fillGuide(d); lastProgress = state.progress || lastProgress; applyLang(); present(state.next);
    toast("Welcome back. Your interview has been restored.");
  };
  $("resumeDiscard").onclick = () => discardDraft(d.id);
}
async function discardDraft(id) {
  if (!confirm("Discard this draft and any audio saved with it? This cannot be undone.")) return;
  try { await api(`/api/drafts/${id}`, { method: "DELETE" }); toast("Draft discarded."); setTimeout(() => location.reload(), 500); }
  catch (e) { toast(e.message); }
}
$("discard").onclick = () => draftId && discardDraft(draftId);

// ---- optional local AI ----------------------------------------------------------------------------------------
$("aiEnhance").onclick = async () => {
  if (!draftId) return toast("Start an interview first.");
  const btn = $("aiEnhance"); busy(btn, true);
  $("aiStatus").textContent = "Asking your local model. Your saved interview is safe if this times out.";
  const ctl = new AbortController(), to = setTimeout(() => ctl.abort(), 48000);
  try {
    await flushCurrent().catch(() => { });
    const d = await api(`/api/drafts/${draftId}/enhance`, { method: "POST", signal: ctl.signal }), g = d.result || {};
    fillGuide({ title: g.title || $("title").value, materials: g.materials || $("materials").value, steps: g.steps || $("steps").value, precautions: g.precautions || $("precautions").value, unknowns: g.unknowns || $("unknowns").value });
    $("aiStatus").textContent = d.mode === "ollama_local" ? "Local AI draft received. Please verify every detail." : "Local AI is not available. Your original words are kept.";
    toast(d.mode === "ollama_local" ? "AI draft ready. Review it carefully." : "No AI enhancement. Your interview is intact.");
  } catch { $("aiStatus").textContent = "The local model did not answer in time. Your answers are safe; continue with manual review."; toast("AI timed out. Your work is safe."); }
  finally { clearTimeout(to); busy(btn, false); }
};

// ---- approve ----------------------------------------------------------------------------------------------------
$("approve").onclick = async () => {
  if (!draftId) return toast("There is no draft to approve.");
  if (!$("publishConsent").checked) return toast("Please confirm that learners may see this guide.");
  const btn = $("approve"); busy(btn, true);
  try {
    const guide = { title: $("title").value, materials: $("materials").value, steps: $("steps").value, precautions: $("precautions").value, unknowns: $("unknowns").value };
    await api(`/api/drafts/${draftId}/guide`, jsonOpt("POST", guide));
    const r = await api(`/api/drafts/${draftId}/approve`, jsonOpt("POST", { publish_consent: true }));
    $("completeText").textContent = `“${guide.title}” is approved and now in the library. ${r.audio_saved ? "Your original recording is stored with it." : "No audio file was captured."} You can withdraw it at any time from your account.`;
    setStep(4); stats(); window.scrollTo({ top: 0, behavior: "smooth" }); toast("Published. Thank you for sharing your craft.");
  } catch (e) { toast(e.message); } finally { busy(btn, false); }
};
$("newSession").onclick = () => { location.hash = "#capture"; location.reload(); };

// ---- library ----------------------------------------------------------------------------------------------------
const CRAFT_COLORS = {   // one family of tones, so a mixed grid still looks composed
  "Traditional pottery": "linear-gradient(135deg,#b4552f,#88391f)", "Handloom weaving": "linear-gradient(135deg,#3b5183,#1f2b47)",
  "Traditional carpentry": "linear-gradient(135deg,#8f6339,#694420)", "Metalworking": "linear-gradient(135deg,#46536c,#2b3650)",
  "Other traditional skill": "linear-gradient(135deg,#c28d2f,#9a6a16)" };
async function stats() { try { $("guideCount").textContent = (await api("/api/knowledge")).length; } catch { /* decorative counter */ } }
const excerpt = s => (s || "").replace(/\s+/g, " ").trim().slice(0, 190);
function renderChips() {
  const crafts = ["All", ...new Set(allGuides.map(g => g.craft))];
  $("chips").hidden = crafts.length <= 2;
  $("chips").innerHTML = crafts.map(c => `<button class="chip" type="button" data-craft="${esc(c)}" aria-pressed="${c === craftFilter}">${esc(c)}</button>`).join("");
  $$(".chip", $("chips")).forEach(b => b.onclick = () => { craftFilter = b.dataset.craft; renderChips(); renderGuides(); });
}
function renderGuides() {
  const rows = allGuides.filter(g => craftFilter === "All" || g.craft === craftFilter);
  if (!rows.length) {
    const searching = $("search").value.trim() || craftFilter !== "All";
    $("guides").innerHTML = `<div class="empty"><span class="empty-ico">${ico(searching ? "search" : "library")}</span><h3>${searching ? "Nothing matches yet" : "The library is just beginning"}</h3><p>${searching ? "Try a different word, or clear the filters. If the knowledge is not here, it has not been shared yet." : "Approved guides appear here. Be the first to preserve a craft."}</p>${searching ? "" : '<a class="btn btn-primary" href="#capture">Share your craft</a>'}</div>`;
    return;
  }
  $("guides").innerHTML = rows.map(r => `<a class="gcard" href="#guide/${esc(r.id)}" lang="${langOf(r.language)}"><div class="gcard-top" style="--g:${CRAFT_COLORS[r.craft] || CRAFT_COLORS["Traditional pottery"]}"><span class="pill">${esc(r.craft)}</span>${r.has_audio ? `<span class="pill pill-audio">${ico("volume", "icon-sm")} Audio</span>` : ""}</div><div class="gcard-body"><h3>${esc(r.title)}</h3><p>${esc(excerpt(r.steps))}</p><div class="gcard-meta"><span class="avatar" aria-hidden="true">${esc(initials(r.artisan))}</span><span>${esc(r.artisan)}</span><span class="more">Read ${ico("arrow-right", "icon-sm")}</span></div></div></a>`).join("");
}
async function loadLibrary() {
  $("guides").innerHTML = '<div class="skeleton"></div><div class="skeleton"></div><div class="skeleton"></div>';
  try { allGuides = await api("/api/knowledge?q=" + encodeURIComponent($("search").value || "")); renderChips(); renderGuides(); }
  catch (e) { $("guides").innerHTML = `<div class="empty"><span class="empty-ico">${ico("alert")}</span><h3>We could not load the library</h3><p>${esc(e.message)}</p></div>`; }
}
let searchTimer = null;
$("search").oninput = () => { clearTimeout(searchTimer); searchTimer = setTimeout(loadLibrary, 250); };

// ---- guide reader -----------------------------------------------------------------------------------------------
const paras = t => String(t || "").split(/\n\s*\n/).map(p => p.trim()).filter(Boolean).map(p => `<p>${esc(p).replace(/\n/g, "<br>")}</p>`).join("");
const isPlaceholder = t => /^\s*(not documented|not separately identified)/i.test(t || "");
async function openGuide(id) {
  const box = $("guideBody"); box.innerHTML = '<div class="skeleton" style="height:240px"></div>';
  try {
    const r = await api("/api/knowledge/" + encodeURIComponent(id || ""));
    const qa = (r.answers || []).map(x => `<div class="qa"><dt>${esc(x.question)}${x.adaptive ? '<span class="follow">FOLLOW-UP</span>' : ""}</dt><dd>${esc(x.answer).replace(/\n/g, "<br>")}</dd></div>`).join("");
    const sec = (icon, title, body, cls = "") => body ? `<section class="rsec ${cls}"><h2>${ico(icon)}${title}</h2>${body}</section>` : "";
    box.lang = langOf(r.language);
    box.innerHTML = `
      <header class="reader-head"><span class="pill pill-dark" style="background:rgba(255,255,255,.14)">${esc(r.craft)}</span><h1>${esc(r.title)}</h1>
        <div class="reader-by"><span class="avatar" aria-hidden="true">${esc(initials(r.artisan))}</span><span>Shared by <b>${esc(r.artisan)}</b></span>${r.experience ? `<span>·</span><span>${esc(r.experience)} years of experience</span>` : ""}</div></header>
      ${r.has_audio ? `<div class="audio-card">${ico("volume")}<div><b>Hear it in their own voice</b><span>The original recording</span></div><audio controls preload="none" src="${esc(r.audio_url)}"></audio></div>` : ""}
      ${sec("hand", "Materials and tools", isPlaceholder(r.materials) ? `<p class="muted">${esc(r.materials)}</p>` : paras(r.materials))}
      ${sec("file", "What the artisan knows", paras(r.steps))}
      ${qa ? sec("ask", "In their own words", `<dl style="margin:0">${qa}</dl>`) : ""}
      ${sec("alert", "Precautions", isPlaceholder(r.precautions) ? `<p class="muted">${esc(r.precautions)}</p>` : paras(r.precautions), "rsec-warn")}
      ${r.unknowns ? sec("info", "Not yet documented", `<p class="muted">${esc(r.unknowns).replace(/\n/g, "<br>")}</p>`, "rsec-gap") : ""}
      <div class="reader-actions"><button class="btn btn-primary" id="askAbout" type="button">Ask about this guide ${ico("arrow-right")}</button>${r.can_manage ? `<button class="btn btn-danger-ghost" id="withdrawBtn" type="button">${ico("trash")}${r.mine ? "Withdraw guide" : "Remove guide"}</button>` : ""}</div>`;
    document.title = `${r.title} · KaushalKatha`;
    $("askAbout").onclick = () => { $("learnerQuestion").value = `Tell me about ${r.title}`; location.hash = "#learn"; };
    if (r.can_manage) $("withdrawBtn").onclick = () => withdraw(r.id, "#library");
  } catch (e) {
    box.innerHTML = `<div class="empty"><span class="empty-ico">${ico("search")}</span><h3>Guide not found</h3><p>${esc(e.message)} It may have been withdrawn by the artisan.</p><a class="btn btn-primary" href="#library">Back to library</a></div>`;
  }
}
async function withdraw(id, then) {
  if (!confirm("Remove this guide from the library and delete its audio? This cannot be undone.")) return;
  try { await api(`/api/knowledge/${id}`, { method: "DELETE" }); toast("Guide removed."); stats(); if (then) location.hash = then; else route(); }
  catch (e) { toast(e.message); }
}

// ---- ask a master -----------------------------------------------------------------------------------------------
const SUGGESTIONS = ["How do you know when the clay is ready?", "How should I dry the pots?", "What mistakes should a beginner avoid?", "How do you choose thread for weaving?"];
function renderSuggestions() {
  $("suggestions").innerHTML = SUGGESTIONS.map(s => `<button type="button" class="chip" data-q="${esc(s)}">${esc(s)}</button>`).join("");
  $$(".chip", $("suggestions")).forEach(b => b.onclick = () => { $("learnerQuestion").value = b.dataset.q; $("learnerQuestion").focus(); });
}
$("learnerMic").onclick = () => dictate($("learnerQuestion"), $("language").value);
$("ask").onclick = async () => {
  const q = $("learnerQuestion").value.trim(); if (!q) return toast("Type or speak a question first.");
  const btn = $("ask"); busy(btn, true);
  try {
    const r = await api("/api/ask", jsonOpt("POST", { question: q })), box = $("answerBox");
    if (r.mode === "approved_record_match") {
      lastAnswerText = (r.snippets || []).map(s => s.text).join(". ");
      const snips = (r.snippets || []).map(s => `<div class="snippet">${s.question ? `<div class="q">${esc(s.question)}</div>` : (s.label ? `<div class="q">${esc(s.label)}</div>` : "")}<div class="a">${esc(s.text).replace(/\n/g, "<br>")}</div><div class="by">${esc(s.artisan)}</div></div>`).join("");
      box.className = "answer-card";
      box.innerHTML = `<h3>${ico("check")}From approved guides</h3>${snips}<div class="sources"><span>Read the full guide:</span>${(r.sources || []).map(s => `<a class="chip" href="#guide/${esc(s.id)}">${esc(s.title)} · ${esc(s.artisan)}</a>`).join("")}</div>`;
    } else {
      lastAnswerText = ""; box.className = "answer-card is-none";
      box.innerHTML = `<h3>${ico("alert")}Not documented yet</h3><p>${esc(r.answer)}</p><div class="sources"><span>Know the answer?</span><a class="chip" href="#capture">Share your craft</a></div>`;
    }
    box.hidden = false; $("speakAnswer").hidden = !lastAnswerText; box.scrollIntoView({ behavior: "smooth", block: "nearest" });
  } catch (e) { toast(e.message); } finally { busy(btn, false); }
};
$("speakAnswer").onclick = () => speak(lastAnswerText);

// ---- account ----------------------------------------------------------------------------------------------------------
async function renderAccount() {
  if (!me) return;
  $("acctAvatar").textContent = initials(me.name || me.email); $("acctName").textContent = me.name || "Your account"; $("acctEmail").textContent = me.email;
  $("acctRole").textContent = me.role === "admin" ? "ADMINISTRATOR" : "ARTISAN"; $("acctRole").className = "pill " + (me.role === "admin" ? "pill-dark" : "");
  $("acctVerified").textContent = me.email_verified ? "EMAIL CONFIRMED" : "EMAIL NOT CONFIRMED"; $("acctVerified").className = "pill " + (me.email_verified ? "pill-ok" : "pill-warn");
  try {
    const rows = await api("/api/me/records");
    $("myRecords").innerHTML = rows.length ? rows.map(r => `<li><div class="rl-main"><b>${esc(r.title)}</b><small>${esc(r.craft)} · ${r.answers} answer${r.answers === 1 ? "" : "s"}</small></div><span class="pill ${r.status === "approved" ? "pill-ok" : "pill-warn"}">${r.status === "approved" ? "PUBLISHED" : "DRAFT"}</span>${r.status === "approved" ? `<a class="btn btn-secondary btn-sm" href="#guide/${esc(r.id)}">View</a><button class="btn btn-danger-ghost btn-sm" data-withdraw="${esc(r.id)}">Withdraw</button>` : `<a class="btn btn-primary btn-sm" href="#capture">Resume</a>`}</li>`).join("") : `<li class="rl-empty">Nothing here yet. <a href="#capture">Share your first craft</a>.</li>`;
    $$("[data-withdraw]", $("myRecords")).forEach(b => b.onclick = () => withdraw(b.dataset.withdraw, null));
  } catch { /* list is optional */ }
}
$("passwordForm").onsubmit = async e => {
  e.preventDefault(); $("pwMsg").textContent = ""; $("pwMsg").style.color = "";
  try {
    const d = await api("/api/auth/password", jsonOpt("POST", { current: $("pwCurrent").value, new: $("pwNew").value }));
    csrf = d.csrf; $("pwCurrent").value = ""; $("pwNew").value = ""; $("pwMsg").textContent = "Password updated. Other devices have been signed out."; $("pwMsg").style.color = "var(--sage)";
  } catch (err) { $("pwMsg").textContent = err.message; $("pwMsg").style.color = "var(--danger)"; }
};
// Records created with 3.1's browser-only tokens are attached to the account once, then forgotten.
async function adoptLegacyRecords() {
  let tokens = {}; try { tokens = JSON.parse(localStorage.getItem("kk_tokens") || "{}"); } catch { /* none */ }
  const ids = Object.keys(tokens); if (!ids.length) return; let n = 0;
  for (const id of ids) { try { await api("/api/claim", jsonOpt("POST", { id, token: tokens[id] })); n++; } catch { /* not claimable */ } }
  try { localStorage.removeItem("kk_tokens"); localStorage.removeItem("kk_current"); } catch { /* ignore */ }
  if (n) toast(`${n} earlier record${n === 1 ? "" : "s"} added to your account.`);
}

// ---- moderation --------------------------------------------------------------------------------------------------------
async function loadAdmin() {
  try {
    const [rows, log] = await Promise.all([api("/api/admin/records"), api("/api/admin/audit")]);
    $("adminRecords").innerHTML = rows.map(r => `<tr><td>${esc(r.title)}</td><td>${esc(r.craft)}</td><td>${esc(r.owner_email || "legacy")}</td><td><span class="pill ${r.status === "approved" ? "pill-ok" : "pill-warn"}">${esc(r.status.toUpperCase())}</span></td><td>${r.status === "approved" ? `<button class="btn btn-danger-ghost btn-sm" data-admin-remove="${esc(r.id)}">Remove</button>` : ""}</td></tr>`).join("") || '<tr><td colspan="5" class="muted">No records.</td></tr>';
    $$("[data-admin-remove]").forEach(b => b.onclick = async () => {
      if (!confirm("Remove this published guide and its audio?")) return;
      try { await api(`/api/knowledge/${b.dataset.adminRemove}`, { method: "DELETE" }); toast("Removed."); loadAdmin(); } catch (e) { toast(e.message); }
    });
    $("adminAudit").innerHTML = log.map(a => `<tr><td>${esc(a.ts.slice(0, 19).replace("T", " "))}</td><td>${esc(a.email || "—")}</td><td>${esc(a.action)}</td><td>${esc((a.record_id || "").slice(0, 8))}</td></tr>`).join("");
  } catch (e) { toast(e.message); }
}

// ---- startup ---------------------------------------------------------------------------------------------------------------
(async () => {
  try { await refreshMe(); } catch { toast("Could not reach the server. Please check your connection."); }
  applyLang();
  const qp = new URLSearchParams(location.search), vt = qp.get("verify"), rt = qp.get("reset");
  if (vt || rt) history.replaceState(null, "", location.pathname + (vt ? "#verify" : "#reset"));   // keep one-time tokens out of history and referrers
  if (vt) { await runVerify(vt); return; }
  if (rt) { pendingReset = rt; }
  route();
})();
