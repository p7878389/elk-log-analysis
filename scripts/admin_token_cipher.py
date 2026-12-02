"""Authenticated encryption for recoverable member credentials."""
import os
from pathlib import Path
import tempfile

from cryptography.fernet import Fernet, InvalidToken


def cipher(tokens_path, *, initialize=False):
    if not tokens_path:
        raise ValueError("未配置成员文件")
    key_path = Path(os.environ.get("ELK_MEMBER_TOKEN_KEY_FILE") or (str(tokens_path) + ".key"))
    if initialize and not key_path.exists():
        # Publish a fully written, owner-only key without replacing a concurrent creator.
        fd, temp_path = tempfile.mkstemp(dir=key_path.parent)
        try:
            with os.fdopen(fd, "wb") as tmp:
                tmp.write(Fernet.generate_key())
                tmp.flush()
                os.fsync(tmp.fileno())
            try:
                os.link(temp_path, key_path)
            except FileExistsError:
                pass
        finally:
            os.unlink(temp_path)
    return Fernet(key_path.read_bytes())


def decrypt(tokens_path, ciphertext):
    try:
        return cipher(tokens_path).decrypt(ciphertext.encode("ascii")).decode("utf8")
    except (InvalidToken, UnicodeError, ValueError) as exc:
        raise ValueError("成员凭据无法解密，请检查密钥") from exc
