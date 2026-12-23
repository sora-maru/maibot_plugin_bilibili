from __future__ import annotations

import base64
import json
import os
import secrets
import tempfile
from pathlib import Path
from typing import Any

from Cryptodome.Cipher import AES


class CredentialStore:
    """AES-256-GCM storage for Bilibili credentials."""

    def __init__(self, data_dir: str | os.PathLike[str]):
        self.data_dir = Path(data_dir)
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.key_path = self.data_dir / "credential.key"
        self.credential_path = self.data_dir / "credential.bin"

    def _key(self) -> bytes:
        override = os.getenv("BILI_MASTER_KEY", "").strip()
        if override:
            try:
                key = base64.b64decode(override, validate=True)
            except Exception as exc:
                raise ValueError("BILI_MASTER_KEY 必须是 base64 编码的 32 字节密钥") from exc
            if len(key) != 32:
                raise ValueError("BILI_MASTER_KEY 必须是 base64 编码的 32 字节密钥")
            return key
        if self.key_path.exists():
            key = self.key_path.read_bytes()
            if len(key) == 32:
                return key
            raise ValueError("凭据密钥文件长度无效")
        if self.credential_path.exists():
            raise ValueError("凭据密钥缺失，请恢复原密钥或重新登录")
        key = secrets.token_bytes(32)
        try:
            with self.key_path.open("xb") as handle:
                handle.write(key)
        except FileExistsError:
            return self._key()
        try:
            os.chmod(self.key_path, 0o600)
        except OSError:
            pass
        return key

    def load(self) -> dict[str, Any] | None:
        if not self.credential_path.exists():
            return None
        raw = self.credential_path.read_bytes()
        if len(raw) < 12 + 16:
            raise ValueError("credential.bin 格式无效")
        nonce, tag, ciphertext = raw[:12], raw[12:28], raw[28:]
        data = AES.new(self._key(), AES.MODE_GCM, nonce=nonce)
        plaintext = data.decrypt_and_verify(ciphertext, tag)
        value = json.loads(plaintext.decode("utf-8"))
        return value if isinstance(value, dict) else None

    def save(self, credential: dict[str, Any]) -> None:
        nonce = secrets.token_bytes(12)
        cipher = AES.new(self._key(), AES.MODE_GCM, nonce=nonce)
        ciphertext, tag = cipher.encrypt_and_digest(json.dumps(credential, ensure_ascii=False).encode("utf-8"))
        descriptor, temporary = tempfile.mkstemp(prefix=".credential-", dir=self.data_dir)
        try:
            with os.fdopen(descriptor, "wb") as handle:
                handle.write(nonce + tag + ciphertext)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temporary, self.credential_path)
        finally:
            Path(temporary).unlink(missing_ok=True)

    def clear(self) -> None:
        self.credential_path.unlink(missing_ok=True)
