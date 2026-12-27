import hashlib
import unittest

from security import hash_password, verify_password


class PasswordSecurityTests(unittest.TestCase):
    def test_hash_is_salted_and_not_plain_sha256(self):
        first = hash_password("correct horse battery staple")
        second = hash_password("correct horse battery staple")
        self.assertNotEqual(first, second)
        self.assertTrue(first.startswith("pbkdf2_sha256$"))
        self.assertNotEqual(first, hashlib.sha256(b"correct horse battery staple").hexdigest())

    def test_new_hash_verifies(self):
        hashed = hash_password("a sufficiently long password")
        self.assertEqual(verify_password("a sufficiently long password", hashed), (True, False))
        self.assertEqual(verify_password("wrong password", hashed), (False, False))

    def test_legacy_hash_is_upgraded_on_login(self):
        legacy = hashlib.sha256(b"old-password").hexdigest()
        self.assertEqual(verify_password("old-password", legacy), (True, True))
        self.assertEqual(verify_password("not-it", legacy), (False, False))

    def test_malformed_hash_fails_closed(self):
        self.assertEqual(verify_password("anything", "pbkdf2_sha256$bad"), (False, False))


if __name__ == "__main__":
    unittest.main()
