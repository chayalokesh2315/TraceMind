"""Local account registration and signed dashboard sessions."""
import base64, hashlib, hmac, os, secrets, sqlite3, time
from contextlib import contextmanager


class Auth:
    def __init__(self, password=None, secret=None, ttl=8 * 3600, account_db="data/users.db"):
        self.password, self.ttl = password or None, ttl
        self.secret = (secret or secrets.token_hex(32)).encode()
        self.account_db = account_db
        parent = os.path.dirname(os.path.abspath(account_db))
        os.makedirs(parent, exist_ok=True)
        with self._db() as db:
            db.execute("CREATE TABLE IF NOT EXISTS users (id INTEGER PRIMARY KEY AUTOINCREMENT, email TEXT NOT NULL UNIQUE COLLATE NOCASE, display_name TEXT NOT NULL, password_hash BLOB NOT NULL, salt BLOB NOT NULL, created_at INTEGER NOT NULL)")

    def _connect(self):
        db = sqlite3.connect(self.account_db, timeout=10)
        db.execute("PRAGMA journal_mode=WAL")
        return db

    @contextmanager
    def _db(self):
        db = self._connect()
        try:
            yield db
            db.commit()
        except Exception:
            db.rollback()
            raise
        finally:
            db.close()

    @property
    def enabled(self):
        # The CLI always supplies a bootstrap password; tests may intentionally use open mode.
        return bool(self.password)

    def user_count(self):
        with self._db() as db:
            return db.execute("SELECT COUNT(*) FROM users").fetchone()[0]

    def registration_available(self):
        return self.user_count() == 0

    @staticmethod
    def _password_hash(password, salt):
        return hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, 310000, dklen=32)

    def register(self, email, password, display_name):
        email = (email or "").strip().lower()
        display_name = (display_name or "").strip()
        if len(email) > 254 or not re_email(email):
            raise ValueError("Enter a valid email address.")
        if len(display_name) < 2 or len(display_name) > 80:
            raise ValueError("Name must contain 2 to 80 characters.")
        if not isinstance(password, str) or len(password) < 10 or len(password) > 256:
            raise ValueError("Password must contain 10 to 256 characters.")
        salt = secrets.token_bytes(16)
        digest = self._password_hash(password, salt)
        try:
            with self._db() as db:
                count = db.execute("SELECT COUNT(*) FROM users").fetchone()[0]
                if count:
                    raise ValueError("Registration is closed because the workspace owner account already exists.")
                cur = db.execute("INSERT INTO users(email, display_name, password_hash, salt, created_at) VALUES(?,?,?,?,?)", (email, display_name, digest, salt, int(time.time())))
                return {"id": str(cur.lastrowid), "email": email, "display_name": display_name}
        except sqlite3.IntegrityError:
            raise ValueError("An account with this email already exists.")

    def authenticate(self, email, password):
        email = (email or "").strip().lower()
        with self._db() as db:
            row = db.execute("SELECT id,email,display_name,password_hash,salt FROM users WHERE email=?", (email,)).fetchone()
        if not row:
            # Constant-cost dummy hash makes unknown-account checks less distinguishable.
            self._password_hash(password or "", b"\0" * 16)
            return None
        actual = self._password_hash(password or "", row[4])
        if not hmac.compare_digest(actual, row[3]):
            return None
        return {"id": str(row[0]), "email": row[1], "display_name": row[2]}

    def check_password(self, given):
        a = hashlib.sha256((given or "").encode()).digest()
        b = hashlib.sha256((self.password or "").encode()).digest()
        return bool(self.password) and hmac.compare_digest(a, b)

    def _sig(self, payload):
        return hmac.new(self.secret, payload.encode(), hashlib.sha256).hexdigest()

    def make_token(self, user_id="legacy", now=None):
        exp = int((now or time.time()) + self.ttl)
        payload = f"{exp}:{user_id}"
        encoded = base64.urlsafe_b64encode(payload.encode()).decode().rstrip("=")
        return f"{encoded}.{self._sig(encoded)}"

    def valid_token(self, token, now=None):
        try:
            encoded, sig = (token or "").split(".", 1)
            if not hmac.compare_digest(sig, self._sig(encoded)):
                return False
            payload = base64.urlsafe_b64decode(encoded + "=" * (-len(encoded) % 4)).decode()
            exp, _user_id = payload.split(":", 1)
            return int(exp) > (now or time.time())
        except (ValueError, TypeError, UnicodeDecodeError):
            return False


def re_email(value):
    import re
    return bool(re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", value))


class RateLimiter:
    def __init__(self, max_fail=5, window=300):
        self.max_fail, self.window, self.fails = max_fail, window, {}

    def _recent(self, key, now):
        self.fails[key] = [t for t in self.fails.get(key, []) if now - t < self.window]
        return self.fails[key]

    def blocked(self, key, now=None):
        return len(self._recent(key, now or time.time())) >= self.max_fail

    def fail(self, key, now=None):
        self._recent(key, now or time.time()).append(now or time.time())

    def reset(self, key):
        self.fails.pop(key, None)
