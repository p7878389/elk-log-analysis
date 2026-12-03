"""Authenticated encryption for recoverable member credentials."""
import os
from pathlib import Path
import tempfile

from cryptography.fernet import Fernet, InvalidToken

import unified_config


def cipher(tokens_path, *, initialize=False):
    if not tokens_path:
        raise ValueError("未配置成员文件")
    explicit_key = (os.environ.get("ELK_MEMBER_TOKEN_KEY_FILE") or "").strip()
    ucfg_path = unified_config.config_path()
    if not explicit_key and ucfg_path and os.path.abspath(str(tokens_path)) == ucfg_path:
        key_text = unified_config.get_member_token_key()
        if not key_text and initialize:
            key_text = unified_config.set_member_token_key(Fernet.generate_key().decode("ascii"))
        if not key_text:
            raise ValueError("尚未生成成员加密密钥")
        return Fernet(key_text.encode("ascii"))
    key_path = Path(explicit_key or (str(tokens_path) + ".key"))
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
