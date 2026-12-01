"""Local auth token and API-key storage.

The token authenticates every client of the core. It lives in a file inside the
user's own LocalAppData folder so the notch (Rust) can read it without a
keyring crate. API keys for AI providers go to Windows Credential Manager.
"""

from __future__ import annotations

import hmac
import logging
import secrets

import keyring

from . import config

log = logging.getLogger("buddy.security")


def load_or_create_token() -> str:
    config.ensure_dirs()
    if config.TOKEN_PATH.exists():
        tok = config.TOKEN_PATH.read_text(encoding="utf-8").strip()
        if len(tok) >= 32:
            return tok
    tok = secrets.token_urlsafe(32)
    config.TOKEN_PATH.write_text(tok, encoding="utf-8")
    return tok


TOKEN = load_or_create_token()


def _load_ext_token() -> str:
    path = config.DATA_DIR / "ext_token"
    if path.exists() and len(path.read_text(encoding="utf-8").strip()) >= 32:
        return path.read_text(encoding="utf-8").strip()
    tok = secrets.token_urlsafe(32)
    path.write_text(tok, encoding="utf-8")
    return tok


# Given to the Chrome extension: valid only on the /ext channel.
EXT_TOKEN = _load_ext_token()


def check_token(candidate: str | None) -> bool:
    return bool(candidate) and hmac.compare_digest(candidate.encode(), TOKEN.encode())


def check_ext_token(candidate: str | None) -> bool:
    return bool(candidate) and hmac.compare_digest(candidate.encode(), EXT_TOKEN.encode())


def get_secret(name: str) -> str | None:
    try:
        return keyring.get_password(config.KEYRING_SERVICE, name)
    except Exception:
        log.exception("keyring read failed for %s", name)
        return None


def known_secrets() -> tuple[str, ...]:
    """Fixed secrets plus every key (and account ID) the free AI provider catalog uses."""
    from .router import llm  # imported here: llm imports this module

    extra = [x for prov in llm.CATALOG for x in (prov.secret, prov.account_secret) if x]
    return tuple(dict.fromkeys([*config.SECRET_KEYS, *extra]))


def set_secret(name: str, value: str | None) -> None:
    if name not in known_secrets():
        raise ValueError(f"unknown secret {name}")
    if value:
        keyring.set_password(config.KEYRING_SERVICE, name, value.strip())
    else:
        try:
            keyring.delete_password(config.KEYRING_SERVICE, name)
        except keyring.errors.PasswordDeleteError:
            pass


def secret_status() -> dict[str, bool]:
    return {name: bool(get_secret(name)) for name in known_secrets()}
