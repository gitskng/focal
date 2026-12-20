from __future__ import annotations

import hashlib
import hmac
import os
import re
import secrets
import shutil
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Iterator

USERNAME_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9_.-]{1,31}$")

AUTH_SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    username TEXT NOT NULL UNIQUE,
    display_name TEXT NOT NULL,
    password_hash TEXT NOT NULL,
    is_admin INTEGER NOT NULL DEFAULT 0,
    projects_dir TEXT NOT NULL DEFAULT '',
    ics_token TEXT NOT NULL UNIQUE,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS sessions (
    token_hash TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    created_at TEXT NOT NULL,
    expires_at TEXT NOT NULL
);
"""


def _now_iso() -> str:
    return datetime.now().replace(microsecond=0).isoformat()


def _base_data_dir() -> Path:
    app_root = Path(__file__).resolve().parent.parent
    d = Path(os.environ.get("FOCAL_DATA_DIR", app_root / "data"))
    d.mkdir(parents=True, exist_ok=True)
    return d


@contextmanager
def _auth_conn() -> Iterator[sqlite3.Connection]:
    db_file = _base_data_dir() / "auth.db"
    conn = sqlite3.connect(db_file, timeout=15.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    conn.executescript(AUTH_SCHEMA)
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def _hash_password(password: str) -> str:
    if len(password) < 6:
        raise ValueError("Password must be at least 6 characters")
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=16384, r=8, p=1, dklen=32)
    return f"scrypt${salt.hex()}${digest.hex()}"


def _verify_password(password: str, stored: str) -> bool:
    try:
        algo, salt_hex, hash_hex = stored.split("$", 2)
        if algo != "scrypt":
            return False
        salt = bytes.fromhex(salt_hex)
        expected = bytes.fromhex(hash_hex)
        actual = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=16384, r=8, p=1, dklen=len(expected))
        return hmac.compare_digest(actual, expected)
    except Exception:
        return False


def _hash_session_token(raw_token: str) -> str:
    return hashlib.sha256(f"focal-sess:{raw_token}".encode("utf-8")).hexdigest()


def _normalize_username(username: str) -> tuple[str, str]:
    disp = username.strip()
    if not USERNAME_RE.match(disp):
        raise ValueError("Username must be 2–32 characters (letters, numbers, _, ., -)")
    return disp.lower(), disp


def _row_to_user(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": row["id"],
        "username": row["username"],
        "display_name": row["display_name"],
        "is_admin": bool(row["is_admin"]),
        "projects_dir": row["projects_dir"],
        "ics_token": row["ics_token"],
        "created_at": row["created_at"],
    }


def user_count() -> int:
    with _auth_conn() as conn:
        return int(conn.execute("SELECT COUNT(*) FROM users").fetchone()[0])


def list_users() -> list[dict[str, Any]]:
    with _auth_conn() as conn:
        rows = conn.execute("SELECT * FROM users ORDER BY id ASC").fetchall()
        return [_row_to_user(r) for r in rows]


def get_default_cli_user() -> dict[str, Any] | None:
    with _auth_conn() as conn:
        row = conn.execute("SELECT * FROM users ORDER BY is_admin DESC, id ASC LIMIT 1").fetchone()
        return _row_to_user(row) if row else None


def get_user_by_username(username: str) -> dict[str, Any] | None:
    uname = username.strip().lower()
    with _auth_conn() as conn:
        row = conn.execute("SELECT * FROM users WHERE username = ?", (uname,)).fetchone()
        return _row_to_user(row) if row else None


def _seed_user_storage(uname: str, migrate_legacy: bool = False) -> None:
    app_root = Path(__file__).resolve().parent.parent
    data_dir = _base_data_dir()
    users_db_dir = data_dir / "users"
    users_db_dir.mkdir(parents=True, exist_ok=True)
    user_db = users_db_dir / f"{uname}.db"

    legacy_db = data_dir / "focal.db"
    if migrate_legacy and legacy_db.is_file() and not user_db.exists():
        shutil.copy2(legacy_db, user_db)

    base_prot = Path(os.environ.get("FOCAL_PROTOCOLS_DIR", app_root / "protocols"))
    user_prot = base_prot / "users" / uname
    user_prot.mkdir(parents=True, exist_ok=True)
    starter = base_prot / "_example_sop.md"
    if starter.is_file() and not any(user_prot.glob("*.md")):
        shutil.copy2(starter, user_prot / "_example_sop.md")


def register_initial_admin(username: str, password: str, projects_dir: str = "") -> dict[str, Any]:
    uname, disp = _normalize_username(username)
    pw_hash = _hash_password(password)
    default_pdir = (
        projects_dir.strip()
        or os.environ.get("FOCAL_PROJECTS_DIR", "").strip()
        or os.environ.get("FOCAL_DEFAULT_PROJECTS_DIR", "").strip()
    )
    ics_tok = secrets.token_urlsafe(24)
    ts = _now_iso()

    with _auth_conn() as conn:
        conn.execute("BEGIN IMMEDIATE")
        existing_cnt = conn.execute("SELECT COUNT(*) FROM users").fetchone()[0]
        if existing_cnt > 0:
            raise PermissionError("Initial setup is complete. Sign in with an existing account.")
        conn.execute(
            """
            INSERT INTO users (username, display_name, password_hash, is_admin, projects_dir, ics_token, created_at)
            VALUES (?, ?, ?, 1, ?, ?, ?)
            """,
            (uname, disp, pw_hash, default_pdir, ics_tok, ts),
        )
        row = conn.execute("SELECT * FROM users WHERE username = ?", (uname,)).fetchone()

    _seed_user_storage(uname, migrate_legacy=True)
    return _row_to_user(row)


def create_user(username: str, password: str, projects_dir: str = "", is_admin: bool = False) -> dict[str, Any]:
    uname, disp = _normalize_username(username)
    pw_hash = _hash_password(password)
    ics_tok = secrets.token_urlsafe(24)
    ts = _now_iso()
    with _auth_conn() as conn:
        if conn.execute("SELECT 1 FROM users WHERE username = ?", (uname,)).fetchone():
            raise FileExistsError(f"Account '{uname}' already exists")
        conn.execute(
            """
            INSERT INTO users (username, display_name, password_hash, is_admin, projects_dir, ics_token, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (uname, disp, pw_hash, 1 if is_admin else 0, projects_dir.strip(), ics_tok, ts),
        )
        row = conn.execute("SELECT * FROM users WHERE username = ?", (uname,)).fetchone()
    _seed_user_storage(uname, migrate_legacy=False)
    return _row_to_user(row)


def create_session(user_id: int, days: int = 30) -> str:
    raw_tok = secrets.token_urlsafe(32)
    tok_hash = _hash_session_token(raw_tok)
    now = datetime.now().replace(microsecond=0)
    exp = (now + timedelta(days=days)).isoformat()
    with _auth_conn() as conn:
        conn.execute("DELETE FROM sessions WHERE expires_at < ?", (now.isoformat(),))
        conn.execute(
            "INSERT INTO sessions (token_hash, user_id, created_at, expires_at) VALUES (?, ?, ?, ?)",
            (tok_hash, user_id, now.isoformat(), exp),
        )
    return raw_tok


def authenticate(username: str, password: str) -> tuple[dict[str, Any], str]:
    uname = username.strip().lower()
    with _auth_conn() as conn:
        row = conn.execute("SELECT * FROM users WHERE username = ?", (uname,)).fetchone()
        if not row or not _verify_password(password, row["password_hash"]):
            raise PermissionError("Invalid username or password")
        user = _row_to_user(row)
    _seed_user_storage(user["username"], migrate_legacy=False)
    tok = create_session(user["id"])
    return user, tok


def get_user_by_session(raw_token: str) -> dict[str, Any] | None:
    if not raw_token:
        return None
    tok_hash = _hash_session_token(raw_token)
    now_str = _now_iso()
    with _auth_conn() as conn:
        row = conn.execute(
            """
            SELECT u.* FROM sessions s
            JOIN users u ON u.id = s.user_id
            WHERE s.token_hash = ? AND s.expires_at >= ?
            """,
            (tok_hash, now_str),
        ).fetchone()
        return _row_to_user(row) if row else None


def get_user_by_ics_token(ics_token: str) -> dict[str, Any] | None:
    if not ics_token:
        return None
    with _auth_conn() as conn:
        row = conn.execute("SELECT * FROM users WHERE ics_token = ?", (ics_token,)).fetchone()
        return _row_to_user(row) if row else None


def logout_session(raw_token: str) -> None:
    if not raw_token:
        return
    with _auth_conn() as conn:
        conn.execute("DELETE FROM sessions WHERE token_hash = ?", (_hash_session_token(raw_token),))


def set_password(username: str, new_password: str) -> None:
    uname = username.strip().lower()
    pw_hash = _hash_password(new_password)
    with _auth_conn() as conn:
        cur = conn.execute("UPDATE users SET password_hash = ? WHERE username = ?", (pw_hash, uname))
        if cur.rowcount == 0:
            raise KeyError(f"Unknown user: {username}")


def update_user_projects_dir(user_id: int, projects_dir: str) -> dict[str, Any]:
    with _auth_conn() as conn:
        conn.execute("UPDATE users SET projects_dir = ? WHERE id = ?", (projects_dir.strip(), user_id))
        row = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
        if not row:
            raise KeyError("User not found")
        return _row_to_user(row)
