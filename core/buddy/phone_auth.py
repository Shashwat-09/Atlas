"""Who may use the phone link: a password the owner sets on the laptop, then a one-time OK on the
laptop for each new phone. An approved phone gets a long random session (a cookie), listed in
Settings > Phone, where it can be revoked.

Nothing here trusts the client: the device name comes from a fixed list matched against the
User-Agent, the password is kept only as a scrypt hash, and every compare is constant-time.
Wrong passwords are slowed down per address and for everyone (see Limiter).
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import ipaddress
import logging
import math
import secrets
import time
from dataclasses import dataclass, field
from typing import Any

from . import config, db
from .bus import bus

log = logging.getLogger("buddy.phone_auth")

SESSION_DAYS = 180
SESSION_SECONDS = SESSION_DAYS * 86400
# A session is extended (and its cookie sent again) at most this often.
SLIDE_EVERY = 86400
APPROVE_SECONDS = 120
# The owner's choice (1 Dec 2026): a PIN of 4+ digits, or a password of 8+ characters. A short PIN is
# easy to guess, so it stays safe only with the rest: every new phone needs the OK on the laptop (never
# optional on the public link), per-address waits, the pause for everyone, and 2 checks at a time.
PIN_MIN = 4
PASSWORD_MIN = 8
SHORT_PIN = 8  # a PIN under this many digits gets the "easy to guess" note in Settings
PASSWORD_MAX = 200
# Sign-ins waiting for the laptop's OK: one per address, and this many in all. Room for a few, so two strangers
# who know the PIN can't keep the owner's own phone out: the cards all show, each saying the others are there,
# and the first one turned down pauses sign-in (Limiter.leaked).
MAX_PENDING = 4
COOKIE = "__Host-buddy"

# scrypt: about 50 ms and 32 MB per check on this laptop, so guessing is slow even offline.
_N, _R, _P = 2 ** 15, 8, 1
_MAXMEM = 64 * 1024 * 1024


def _password_path():
    return config.DATA_DIR / "phone_password"


def _b64(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).decode().rstrip("=")


def _unb64(s: str) -> bytes:
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    dk = hashlib.scrypt(password.encode(), salt=salt, n=_N, r=_R, p=_P, maxmem=_MAXMEM, dklen=32)
    return f"scrypt${_N}${_R}${_P}${_b64(salt)}${_b64(dk)}"


def verify_hash(password: str, stored: str) -> bool:
    try:
        kind, n, r, p, salt, want = stored.split("$")
        if kind != "scrypt":
            return False
        dk = hashlib.scrypt(password.encode(), salt=_unb64(salt), n=int(n), r=int(r), p=int(p),
                            maxmem=_MAXMEM, dklen=len(_unb64(want)))
    except (ValueError, TypeError):
        return False
    return hmac.compare_digest(dk, _unb64(want))


def password_set() -> bool:
    try:
        return _password_path().read_text(encoding="utf-8").startswith("scrypt$")
    except OSError:
        return False


RULE = f"Use a PIN of at least {PIN_MIN} digits, or a password of at least {PASSWORD_MIN} characters."


def is_pin(password: str) -> bool:
    return isinstance(password, str) and password.isascii() and password.isdigit()


def password_problem(password: Any) -> str | None:
    """Why this can't be the phone passcode, or None when it can."""
    if not isinstance(password, str) or not password:
        return RULE
    if len(password) > PASSWORD_MAX:
        return "That password is too long."
    if is_pin(password):
        return None if len(password) >= PIN_MIN else RULE
    return None if len(password) >= PASSWORD_MIN else RULE


def short_pin(password: str) -> int:
    """The number of digits when this is a PIN short enough to warn about, else 0."""
    return len(password) if is_pin(password) and len(password) < SHORT_PIN else 0


def set_password(password: str) -> dict[str, Any]:
    """Only from the laptop: Settings > Phone over the local, token-protected channel, or the
    `set-password` command below. Only the scrypt hash is kept."""
    problem = password_problem(password)
    if problem:
        return {"ok": False, "error": problem}
    config.ensure_dirs()
    path = _password_path()
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(hash_password(password), encoding="utf-8")
    tmp.replace(path)
    # For Settings' note only. Whoever can read this can read the hash too, and a short PIN falls
    # to its hash in seconds either way, so this says nothing more.
    n = short_pin(password)
    try:
        if n:
            _short_pin_path().write_text(str(n), encoding="utf-8")
        else:
            _short_pin_path().unlink(missing_ok=True)
    except OSError:
        pass
    limiter.reset()
    return {"ok": True, "short_pin": n}


def _short_pin_path():
    return config.DATA_DIR / "phone_password_short_pin"


def saved_short_pin() -> int:
    """Digits of the saved passcode when it is a short PIN (for Settings' note), else 0."""
    if not password_set():
        return 0
    try:
        n = int(_short_pin_path().read_text(encoding="utf-8").strip())
    except (OSError, ValueError):
        return 0
    return n if PIN_MIN <= n < SHORT_PIN else 0


def check_password(password: str) -> bool:
    try:
        stored = _password_path().read_text(encoding="utf-8").strip()
    except OSError:
        # Same cost as a real check, so timing doesn't say whether a password exists.
        verify_hash(password, hash_password("x" * PASSWORD_MIN))
        return False
    return verify_hash(password, stored)


# ---------------- brute-force limits ----------------

@dataclass
class _Ip:
    fails: int = 0
    last_fail: float = 0.0
    locked_until: float = 0.0
    attempts: list[float] = field(default_factory=list)


def ip_key(ip: str) -> str:
    """Who a try counts against. One IPv6 home or server gets a whole /64, so its addresses
    count as one; an IPv4-mapped address counts as the IPv4 address."""
    try:
        addr = ipaddress.ip_address(ip)
    except ValueError:
        return ip
    if isinstance(addr, ipaddress.IPv6Address):
        if addr.ipv4_mapped:
            return str(addr.ipv4_mapped)
        return str(ipaddress.ip_network(f"{addr}/64", strict=False))
    return str(addr)


class Limiter:
    """Per address (an IPv6 /64 counts as one): 5 free tries, then a wait that doubles with every
    miss (30 s up to an hour), and no more than 10 tries a minute. For everyone: 20 misses in
    15 minutes pause sign-in for 15 minutes, and 40 misses in a day pause it until the oldest of
    them is a day old, so many addresses can't share the work, even slowly; and no more than 2
    passwords are checked at the same moment. Misses are forgotten after a day.

    A try is counted as a miss *before* its password is checked (start), and forgiven only when
    the password was right (finish), so tries sent all at once can't slip past the limits while
    the first ones are still being checked.

    The pause for everyone would let a stranger keep the owner out for good, so the laptop can
    lift it (Settings > Phone, Let a Phone Sign In) for OPEN_SECONDS. The opening is small, because
    a stranger could be guessing at that very moment: at most OPEN_CHECKS passwords are checked in
    all while it lasts, at most one every OPEN_SPACING seconds for everyone together, and it closes
    as soon as a right password brings up the laptop's card (close_opening). Per-address limits
    still apply. Signing in needs the laptop's OK anyway, so the owner is at the laptop.

    With a 4-digit PIN this keeps a guesser with any number of addresses to about 40 tries a day,
    plus 10 each time the owner opens sign-in: months on average (the simulator in
    tests/test_phone_gateway.py)."""

    FREE = 5
    BASE = 30.0
    MAX_WAIT = 3600.0
    PER_MINUTE = 10
    GLOBAL_FAILS = 20
    GLOBAL_WINDOW = 900.0
    GLOBAL_LOCK = 900.0
    DAY_FAILS = 40
    DAY = 86400.0
    MAX_CHECKS = 2
    BUSY_WAIT = 2.0
    OPEN_SECONDS = 300.0
    OPEN_CHECKS = 10
    OPEN_SPACING = 3.0
    FORGET = 86400.0
    # A right PIN the laptop turned down (Deny, or nobody answered): sign-in pauses for everyone until the owner
    # presses Let a Phone Sign In (open), at most this long, and that address is locked for a day.
    LEAK_PAUSE = 30 * 86400.0
    LEAK_LOCK = 86400.0

    def __init__(self) -> None:
        self.reset()

    def reset(self) -> None:
        self.leak_until = 0.0
        self.leak_locked: set[str] = set()
        self.ips: dict[str, _Ip] = {}
        self.global_fails: list[float] = []
        self.global_until = 0.0
        self.day_fails: list[float] = []
        self.open_until = 0.0
        self.open_checks = 0
        self.open_last = -math.inf
        self.checking = 0
        self.warned = 0.0

    def _ip(self, key: str, now: float) -> _Ip:
        st = self.ips.get(key)
        if st is None or (st.fails and now - st.last_fail > self.FORGET):
            st = self.ips[key] = _Ip()
        if len(self.ips) > 5000:  # many addresses: drop the oldest quiet ones
            for k in sorted(self.ips, key=lambda k: self.ips[k].last_fail)[:1000]:
                if k != key:
                    self.ips.pop(k, None)
        return st

    def _day_until(self, now: float) -> float:
        """When the day's misses stop pausing sign-in (0 when they don't)."""
        self.day_fails = [t for t in self.day_fails if now - t < self.DAY][-self.DAY_FAILS:]
        if len(self.day_fails) < self.DAY_FAILS:
            return 0.0
        return self.day_fails[0] + self.DAY

    def paused(self, now: float | None = None) -> float:
        """Seconds left of the pause for everyone (0 = not paused, or the laptop lifted it)."""
        now = time.time() if now is None else now
        if self.opening(now):
            return 0.0
        return max(0.0, self.global_until - now, self._day_until(now) - now, self.leak_until - now)

    def leaked(self, ip: str, now: float | None = None) -> None:
        """Someone gave the right PIN and the laptop said no, or nobody answered: the PIN is probably known to
        someone else. A right PIN is never counted as a miss, so without this they could raise one card after
        another (each a chance of a wrong Allow). Sign-in now pauses for everyone until the laptop's Let a Phone
        Sign In, and that address is locked for a day."""
        now = time.time() if now is None else now
        self.leak_until = now + self.LEAK_PAUSE
        self.open_until = 0.0
        key = ip_key(ip)
        st = self._ip(key, now)
        st.fails = max(st.fails, self.FREE)
        st.last_fail = now
        st.locked_until = max(st.locked_until, now + self.LEAK_LOCK)
        self.leak_locked.add(key)

    def opening(self, now: float | None = None) -> bool:
        """Whether the laptop's Let a Phone Sign In is in effect now."""
        now = time.time() if now is None else now
        return now < self.open_until

    def open(self, now: float | None = None) -> float:
        """The laptop lifts the pause for everyone for a while, for a few checks. Returns when that ends."""
        now = time.time() if now is None else now
        # The owner, at the laptop, lets sign-in go on after a turned-down one; the addresses that one locked
        # are let go too, as the owner's own phone may have been among them (a card nobody answered in time).
        self.leak_until = 0.0
        for key in self.leak_locked:
            st = self.ips.get(key)
            if st is not None:
                st.fails, st.locked_until = 0, 0.0
        self.leak_locked = set()
        self.open_until = now + self.OPEN_SECONDS
        self.open_checks = 0
        self.open_last = -math.inf
        return self.open_until

    def close_opening(self, now: float | None = None) -> bool:
        """Ends the laptop's opening (a right password brought up the card). True when one was open."""
        was = self.opening(now)
        self.open_until = 0.0
        return was

    def start(self, ip: str, now: float | None = None) -> tuple[float, str]:
        """Before a password check. Returns (wait, why): wait 0 means go ahead, and the try is
        already counted as a miss; call finish() when the check is done. Otherwise wait is the
        seconds to wait and why is 'busy', 'paused' or 'address'."""
        now = time.time() if now is None else now
        if self.checking >= self.MAX_CHECKS:
            return self.BUSY_WAIT, "busy"
        if self.opening(now) and self.open_checks >= self.OPEN_CHECKS:
            self.open_until = 0.0  # its few checks are used up: the usual limits again
        opening = self.opening(now)
        if opening and now - self.open_last < self.OPEN_SPACING:
            return self.OPEN_SPACING - (now - self.open_last), "busy"
        left = self.paused(now)
        if left > 0:
            return left, "paused"
        st = self._ip(ip_key(ip), now)
        if now < st.locked_until:
            return st.locked_until - now, "address"
        st.attempts = [t for t in st.attempts if now - t < 60] + [now]
        if len(st.attempts) > self.PER_MINUTE:
            return 60 - (now - st.attempts[0]), "address"
        if opening:
            self.open_checks += 1
            self.open_last = now
        self.checking += 1
        self.failed(ip, now)
        return 0.0, ""

    def finish(self, ip: str, ok: bool, now: float | None = None) -> None:
        """After the check that start() allowed. A right password forgives the miss counted there."""
        self.checking = max(0, self.checking - 1)
        if ok:
            st = self.ips.get(ip_key(ip))
            if st is not None:  # its misses are forgiven; its tries this minute still count
                st.fails, st.last_fail, st.locked_until = 0, 0.0, 0.0
            # Forgive this try's miss for everyone too (the newest one counted for it).
            now = time.time() if now is None else now
            for fails in (self.global_fails, self.day_fails):
                for i in range(len(fails) - 1, -1, -1):
                    if fails[i] <= now:
                        del fails[i]
                        break

    def failed(self, ip: str, now: float | None = None) -> bool:
        """Records a wrong password. True when this miss paused sign-in for everyone."""
        now = time.time() if now is None else now
        st = self._ip(ip_key(ip), now)
        st.fails += 1
        st.last_fail = now
        if st.fails >= self.FREE:
            st.locked_until = now + min(self.MAX_WAIT, self.BASE * 2 ** (st.fails - self.FREE))
        self.global_fails = [t for t in self.global_fails if now - t < self.GLOBAL_WINDOW] + [now]
        self.day_fails = [t for t in self.day_fails if now - t < self.DAY][-self.DAY_FAILS:] + [now]
        if len(self.day_fails) >= self.DAY_FAILS and not self.opening(now):
            return True  # paused until the oldest of the day's misses is a day old (paused)
        if len(self.global_fails) >= self.GLOBAL_FAILS:
            self.global_until = now + self.GLOBAL_LOCK
            self.global_fails = []
            return True
        return False

    def state(self, now: float | None = None) -> dict[str, Any]:
        """For Settings > Phone: seconds left of the pause, and of the laptop's opening, and whether the pause is
        for a right PIN the laptop turned down (leaked) rather than for wrong ones."""
        now = time.time() if now is None else now
        return {"paused_for": math.ceil(self.paused(now)), "open_for": math.ceil(max(0.0, self.open_until - now)),
                "leaked": bool(self.paused(now) > 0 and self.leak_until > now)}


limiter = Limiter()


# ---------------- devices and sessions ----------------

def _token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def device_name(user_agent: str) -> str:
    """A plain name from a fixed list; nothing the client typed is shown on the laptop."""
    ua = user_agent or ""
    if "iPhone" in ua:
        phone = "iPhone"
    elif "iPad" in ua or ("Macintosh" in ua and "Mobile" in ua):
        phone = "iPad"
    elif "Android" in ua:
        phone = "Android phone"
    elif "Windows" in ua:
        phone = "Windows computer"
    elif "Macintosh" in ua:
        phone = "Mac"
    elif "Linux" in ua:
        phone = "Linux computer"
    else:
        phone = "Unknown device"
    if "EdgA" in ua or "Edg/" in ua:
        app = "Edge"
    elif "SamsungBrowser" in ua:
        app = "Samsung Internet"
    elif "Firefox" in ua or "FxiOS" in ua:
        app = "Firefox"
    elif "CriOS" in ua or "Chrome" in ua:
        app = "Chrome"
    elif "Safari" in ua:
        app = "Safari"
    elif "AppleWebKit" in ua and phone in ("iPhone", "iPad"):
        app = "Home Screen app"
    else:
        app = "browser"
    return f"{phone}, {app}"


def _public(row: dict[str, Any]) -> dict[str, Any]:
    return {"id": row["id"], "name": row["name"], "ip": row["ip"], "status": row["status"],
            "created_at": row["created_at"], "last_seen": row["last_seen"], "expires_at": row["expires_at"]}


def devices() -> list[dict[str, Any]]:
    now = time.time()
    db.x("DELETE FROM phone_devices WHERE expires_at < ?", (now,))
    return [_public(r) for r in db.q("SELECT * FROM phone_devices WHERE status='approved' ORDER BY last_seen DESC")]


def pending_count() -> int:
    return db.q("SELECT COUNT(*) AS n FROM phone_devices WHERE status='pending' AND expires_at > ?",
                (time.time(),))[0]["n"]


def pending_from(ip: str) -> int:
    """Sign-ins waiting for the laptop's OK from this address (an IPv6 /64 counts as one)."""
    key = ip_key(ip)
    rows = db.q("SELECT ip FROM phone_devices WHERE status='pending' AND expires_at > ?", (time.time(),))
    return sum(1 for r in rows if ip_key(str(r["ip"] or "")) == key)


def start_pending(name: str, ip: str) -> tuple[int, str]:
    """A phone that knew the password; it waits for the OK on the laptop. Returns (id, token)."""
    token = secrets.token_urlsafe(32)
    now = time.time()
    did = db.x("INSERT INTO phone_devices(token_hash, name, ip, status, created_at, last_seen, expires_at) "
               "VALUES(?, ?, ?, 'pending', ?, ?, ?)",
               (_token_hash(token), name, ip, now, now, now + APPROVE_SECONDS + 30))
    return did, token


def settle(device_id: int, approved: bool) -> None:
    if approved:
        now = time.time()
        db.x("UPDATE phone_devices SET status='approved', last_seen=?, expires_at=? WHERE id=? AND status='pending'",
             (now, now + SESSION_SECONDS, device_id))
    else:
        db.x("DELETE FROM phone_devices WHERE id=? AND status='pending'", (device_id,))


def lookup(token: str | None) -> dict[str, Any] | None:
    """The device row for a session cookie, approved or pending, if it is still valid."""
    if not token or len(token) > 200:
        return None
    rows = db.q("SELECT * FROM phone_devices WHERE token_hash=?", (_token_hash(token),))
    if not rows:
        return None
    row = rows[0]
    # The lookup is by hash; compare again in constant time all the same.
    if not hmac.compare_digest(row["token_hash"], _token_hash(token)) or row["expires_at"] < time.time():
        return None
    return row


def session(token: str | None) -> dict[str, Any] | None:
    """An approved device for this cookie, or None."""
    row = lookup(token)
    return row if row and row["status"] == "approved" else None


def session_by_id(device_id: int) -> dict[str, Any] | None:
    rows = db.q("SELECT * FROM phone_devices WHERE id=? AND status='approved' AND expires_at > ?",
                (int(device_id), time.time()))
    return rows[0] if rows else None


def touch(row: dict[str, Any]) -> bool:
    """Marks the device as just used. True when its 180 days were renewed (send the cookie again)."""
    now = time.time()
    if now - row["last_seen"] < SLIDE_EVERY and row["expires_at"] - now > SESSION_SECONDS - SLIDE_EVERY:
        return False
    db.x("UPDATE phone_devices SET last_seen=?, expires_at=? WHERE id=? AND status='approved'",
         (now, now + SESSION_SECONDS, row["id"]))
    return True


def revoke(device_id: int) -> bool:
    n = db.q("SELECT COUNT(*) AS n FROM phone_devices WHERE id=?", (int(device_id),))[0]["n"]
    db.x("DELETE FROM phone_push WHERE device_id=?", (int(device_id),))
    db.x("DELETE FROM phone_devices WHERE id=?", (int(device_id),))
    return bool(n)


def revoke_all() -> int:
    n = db.q("SELECT COUNT(*) AS n FROM phone_devices")[0]["n"]
    db.x("DELETE FROM phone_push")
    db.x("DELETE FROM phone_devices")
    return n


DENY_HINT = "If you didn't just sign in on your phone, press Deny."


def card_detail(name: str, where: str, asked_at: float | None = None, others: int = 0) -> str:
    """The laptop card's text: which phone, from where, when it asked, and what to do if it wasn't you."""
    at = time.strftime("%H:%M:%S", time.localtime(time.time() if asked_at is None else asked_at))
    also = ""
    if others > 0:
        also = (f"\n{others} other phone{' is' if others == 1 else 's are'} asking at the same time, with your PIN. "
                "Deny every one that isn't yours, and change the PIN.")
    return f"{name}, from {where}.\nAsked at {at}.\n{DENY_HINT}{also}"


LEAKED_NOTE = ("Someone signed in to Atlas with your phone PIN and the laptop didn't allow it (or nobody answered in "
               "time), so new phone sign-ins are paused. Phones you already allowed keep working. If it wasn't you, "
               "change the phone PIN in Settings > Phone. ") + \
    "To sign in a phone now, open Settings > Phone on your laptop and press Let a Phone Sign In."


async def ask_laptop(device_id: int, name: str, ip: str) -> bool:
    """The card in the notch (kind "phone_signin": Allow / Deny). Only the laptop can answer it (never a phone).
    Turned down or unanswered, the PIN is taken as known to someone else (Limiter.leaked)."""
    from . import confirm

    where = "this laptop" if ip in ("127.0.0.1", "::1", "") else ip
    others = max(0, pending_count() - 1)
    choice = await confirm.ask("A new phone wants to use Atlas", card_detail(name, where, others=others),
                               kind="phone_signin", timeout=APPROVE_SECONDS, laptop_only=True)
    ok = choice == "allow"
    settle(device_id, ok)
    await bus.emit("phone.devices", {"devices": devices()})
    if ok:
        log.info("phone approved: %s (%s)", name, where)
    else:
        log.info("phone not approved (%s): %s (%s); sign-in paused until the laptop opens it", choice, name, where)
        limiter.leaked(ip)
        await bus.emit("notify", {"kind": "message", "title": "Phone sign-in paused", "body": LEAKED_NOTE})
        await bus.emit("phone.signin", {"signin": limiter.state()})
    return ok


PAUSED_HELP = "To sign in a phone now, open Settings > Phone on your laptop and press Let a Phone Sign In."


def duration_words(seconds: float) -> str:
    m = max(1, math.ceil(seconds / 60))
    if m >= 120:
        return f"{math.ceil(m / 60)} hours"
    return "1 minute" if m == 1 else f"{m} minutes"


async def warn_laptop() -> None:
    """Said once in a while when sign-in paused for everyone."""
    now = time.time()
    if now - limiter.warned < 3600:
        return
    limiter.warned = now
    await bus.emit("notify", {"kind": "message", "title": "Wrong phone passwords",
                              "body": "Someone tried many wrong passwords on your phone link, so new sign-ins are "
                                      f"paused for {duration_words(limiter.paused(now))}. Phones you already allowed "
                                      "keep working. " + PAUSED_HELP})


async def check_password_async(password: str) -> bool:
    return await asyncio.to_thread(check_password, password)


# ---------------- setting it from a terminal ----------------

USAGE = """Usage: uv run python -m buddy.phone_auth set-password

Sets the phone passcode (a PIN of 4+ digits, or a password of 8+ characters) for the Atlas data
folder (BUDDY_DATA_DIR, else %LOCALAPPDATA%\\AtlasDev). The passcode is read from standard input,
never from the command line: piped in (first line), or typed without echo. Only its scrypt hash
is stored. Phones already allowed stay allowed; a new phone still needs your OK on the laptop."""


def _read_passcode(stdin: Any) -> str | None:
    if stdin.isatty():
        import getpass

        first = getpass.getpass("New phone passcode: ")
        again = getpass.getpass("Type it again: ")
        return first if first == again else None
    line = stdin.readline()
    return line.rstrip("\r\n")


def main(argv: list[str] | None = None, stdin: Any = None, out: Any = None) -> int:
    import sys

    argv = sys.argv[1:] if argv is None else argv
    stdin = sys.stdin if stdin is None else stdin
    out = sys.stdout if out is None else out
    if argv != ["set-password"]:
        # Any extra argument could be the passcode itself, which must never be on a command line.
        print(USAGE, file=out)
        return 2
    passcode = _read_passcode(stdin)
    if passcode is None:
        print("The two didn't match. Nothing changed.", file=out)
        return 1
    res = set_password(passcode)
    passcode = ""
    if not res["ok"]:
        print(f"{res['error']} Nothing changed.", file=out)
        return 1
    print(f"Phone passcode saved for {config.DATA_DIR}.", file=out)
    if res.get("short_pin"):
        print(f"A {res['short_pin']}-digit passcode is easy to guess. New phones still need your OK on the laptop.",
              file=out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
