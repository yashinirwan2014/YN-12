"""Password hashing helpers for YN-12. New passwords use PBKDF2-HMAC-SHA256 with a random salt."""
import hashlib
import hmac
import secrets

_ITERATIONS = 310_000
_PREFIX = "pbkdf2_sha256"

def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, _ITERATIONS)
    return "{}${}${}${}".format(_PREFIX, _ITERATIONS, salt.hex(), digest.hex())

def verify_password(password: str, stored_hash: str) -> tuple[bool, bool]:
    """Return (is_valid, should_upgrade_legacy_hash)."""
    if not stored_hash:
        return False, False
    if stored_hash.startswith(_PREFIX + "$"):
        try:
            _, iterations, salt_hex, digest_hex = stored_hash.split("$", 3)
            iterations_int = int(iterations)
            if iterations_int < 100_000 or iterations_int > 2_000_000:
                return False, False
            salt = bytes.fromhex(salt_hex)
            expected = bytes.fromhex(digest_hex)
            actual = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, iterations_int)
            return hmac.compare_digest(actual, expected), False
        except (ValueError, TypeError):
            return False, False
    legacy = hashlib.sha256(password.encode('utf-8')).hexdigest()
    if hmac.compare_digest(legacy, stored_hash):
        return True, True
    return False, False
