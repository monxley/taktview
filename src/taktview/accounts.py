"""Admin accounts, hashed sessions, and login rate limiting."""

from __future__ import annotations

import hashlib
import hmac
import logging
import os
import secrets
import sqlite3
import string
import threading
import time
from pathlib import Path

logger = logging.getLogger(__name__)

SCRYPT_N = 2**14
SCRYPT_R = 8
SCRYPT_P = 1
SESSION_TTL_S = 12 * 60 * 60
MAX_FAILURES = 5
LOCKOUT_S = 60
COOKIE_NAME = "taktview_session"
DEFAULT_ADMIN_USER = "AdminTakt"
PASSWORD_SYMBOLS = "!@#$%^&*-_=+"

SCHEMA = """
CREATE TABLE IF NOT EXISTS admins (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    username TEXT NOT NULL UNIQUE,
    password_hash TEXT NOT NULL,
    must_change_password INTEGER NOT NULL DEFAULT 0,
    created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS sessions (
    token_hash TEXT PRIMARY KEY,
    username TEXT NOT NULL,
    csrf_hash TEXT NOT NULL,
    expires_at REAL NOT NULL,
    created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS login_attempts (
    key TEXT PRIMARY KEY,
    failures INTEGER NOT NULL,
    window_start REAL NOT NULL,
    locked_until REAL NOT NULL
);
"""


class AuthError(ValueError):
    """Raised for login, bootstrap, or session problems."""


def default_admin_user() -> str:
    return os.environ.get("TAKTVIEW_ADMIN_USER", DEFAULT_ADMIN_USER).strip() or DEFAULT_ADMIN_USER


def generate_password(length: int = 24) -> str:
    alphabet = string.ascii_letters + string.digits + PASSWORD_SYMBOLS
    while True:
        password = "".join(secrets.choice(alphabet) for _ in range(max(20, length)))
        if (
            any(char.islower() for char in password)
            and any(char.isupper() for char in password)
            and any(char.isdigit() for char in password)
            and any(char in PASSWORD_SYMBOLS for char in password)
        ):
            return password


def hash_password(password: str, salt: bytes | None = None) -> str:
    salt = salt or os.urandom(16)
    digest = hashlib.scrypt(
        password.encode("utf-8"),
        salt=salt,
        n=SCRYPT_N,
        r=SCRYPT_R,
        p=SCRYPT_P,
        dklen=32,
    )
    return f"scrypt${salt.hex()}${digest.hex()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        scheme, salt_hex, digest_hex = stored.split("$", 2)
    except ValueError:
        return False
    if scheme != "scrypt":
        return False
    candidate = hash_password(password, bytes.fromhex(salt_hex))
    return hmac.compare_digest(candidate, stored)


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def initial_admin_path(data_dir: str | Path) -> Path:
    return Path(data_dir) / "initial-admin.txt"


def write_initial_admin_file(path: Path, username: str, password: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".txt.tmp")
    tmp.write_text(f"username={username}\npassword={password}\n", encoding="utf-8")
    os.chmod(tmp, 0o600)
    tmp.replace(path)
    os.chmod(path, 0o600)


def read_initial_admin_file(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    if not path.exists():
        return values
    for line in path.read_text(encoding="utf-8").splitlines():
        if "=" in line:
            key, value = line.split("=", 1)
            values[key.strip()] = value.strip()
    return values


class AccountStore:
    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(self.path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._conn.executescript(SCHEMA)
        self._ensure_must_change_column()
        self._ensure_csrf_column()
        self._conn.commit()

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    def admin_count(self) -> int:
        with self._lock:
            row = self._conn.execute("SELECT COUNT(*) AS n FROM admins").fetchone()
            return int(row["n"])

    def create_admin(self, username: str, password: str, must_change: bool = False) -> None:
        cleaned = username.strip()
        if len(cleaned) < 1:
            raise AuthError("Please choose a username.")
        if len(password) < 8:
            raise AuthError("Password must be at least 8 characters.")
        with self._lock:
            if self._admin_count() > 0:
                raise AuthError("An admin account already exists.")
            self._create_admin(cleaned, password, must_change)

    def _admin_count(self) -> int:
        row = self._conn.execute("SELECT COUNT(*) AS n FROM admins").fetchone()
        return int(row["n"])

    def _create_admin(self, username: str, password: str, must_change: bool) -> None:
        self._conn.execute(
            """
            INSERT INTO admins (username, password_hash, must_change_password, created_at)
            VALUES (?, ?, ?, ?)
            """,
            (username, hash_password(password), 1 if must_change else 0, time.time()),
        )
        self._conn.commit()

    def authenticate(self, username: str, password: str) -> bool:
        with self._lock:
            row = self._conn.execute(
                "SELECT password_hash FROM admins WHERE username = ?",
                (username.strip(),),
            ).fetchone()
        if row is None:
            verify_password(password, hash_password("invalid-password"))
            return False
        return verify_password(password, str(row["password_hash"]))

    def must_change_password(self, username: str | None = None) -> bool:
        with self._lock:
            if username:
                row = self._conn.execute(
                    "SELECT must_change_password FROM admins WHERE username = ?",
                    (username,),
                ).fetchone()
            else:
                row = self._conn.execute(
                    "SELECT must_change_password FROM admins ORDER BY id ASC LIMIT 1"
                ).fetchone()
            return bool(row and int(row["must_change_password"]))

    def change_password(
        self,
        username: str,
        current_password: str,
        new_password: str,
        new_username: str | None = None,
    ) -> str:
        if not self.authenticate(username, current_password):
            raise AuthError("Current password is incorrect.")
        if len(new_password) < 8:
            raise AuthError("Password must be at least 8 characters.")
        renamed = (new_username or username).strip() or username
        with self._lock:
            self._change_password(username, new_password, renamed)
        return renamed

    def _change_password(self, username: str, new_password: str, renamed: str) -> None:
        self._conn.execute(
            """
            UPDATE admins
            SET username = ?, password_hash = ?, must_change_password = 0
            WHERE username = ?
            """,
            (renamed, hash_password(new_password), username),
        )
        self._conn.execute("DELETE FROM sessions WHERE username = ?", (username,))
        self._conn.commit()

    def create_session(self, username: str) -> tuple[str, str]:
        with self._lock:
            return self._create_session(username)

    def _create_session(self, username: str) -> tuple[str, str]:
        self._revoke_user_sessions(username)
        token = secrets.token_hex(32)
        csrf = secrets.token_hex(32)
        now = time.time()
        self._conn.execute(
            """
            INSERT INTO sessions (token_hash, username, csrf_hash, expires_at, created_at)
            VALUES (?, ?, ?, ?, ?)
            """,
            (hash_token(token), username.strip(), hash_token(csrf), now + SESSION_TTL_S, now),
        )
        self._conn.commit()
        return token, csrf

    def session_username(self, token: str | None) -> str | None:
        if not token:
            return None
        with self._lock:
            row = self._conn.execute(
                "SELECT username, expires_at FROM sessions WHERE token_hash = ?",
                (hash_token(token),),
            ).fetchone()
            if row is None:
                return None
            if float(row["expires_at"]) < time.time():
                self._revoke_session(token)
                return None
            return str(row["username"])

    def csrf_matches(self, token: str | None, csrf: str | None) -> bool:
        if not token or not csrf:
            return False
        with self._lock:
            row = self._conn.execute(
                "SELECT csrf_hash FROM sessions WHERE token_hash = ?",
                (hash_token(token),),
            ).fetchone()
            if row is None:
                return False
            return hmac.compare_digest(str(row["csrf_hash"]), hash_token(csrf))

    def revoke_session(self, token: str | None) -> None:
        if not token:
            return
        with self._lock:
            self._revoke_session(token)

    def _revoke_session(self, token: str) -> None:
        self._conn.execute("DELETE FROM sessions WHERE token_hash = ?", (hash_token(token),))
        self._conn.commit()

    def revoke_user_sessions(self, username: str) -> None:
        with self._lock:
            self._revoke_user_sessions(username)

    def _revoke_user_sessions(self, username: str) -> None:
        self._conn.execute("DELETE FROM sessions WHERE username = ?", (username.strip(),))
        self._conn.commit()

    def check_rate_limit(self, ip: str, username: str) -> None:
        now = time.time()
        with self._lock:
            for key in (f"ip:{ip}", f"user:{username.strip().lower()}"):
                row = self._conn.execute(
                    "SELECT locked_until FROM login_attempts WHERE key = ?",
                    (key,),
                ).fetchone()
                if row is not None and float(row["locked_until"]) > now:
                    raise AuthError("Too many tries. Wait a minute and try again.")

    def record_failure(self, ip: str, username: str) -> None:
        now = time.time()
        with self._lock:
            self._record_failure(ip, username, now)

    def _record_failure(self, ip: str, username: str, now: float) -> None:
        for key in (f"ip:{ip}", f"user:{username.strip().lower()}"):
            row = self._conn.execute(
                "SELECT failures, window_start FROM login_attempts WHERE key = ?",
                (key,),
            ).fetchone()
            failures = 1
            window_start = now
            if row is not None and now - float(row["window_start"]) < LOCKOUT_S:
                failures = int(row["failures"]) + 1
                window_start = float(row["window_start"])
            locked_until = now + LOCKOUT_S if failures >= MAX_FAILURES else 0.0
            self._conn.execute(
                """
                INSERT INTO login_attempts (key, failures, window_start, locked_until)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(key) DO UPDATE SET
                    failures = excluded.failures,
                    window_start = excluded.window_start,
                    locked_until = excluded.locked_until
                """,
                (key, failures, window_start, locked_until),
            )
        self._conn.commit()

    def clear_failures(self, ip: str, username: str) -> None:
        with self._lock:
            self._conn.execute(
                "DELETE FROM login_attempts WHERE key IN (?, ?)",
                (f"ip:{ip}", f"user:{username.strip().lower()}"),
            )
            self._conn.commit()

    def _ensure_must_change_column(self) -> None:
        columns = {
            str(row["name"]) for row in self._conn.execute("PRAGMA table_info(admins)").fetchall()
        }
        if "must_change_password" not in columns:
            self._conn.execute(
                "ALTER TABLE admins ADD COLUMN must_change_password INTEGER NOT NULL DEFAULT 0"
            )

    def _ensure_csrf_column(self) -> None:
        columns = {
            str(row["name"]) for row in self._conn.execute("PRAGMA table_info(sessions)").fetchall()
        }
        if columns and "csrf_hash" not in columns:
            self._conn.execute("ALTER TABLE sessions ADD COLUMN csrf_hash TEXT NOT NULL DEFAULT ''")


def ensure_initial_admin(store: AccountStore, data_dir: str | Path) -> None:
    if store.admin_count() > 0:
        return
    username = default_admin_user()
    env_password = os.environ.get("TAKTVIEW_ADMIN_PASS", "").strip()
    path = initial_admin_path(data_dir)
    if env_password:
        store.create_admin(username, env_password, must_change=False)
        if path.exists():
            path.unlink()
        logger.info("Created admin account from TAKTVIEW_ADMIN_USER / TAKTVIEW_ADMIN_PASS.")
        return
    password = generate_password()
    store.create_admin(username, password, must_change=True)
    write_initial_admin_file(path, username, password)
    print(
        "\nTaktview first login\n"
        f"  Username: {username}\n"
        f"  Password: {password}\n"
        "  Open the dashboard and set your own password.\n",
        flush=True,
    )
    logger.info("Wrote first-login credentials to %s", path)
