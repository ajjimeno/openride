"""Protect authenticator keys independently of a copy of the SQLite database."""
import base64
import os
from pathlib import Path

from cryptography.hazmat.primitives.ciphers.aead import AESGCM


class Vault:
    def __init__(self, db_path, configured_key):
        if configured_key:
            key = bytes.fromhex(configured_key)
        elif str(db_path) == ":memory:":
            key = os.urandom(32)
        else:
            path = Path(str(db_path) + ".key")
            try:
                with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as f:
                    f.write(os.urandom(32).hex().encode())
            except FileExistsError:
                pass
            key = bytes.fromhex(path.read_text(encoding="ascii"))
        if len(key) != 32:
            raise ValueError("expected a 32-byte encryption key")
        self.cipher = AESGCM(key)

    def seal(self, uid, secret):
        nonce = os.urandom(12)
        data = self.cipher.encrypt(nonce, secret.encode(), str(uid).encode())
        return "v1:" + base64.b64encode(nonce + data).decode()

    def open(self, uid, value):
        if not value.startswith("v1:"):
            raise ValueError("unknown secret format")
        data = base64.b64decode(value[3:], validate=True)
        return self.cipher.decrypt(data[:12], data[12:], str(uid).encode()).decode()
