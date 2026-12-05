"""كلمات المرور (scrypt) والجلسات والأدوار وتقييد محاولات الدخول."""
import datetime
import hashlib
import hmac
import secrets
import threading
import time

from .errors import bad

SESSION_HOURS = 12
MIN_PASSWORD = 8
_SCRYPT = dict(n=2**14, r=8, p=1, dklen=32)


def _hash(password, salt_hex):
    return hashlib.scrypt(password.encode("utf-8"), salt=bytes.fromhex(salt_hex), **_SCRYPT).hex()


def check_password_strength(password):
    if not isinstance(password, str) or len(password) < MIN_PASSWORD:
        raise bad(f"كلمة المرور لا تقل عن {MIN_PASSWORD} أحرف")


def _now():
    return datetime.datetime.now()


def _fmt(dt):
    return dt.strftime("%Y-%m-%d %H:%M:%S")


def create_user(conn, username, name, role, password, must_change=False):
    username = (username or "").strip()
    if not username or len(username) > 40:
        raise bad("اسم المستخدم مطلوب")
    if role not in ("admin", "viewer"):
        raise bad("الدور غير صالح")
    check_password_strength(password)
    salt = secrets.token_hex(16)
    cur = conn.execute(
        "INSERT INTO users(username,name,role,pw_salt,pw_hash,must_change,active,created_at) "
        "VALUES(?,?,?,?,?,?,1,?)",
        (username, (name or username).strip(), role, salt, _hash(password, salt), int(bool(must_change)), _fmt(_now())),
    )
    return cur.lastrowid


def set_password(conn, user_id, password, must_change=False):
    check_password_strength(password)
    salt = secrets.token_hex(16)
    conn.execute(
        "UPDATE users SET pw_salt=?, pw_hash=?, must_change=? WHERE id=?",
        (salt, _hash(password, salt), int(bool(must_change)), user_id),
    )


def authenticate(conn, username, password):
    row = conn.execute(
        "SELECT * FROM users WHERE username=? AND active=1", ((username or "").strip(),)
    ).fetchone()
    # نحسب التجزئة دائماً كي لا يتسرب وجود المستخدم من زمن الاستجابة
    salt = row["pw_salt"] if row else "00" * 16
    candidate = _hash(password or "", salt)
    if row and hmac.compare_digest(candidate, row["pw_hash"]):
        return dict(row)
    return None


def _token_hash(token):
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def create_session(conn, user_id):
    token = secrets.token_urlsafe(32)
    now = _now()
    conn.execute("DELETE FROM sessions WHERE expires_at < ?", (_fmt(now),))
    conn.execute(
        "INSERT INTO sessions(token_hash,user_id,created_at,expires_at) VALUES(?,?,?,?)",
        (_token_hash(token), user_id, _fmt(now), _fmt(now + datetime.timedelta(hours=SESSION_HOURS))),
    )
    return token


def session_user(conn, token):
    if not token:
        return None
    row = conn.execute(
        "SELECT u.id, u.username, u.name, u.role, u.must_change FROM sessions s "
        "JOIN users u ON u.id = s.user_id "
        "WHERE s.token_hash=? AND s.expires_at >= ? AND u.active=1",
        (_token_hash(token), _fmt(_now())),
    ).fetchone()
    return dict(row) if row else None


def destroy_session(conn, token):
    if token:
        conn.execute("DELETE FROM sessions WHERE token_hash=?", (_token_hash(token),))


def destroy_user_sessions(conn, user_id):
    conn.execute("DELETE FROM sessions WHERE user_id=?", (user_id,))


class LoginThrottle:
    """5 محاولات فاشلة خلال 5 دقائق تقفل الدخول 5 دقائق (حسب المستخدم + العنوان)."""

    def __init__(self, max_fail=5, window=300, lock=300):
        self.max_fail, self.window, self.lock = max_fail, window, lock
        self._fails = {}
        self._lock = threading.Lock()

    def blocked_for(self, key):
        with self._lock:
            rec = self._fails.get(key)
            if rec and rec.get("until", 0) > time.time():
                return int(rec["until"] - time.time()) + 1
            return 0

    def failure(self, key):
        with self._lock:
            now = time.time()
            rec = self._fails.get(key)
            if not rec or now - rec["first"] > self.window:
                rec = {"first": now, "n": 0}
            rec["n"] += 1
            if rec["n"] >= self.max_fail:
                rec["until"] = now + self.lock
                rec["n"] = 0
                rec["first"] = now
            self._fails[key] = rec

    def success(self, key):
        with self._lock:
            self._fails.pop(key, None)
