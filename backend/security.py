"""Password hashing and login tokens (standard library only)."""
import hashlib
import hmac
import os
import secrets

ITERATIONS = 120_000


def hash_password(password, salt=None):
    salt = salt or os.urandom(16).hex()
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(salt), ITERATIONS)
    return salt, digest.hex()


def verify_password(password, salt, expected_hash):
    _, digest = hash_password(password, salt)
    return hmac.compare_digest(digest, expected_hash)


def new_token():
    return secrets.token_urlsafe(32)
