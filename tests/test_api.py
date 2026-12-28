import unittest
import json
import os
import tempfile
from unittest.mock import patch

from fastapi.testclient import TestClient

from api import main
from api.agent import _safe_math
from security import hash_password
from yn12_core import clean_inline_math as _clean_inline_math, run_ollama_tool_loop, save_memory_in_vault, search_chats_in_vault, render_latex_png, build_pdf_bytes, _normalise_math_delimiters


class WebsiteAuthApiTests(unittest.TestCase):
    def setUp(self):
        main.LOGIN_OTP_CHALLENGES.clear()
        main.LOGIN_OTP_REQUESTS.clear()
        self.root = {"users": {}}
        self.load_patch = patch.object(main, "load_root_vault", side_effect=lambda: self.root)
        self.save_patch = patch.object(main, "save_root_vault", side_effect=lambda value: None)
        self.load_patch.start()
        self.save_patch.start()
        self.client = TestClient(main.app)

    def tearDown(self):
        self.client.close()
        self.load_patch.stop()
        self.save_patch.stop()

    def test_health_is_public(self):
        response = self.client.get("/api/health")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["status"], "ok")

    def test_signup_login_and_me(self):
        response = self.client.post("/api/auth/signup", json={
            "name": "Test User",
            "email": "test@example.com",
            "password": "a sufficiently long password",
        })
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.json()["ok"])
        self.assertIn("test@example.com", self.root["users"])

        me = self.client.get("/api/me")
        self.assertEqual(me.status_code, 200)
        self.assertEqual(me.json()["name"], "Test User")

        self.client.post("/api/auth/logout")
        self.assertEqual(self.client.get("/api/me").status_code, 401)

        sent_codes = []
        with patch.object(main, "_env", return_value="configured"), patch.object(main, "send_login_otp", side_effect=lambda name, email, config, code: (sent_codes.append(code) or True, "sent")):
            login = self.client.post("/api/auth/login", json={
                "email": "test@example.com",
                "password": "a sufficiently long password",
            })
        self.assertEqual(login.status_code, 200)
        self.assertTrue(login.json()["otp_required"])
        self.assertEqual(self.client.get("/api/me").status_code, 401)
        verified = self.client.post("/api/auth/verify-otp", json={
            "challenge_id": login.json()["challenge_id"], "code": sent_codes[0],
        })
        self.assertEqual(verified.status_code, 200)
        self.assertEqual(self.client.get("/api/me").status_code, 200)

    def test_signup_rejects_duplicate_and_short_password(self):
        payload = {
            "name": "Test User",
            "email": "test@example.com",
            "password": "a sufficiently long password",
        }
        self.assertEqual(self.client.post("/api/auth/signup", json=payload).status_code, 200)
        self.assertEqual(self.client.post("/api/auth/signup", json=payload).status_code, 409)
        payload["email"] = "other@example.com"
        payload["password"] = "short"
        self.assertEqual(self.client.post("/api/auth/signup", json=payload).status_code, 422)

    def test_user_vault_is_private_and_memories_persist(self):
        self.client.post("/api/auth/signup", json={
            "name": "Test User",
            "email": "test@example.com",
            "password": "a sufficiently long password",
        })
        added = self.client.post("/api/memories", json={"fact": "Prefers concise answers"})
        self.assertEqual(added.status_code, 200)
        self.assertEqual(added.json()["memories"], ["Prefers concise answers"])
        self.assertEqual(self.client.get("/api/vault").json()["memories"], ["Prefers concise answers"])

    def test_saved_chats_round_trip_and_delete(self):
        self.client.post("/api/auth/signup", json={
            "name": "Test User",
            "email": "test@example.com",
            "password": "a sufficiently long password",
        })
        saved = self.client.post("/api/chats/chat_test_1", json={
            "messages": [
                {"role": "user", "content": "Hello YN-12", "images": [], "videos": []},
                {"role": "assistant", "content": "Hello!", "tools": [], "images": [], "videos": []},
            ],
            "slate_title": "Notes",
            "slate_content": "# Notes",
        })
        self.assertEqual(saved.status_code, 200)
        self.assertEqual(saved.json()["title"], "Hello YN-12")
        loaded = self.client.get("/api/chats/chat_test_1")
        self.assertEqual(loaded.status_code, 200)
        self.assertEqual(loaded.json()["slate_content"], "# Notes")
        self.assertEqual(self.client.delete("/api/chats/chat_test_1").status_code, 200)
        self.assertEqual(self.client.get("/api/chats/chat_test_1").status_code, 404)

    def test_agent_math_tool_rejects_python_execution(self):
        self.assertEqual(_safe_math("2 + 3 * 4"), "14")
        self.assertIn("only basic arithmetic", _safe_math("__import__('os').system('whoami')").lower())
        self.assertIn("exponent is too large", _safe_math("2 ** 1000"))

    def test_latex_cleanup(self):
        self.assertEqual(_clean_inline_math("$" + chr(92) + "alpha + " + chr(92) + "beta$"), "α + β")

    def test_latex_renderer_handles_common_math_and_matrices(self):
        expressions = [
            r"\frac{a+b}{c}", r"\sqrt{x^2+y^2}",
            r"\int_0^\infty e^{-x}\,dx",
            r"\sum_{i=1}^{n} i", r"\mathrm{NaCl} \rightarrow \mathrm{Na^+}+\mathrm{Cl^-}",
            r"\begin{bmatrix}a&b\\c&d\end{bmatrix}",
            r"\begin{cases}x^2,&x>0\\-x,&x\leq0\end{cases}",
        ]
        for expression in expressions:
            with self.subTest(expression=expression):
                path = tempfile.NamedTemporaryFile(suffix=".png", delete=False).name
                try:
                    self.assertTrue(render_latex_png(expression, path))
                    self.assertGreater(os.path.getsize(path), 100)
                finally:
                    if os.path.exists(path):
                        os.remove(path)

    def test_pdf_accepts_latex_delimiters_and_unicode_symbols(self):
        source = (
            "## Formulae and symbols\n"
            "Inline: \\(E=mc^2\\), Greek: α β γ Δ θ λ Ω, "
            "arrows: → ⇒, signs: ≤ ≥ ≠ × ± ∞, degree: 30°.\n\n"
            "\\[\\frac{1}{2}mv^2 = \\int F\\,dx\\]\n\n"
            "$\\begin{pmatrix}a&b\\\\c&d\\end{pmatrix}$\n"
        )
        normalized = _normalise_math_delimiters(source)
        self.assertIn("$E=mc^2$", normalized)
        self.assertIn("$", normalized)
        pdf_bytes = build_pdf_bytes("Unicode + LaTeX test", source)
        self.assertTrue(pdf_bytes.startswith(b"%PDF"))
        self.assertGreater(len(pdf_bytes), 1500)

    def test_shared_ollama_tool_loop_runs_tool_and_returns_final_message(self):
        class FakeResponse:
            def __init__(self, payload):
                self.payload = payload
            def __enter__(self):
                return self
            def __exit__(self, *args):
                return False
            def read(self):
                return json.dumps(self.payload).encode("utf-8")

        responses = [
            FakeResponse({"message": {"role": "assistant", "tool_calls": [
                {"function": {"name": "echo_tool", "arguments": {"value": "hello"}}}
            ]}}),
            FakeResponse({"message": {"role": "assistant", "content": "finished"}}),
        ]
        messages = [{"role": "user", "content": "use the tool"}]
        with patch("yn12_core.urllib.request.urlopen", side_effect=responses):
            result_messages, final = run_ollama_tool_loop(
                messages, "test-model", "http://127.0.0.1:11434", "",
                [{"type": "function"}],
                lambda name, args: f"{name}:{args['value']}",
            )
        self.assertEqual(final["content"], "finished")
        self.assertEqual(result_messages[-2]["content"], "echo_tool:hello")

    def test_shared_ollama_loop_requires_https_for_remote_api_key(self):
        with self.assertRaisesRegex(ValueError, "HTTPS"):
            run_ollama_tool_loop([], "model", "http://example.com:11434", "secret", [], lambda n, a: "")

    def test_shared_memory_helpers_update_and_search_vault(self):
        vault = {"memories": [], "chats": {
            "old": {"title": "Physics notes", "updated": "today", "messages": [
                {"role": "user", "content": "Ray optics"}
            ]}
        }}
        self.assertIn("Remembered", save_memory_in_vault(vault, "Prefers worked examples"))
        self.assertEqual(vault["memories"], ["Prefers worked examples"])
        self.assertIn("Ray optics", search_chats_in_vault(vault, "current", "ray"))

    def test_chat_requires_login(self):
        response = self.client.post("/api/chat", json={
            "chat_id": "chat_test",
            "prompt": "Hello",
            "mode": "chat",
            "attachments": [],
        })
        self.assertEqual(response.status_code, 401)

    def test_chat_calls_agent_and_persists_result(self):
        self.client.post("/api/auth/signup", json={
            "name": "Test User",
            "email": "test@example.com",
            "password": "a sufficiently long password",
        })

        class FakeAgent:
            def __init__(self, root, email, chat_id, messages, slate_title, slate_content):
                self.messages = list(messages)
                self.vault = root["users"][email].setdefault("vault", {"memories": [], "chats": {}})
            def run(self, prompt, attachments):
                self.messages.extend([
                    {"role": "user", "content": prompt, "images": []},
                    {"role": "assistant", "content": "Hello from YN-12", "tools": [], "images": [], "videos": []},
                ])
                return {
                    "reply": "Hello from YN-12",
                    "tools": [],
                    "images": [],
                    "videos": [],
                    "slate_title": "Untitled Document",
                    "slate_content": "",
                    "messages": self.messages,
                }

        with patch.object(main, "YN12Agent", FakeAgent):
            response = self.client.post("/api/chat", json={
                "chat_id": "chat_test",
                "prompt": "Hello",
                "mode": "chat",
                "attachments": [],
            })
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["reply"], "Hello from YN-12")
        self.assertIn("chat_test", self.root["users"]["test@example.com"]["vault"]["chats"])

    def test_slate_update_and_export(self):
        self.client.post("/api/auth/signup", json={
            "name": "Test User",
            "email": "test@example.com",
            "password": "a sufficiently long password",
        })
        saved = self.client.post("/api/chats/slate_test", json={
            "messages": [{"role": "user", "content": "Create notes", "images": [], "videos": []}],
            "slate_title": "Notes",
            "slate_content": "# Notes\\n\\nA formula: $E=mc^2$",
        })
        self.assertEqual(saved.status_code, 200)
        pdf = self.client.get("/api/slate/slate_test/pdf")
        self.assertEqual(pdf.status_code, 200)
        self.assertEqual(pdf.headers["content-type"], "application/pdf")
        self.assertTrue(pdf.content.startswith(b"%PDF-"))
        docx = self.client.get("/api/slate/slate_test/docx")
        self.assertEqual(docx.status_code, 200)
        self.assertEqual(
            docx.headers["content-type"],
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        )
        import io
        import zipfile
        with zipfile.ZipFile(io.BytesIO(docx.content)) as archive:
            self.assertIn("word/document.xml", archive.namelist())
            document_xml = archive.read("word/document.xml")
            self.assertIn(b"Notes", document_xml)
            self.assertIn(b"<m:oMath>", document_xml)
            self.assertIn(b"<m:t>E</m:t>", document_xml)
            self.assertIn(b"<m:t>c</m:t>", document_xml)

    def test_python_and_website_workspace_persistence(self):
        self.client.post("/api/auth/signup", json={
            "name": "Test User",
            "email": "test@example.com",
            "password": "a sufficiently long password",
        })
        response = self.client.put("/api/workspaces/chat_code", json={
            "kind": "python",
            "code": "print('hello')",
        })
        self.assertEqual(response.status_code, 200)
        loaded = self.client.get("/api/workspaces/chat_code")
        self.assertEqual(loaded.json(), {"kind": "python", "code": "print('hello')"})

    def test_background_job_is_private_to_owner(self):
        self.client.post("/api/auth/signup", json={
            "name": "Test User",
            "email": "test@example.com",
            "password": "a sufficiently long password",
        })
        with patch.object(main, "chat", return_value={"reply": "finished"}):
            queued = self.client.post("/api/chat/jobs", json={
                "chat_id": "chat_job",
                "prompt": "Hello",
                "mode": "chat",
                "attachments": [],
            })
        self.assertEqual(queued.status_code, 202)
        job_id = queued.json()["job_id"]
        import time
        for _ in range(30):
            status = self.client.get("/api/jobs/" + job_id)
            if status.json()["status"] == "completed":
                break
            time.sleep(0.02)
        self.assertEqual(status.json()["status"], "completed")
        self.assertEqual(status.json()["result"]["reply"], "finished")

    def test_successful_login_sends_notification_email(self):
        self.root["users"]["test@example.com"] = {
            "name": "Test User",
            "password": hash_password("a sufficiently long password"),
            "vault": {"memories": [], "chats": {}},
        }
        issued = []
        with patch.object(main, "_env", return_value="configured"), patch.object(main, "send_login_otp", side_effect=lambda name, email, config, code: (issued.append(code) or True, "sent")), patch.object(main, "_send_login_email", return_value=True) as send_email:
            response = self.client.post("/api/auth/login", json={
                "email": "test@example.com",
                "password": "a sufficiently long password",
            })
            self.assertEqual(self.client.get("/api/me").status_code, 401)
            verified = self.client.post("/api/auth/verify-otp", json={
                "challenge_id": response.json()["challenge_id"], "code": issued[0],
            })
        self.assertEqual(response.status_code, 200)
        self.assertEqual(verified.status_code, 200)
        self.assertTrue(verified.json()["login_email_sent"])
        send_email.assert_called_once_with("Test User", "test@example.com")


    def test_login_rejects_wrong_otp_without_authenticating(self):
        self.root["users"]["test@example.com"] = {
            "name": "Test User",
            "password": hash_password("a sufficiently long password"),
            "vault": {"memories": [], "chats": {}},
        }
        with patch.object(main, "_env", return_value="configured"), patch.object(main, "send_login_otp", return_value=(True, "sent")):
            login = self.client.post("/api/auth/login", json={
                "email": "test@example.com", "password": "a sufficiently long password",
            })
        rejected = self.client.post("/api/auth/verify-otp", json={
            "challenge_id": login.json()["challenge_id"], "code": "000000",
        })
        self.assertEqual(rejected.status_code, 400)
        self.assertEqual(self.client.get("/api/me").status_code, 401)

    def test_login_upgrades_legacy_sha256_hash(self):
        import hashlib
        self.root["users"]["legacy@example.com"] = {
            "name": "Legacy",
            "password": hashlib.sha256(b"old-password").hexdigest(),
            "vault": {"memories": [], "chats": {}},
        }
        issued = []
        with patch.object(main, "_env", return_value="configured"), patch.object(main, "send_login_otp", side_effect=lambda name, email, config, code: (issued.append(code) or True, "sent")):
            response = self.client.post("/api/auth/login", json={
                "email": "legacy@example.com",
                "password": "old-password",
            })
            verified = self.client.post("/api/auth/verify-otp", json={
                "challenge_id": response.json()["challenge_id"], "code": issued[0],
            })
        self.assertEqual(response.status_code, 200)
        self.assertEqual(verified.status_code, 200)
        self.assertTrue(self.root["users"]["legacy@example.com"]["password"].startswith("pbkdf2_sha256$"))


if __name__ == "__main__":
    unittest.main()
