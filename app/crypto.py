"""AES-256-GCM encryption. Every stored byte of an upload goes through here."""
import os
from pathlib import Path

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

NONCE_LEN = 12   # 96-bit nonce, the size GCM is designed for
TAG_LEN = 16     # 128-bit authentication tag


def load_key(data_dir: Path) -> bytes:
    """Return the server's 256-bit key.

    Online, set MEDCRYPT_KEY to a long random string. On your own computer a
    random key is created once and kept in data/secret.key.
    """
    secret = os.environ.get("MEDCRYPT_KEY", "").strip()
    if secret:
        if len(secret) < 32:
            raise RuntimeError("MEDCRYPT_KEY must be at least 32 random characters")
        # HKDF turns the random string into exactly 32 key bytes.
        return HKDF(algorithm=hashes.SHA256(), length=32, salt=None,
                    info=b"medcrypt aes-256-gcm").derive(secret.encode())
    path = data_dir / "secret.key"
    if not path.exists():
        data_dir.mkdir(parents=True, exist_ok=True)
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "wb") as f:
            f.write(AESGCM.generate_key(bit_length=256))
    return path.read_bytes()


def encrypt(key: bytes, data: bytes, context: str) -> bytes:
    """Return nonce + ciphertext + tag.

    `context` is authenticated but not hidden, so a ciphertext copied from one
    record to another is rejected. A new random nonce is used on every call.
    """
    nonce = os.urandom(NONCE_LEN)
    return nonce + AESGCM(key).encrypt(nonce, data, context.encode())


def decrypt(key: bytes, blob: bytes, context: str) -> bytes:
    """Return the plaintext, or raise InvalidTag if anything was changed."""
    return AESGCM(key).decrypt(blob[:NONCE_LEN], blob[NONCE_LEN:], context.encode())
