import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

from api import main


class WebsiteAuthApiTests(unittest.TestCase):
    def setUp(self):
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

        login = self.client.post("/api/auth/login", json={
            "email": "test@example.com",
            "password": "a sufficiently long password",
        })
        self.assertEqual(login.status_code, 200)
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

    def test_login_upgrades_legacy_sha256_hash(self):
        import hashlib
        self.root["users"]["legacy@example.com"] = {
            "name": "Legacy",
            "password": hashlib.sha256(b"old-password").hexdigest(),
            "vault": {"memories": [], "chats": {}},
        }
        response = self.client.post("/api/auth/login", json={
            "email": "legacy@example.com",
            "password": "old-password",
        })
        self.assertEqual(response.status_code, 200)
        self.assertTrue(self.root["users"]["legacy@example.com"]["password"].startswith("pbkdf2_sha256$"))


if __name__ == "__main__":
    unittest.main()
