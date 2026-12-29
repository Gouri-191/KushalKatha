import io
import re
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import app as kk
from flask.testing import FlaskClient

PASSWORD = "correct horse battery"
REAL_DELIVER = kk._deliver          # Base swaps kk._deliver for a capture; keep the real one for the delivery tests


class CsrfClient(FlaskClient):
    """Test client that behaves like the real front end: it echoes the session's CSRF token."""
    csrf = None

    def open(self, *args, **kwargs):
        headers = dict(kwargs.pop("headers", None) or {})
        if self.csrf:
            headers.setdefault("X-CSRF-Token", self.csrf)
        kwargs["headers"] = headers
        return super().open(*args, **kwargs)

    def boot(self):
        self.csrf = self.get("/api/auth/me").get_json()["csrf"]
        return self

    def register(self, email, name="Tester", password=PASSWORD):
        r = self.post("/api/auth/register", json={"email": email, "password": password, "name": name})
        if r.status_code == 201:
            self.csrf = r.get_json()["csrf"]
        return r

    def login(self, email, password=PASSWORD):
        r = self.post("/api/auth/login", json={"email": email, "password": password})
        if r.status_code == 200:
            self.csrf = r.get_json()["csrf"]
        return r


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        kk.DB = Path(self.tmp.name) / "test.db"
        kk.UPLOADS = Path(self.tmp.name)
        kk._hits.clear()
        kk.ADMIN_EMAILS = {"admin@example.com"}
        kk.ALLOW_REGISTRATION = True
        kk.REQUIRE_VERIFIED = False          # individual tests switch this on
        kk.MAIL_ENABLED = False
        kk.MAIL_ASYNC = False
        kk.APP_BASE_URL = ""
        self.mail = []
        kk._deliver = lambda msg: self.mail.append(msg)       # capture instead of sending
        kk.init()
        kk.app.test_client_class = CsrfClient
        self.client = self.new_client("artisan@example.com")      # signed in as the default artisan

    def new_client(self, email, name="Tester"):
        c = kk.app.test_client().boot()
        r = c.register(email, name)
        self.assertEqual(r.status_code, 201, r.get_data(as_text=True))
        return c

    def anon(self):
        return kk.app.test_client().boot()

    def tearDown(self):
        self.tmp.cleanup()

    def new_draft(self, **extra):
        payload = {"consent": True, "transcript": "I shape clay by hand.", "craft": "Traditional pottery",
                   "artisan": "Test artisan", "language": "en-IN"}
        payload.update(extra)
        r = self.client.post("/api/drafts", json=payload)
        self.assertEqual(r.status_code, 201, r.get_data(as_text=True))
        data = r.get_json()
        return data["id"], {}, data

    def answer(self, kid, hdr, question, answer, **extra):
        return self.client.post(f"/api/drafts/{kid}/answer", headers=hdr,
                                json={"question": question, "answer": answer, **extra})

    def approve(self, kid, hdr, steps="Shape the clay slowly by hand.", title="Hand-shaped pottery"):
        self.client.post(f"/api/drafts/{kid}/guide", headers=hdr, json={
            "title": title, "materials": "Clay", "steps": steps, "precautions": "Not documented.", "unknowns": ""})
        return self.client.post(f"/api/drafts/{kid}/approve", headers=hdr, json={"publish_consent": True})


class InterviewFlow(Base):
    def test_answer_saved_and_follow_up_returned(self):
        kid, hdr, _ = self.new_draft()
        data = self.answer(kid, hdr, "Where do you find clay?", "I select clay by its moisture and feel.").get_json()
        self.assertTrue(data["saved"])
        self.assertTrue(data["next"]["adaptive"])
        self.assertEqual(data["next"]["topic"], "judgement")
        self.assertIn("feel", data["next"]["question"])

    def test_follow_up_is_in_the_interview_language_without_craft_prefix(self):
        kid, hdr, _ = self.new_draft(language="hi-IN", craft="Handloom weaving")
        data = self.answer(kid, hdr, "q", "Dhaga toot jaye to problem hoti hai").get_json()
        self.assertTrue(data["next"]["adaptive"])
        self.assertNotIn("Handloom weaving:", data["next"]["question"])
        self.assertIn("samasya", data["next"]["question"])

    def test_cues_need_whole_words(self):
        kid, hdr, _ = self.new_draft()
        data = self.answer(kid, hdr, "q", "Whenever I renew the stock I just wait.").get_json()
        self.assertFalse(data["next"]["adaptive"])

    def test_follow_up_topic_is_never_asked_twice_and_is_capped(self):
        kid, hdr, _ = self.new_draft()
        d = self.answer(kid, hdr, "q1", "A crack can happen").get_json()["next"]
        self.assertEqual(d["topic"], "failure")
        d = self.answer(kid, hdr, d["question"], "Too much water", adaptive=True, topic="failure").get_json()["next"]
        self.assertFalse(d["adaptive"])
        d = self.answer(kid, hdr, "q2", "another crack, another problem").get_json()["next"]
        self.assertFalse(d["adaptive"])  # 'failure' already asked

    def test_server_tracks_base_questions_by_text_not_by_count(self):
        kid, hdr, _ = self.new_draft()
        bank = kk.base_questions("Traditional pottery", "en-IN")
        # Answering out of order: the next question is always the first one still unanswered.
        self.assertEqual(self.answer(kid, hdr, bank[2], "plain").get_json()["next"]["question"], bank[0])
        self.assertEqual(self.answer(kid, hdr, bank[0], "plain").get_json()["next"]["question"], bank[1])
        self.assertEqual(self.answer(kid, hdr, bank[1], "plain").get_json()["next"]["question"], bank[3])

    def test_client_cannot_fake_the_adaptive_flag_to_skip_or_repeat_questions(self):
        kid, hdr, _ = self.new_draft()
        bank = kk.base_questions("Traditional pottery", "en-IN")
        d = self.answer(kid, hdr, bank[0], "plain", adaptive=True, topic="failure").get_json()
        self.assertEqual(d["next"]["question"], bank[1])      # bank[0] still counted as answered
        stored = self.client.get(f"/api/drafts/{kid}", headers=hdr).get_json()["draft"]["answers"][0]
        self.assertFalse(stored["adaptive"])
        self.assertIsNone(stored["topic"])

    def test_real_follow_up_is_recognised_as_adaptive_from_its_text(self):
        kid, hdr, _ = self.new_draft()
        fu = self.answer(kid, hdr, "q", "a crack can happen").get_json()["next"]
        self.answer(kid, hdr, fu["question"], "too much water")
        stored = self.client.get(f"/api/drafts/{kid}", headers=hdr).get_json()["draft"]["answers"][1]
        self.assertTrue(stored["adaptive"])
        self.assertEqual(stored["topic"], "failure")

    def test_interview_completes_and_skips_count_as_answered(self):
        kid, hdr, _ = self.new_draft(craft="Metalworking")
        bank = kk.base_questions("Metalworking", "en-IN")
        nxt = None
        for q in bank:
            nxt = self.answer(kid, hdr, q, "").get_json()["next"]
        self.assertIsNone(nxt)

    def test_three_distinct_banks_of_equal_length(self):
        en = self.client.get("/api/interview/questions?craft=Metalworking&language=en-IN").get_json()
        hi = self.client.get("/api/interview/questions?craft=Metalworking&language=hi-IN").get_json()
        mr = self.client.get("/api/interview/questions?craft=Metalworking&language=mr-IN").get_json()
        self.assertEqual(len({tuple(x["questions"]) for x in (en, hi, mr)}), 3)
        self.assertEqual(len(en["questions"]), len(hi["questions"]))
        self.assertEqual(len(mr["questions"]), len(hi["questions"]))
        self.assertFalse(mr["fallback"])
        self.assertTrue(all("\u0900" <= q[0] <= "\u097f" for q in mr["questions"]))   # Devanagari

    def test_all_crafts_have_matching_marathi_questions(self):
        for craft in kk.QUESTION_BANK_HI:
            self.assertEqual(len(kk.QUESTION_BANK_MR[craft]), len(kk.QUESTION_BANK_HI[craft]), craft)
            self.assertEqual(len(kk.QUESTION_BANK_EN[craft]), len(kk.QUESTION_BANK_HI[craft]), craft)

    def test_marathi_interview_follow_up_in_marathi_from_marathi_answer(self):
        kid, hdr, _ = self.new_draft(language="mr-IN")
        bank = kk.base_questions("Traditional pottery", "mr-IN")
        d = self.answer(kid, hdr, bank[0], "आम्ही नदीकाठची माती वापरतो, पण कधी कधी तडे पडतात").get_json()["next"]
        self.assertTrue(d["adaptive"])
        self.assertEqual(d["topic"], "failure")
        self.assertEqual(d["question"], kk.FOLLOWUPS["mr"]["failure"])
        stored = self.client.get(f"/api/drafts/{kid}").get_json()["draft"]["answers"]
        self.assertEqual(len(stored), 1)
        again = self.answer(kid, hdr, d["question"], "जास्त पाणी असल्यामुळे").get_json()
        self.assertFalse(again["next"]["adaptive"])
        self.assertTrue(self.client.get(f"/api/drafts/{kid}").get_json()["draft"]["answers"][1]["adaptive"])

    def test_resume_returns_saved_state(self):
        kid, hdr, _ = self.new_draft()
        self.answer(kid, hdr, "Where do you find clay?", "From the river bank")
        r = self.client.get(f"/api/drafts/{kid}", headers=hdr).get_json()
        self.assertEqual(len(r["draft"]["answers"]), 1)
        self.assertIsNotNone(r["next"])
        self.assertNotIn("owner_hash", r["draft"])


class Persistence(Base):
    def test_retry_does_not_duplicate_answer(self):
        kid, hdr, _ = self.new_draft()
        first = self.answer(kid, hdr, "How do you prepare clay?", "I knead the clay.").get_json()
        retry = self.answer(kid, hdr, "How do you prepare clay?", "I knead the clay.").get_json()
        self.assertFalse(first["duplicate"])
        self.assertTrue(retry["duplicate"])
        self.assertEqual(retry["answer_count"], 1)

    def test_corrections_update_the_saved_answer(self):
        kid, hdr, _ = self.new_draft()
        self.answer(kid, hdr, "How do you prepare clay?", "I knead it.")
        revised = self.answer(kid, hdr, "How do you prepare clay?", "I knead it until the moisture feels even.").get_json()
        self.assertFalse(revised["duplicate"])
        self.assertEqual(revised["answer_count"], 1)
        state = self.client.get(f"/api/drafts/{kid}", headers=hdr).get_json()
        self.assertIn("moisture feels even", state["draft"]["answers"][0]["answer"])

    def test_concurrent_saves_do_not_lose_answers(self):
        kid, hdr, _ = self.new_draft()
        errors = []

        def save(i):
            try:
                c = kk.app.test_client().boot()
                c.login("artisan@example.com")
                r = c.post(f"/api/drafts/{kid}/answer", headers=hdr, json={"question": f"Question {i}", "answer": f"Answer {i}"})
                if r.status_code != 200:
                    errors.append(r.get_data(as_text=True))
            except Exception as e:  # pragma: no cover
                errors.append(repr(e))

        threads = [threading.Thread(target=save, args=(i,)) for i in range(8)]
        [t.start() for t in threads]
        [t.join() for t in threads]
        self.assertEqual(errors, [])
        state = self.client.get(f"/api/drafts/{kid}", headers=hdr).get_json()
        self.assertEqual(len(state["draft"]["answers"]), 8)

    def test_audio_is_stored_with_the_draft_and_extension_is_validated(self):
        kid, hdr, _ = self.new_draft()
        ok = self.client.post(f"/api/drafts/{kid}/audio", headers=hdr,
                              data={"audio": (io.BytesIO(b"RIFFdata"), "rec.mp4")}, content_type="multipart/form-data")
        self.assertEqual(ok.status_code, 200)
        self.assertTrue((Path(self.tmp.name) / f"{kid}.mp4").exists())
        bad = self.client.post(f"/api/drafts/{kid}/audio", headers=hdr,
                               data={"audio": (io.BytesIO(b"x"), "evil.exe")}, content_type="multipart/form-data")
        self.assertEqual(bad.status_code, 400)


class PrivacyAndOwnership(Base):
    def test_consent_is_required(self):
        r = self.client.post("/api/drafts", json={"transcript": "A story", "consent": False})
        self.assertEqual(r.status_code, 400)

    def test_anonymous_users_cannot_create_or_change_anything(self):
        kid, _, _ = self.new_draft()
        anon = self.anon()
        self.assertEqual(anon.post("/api/drafts", json={"consent": True, "transcript": "x"}).status_code, 401)
        for method, url in (("post", f"/api/drafts/{kid}/answer"), ("post", f"/api/drafts/{kid}/guide"),
                            ("post", f"/api/drafts/{kid}/approve"), ("delete", f"/api/drafts/{kid}"),
                            ("get", f"/api/drafts/{kid}"), ("post", f"/api/drafts/{kid}/enhance"),
                            ("get", "/api/me/records")):
            self.assertEqual(getattr(anon, method)(url, json={"question": "q", "answer": "a"}).status_code, 401, url)

    def test_another_signed_in_user_cannot_touch_my_draft(self):
        kid, _, _ = self.new_draft()
        other = self.new_client("other@example.com")
        for method, url in (("post", f"/api/drafts/{kid}/answer"), ("post", f"/api/drafts/{kid}/guide"),
                            ("post", f"/api/drafts/{kid}/approve"), ("delete", f"/api/drafts/{kid}"),
                            ("get", f"/api/drafts/{kid}"), ("post", f"/api/drafts/{kid}/enhance")):
            self.assertEqual(getattr(other, method)(url, json={"question": "q", "answer": "a",
                                                              "publish_consent": True}).status_code, 403, url)
        self.assertEqual(self.client.get(f"/api/drafts/{kid}").status_code, 200)

    def test_owner_can_list_only_their_own_records(self):
        kid, _, _ = self.new_draft()
        other = self.new_client("other@example.com")
        self.assertEqual([r["id"] for r in self.client.get("/api/me/records").get_json()], [kid])
        self.assertEqual(other.get("/api/me/records").get_json(), [])

    def test_approval_requires_publish_consent(self):
        kid, hdr, _ = self.new_draft()
        r = self.client.post(f"/api/drafts/{kid}/approve", headers=hdr, json={})
        self.assertEqual(r.status_code, 400)

    def test_public_endpoints_do_not_leak_private_data(self):
        kid, hdr, _ = self.new_draft(transcript="PRIVATE opening story about my family")
        self.client.post(f"/api/drafts/{kid}/audio", headers=hdr,
                         data={"audio": (io.BytesIO(b"RIFFdata"), "rec.webm")}, content_type="multipart/form-data")
        self.approve(kid, hdr, steps="Shape the clay slowly by hand.")
        for data in (self.client.get("/api/knowledge").get_json()[0], self.client.get(f"/api/knowledge/{kid}").get_json()):
            self.assertNotIn("transcript", data)
            self.assertNotIn("audio_filename", data)
            self.assertNotIn("owner_hash", data)
            self.assertNotIn("PRIVATE", str(data))
            self.assertTrue(data["has_audio"])
        audio = self.client.get(self.client.get("/api/knowledge").get_json()[0]["audio_url"])
        self.assertEqual(audio.status_code, 200)
        audio.close()

    def test_drafts_are_not_in_the_library_and_their_audio_is_not_served(self):
        kid, hdr, _ = self.new_draft()
        self.client.post(f"/api/drafts/{kid}/audio", headers=hdr,
                         data={"audio": (io.BytesIO(b"RIFFdata"), "rec.webm")}, content_type="multipart/form-data")
        self.assertEqual(self.client.get("/api/knowledge").get_json(), [])
        self.assertEqual(self.client.get(f"/media/{kid}.webm").status_code, 404)

    def test_artisan_can_withdraw_an_approved_guide_and_its_audio(self):
        kid, hdr, _ = self.new_draft()
        self.client.post(f"/api/drafts/{kid}/audio", headers=hdr,
                         data={"audio": (io.BytesIO(b"RIFFdata"), "rec.webm")}, content_type="multipart/form-data")
        self.approve(kid, hdr)
        self.assertEqual(self.anon().delete(f"/api/knowledge/{kid}").status_code, 401)
        self.assertEqual(self.new_client("other@example.com").delete(f"/api/knowledge/{kid}").status_code, 403)
        self.assertEqual(self.client.delete(f"/api/knowledge/{kid}").status_code, 200)
        self.assertEqual(self.client.get("/api/knowledge").get_json(), [])
        self.assertFalse((Path(self.tmp.name) / f"{kid}.webm").exists())

    def test_discarding_a_draft_removes_it_and_its_audio(self):
        kid, hdr, _ = self.new_draft()
        self.client.post(f"/api/drafts/{kid}/audio", headers=hdr,
                         data={"audio": (io.BytesIO(b"RIFFdata"), "rec.webm")}, content_type="multipart/form-data")
        self.assertEqual(self.client.delete(f"/api/drafts/{kid}", headers=hdr).status_code, 200)
        self.assertFalse((Path(self.tmp.name) / f"{kid}.webm").exists())
        self.assertEqual(self.client.get(f"/api/drafts/{kid}", headers=hdr).status_code, 404)

    def test_approved_records_are_immutable_to_draft_endpoints(self):
        kid, hdr, _ = self.new_draft()
        self.approve(kid, hdr)
        r = self.client.post(f"/api/drafts/{kid}/guide", headers=hdr, json={"title": "hacked", "steps": "x"})
        self.assertEqual(r.status_code, 404)


class Robustness(Base):
    def test_non_object_and_invalid_json_return_400_not_500(self):
        self.assertEqual(self.client.post("/api/drafts", data="[1,2]", content_type="application/json").status_code, 400)
        self.assertEqual(self.client.post("/api/ask", data="{bad", content_type="application/json").status_code, 400)

    def test_oversized_fields_are_rejected(self):
        kid, hdr, _ = self.new_draft()
        r = self.answer(kid, hdr, "q", "a" * (kk.MAX_ANSWER + 1))
        self.assertEqual(r.status_code, 413)
        r = self.client.post("/api/drafts", json={"consent": True, "transcript": "x" * (kk.MAX_TRANSCRIPT + 1)})
        self.assertEqual(r.status_code, 413)

    def test_wrong_types_are_rejected(self):
        r = self.client.post("/api/drafts", json={"consent": True, "transcript": ["not", "text"]})
        self.assertEqual(r.status_code, 400)

    def test_cannot_approve_an_empty_guide(self):
        kid, hdr, _ = self.new_draft()
        self.client.post(f"/api/drafts/{kid}/guide", headers=hdr, json={"title": "", "steps": ""})
        r = self.client.post(f"/api/drafts/{kid}/approve", headers=hdr, json={"publish_consent": True})
        self.assertEqual(r.status_code, 400)

    def test_health_does_not_probe_ollama(self):
        with patch("app.urllib.request.urlopen", side_effect=AssertionError("health must not wait on Ollama")):
            self.assertEqual(self.client.get("/api/health").status_code, 200)

    def test_ollama_output_is_coerced_to_text(self):
        kid, hdr, _ = self.new_draft()
        fake = {"title": "T", "materials": ["clay", "water"], "steps": ["a", "b"], "precautions": "p", "unknowns": "none"}
        import json as _json

        class Resp:
            def __enter__(self): return self
            def __exit__(self, *a): return False
            def read(self): return _json.dumps({"message": {"content": _json.dumps(fake)}}).encode()

        with patch("app.urllib.request.urlopen", return_value=Resp()):
            r = self.client.post(f"/api/drafts/{kid}/enhance", headers=hdr).get_json()
        self.assertEqual(r["mode"], "ollama_local")
        self.assertEqual(r["result"]["materials"], "clay\nwater")
        self.assertEqual(r["result"]["unknowns"], ["none"])

    def test_enhance_falls_back_when_ollama_is_down(self):
        kid, hdr, _ = self.new_draft()
        with patch("app.urllib.request.urlopen", side_effect=OSError("down")):
            r = self.client.post(f"/api/drafts/{kid}/enhance", headers=hdr).get_json()
        self.assertEqual(r["mode"], "deterministic")

    def test_security_headers_present(self):
        r = self.client.get("/")
        self.assertEqual(r.headers["X-Content-Type-Options"], "nosniff")
        self.assertIn("default-src 'self'", r.headers["Content-Security-Policy"])


class LearnerSearch(Base):
    def make_approved(self, steps, answers=()):
        kid, hdr, _ = self.new_draft()
        for q, a in answers:
            self.answer(kid, hdr, q, a)
        self.approve(kid, hdr, steps=steps)
        return kid

    def ask(self, q):
        return self.client.post("/api/ask", json={"question": q}).get_json()

    def test_finds_the_relevant_part_not_the_whole_record(self):
        self.make_approved("Knead the clay for ten minutes.\n\nDry the pots in shade, never in direct sun.\n\nFire slowly overnight.")
        a = self.ask("How should I dry the pots?")
        self.assertEqual(a["mode"], "approved_record_match")
        self.assertIn("shade", a["answer"])
        self.assertNotIn("Fire slowly", a["answer"])

    def test_unrelated_question_is_not_answered_even_with_common_words(self):
        self.make_approved("Ask the artisan before the firing. The way to the kiln is long. Get the clay ready.")
        for q in ("what is the best way to get rich quick", "who won the cricket world cup"):
            self.assertEqual(self.ask(q)["mode"], "no_match", q)

    def test_hinglish_inflections_and_devanagari(self):
        self.make_approved("Mitti ko achhi tarah gundhte hain phir chak par rakhte hain.\n\nबर्तन को छाया में सुखाते हैं।")
        self.assertEqual(self.ask("kya aap mitti gundhta hai?")["mode"], "approved_record_match")
        self.assertEqual(self.ask("बर्तन कैसे सुखाते हैं?")["mode"], "approved_record_match")

    def test_no_data_message_when_library_empty(self):
        self.assertEqual(self.ask("anything about clay")["mode"], "no_data")

    def test_library_search_is_case_insensitive_and_includes_answers(self):
        self.make_approved("Steps here.", answers=[("How do you dry pots?", "Under a Banyan tree")])
        self.assertEqual(len(self.client.get("/api/knowledge?q=BANYAN").get_json()), 1)
        self.assertEqual(len(self.client.get("/api/knowledge?q=zzz").get_json()), 0)
        self.assertEqual(len(self.client.get("/api/knowledge?q=%25").get_json()), 0)  # '%' is literal, not a wildcard


class Migration(unittest.TestCase):
    def make_old_db(self, tmp, with_token=None):
        import sqlite3
        kk.DB = Path(tmp) / "old.db"
        c = sqlite3.connect(kk.DB)
        c.execute("""CREATE TABLE knowledge(id TEXT PRIMARY KEY, craft TEXT, artisan TEXT, experience TEXT, language TEXT,
            title TEXT, materials TEXT, steps TEXT, precautions TEXT, transcript TEXT, answers_json TEXT,
            audio_filename TEXT, status TEXT, consent INTEGER, created_at TEXT, approved_at TEXT)""")
        c.execute("INSERT INTO knowledge VALUES('old','Metalworking','A','','hi-IN','T','m','s','p','tr','[]',NULL,'draft',1,'x',NULL)")
        c.commit(); c.close()

    def test_3_0_database_is_upgraded_and_legacy_rows_are_not_hijackable(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.make_old_db(tmp)
            kk._hits.clear(); kk.ALLOW_REGISTRATION = True; kk.init()
            kk.app.test_client_class = CsrfClient
            db = kk.conn()
            row = db.execute("SELECT owner_id, owner_hash FROM knowledge WHERE id='old'").fetchone()
            self.assertIsNone(row["owner_id"]); self.assertIsNone(row["owner_hash"])
            db.close()
            c = kk.app.test_client().boot(); c.register("someone@example.com")
            self.assertEqual(c.post("/api/drafts/old/approve", json={"publish_consent": True}).status_code, 403)
            self.assertEqual(c.post("/api/claim", json={"id": "old", "token": "guess"}).status_code, 403)

    def test_a_3_1_browser_token_can_be_claimed_by_an_account(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.make_old_db(tmp)
            kk._hits.clear(); kk.ALLOW_REGISTRATION = True; kk.init()
            kk.app.test_client_class = CsrfClient
            db = kk.conn()
            db.execute("UPDATE knowledge SET owner_hash=? WHERE id='old'", (kk.hash_token("secret-token"),))
            db.commit(); db.close()
            c = kk.app.test_client().boot(); c.register("someone@example.com")
            self.assertEqual(c.post("/api/claim", json={"id": "old", "token": "wrong"}).status_code, 403)
            self.assertEqual(c.post("/api/claim", json={"id": "old", "token": "secret-token"}).status_code, 200)
            self.assertEqual(c.get("/api/drafts/old").status_code, 200)
            c2 = kk.app.test_client().boot(); c2.register("second@example.com")
            self.assertEqual(c2.post("/api/claim", json={"id": "old", "token": "secret-token"}).status_code, 403)  # already owned


class Auth(Base):
    def test_register_login_logout_cycle(self):
        c = self.anon()
        self.assertIsNone(c.get("/api/auth/me").get_json()["user"])
        r = c.register("new@example.com", "New Person")
        self.assertEqual(r.status_code, 201)
        me = c.get("/api/auth/me").get_json()["user"]
        self.assertEqual((me["email"], me["name"], me["role"]), ("new@example.com", "New Person", "artisan"))
        self.assertNotIn("password", str(r.get_json()))
        c.csrf = c.post("/api/auth/logout").get_json()["csrf"]       # logout rotates the CSRF token
        self.assertIsNone(c.get("/api/auth/me").get_json()["user"])
        self.assertEqual(c.post("/api/auth/login", json={"email": "NEW@example.com", "password": PASSWORD}).status_code, 200)

    def test_passwords_are_hashed_and_policy_enforced(self):
        db = kk.conn()
        stored = db.execute("SELECT password_hash FROM users WHERE email='artisan@example.com'").fetchone()[0]
        db.close()
        self.assertNotIn(PASSWORD, stored)
        self.assertTrue(stored.startswith(("scrypt:", "pbkdf2:")))
        c = self.anon()
        self.assertEqual(c.register("short@example.com", password="tooshort").status_code, 400)
        self.assertEqual(c.register("not-an-email").status_code, 400)
        self.assertEqual(c.post("/api/auth/register", json={"email": "x@example.com", "password": ["a"]}).status_code, 400)

    def test_duplicate_email_and_wrong_password(self):
        self.assertEqual(self.anon().register("Artisan@Example.com").status_code, 409)
        c = self.anon()
        self.assertEqual(c.login("artisan@example.com", "wrong password!!").status_code, 401)
        self.assertEqual(c.login("nobody@example.com").status_code, 401)
        a = c.login("artisan@example.com", "wrong password!!").get_json()["error"]
        b = c.login("nobody@example.com").get_json()["error"]
        self.assertEqual(a, b)                      # no account enumeration

    def test_login_is_throttled_per_account(self):
        codes = [self.anon().login("artisan@example.com", "bad password!!").status_code for _ in range(10)]
        self.assertIn(429, codes)
        self.assertEqual(self.anon().login("artisan@example.com").status_code, 429)  # even the right password is held back

    def test_csrf_is_required_on_every_state_changing_call(self):
        raw = kk.app.test_client()                  # no CSRF header, no session token
        self.assertEqual(raw.post("/api/auth/login", json={"email": "artisan@example.com", "password": PASSWORD}).status_code, 403)
        c = self.client
        good = c.csrf
        c.csrf = "forged"
        self.assertEqual(c.post("/api/drafts", json={"consent": True, "transcript": "x"}).status_code, 403)
        self.assertEqual(c.delete("/api/drafts/whatever").status_code, 403)
        c.csrf = good
        self.assertEqual(c.post("/api/drafts", json={"consent": True, "transcript": "x"}).status_code, 201)

    def test_session_is_rotated_on_login_and_cookie_flags(self):
        c = self.anon()
        before = c.csrf
        c.register("rot@example.com")
        self.assertNotEqual(before, c.csrf)
        cookie = [h for h in c.get("/api/auth/me").headers.getlist("Set-Cookie")] or []
        r = c.post("/api/auth/logout")
        flags = " ".join(r.headers.getlist("Set-Cookie")).lower()
        self.assertIn("httponly", flags); self.assertIn("samesite=lax", flags)

    def test_registration_can_be_closed(self):
        kk.ALLOW_REGISTRATION = False
        self.assertEqual(self.anon().register("late@example.com").status_code, 403)
        self.assertEqual(self.anon().login("artisan@example.com").status_code, 200)   # existing users unaffected

    def test_change_password(self):
        c = self.client
        self.assertEqual(c.post("/api/auth/password", json={"current": "nope nope nope", "new": "brand new password"}).status_code, 403)
        self.assertEqual(c.post("/api/auth/password", json={"current": PASSWORD, "new": "short"}).status_code, 400)
        self.assertEqual(c.post("/api/auth/password", json={"current": PASSWORD, "new": "brand new password"}).status_code, 200)
        self.assertEqual(self.anon().login("artisan@example.com").status_code, 401)
        self.assertEqual(self.anon().login("artisan@example.com", "brand new password").status_code, 200)


def token_from(msg, kind):
    body = msg.get_body(preferencelist=("plain",)).get_content()
    m = re.search(r"\?%s=([A-Za-z0-9_\-]+)" % kind, body)
    assert m, body
    return m.group(1)


class EmailVerification(Base):
    def test_registration_sends_a_verification_email_with_a_single_use_link(self):
        c = self.anon(); r = c.register("v@example.com", "Vee")
        self.assertTrue(r.get_json()["verification_sent"])
        self.assertFalse(r.get_json()["user"]["email_verified"])
        msg = self.mail[-1]
        self.assertEqual(msg["To"], "v@example.com")
        self.assertIn("/?verify=", msg.get_body(preferencelist=("html",)).get_content())     # HTML part has the button
        token = token_from(msg, "verify")
        self.assertEqual(c.post("/api/auth/verify", json={"token": token}).status_code, 200)
        self.assertTrue(c.get("/api/auth/me").get_json()["user"]["email_verified"])
        self.assertEqual(c.post("/api/auth/verify", json={"token": token}).status_code, 400)    # single use

    def test_bad_and_expired_tokens_are_rejected(self):
        c = self.anon(); c.register("v@example.com")
        self.assertEqual(c.post("/api/auth/verify", json={"token": "nonsense"}).status_code, 400)
        self.assertEqual(c.post("/api/auth/verify", json={"token": ["x"]}).status_code, 400)
        token = token_from(self.mail[-1], "verify")
        db = kk.conn(); db.execute("UPDATE auth_tokens SET expires_at='2000-01-01T00:00:00+00:00'"); db.commit(); db.close()
        self.assertEqual(c.post("/api/auth/verify", json={"token": token}).status_code, 400)

    def test_tokens_are_stored_hashed(self):
        c = self.anon(); c.register("v@example.com")
        token = token_from(self.mail[-1], "verify")
        db = kk.conn(); rows = [r[0] for r in db.execute("SELECT token_hash FROM auth_tokens")]; db.close()
        self.assertNotIn(token, rows)
        self.assertEqual(len(rows[0]), 64)

    def test_resend_replaces_the_old_link_and_is_rate_limited(self):
        c = self.anon(); c.register("v@example.com")
        first = token_from(self.mail[-1], "verify")
        self.assertEqual(c.post("/api/auth/resend").status_code, 200)
        second = token_from(self.mail[-1], "verify")
        self.assertNotEqual(first, second)
        self.assertEqual(c.post("/api/auth/verify", json={"token": first}).status_code, 400)   # superseded
        self.assertEqual(c.post("/api/auth/verify", json={"token": second}).status_code, 200)
        self.assertTrue(c.post("/api/auth/resend").get_json()["already_verified"])
        d = self.anon(); d.register("w@example.com")
        codes = [d.post("/api/auth/resend").status_code for _ in range(5)]
        self.assertIn(429, codes)

    def test_unverified_users_cannot_publish_when_verification_is_required(self):
        kk.REQUIRE_VERIFIED = True
        c = self.anon(); c.register("v@example.com")
        kid = c.post("/api/drafts", json={"consent": True, "transcript": "story", "language": "en-IN"}).get_json()["id"]
        c.post(f"/api/drafts/{kid}/guide", json={"title": "T", "steps": "S"})
        blocked = c.post(f"/api/drafts/{kid}/approve", json={"publish_consent": True})
        self.assertEqual(blocked.status_code, 403)
        self.assertIn("confirm your email", blocked.get_json()["error"])
        c.post("/api/auth/verify", json={"token": token_from(self.mail[-1], "verify")})
        self.assertEqual(c.post(f"/api/drafts/{kid}/approve", json={"publish_consent": True}).status_code, 200)

    def test_drafting_is_allowed_before_verification(self):
        kk.REQUIRE_VERIFIED = True
        c = self.anon(); c.register("v@example.com")
        self.assertEqual(c.post("/api/drafts", json={"consent": True, "transcript": "story"}).status_code, 201)

    def test_email_failure_never_breaks_registration(self):
        def boom(msg): raise OSError("smtp down")
        kk._deliver = boom
        self.assertEqual(self.anon().register("v@example.com").status_code, 201)

    def test_links_never_use_the_request_host_header_when_real_email_is_on(self):
        kk.MAIL_ENABLED = True; kk.APP_BASE_URL = "https://kaushalkatha.example"
        c = kk.app.test_client()
        evil = "http://evil.attacker.test"                 # every request, including the CSRF bootstrap, uses the forged host
        c.csrf = c.get("/api/auth/me", base_url=evil).get_json()["csrf"]
        r = c.post("/api/auth/register", json={"email": "p@example.com", "password": PASSWORD, "name": "P"}, base_url=evil)
        self.assertEqual(r.status_code, 201)
        body = self.mail[-1].get_body(preferencelist=("plain",)).get_content()
        self.assertIn("https://kaushalkatha.example/?verify=", body)
        self.assertNotIn("evil.attacker", body)

    def test_real_email_without_app_base_url_sends_nothing_rather_than_trusting_the_host(self):
        kk.MAIL_ENABLED = True; kk.APP_BASE_URL = ""
        n = len(self.mail)
        r = self.anon().register("p@example.com")
        self.assertEqual(r.status_code, 201)
        self.assertFalse(r.get_json()["verification_sent"])
        self.assertEqual(len(self.mail), n)

    def test_local_mode_writes_to_the_outbox(self):
        from email.message import EmailMessage
        kk.OUTBOX = Path(self.tmp.name) / "outbox"
        kk.MAIL_ENABLED = False
        msg = EmailMessage(); msg["To"], msg["From"], msg["Subject"] = "a@b.test", "x@y.test", "hi"; msg.set_content("hello")
        REAL_DELIVER(msg)
        files = list(kk.OUTBOX.glob("*.eml"))
        self.assertEqual(len(files), 1)
        self.assertIn(b"hello", files[0].read_bytes())

    def test_smtp_settings_are_used_when_configured(self):
        from email.message import EmailMessage
        from unittest.mock import MagicMock
        kk.MAIL_ENABLED = True; kk.SMTP_HOST = "smtp.example.test"; kk.SMTP_PORT = 587; kk.SMTP_SECURITY = "starttls"
        kk.SMTP_USER = "user"; kk.SMTP_PASSWORD = "pw"
        server = MagicMock(); server.__enter__.return_value = server
        with patch("app.smtplib.SMTP", return_value=server) as smtp:
            msg = EmailMessage(); msg["To"], msg["From"], msg["Subject"] = "a@b.test", "x@y.test", "hi"; msg.set_content("hello")
            REAL_DELIVER(msg)
        smtp.assert_called_once_with("smtp.example.test", 587, timeout=20)
        server.starttls.assert_called_once()
        server.login.assert_called_once_with("user", "pw")
        server.send_message.assert_called_once_with(msg)


class PasswordReset(Base):
    def test_forgot_password_does_not_reveal_whether_an_account_exists(self):
        n = len(self.mail)
        known = self.anon().post("/api/auth/forgot", json={"email": "artisan@example.com"})
        unknown = self.anon().post("/api/auth/forgot", json={"email": "ghost@example.com"})
        self.assertEqual(known.status_code, unknown.status_code)
        self.assertEqual(known.get_json(), unknown.get_json())
        self.assertEqual(len(self.mail), n + 1)             # only the real account was emailed
        self.assertEqual(self.mail[-1]["To"], "artisan@example.com")

    def test_full_reset_flow(self):
        c = self.anon()
        c.post("/api/auth/forgot", json={"email": "ARTISAN@example.com"})
        token = token_from(self.mail[-1], "reset")
        self.assertEqual(c.post("/api/auth/reset", json={"token": token, "password": "short"}).status_code, 400)
        ok = c.post("/api/auth/reset", json={"token": token, "password": "a brand new passphrase"})
        self.assertEqual(ok.status_code, 200, "a weak password must not burn the link")
        c.csrf = ok.get_json()["csrf"]                                       # the reset rotates the session's CSRF token
        self.assertEqual(c.post("/api/auth/reset", json={"token": token, "password": "another brand new one"}).status_code, 400)   # single use
        self.assertEqual(self.anon().login("artisan@example.com").status_code, 401)           # old password dead
        self.assertEqual(self.anon().login("artisan@example.com", "a brand new passphrase").status_code, 200)

    def test_reset_signs_out_every_existing_session(self):
        self.assertIsNotNone(self.client.get("/api/auth/me").get_json()["user"])
        a = self.anon(); a.post("/api/auth/forgot", json={"email": "artisan@example.com"})
        a.post("/api/auth/reset", json={"token": token_from(self.mail[-1], "reset"), "password": "a brand new passphrase"})
        self.assertIsNone(self.client.get("/api/auth/me").get_json()["user"])                # old browser is logged out
        self.assertEqual(self.client.get("/api/me/records").status_code, 401)

    def test_changing_password_signs_out_other_devices_but_not_this_one(self):
        other = self.anon(); other.login("artisan@example.com")
        self.assertEqual(self.client.post("/api/auth/password", json={"current": PASSWORD, "new": "a brand new passphrase"}).status_code, 200)
        self.assertIsNotNone(self.client.get("/api/auth/me").get_json()["user"])
        self.assertIsNone(other.get("/api/auth/me").get_json()["user"])

    def test_a_newer_reset_link_replaces_the_older_one(self):
        c = self.anon()
        c.post("/api/auth/forgot", json={"email": "artisan@example.com"}); first = token_from(self.mail[-1], "reset")
        c.post("/api/auth/forgot", json={"email": "artisan@example.com"}); second = token_from(self.mail[-1], "reset")
        self.assertEqual(c.post("/api/auth/reset", json={"token": first, "password": "a brand new passphrase"}).status_code, 400)
        self.assertEqual(c.post("/api/auth/reset", json={"token": second, "password": "a brand new passphrase"}).status_code, 200)

    def test_expired_and_forged_reset_tokens_fail(self):
        c = self.anon()
        c.post("/api/auth/forgot", json={"email": "artisan@example.com"}); token = token_from(self.mail[-1], "reset")
        self.assertEqual(c.post("/api/auth/reset", json={"token": "forged", "password": "a brand new passphrase"}).status_code, 400)
        db = kk.conn(); db.execute("UPDATE auth_tokens SET expires_at='2000-01-01T00:00:00+00:00'"); db.commit(); db.close()
        self.assertEqual(c.post("/api/auth/reset", json={"token": token, "password": "a brand new passphrase"}).status_code, 400)

    def test_a_verify_token_cannot_be_used_to_reset_a_password(self):
        c = self.anon(); c.register("v@example.com")
        token = token_from(self.mail[-1], "verify")
        self.assertEqual(c.post("/api/auth/reset", json={"token": token, "password": "a brand new passphrase"}).status_code, 400)

    def test_resetting_also_confirms_the_email(self):
        c = self.anon(); c.register("v@example.com")
        c.post("/api/auth/forgot", json={"email": "v@example.com"})
        c.post("/api/auth/reset", json={"token": token_from(self.mail[-1], "reset"), "password": "a brand new passphrase"})
        d = self.anon(); d.login("v@example.com", "a brand new passphrase")
        self.assertTrue(d.get("/api/auth/me").get_json()["user"]["email_verified"])

    def test_forgot_is_rate_limited_per_account_without_leaking_existence(self):
        codes = [self.anon().post("/api/auth/forgot", json={"email": "artisan@example.com"}).status_code for _ in range(5)]
        self.assertIn(429, codes)


class ProgressAndSnippets(Base):
    def test_progress_grows_with_answers_and_never_shrinks_below_done(self):
        kid, hdr, data = self.new_draft()
        self.assertEqual(data["progress"], {"done": 0, "total": len(kk.base_questions("Traditional pottery", "en-IN"))})
        r = self.answer(kid, hdr, "q", "a crack can happen").get_json()           # triggers a follow-up
        self.assertEqual(r["progress"]["done"], 1)
        self.assertEqual(r["progress"]["total"], len(kk.base_questions("Traditional pottery", "en-IN")) + 1)
        self.assertGreaterEqual(r["progress"]["total"], r["progress"]["done"])

    def test_ask_returns_structured_snippets_with_sources(self):
        kid, hdr, _ = self.new_draft()
        self.answer(kid, hdr, "How do you dry pots?", "Slowly, in the shade")
        self.approve(kid, hdr, steps="Dry the pots in shade.")
        r = self.client.post("/api/ask", json={"question": "How should I dry the pots?"}).get_json()
        self.assertEqual(r["mode"], "approved_record_match")
        self.assertTrue(r["snippets"])
        snip = r["snippets"][0]
        for key in ("kind", "text", "artisan", "guide_id", "guide_title"):
            self.assertIn(key, snip)
        self.assertEqual(r["sources"][0]["id"], snip["guide_id"])
        self.assertIn("shade", r["answer"])                                       # the plain-text field is still there


class AdminRole(Base):
    def test_only_configured_emails_become_admin(self):
        admin = self.new_client("admin@example.com", "Boss")
        self.assertEqual(admin.get("/api/auth/me").get_json()["user"]["role"], "admin")
        self.assertEqual(self.client.get("/api/auth/me").get_json()["user"]["role"], "artisan")

    def test_admin_endpoints_are_admin_only(self):
        admin = self.new_client("admin@example.com")
        for url in ("/api/admin/records", "/api/admin/audit"):
            self.assertEqual(self.anon().get(url).status_code, 401)
            self.assertEqual(self.client.get(url).status_code, 403)
            self.assertEqual(admin.get(url).status_code, 200)

    def test_admin_sees_metadata_not_private_content_and_can_remove_a_published_guide(self):
        kid, hdr, _ = self.new_draft(transcript="PRIVATE story")
        admin = self.new_client("admin@example.com")
        listing = admin.get("/api/admin/records").get_json()
        self.assertEqual(listing[0]["owner_email"], "artisan@example.com")
        self.assertNotIn("PRIVATE", str(listing))
        self.assertEqual(admin.get(f"/api/drafts/{kid}").status_code, 403)         # cannot read a private draft
        self.assertEqual(admin.delete(f"/api/drafts/{kid}").status_code, 403)       # cannot discard it either
        self.approve(kid, hdr)
        guide = admin.get(f"/api/knowledge/{kid}").get_json()
        self.assertTrue(guide["can_manage"])
        self.assertEqual(admin.delete(f"/api/knowledge/{kid}").status_code, 200)    # moderation
        actions = [a["action"] for a in admin.get("/api/admin/audit").get_json()]
        self.assertIn("withdrawn_by_admin", actions)

    def test_audit_trail_records_key_events(self):
        kid, hdr, _ = self.new_draft(); self.approve(kid, hdr); self.client.delete(f"/api/knowledge/{kid}")
        actions = [a["action"] for a in self.new_client("admin@example.com").get("/api/admin/audit").get_json()]
        for expected in ("registered", "draft_created", "approved", "withdrawn"):
            self.assertIn(expected, actions)

    def test_can_manage_hint_is_true_only_for_owner(self):
        kid, hdr, _ = self.new_draft(); self.approve(kid, hdr)
        self.assertTrue(self.client.get("/api/knowledge").get_json()[0]["can_manage"])
        self.assertFalse(self.new_client("other@example.com").get("/api/knowledge").get_json()[0]["can_manage"])
        self.assertFalse(self.anon().get("/api/knowledge").get_json()[0]["can_manage"])


if __name__ == "__main__":
    unittest.main()
