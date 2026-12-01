"""Web Push to the phone app: approvals, finished agents and timers while the app is closed.

Standard Web Push, written out here so nothing new has to be installed:
- VAPID (RFC 8292): a P-256 key made once and kept in Atlas's data folder; each push carries a
  short ES256 token signed with it.
- Message encryption (RFC 8291, "aes128gcm"): only the phone can read what Apple's or Google's
  push service carries.

Pushes only go to the push services browsers use (Apple, Google, Mozilla, Microsoft), so a phone
session can't make the laptop call any other address.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
import os
import struct
import time
from typing import Any
from urllib.parse import urlsplit

import httpx
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from . import config, db

log = logging.getLogger("buddy.push")

PUSH_HOSTS = ("fcm.googleapis.com", "android.googleapis.com", "web.push.apple.com", "push.apple.com",
              "updates.push.services.mozilla.com", "push.services.mozilla.com", "notify.windows.com")
MAX_SUBSCRIPTIONS = 20
TTL = 3600


def _b64(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).decode().rstrip("=")


def _unb64(s: str) -> bytes:
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


# ---------------- VAPID key ----------------

def _key_path():
    return config.DATA_DIR / "vapid_private.pem"


_key: ec.EllipticCurvePrivateKey | None = None


def private_key() -> ec.EllipticCurvePrivateKey:
    global _key
    if _key is not None:
        return _key
    path = _key_path()
    if path.exists():
        loaded = serialization.load_pem_private_key(path.read_bytes(), password=None)
        if isinstance(loaded, ec.EllipticCurvePrivateKey) and loaded.curve.name == "secp256r1":
            _key = loaded
            return _key
    config.ensure_dirs()
    _key = ec.generate_private_key(ec.SECP256R1())
    pem = _key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                             serialization.NoEncryption())
    tmp = path.with_suffix(".tmp")
    tmp.write_bytes(pem)
    os.replace(tmp, path)
    return _key


def _raw_public(key: ec.EllipticCurvePublicKey) -> bytes:
    return key.public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)


def public_key() -> str:
    """The applicationServerKey the phone subscribes with (base64url, uncompressed point)."""
    return _b64(_raw_public(private_key().public_key()))


def vapid_header(endpoint: str, subject: str, now: float | None = None) -> str:
    parts = urlsplit(endpoint)
    claims = {"aud": f"{parts.scheme}://{parts.netloc}", "exp": int((now or time.time()) + 12 * 3600), "sub": subject}
    head = _b64(json.dumps({"typ": "JWT", "alg": "ES256"}, separators=(",", ":")).encode())
    body = _b64(json.dumps(claims, separators=(",", ":")).encode())
    der = private_key().sign(f"{head}.{body}".encode(), ec.ECDSA(hashes.SHA256()))
    r, s = decode_dss_signature(der)
    sig = _b64(r.to_bytes(32, "big") + s.to_bytes(32, "big"))
    return f"vapid t={head}.{body}.{sig}, k={public_key()}"


# ---------------- RFC 8291 encryption ----------------

def _hkdf(salt: bytes, ikm: bytes, info: bytes, length: int) -> bytes:
    prk = hmac.new(salt, ikm, hashlib.sha256).digest()
    return hmac.new(prk, info + b"\x01", hashlib.sha256).digest()[:length]


def encrypt(plaintext: bytes, p256dh: str, auth: str, *, salt: bytes | None = None,
            sender: ec.EllipticCurvePrivateKey | None = None) -> bytes:
    """One aes128gcm record: salt | rs | idlen | sender key | ciphertext."""
    ua_public = _unb64(p256dh)
    auth_secret = _unb64(auth)
    if len(ua_public) != 65 or ua_public[0] != 4 or len(auth_secret) != 16:
        raise ValueError("bad subscription keys")
    ua_key = ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), ua_public)
    sender = sender or ec.generate_private_key(ec.SECP256R1())
    as_public = _raw_public(sender.public_key())
    shared = sender.exchange(ec.ECDH(), ua_key)
    ikm = _hkdf(auth_secret, shared, b"WebPush: info\x00" + ua_public + as_public, 32)
    salt = salt or os.urandom(16)
    cek = _hkdf(salt, ikm, b"Content-Encoding: aes128gcm\x00", 16)
    nonce = _hkdf(salt, ikm, b"Content-Encoding: nonce\x00", 12)
    rs = 4096
    if len(plaintext) + 1 + 16 > rs:
        raise ValueError("push message too long")
    cipher = AESGCM(cek).encrypt(nonce, plaintext + b"\x02", None)
    return salt + struct.pack(">I", rs) + bytes([len(as_public)]) + as_public + cipher


# ---------------- subscriptions ----------------

def allowed_endpoint(endpoint: str) -> bool:
    try:
        parts = urlsplit(endpoint)
    except ValueError:
        return False
    host = (parts.hostname or "").lower()
    if parts.scheme != "https" or parts.port not in (None, 443) or parts.username or parts.password:
        return False
    return any(host == h or host.endswith("." + h) for h in PUSH_HOSTS)


def subscribe(device_id: int, sub: Any) -> dict[str, Any]:
    if not isinstance(sub, dict):
        return {"ok": False, "error": "bad subscription"}
    endpoint = str(sub.get("endpoint") or "")
    keys = sub.get("keys") if isinstance(sub.get("keys"), dict) else {}
    p256dh, auth = str(keys.get("p256dh") or ""), str(keys.get("auth") or "")
    if len(endpoint) > 1000 or not allowed_endpoint(endpoint):
        return {"ok": False, "error": "That push service isn't supported."}
    try:
        if len(_unb64(p256dh)) != 65 or len(_unb64(auth)) != 16:
            raise ValueError
    except (ValueError, TypeError):
        return {"ok": False, "error": "bad subscription keys"}
    db.x("DELETE FROM phone_push WHERE endpoint=?", (endpoint,))
    db.x("INSERT INTO phone_push(device_id, endpoint, p256dh, auth, created_at) VALUES(?, ?, ?, ?, ?)",
         (int(device_id), endpoint, p256dh, auth, time.time()))
    # Old subscriptions of this phone (the browser makes a new one now and then).
    keep = db.q("SELECT id FROM phone_push WHERE device_id=? ORDER BY id DESC LIMIT 3", (int(device_id),))
    if keep:
        db.x(f"DELETE FROM phone_push WHERE device_id=? AND id NOT IN ({','.join('?' * len(keep))})",
             (int(device_id), *[r["id"] for r in keep]))
    rows = db.q("SELECT id FROM phone_push ORDER BY id DESC")
    for r in rows[MAX_SUBSCRIPTIONS:]:
        db.x("DELETE FROM phone_push WHERE id=?", (r["id"],))
    return {"ok": True}


def unsubscribe(device_id: int, endpoint: str | None = None) -> None:
    if endpoint:
        db.x("DELETE FROM phone_push WHERE device_id=? AND endpoint=?", (int(device_id), endpoint))
    else:
        db.x("DELETE FROM phone_push WHERE device_id=?", (int(device_id),))


def subscribed(device_id: int) -> bool:
    return bool(db.q("SELECT 1 FROM phone_push WHERE device_id=? LIMIT 1", (int(device_id),)))


def _subject() -> str:
    host = db.get_setting("phone.link_host")
    return f"https://{host}" if host else "mailto:buddy@example.com"


async def send_all(message: dict[str, Any], client: httpx.AsyncClient | None = None) -> int:
    """Sends {title, body, tab, tag} to every approved phone. Returns how many took it."""
    rows = db.q("SELECT p.* FROM phone_push p JOIN phone_devices d ON d.id = p.device_id "
                "WHERE d.status='approved' AND d.expires_at > ?", (time.time(),))
    if not rows:
        return 0
    data = json.dumps({k: message.get(k) for k in ("title", "body", "tab", "tag")}).encode()[:3000]
    own = client is None
    client = client or httpx.AsyncClient(timeout=10)
    sent = 0
    try:
        for r in rows:
            if not allowed_endpoint(r["endpoint"]):
                continue
            try:
                body = encrypt(data, r["p256dh"], r["auth"])
                res = await client.post(r["endpoint"], content=body, headers={
                    "Authorization": vapid_header(r["endpoint"], _subject()),
                    "Content-Encoding": "aes128gcm", "Content-Type": "application/octet-stream",
                    "TTL": str(TTL), "Urgency": "high"})
            except Exception as e:
                log.warning("push failed: %s", type(e).__name__)
                continue
            if res.status_code in (404, 410):
                db.x("DELETE FROM phone_push WHERE id=?", (r["id"],))  # the phone unsubscribed
            elif res.status_code < 300:
                sent += 1
            else:
                log.warning("push service said %s", res.status_code)
    finally:
        if own:
            await client.aclose()
    return sent
