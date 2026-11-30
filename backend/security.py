"""Authentication, pairing PIN, HMAC challenge-response, and session tokens."""
from __future__ import annotations

import hashlib
import hmac
import secrets
import time
from typing import Optional, Tuple


def generate_pairing_pin() -> str:
    """Generate a secure 6-digit pairing PIN (e.g., '583921')."""
    return f"{secrets.randbelow(1_000_000):06d}"


def derive_pin_key(pin: str, salt: bytes) -> bytes:
    """Derive a cryptographic key from a 6-digit PIN and salt using PBKDF2-HMAC-SHA256."""
    clean_pin = pin.strip().replace(" ", "")
    return hashlib.pbkdf2_hmac("sha256", clean_pin.encode("utf-8"), salt, iterations=10_000)


def create_challenge() -> Tuple[str, str]:
    """Generate a random 32-byte hex challenge."""
    challenge_bytes = secrets.token_bytes(32)
    return challenge_bytes.hex(), secrets.token_hex(16)  # challenge, salt


def compute_challenge_response(pin: str, challenge_hex: str, salt_hex: str) -> str:
    """Compute HMAC-SHA256 response for a challenge using PIN-derived key."""
    salt = bytes.fromhex(salt_hex.strip())
    key = derive_pin_key(pin.strip(), salt)
    challenge = bytes.fromhex(challenge_hex.strip())
    return hmac.new(key, challenge, hashlib.sha256).hexdigest()


def verify_challenge_response(pin: str, challenge_hex: str, salt_hex: str, response_hex: str) -> bool:
    """Constant-time comparison of challenge response."""
    try:
        expected = compute_challenge_response(pin.strip(), challenge_hex.strip(), salt_hex.strip())
        return hmac.compare_digest(expected, response_hex.strip())
    except Exception:
        return False


def generate_session_token() -> str:
    """Generate a 256-bit cryptographically secure session token."""
    return f"vst_{secrets.token_urlsafe(32)}"


def generate_shared_secret() -> str:
    """Generate a high-entropy 256-bit shared encryption/auth secret."""
    return secrets.token_hex(32)


def sign_payload(secret_hex: str, payload_bytes: bytes) -> str:
    """Sign arbitrary payload bytes with HMAC-SHA256."""
    key = bytes.fromhex(secret_hex)
    return hmac.new(key, payload_bytes, hashlib.sha256).hexdigest()


def verify_signature(secret_hex: str, payload_bytes: bytes, signature_hex: str) -> bool:
    """Verify HMAC-SHA256 signature in constant time."""
    key = bytes.fromhex(secret_hex)
    expected = hmac.new(key, payload_bytes, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, signature_hex)
