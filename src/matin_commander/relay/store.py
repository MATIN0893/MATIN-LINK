from __future__ import annotations

import hashlib
import hmac
import json
import os
from pathlib import Path
import re
import secrets
import sqlite3
import threading
import time
import uuid


class RelayConflict(ValueError):
    pass


class RelayStore:
    password_iterations = 310_000

    def __init__(self, path: Path) -> None:
        self.path = path
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._initialize()

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.path, timeout=10)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys=ON")
        return connection

    def _initialize(self) -> None:
        statements = [
            """CREATE TABLE IF NOT EXISTS owners (
                id TEXT PRIMARY KEY, username TEXT NOT NULL UNIQUE,
                password_hash TEXT NOT NULL, created_at REAL NOT NULL
            )""",
            """CREATE TABLE IF NOT EXISTS owner_sessions (
                token_hash TEXT PRIMARY KEY, owner_id TEXT NOT NULL REFERENCES owners(id),
                expires_at REAL NOT NULL
            )""",
            """CREATE TABLE IF NOT EXISTS browser_sessions (
                token_hash TEXT PRIMARY KEY, owner_id TEXT NOT NULL REFERENCES owners(id),
                csrf TEXT NOT NULL, expires_at REAL NOT NULL
            )""",
            """CREATE TABLE IF NOT EXISTS pairings (
                code_hash TEXT PRIMARY KEY, owner_id TEXT NOT NULL REFERENCES owners(id),
                expires_at REAL NOT NULL
            )""",
            """CREATE TABLE IF NOT EXISTS devices (
                id TEXT PRIMARY KEY, owner_id TEXT NOT NULL REFERENCES owners(id),
                name TEXT NOT NULL, token_hash TEXT NOT NULL, tools_json TEXT NOT NULL DEFAULT '[]',
                created_at REAL NOT NULL, last_seen REAL, revoked INTEGER NOT NULL DEFAULT 0
            )""",
            """CREATE TABLE IF NOT EXISTS oauth_clients (
                client_id TEXT PRIMARY KEY, name TEXT NOT NULL, redirect_uris TEXT NOT NULL,
                created_at REAL NOT NULL
            )""",
            """CREATE TABLE IF NOT EXISTS oauth_codes (
                code_hash TEXT PRIMARY KEY, client_id TEXT NOT NULL REFERENCES oauth_clients(client_id),
                owner_id TEXT NOT NULL REFERENCES owners(id), redirect_uri TEXT NOT NULL,
                challenge TEXT NOT NULL, state TEXT NOT NULL, expires_at REAL NOT NULL
            )""",
            """CREATE TABLE IF NOT EXISTS oauth_tokens (
                access_hash TEXT PRIMARY KEY, refresh_hash TEXT NOT NULL UNIQUE,
                client_id TEXT NOT NULL REFERENCES oauth_clients(client_id),
                owner_id TEXT NOT NULL REFERENCES owners(id), expires_at REAL NOT NULL,
                revoked INTEGER NOT NULL DEFAULT 0
            )""",
            """CREATE TABLE IF NOT EXISTS relay_audit (
                id INTEGER PRIMARY KEY AUTOINCREMENT, created_at REAL NOT NULL,
                owner_id TEXT, action TEXT NOT NULL, device_id TEXT, detail TEXT NOT NULL
            )""",
        ]
        with self._lock, self._connect() as connection:
            connection.execute("PRAGMA journal_mode=WAL")
            for statement in statements:
                connection.execute(statement)

    def record_audit(
        self, action: str, owner_id: str | None = None,
        device_id: str | None = None, detail: str = "",
    ) -> None:
        with self._lock, self._connect() as connection:
            connection.execute(
                "INSERT INTO relay_audit(created_at, owner_id, action, device_id, detail) "
                "VALUES (?, ?, ?, ?, ?)",
                (time.time(), owner_id, action[:80], device_id, detail[:200]),
            )

    def recent_audit(self, owner_id: str, limit: int = 100) -> list[dict]:
        with self._lock, self._connect() as connection:
            rows = connection.execute(
                "SELECT created_at, action, device_id, detail FROM relay_audit "
                "WHERE owner_id=? ORDER BY id DESC LIMIT ?",
                (owner_id, max(1, min(limit, 500))),
            ).fetchall()
        return [dict(row) for row in rows]

    @staticmethod
    def _hash(value: str) -> str:
        return hashlib.sha256(value.encode("utf-8")).hexdigest()

    @classmethod
    def _password_hash(cls, password: str, salt: bytes | None = None) -> str:
        salt = salt or os.urandom(16)
        digest = hashlib.pbkdf2_hmac(
            "sha256", password.encode("utf-8"), salt, cls.password_iterations
        )
        return f"pbkdf2_sha256${cls.password_iterations}${salt.hex()}${digest.hex()}"

    @classmethod
    def _verify_password(cls, password: str, encoded: str) -> bool:
        try:
            algorithm, iterations, salt_hex, digest_hex = encoded.split("$")
            if algorithm != "pbkdf2_sha256":
                return False
            actual = hashlib.pbkdf2_hmac(
                "sha256", password.encode("utf-8"), bytes.fromhex(salt_hex),
                int(iterations),
            )
            return hmac.compare_digest(actual.hex(), digest_hex)
        except (ValueError, TypeError):
            return False

    def create_account(self, username: str, password: str) -> str:
        username = username.strip().lower()
        if not re.fullmatch(r"[a-z0-9][a-z0-9_.@+-]{2,63}", username):
            raise ValueError("Username must be 3-64 valid letters, digits, or ._@+-")
        if len(password) < 12 or len(password) > 1024:
            raise ValueError("Password must contain 12-1024 characters")
        owner_id = str(uuid.uuid4())
        with self._lock, self._connect() as connection:
            try:
                connection.execute(
                    "INSERT INTO owners(id, username, password_hash, created_at) VALUES (?, ?, ?, ?)",
                    (owner_id, username, self._password_hash(password), time.time()),
                )
            except sqlite3.IntegrityError as exc:
                raise RelayConflict("Username is already registered") from exc
        self.record_audit("account_created", owner_id)
        return owner_id

    def authenticate_account(self, username: str, password: str) -> str | None:
        if len(password) > 1024:
            return None
        with self._lock, self._connect() as connection:
            owner = connection.execute(
                "SELECT id, password_hash FROM owners WHERE username=?",
                (username.strip().lower(),),
            ).fetchone()
        if owner is None or not self._verify_password(password, owner["password_hash"]):
            self.record_audit("login_failed")
            return None
        self.record_audit("login_succeeded", str(owner["id"]))
        return str(owner["id"])

    def create_owner_session(self, owner_id: str, ttl: int = 12 * 60 * 60) -> str:
        token = secrets.token_urlsafe(32)
        with self._lock, self._connect() as connection:
            connection.execute(
                "INSERT INTO owner_sessions(token_hash, owner_id, expires_at) VALUES (?, ?, ?)",
                (self._hash(token), owner_id, time.time() + ttl),
            )
        return token

    def owner_from_session(self, token: str | None) -> str | None:
        if not token:
            return None
        with self._lock, self._connect() as connection:
            row = connection.execute(
                "SELECT owner_id FROM owner_sessions WHERE token_hash=? AND expires_at>?",
                (self._hash(token), time.time()),
            ).fetchone()
        return str(row["owner_id"]) if row else None

    def create_browser_session(self, owner_id: str, ttl: int = 12 * 60 * 60) -> tuple[str, str]:
        token, csrf = secrets.token_urlsafe(32), secrets.token_urlsafe(24)
        with self._lock, self._connect() as connection:
            connection.execute(
                "INSERT INTO browser_sessions(token_hash, owner_id, csrf, expires_at) VALUES (?, ?, ?, ?)",
                (self._hash(token), owner_id, csrf, time.time() + ttl),
            )
        return token, csrf

    def browser_session(self, token: str | None) -> sqlite3.Row | None:
        if not token:
            return None
        with self._lock, self._connect() as connection:
            return connection.execute(
                "SELECT owner_id, csrf FROM browser_sessions WHERE token_hash=? AND expires_at>?",
                (self._hash(token), time.time()),
            ).fetchone()

    def create_pairing(self, owner_id: str, ttl: int = 300) -> str:
        code = secrets.token_urlsafe(24)
        with self._lock, self._connect() as connection:
            connection.execute(
                "INSERT INTO pairings(code_hash, owner_id, expires_at) VALUES (?, ?, ?)",
                (self._hash(code), owner_id, time.time() + ttl),
            )
        self.record_audit("pairing_created", owner_id)
        return code

    def pair_device(self, code: str, name: str) -> tuple[str, str, str] | None:
        device_id, token = str(uuid.uuid4()), secrets.token_urlsafe(32)
        now = time.time()
        with self._lock, self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            pairing = connection.execute(
                "SELECT owner_id FROM pairings WHERE code_hash=? AND expires_at>?",
                (self._hash(code), now),
            ).fetchone()
            if pairing is None:
                return None
            connection.execute("DELETE FROM pairings WHERE code_hash=?", (self._hash(code),))
            connection.execute(
                """INSERT INTO devices(id, owner_id, name, token_hash, created_at)
                   VALUES (?, ?, ?, ?, ?)""",
                (device_id, pairing["owner_id"], name[:100].strip() or "MATIN device",
                 self._hash(token), now),
            )
        self.record_audit("device_paired", str(pairing["owner_id"]), device_id)
        return device_id, token, str(pairing["owner_id"])

    def device_owner(self, device_id: str) -> str | None:
        with self._lock, self._connect() as connection:
            row = connection.execute(
                "SELECT owner_id FROM devices WHERE id=? AND revoked=0", (device_id,)
            ).fetchone()
        return str(row["owner_id"]) if row else None

    def authenticate_device(self, device_id: str, token: str | None) -> str | None:
        if not token:
            return None
        with self._lock, self._connect() as connection:
            row = connection.execute(
                "SELECT owner_id, token_hash FROM devices WHERE id=? AND revoked=0",
                (device_id,),
            ).fetchone()
        if row and hmac.compare_digest(row["token_hash"], self._hash(token)):
            return str(row["owner_id"])
        return None

    def update_device(self, device_id: str, tools: list[dict]) -> None:
        with self._lock, self._connect() as connection:
            connection.execute(
                "UPDATE devices SET tools_json=?, last_seen=? WHERE id=? AND revoked=0",
                (json.dumps(tools, ensure_ascii=False), time.time(), device_id),
            )

    def touch_device(self, device_id: str) -> None:
        with self._lock, self._connect() as connection:
            connection.execute(
                "UPDATE devices SET last_seen=? WHERE id=? AND revoked=0",
                (time.time(), device_id),
            )

    def get_device(self, device_id: str) -> dict | None:
        with self._lock, self._connect() as connection:
            row = connection.execute(
                "SELECT id, owner_id, name, tools_json, created_at, last_seen, revoked "
                "FROM devices WHERE id=? AND revoked=0",
                (device_id,),
            ).fetchone()
        if not row:
            return None
        data = dict(row)
        data["tools"] = json.loads(data.pop("tools_json"))
        return data

    def list_devices(self, owner_id: str) -> list[dict]:
        with self._lock, self._connect() as connection:
            rows = connection.execute(
                "SELECT id, name, tools_json, created_at, last_seen FROM devices "
                "WHERE owner_id=? AND revoked=0 ORDER BY created_at",
                (owner_id,),
            ).fetchall()
        return [{
            "id": row["id"], "name": row["name"], "created_at": row["created_at"],
            "last_seen": row["last_seen"], "tools": json.loads(row["tools_json"]),
        } for row in rows]

    def revoke_device(self, owner_id: str, device_id: str) -> bool:
        with self._lock, self._connect() as connection:
            cursor = connection.execute(
                "UPDATE devices SET revoked=1, token_hash='' WHERE id=? AND owner_id=? AND revoked=0",
                (device_id, owner_id),
            )
            revoked = cursor.rowcount == 1
        if revoked:
            self.record_audit("device_revoked", owner_id, device_id)
        return revoked

    def revoke_self_device(self, device_id: str) -> bool:
        with self._lock, self._connect() as connection:
            row = connection.execute(
                "SELECT owner_id FROM devices WHERE id=? AND revoked=0", (device_id,),
            ).fetchone()
            cursor = connection.execute(
                "UPDATE devices SET revoked=1, token_hash='' WHERE id=? AND revoked=0",
                (device_id,),
            )
            revoked = cursor.rowcount == 1
        if revoked and row:
            self.record_audit("device_unpaired", str(row["owner_id"]), device_id)
        return revoked

    def register_client(self, name: str, redirect_uris: list[str]) -> str:
        client_id = secrets.token_urlsafe(24)
        with self._lock, self._connect() as connection:
            connection.execute(
                "INSERT INTO oauth_clients(client_id, name, redirect_uris, created_at) VALUES (?, ?, ?, ?)",
                (client_id, name[:100], json.dumps(redirect_uris), time.time()),
            )
        self.record_audit("oauth_client_registered", detail=client_id)
        return client_id

    def get_client(self, client_id: str) -> dict | None:
        with self._lock, self._connect() as connection:
            row = connection.execute(
                "SELECT client_id, name, redirect_uris FROM oauth_clients WHERE client_id=?",
                (client_id,),
            ).fetchone()
        if not row:
            return None
        return {
            "client_id": row["client_id"], "name": row["name"],
            "redirect_uris": json.loads(row["redirect_uris"]),
        }

    def create_oauth_code(
        self, code: str, client_id: str, owner_id: str, redirect_uri: str,
        challenge: str, state: str,
    ) -> None:
        with self._lock, self._connect() as connection:
            connection.execute(
                """INSERT INTO oauth_codes(code_hash, client_id, owner_id, redirect_uri,
                   challenge, state, expires_at) VALUES (?, ?, ?, ?, ?, ?, ?)""",
                (self._hash(code), client_id, owner_id, redirect_uri, challenge,
                 state, time.time() + 300),
            )
        self.record_audit("oauth_authorization_approved", owner_id, detail=client_id)

    def exchange_oauth_code(
        self, code: str, client_id: str, redirect_uri: str, challenge: str,
    ) -> tuple[str, str, int] | None:
        now = time.time()
        access, refresh = secrets.token_urlsafe(32), secrets.token_urlsafe(48)
        with self._lock, self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                "SELECT owner_id, redirect_uri, challenge, expires_at FROM oauth_codes "
                "WHERE code_hash=? AND client_id=?",
                (self._hash(code), client_id),
            ).fetchone()
            if (not row or row["expires_at"] <= now or row["redirect_uri"] != redirect_uri
                    or not hmac.compare_digest(row["challenge"], challenge)):
                return None
            connection.execute("DELETE FROM oauth_codes WHERE code_hash=?", (self._hash(code),))
            expires_at = now + 900
            connection.execute(
                """INSERT INTO oauth_tokens(access_hash, refresh_hash, client_id, owner_id, expires_at)
                   VALUES (?, ?, ?, ?, ?)""",
                (self._hash(access), self._hash(refresh), client_id, row["owner_id"], expires_at),
            )
        self.record_audit("oauth_token_issued", str(row["owner_id"]), detail=client_id)
        return access, refresh, 900

    def refresh_oauth_token(self, refresh: str, client_id: str) -> tuple[str, str, int] | None:
        access, new_refresh = secrets.token_urlsafe(32), secrets.token_urlsafe(48)
        now = time.time()
        with self._lock, self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                "SELECT owner_id FROM oauth_tokens "
                "WHERE refresh_hash=? AND client_id=? AND revoked=0 AND expires_at>?",
                (self._hash(refresh), client_id, now),
            ).fetchone()
            if not row:
                return None
            connection.execute("DELETE FROM oauth_tokens WHERE refresh_hash=?", (self._hash(refresh),))
            connection.execute(
                "INSERT INTO oauth_tokens(access_hash, refresh_hash, client_id, owner_id, expires_at) "
                "VALUES (?, ?, ?, ?, ?)",
                (self._hash(access), self._hash(new_refresh), client_id, row["owner_id"], now + 900),
            )
        self.record_audit("oauth_token_refreshed", str(row["owner_id"]), detail=client_id)
        return access, new_refresh, 900

    def oauth_owner(self, token: str | None) -> tuple[str, str] | None:
        if not token:
            return None
        with self._lock, self._connect() as connection:
            row = connection.execute(
                "SELECT owner_id, client_id FROM oauth_tokens WHERE access_hash=? "
                "AND expires_at>? AND revoked=0",
                (self._hash(token), time.time()),
            ).fetchone()
        return (str(row["owner_id"]), str(row["client_id"])) if row else None

    def revoke_oauth_token(self, token: str) -> None:
        token_hash = self._hash(token)
        with self._lock, self._connect() as connection:
            row = connection.execute(
                "SELECT owner_id, client_id FROM oauth_tokens "
                "WHERE access_hash=? OR refresh_hash=?",
                (token_hash, token_hash),
            ).fetchone()
            connection.execute(
                "DELETE FROM oauth_tokens WHERE access_hash=? OR refresh_hash=?",
                (token_hash, token_hash),
            )
        if row:
            self.record_audit("oauth_token_revoked", str(row["owner_id"]), detail=row["client_id"])
