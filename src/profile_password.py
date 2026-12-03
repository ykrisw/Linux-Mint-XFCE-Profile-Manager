"""Password verifier for changes through the profile manager."""

import hashlib
import hmac
import re
import secrets


KEY = "profile_password"
MAX_LENGTH = 256
SALT_SIZE = 16
DIGEST_SIZE = 32


def valid_verifier(value):
    return (
        isinstance(value, dict)
        and set(value) == {"algorithm", "salt", "digest"}
        and value["algorithm"] == "scrypt"
        and isinstance(value["salt"], str)
        and re.fullmatch(r"[0-9a-f]{32}", value["salt"]) is not None
        and isinstance(value["digest"], str)
        and re.fullmatch(r"[0-9a-f]{64}", value["digest"]) is not None
    )


def derive(password, salt):
    return hashlib.scrypt(
        password.encode("utf-8"), salt=salt, n=2**15, r=8, p=1,
        maxmem=64 * 1024 * 1024, dklen=DIGEST_SIZE,
    )


def create(password):
    if not password.strip() or len(password) > MAX_LENGTH:
        raise ValueError("Invalid profile password length")
    salt = secrets.token_bytes(SALT_SIZE)
    return {"algorithm": "scrypt", "salt": salt.hex(), "digest": derive(password, salt).hex()}


def verify(password, verifier):
    if not valid_verifier(verifier) or not 0 < len(password) <= MAX_LENGTH:
        return False
    actual = derive(password, bytes.fromhex(verifier["salt"]))
    return hmac.compare_digest(actual, bytes.fromhex(verifier["digest"]))
