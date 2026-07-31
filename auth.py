# ════════════════════════════════════════════════════════════════════
#  auth.py — user accounts, sessions & per-user balance.
#  SQLite + Python stdlib only (no external packages needed).
# ════════════════════════════════════════════════════════════════════
import sqlite3, os, hashlib, secrets, threading, contextlib
from datetime import datetime

_DB = None
_lock = threading.Lock()
DEFAULT_BALANCE = 100
_ITER = 200_000            # pbkdf2 rounds

def _now(): return datetime.now().isoformat(timespec="seconds")

def _conn():
    c = sqlite3.connect(_DB, timeout=10)
    c.row_factory = sqlite3.Row
    # WAL companion: NORMAL is safe under WAL and much faster than FULL.
    c.execute("PRAGMA synchronous=NORMAL")
    return c

@contextlib.contextmanager
def _db():
    c = _conn()
    try:
        yield c
        c.commit()
    finally:
        c.close()

def _dict(r):
    if r is None: return None
    d = dict(r); d["is_admin"] = bool(d.get("is_admin"))
    d["active"] = bool(d.get("active", 1)); return d

# ── password hashing (pbkdf2-hmac-sha256) ─────────────────────────────
def _hash(password, salt):
    return hashlib.pbkdf2_hmac("sha256", (password or "").encode(), bytes.fromhex(salt), _ITER).hex()

def _create(c, email, name, password, is_admin=0, balance=0):
    uid = secrets.token_hex(8)
    salt = secrets.token_hex(16)
    c.execute("INSERT INTO users(id,email,name,pw_hash,pw_salt,is_admin,balance,created) "
              "VALUES(?,?,?,?,?,?,?,?)",
              (uid, email.lower().strip(), (name or "").strip(), _hash(password, salt), salt,
               is_admin, balance, _now()))
    return uid

# ── setup ─────────────────────────────────────────────────────────────
def init(data_dir, default_balance=100, seed_admin=None):
    """Create tables if needed and, when no admin exists yet, seed one.
    seed_admin = (email, password)."""
    global _DB, DEFAULT_BALANCE
    _DB = os.path.join(str(data_dir), "users.db")
    DEFAULT_BALANCE = default_balance
    with _db() as c:
        # WAL greatly improves read/write concurrency and avoids most
        # "database is locked" errors. It's a persistent, per-file setting.
        c.execute("PRAGMA journal_mode=WAL")
        c.execute("""CREATE TABLE IF NOT EXISTS users(
            id TEXT PRIMARY KEY, email TEXT UNIQUE NOT NULL, name TEXT,
            pw_hash TEXT NOT NULL, pw_salt TEXT NOT NULL,
            is_admin INTEGER DEFAULT 0, balance REAL DEFAULT 0, created TEXT,
            active INTEGER DEFAULT 1)""")
        c.execute("""CREATE TABLE IF NOT EXISTS sessions(
            token TEXT PRIMARY KEY, user_id TEXT, created TEXT)""")
        # migrate older DBs that predate the `active` column
        cols = [r["name"] for r in c.execute("PRAGMA table_info(users)").fetchall()]
        if "active" not in cols:
            c.execute("ALTER TABLE users ADD COLUMN active INTEGER DEFAULT 1")
    if seed_admin:
        email, password = seed_admin
        with _lock, _db() as c:
            n = c.execute("SELECT COUNT(*) n FROM users WHERE is_admin=1").fetchone()["n"]
            if n == 0 and not c.execute("SELECT 1 FROM users WHERE email=?", (email.lower().strip(),)).fetchone():
                _create(c, email, "Admin", password, is_admin=1, balance=default_balance)

# ── accounts ──────────────────────────────────────────────────────────
def signup(email, name, password):
    """Create a normal user. Returns (user_id, None) or (None, error_message)."""
    email = (email or "").lower().strip()
    if not email or "@" not in email or "." not in email.split("@")[-1]:
        return (None, "Enter a valid email address.")
    if not password or len(password) < 6:
        return (None, "Password must be at least 6 characters.")
    with _lock, _db() as c:
        if c.execute("SELECT 1 FROM users WHERE email=?", (email,)).fetchone():
            return (None, "An account with this email already exists.")
        uid = _create(c, email, name or email.split("@")[0], password,
                      is_admin=0, balance=DEFAULT_BALANCE)
    return (uid, None)

def login(email, password):
    """Return user dict on success, else None."""
    email = (email or "").lower().strip()
    with _db() as c:
        u = c.execute("SELECT * FROM users WHERE email=?", (email,)).fetchone()
    if not u:
        return None
    if not secrets.compare_digest(_hash(password, u["pw_salt"]), u["pw_hash"]):
        return None
    return _dict(u)

# ── sessions ──────────────────────────────────────────────────────────
def create_session(uid):
    tok = secrets.token_urlsafe(32)
    with _db() as c:
        c.execute("INSERT INTO sessions(token,user_id,created) VALUES(?,?,?)", (tok, uid, _now()))
    return tok

def destroy_session(tok):
    if not tok: return
    with _db() as c:
        c.execute("DELETE FROM sessions WHERE token=?", (tok,))

def user_by_token(tok):
    if not tok: return None
    with _db() as c:
        r = c.execute("SELECT u.* FROM sessions s JOIN users u ON u.id=s.user_id "
                      "WHERE s.token=? AND u.active=1", (tok,)).fetchone()
    return _dict(r)

def user_by_id(uid):
    if not uid: return None
    with _db() as c:
        return _dict(c.execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone())

# ── balance ───────────────────────────────────────────────────────────
def get_balance(uid):
    u = user_by_id(uid)
    return float(u["balance"]) if u else 0.0

def adjust_balance(uid, delta, allow_negative=True):
    """Add delta (may be negative) to a user's balance atomically.
    If allow_negative is False, refuses when the result would go below 0.
    Returns the new balance, or None if the user is unknown / refused."""
    with _lock, _db() as c:
        r = c.execute("SELECT balance FROM users WHERE id=?", (uid,)).fetchone()
        if not r:
            return None
        newb = float(r["balance"]) + float(delta)
        if not allow_negative and newb < 0:
            return None
        c.execute("UPDATE users SET balance=? WHERE id=?", (newb, uid))
    return newb

# ── admin ─────────────────────────────────────────────────────────────
def list_users():
    with _db() as c:
        rows = c.execute("SELECT id,email,name,is_admin,balance,created,active FROM users "
                         "ORDER BY is_admin DESC, created").fetchall()
    return [_dict(r) for r in rows]

def set_admin(uid, is_admin):
    with _db() as c:
        c.execute("UPDATE users SET is_admin=? WHERE id=?", (1 if is_admin else 0, uid))

def set_active(uid, active):
    """Pause (active=0) or resume (active=1) an account. Paused users can't log in
    and their existing sessions stop working."""
    with _db() as c:
        c.execute("UPDATE users SET active=? WHERE id=?", (1 if active else 0, uid))
        if not active:
            c.execute("DELETE FROM sessions WHERE user_id=?", (uid,))

def delete_user(uid):
    with _db() as c:
        c.execute("DELETE FROM sessions WHERE user_id=?", (uid,))
        c.execute("DELETE FROM users WHERE id=?", (uid,))

def admin_count():
    with _db() as c:
        return c.execute("SELECT COUNT(*) n FROM users WHERE is_admin=1 AND active=1").fetchone()["n"]