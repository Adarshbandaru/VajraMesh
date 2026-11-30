"""SQLite WAL database layer for state, metadata, vector clocks, and transfers."""
from __future__ import annotations

import json
import sqlite3
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Dict, Generator, List, Optional, Tuple, Union


class Database:
    """Thread-safe SQLite database manager running in WAL mode."""

    def __init__(self, db_path: Union[str, Path]) -> None:
        self.db_path = Path(db_path).resolve()
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._init_db()

    @contextmanager
    def _conn(self) -> Generator[sqlite3.Connection, None, None]:
        conn = sqlite3.connect(str(self.db_path), timeout=30.0, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        try:
            conn.execute("PRAGMA journal_mode=WAL;")
            conn.execute("PRAGMA synchronous=NORMAL;")
            conn.execute("PRAGMA foreign_keys=ON;")
            with conn:
                yield conn
        finally:
            conn.close()

    def _init_db(self) -> None:
        with self._lock, self._conn() as conn:
            conn.executescript("""
            -- Discovered and paired peers
            CREATE TABLE IF NOT EXISTS peers (
                peer_id TEXT PRIMARY KEY,
                device_name TEXT NOT NULL,
                os_platform TEXT,
                ip TEXT NOT NULL,
                http_port INTEGER NOT NULL,
                tcp_port INTEGER NOT NULL,
                is_trusted INTEGER DEFAULT 0,
                pairing_pin TEXT,
                shared_secret TEXT,
                session_token TEXT,
                last_seen REAL NOT NULL,
                created_at REAL NOT NULL
            );

            -- Synchronized workspaces
            CREATE TABLE IF NOT EXISTS workspaces (
                workspace_id TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                local_path TEXT NOT NULL UNIQUE,
                paired_peer_id TEXT,
                is_active INTEGER DEFAULT 1,
                created_at REAL NOT NULL,
                FOREIGN KEY (paired_peer_id) REFERENCES peers(peer_id) ON DELETE SET NULL
            );

            -- File tracking with vector clocks and tombstones
            CREATE TABLE IF NOT EXISTS files_state (
                workspace_id TEXT NOT NULL,
                rel_path TEXT NOT NULL,
                full_file_sha256 TEXT NOT NULL,
                total_size INTEGER NOT NULL,
                mtime REAL NOT NULL,
                is_deleted INTEGER DEFAULT 0,
                vector_clock TEXT NOT NULL, -- JSON dict: {"peer_id": counter}
                updated_at REAL NOT NULL,
                PRIMARY KEY (workspace_id, rel_path),
                FOREIGN KEY (workspace_id) REFERENCES workspaces(workspace_id) ON DELETE CASCADE
            );

            -- Historical file revisions for inspection/restore
            CREATE TABLE IF NOT EXISTS file_revisions (
                revision_id TEXT PRIMARY KEY,
                workspace_id TEXT NOT NULL,
                rel_path TEXT NOT NULL,
                full_file_sha256 TEXT NOT NULL,
                total_size INTEGER NOT NULL,
                vector_clock TEXT NOT NULL,
                snapshot_path TEXT,
                created_at REAL NOT NULL,
                FOREIGN KEY (workspace_id) REFERENCES workspaces(workspace_id) ON DELETE CASCADE
            );

            -- Resumable file transfers
            CREATE TABLE IF NOT EXISTS transfers (
                transfer_id TEXT PRIMARY KEY,
                file_path TEXT NOT NULL,
                workspace_id TEXT,
                peer_id TEXT,
                direction TEXT NOT NULL, -- 'inbound' or 'outbound'
                total_size INTEGER NOT NULL,
                transferred_bytes INTEGER DEFAULT 0,
                status TEXT NOT NULL, -- 'pending','in_progress','paused','completed','failed','cancelled'
                full_file_sha256 TEXT NOT NULL,
                chunks_total INTEGER NOT NULL,
                chunks_completed INTEGER DEFAULT 0,
                bandwidth_saved_bytes INTEGER DEFAULT 0,
                error_message TEXT,
                created_at REAL NOT NULL,
                updated_at REAL NOT NULL,
                FOREIGN KEY (peer_id) REFERENCES peers(peer_id) ON DELETE SET NULL
            );

            -- Out-of-order chunk tracking for crash recovery
            CREATE TABLE IF NOT EXISTS transfer_chunks (
                transfer_id TEXT NOT NULL,
                chunk_index INTEGER NOT NULL,
                offset INTEGER NOT NULL,
                length INTEGER NOT NULL,
                chunk_sha256 TEXT NOT NULL,
                status TEXT NOT NULL, -- 'pending','completed','verified'
                updated_at REAL NOT NULL,
                PRIMARY KEY (transfer_id, chunk_index),
                FOREIGN KEY (transfer_id) REFERENCES transfers(transfer_id) ON DELETE CASCADE
            );

            -- Split-brain conflict records
            CREATE TABLE IF NOT EXISTS conflicts (
                conflict_id TEXT PRIMARY KEY,
                workspace_id TEXT NOT NULL,
                rel_path TEXT NOT NULL,
                local_sha256 TEXT NOT NULL,
                remote_sha256 TEXT NOT NULL,
                local_vclock TEXT NOT NULL,
                remote_vclock TEXT NOT NULL,
                conflict_file_path TEXT NOT NULL,
                resolved INTEGER DEFAULT 0,
                resolution TEXT, -- 'local', 'remote', 'both'
                created_at REAL NOT NULL,
                FOREIGN KEY (workspace_id) REFERENCES workspaces(workspace_id) ON DELETE CASCADE
            );

            -- Indexes for fast query performance
            CREATE INDEX IF NOT EXISTS idx_files_state_ws ON files_state(workspace_id);
            CREATE INDEX IF NOT EXISTS idx_transfer_chunks_tid ON transfer_chunks(transfer_id);
            CREATE INDEX IF NOT EXISTS idx_revisions_ws_path ON file_revisions(workspace_id, rel_path);
            """)

    # --- Peer Management ---

    def upsert_peer(
        self,
        peer_id: str,
        device_name: str,
        os_platform: str,
        ip: str,
        http_port: int,
        tcp_port: int,
        last_seen: Optional[float] = None,
    ) -> None:
        now = last_seen or time.time()
        with self._lock, self._conn() as conn:
            conn.execute("""
            INSERT INTO peers (peer_id, device_name, os_platform, ip, http_port, tcp_port, last_seen, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(peer_id) DO UPDATE SET
                device_name=excluded.device_name,
                os_platform=excluded.os_platform,
                ip=excluded.ip,
                http_port=excluded.http_port,
                tcp_port=excluded.tcp_port,
                last_seen=excluded.last_seen;
            """, (peer_id, device_name, os_platform, ip, http_port, tcp_port, now, now))

    def set_peer_trusted(
        self,
        peer_id: str,
        is_trusted: bool,
        shared_secret: Optional[str] = None,
        session_token: Optional[str] = None,
    ) -> None:
        with self._lock, self._conn() as conn:
            conn.execute("""
            UPDATE peers
            SET is_trusted = ?, shared_secret = COALESCE(?, shared_secret), session_token = COALESCE(?, session_token)
            WHERE peer_id = ?;
            """, (1 if is_trusted else 0, shared_secret, session_token, peer_id))

    def set_peer_pairing_pin(self, peer_id: str, pin: Optional[str]) -> None:
        with self._lock, self._conn() as conn:
            conn.execute("UPDATE peers SET pairing_pin = ? WHERE peer_id = ?;", (pin, peer_id))

    def get_peer(self, peer_id: str) -> Optional[Dict[str, Any]]:
        with self._lock, self._conn() as conn:
            cur = conn.execute("SELECT * FROM peers WHERE peer_id = ?;", (peer_id,))
            row = cur.fetchone()
            return dict(row) if row else None

    def list_peers(self) -> List[Dict[str, Any]]:
        with self._lock, self._conn() as conn:
            cur = conn.execute("SELECT * FROM peers ORDER BY last_seen DESC;")
            return [dict(r) for r in cur.fetchall()]

    def prune_stale_peers(self, timeout_sec: float) -> int:
        threshold = time.time() - timeout_sec
        with self._lock, self._conn() as conn:
            # We don't delete trusted peers, but mark them or check last_seen
            cur = conn.execute("SELECT COUNT(*) FROM peers WHERE last_seen < ? AND is_trusted = 0;", (threshold,))
            count = cur.fetchone()[0]
            conn.execute("DELETE FROM peers WHERE last_seen < ? AND is_trusted = 0;", (threshold,))
            return count

    # --- Workspace Management ---

    def create_workspace(self, workspace_id: str, name: str, local_path: str, paired_peer_id: Optional[str] = None) -> None:
        with self._lock, self._conn() as conn:
            conn.execute("""
            INSERT INTO workspaces (workspace_id, name, local_path, paired_peer_id, is_active, created_at)
            VALUES (?, ?, ?, ?, 1, ?);
            """, (workspace_id, name, str(Path(local_path).resolve()), paired_peer_id, time.time()))

    def get_workspace(self, workspace_id: str) -> Optional[Dict[str, Any]]:
        with self._lock, self._conn() as conn:
            cur = conn.execute("SELECT * FROM workspaces WHERE workspace_id = ?;", (workspace_id,))
            row = cur.fetchone()
            return dict(row) if row else None

    def get_workspace_by_path(self, local_path: str) -> Optional[Dict[str, Any]]:
        resolved = str(Path(local_path).resolve())
        with self._lock, self._conn() as conn:
            cur = conn.execute("SELECT * FROM workspaces WHERE local_path = ?;", (resolved,))
            row = cur.fetchone()
            return dict(row) if row else None

    def list_workspaces(self) -> List[Dict[str, Any]]:
        with self._lock, self._conn() as conn:
            cur = conn.execute("SELECT * FROM workspaces ORDER BY created_at ASC;")
            return [dict(r) for r in cur.fetchall()]

    def delete_workspace(self, workspace_id: str) -> None:
        with self._lock, self._conn() as conn:
            conn.execute("DELETE FROM workspaces WHERE workspace_id = ?;", (workspace_id,))

    # --- File State & Vector Clocks ---

    def upsert_file_state(
        self,
        workspace_id: str,
        rel_path: str,
        full_file_sha256: str,
        total_size: int,
        mtime: float,
        vector_clock: Dict[str, int],
        is_deleted: bool = False,
    ) -> None:
        now = time.time()
        vclock_json = json.dumps(vector_clock, sort_keys=True)
        with self._lock, self._conn() as conn:
            conn.execute("""
            INSERT INTO files_state (workspace_id, rel_path, full_file_sha256, total_size, mtime, is_deleted, vector_clock, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(workspace_id, rel_path) DO UPDATE SET
                full_file_sha256 = excluded.full_file_sha256,
                total_size = excluded.total_size,
                mtime = excluded.mtime,
                is_deleted = excluded.is_deleted,
                vector_clock = excluded.vector_clock,
                updated_at = excluded.updated_at;
            """, (workspace_id, rel_path, full_file_sha256, total_size, mtime, 1 if is_deleted else 0, vclock_json, now))

    def get_file_state(self, workspace_id: str, rel_path: str) -> Optional[Dict[str, Any]]:
        with self._lock, self._conn() as conn:
            cur = conn.execute("SELECT * FROM files_state WHERE workspace_id = ? AND rel_path = ?;", (workspace_id, rel_path))
            row = cur.fetchone()
            if not row:
                return None
            res = dict(row)
            res["vector_clock"] = json.loads(res["vector_clock"])
            res["is_deleted"] = bool(res["is_deleted"])
            return res

    def list_workspace_files(self, workspace_id: str, include_deleted: bool = False) -> List[Dict[str, Any]]:
        with self._lock, self._conn() as conn:
            query = "SELECT * FROM files_state WHERE workspace_id = ?"
            if not include_deleted:
                query += " AND is_deleted = 0"
            query += " ORDER BY rel_path ASC;"
            cur = conn.execute(query, (workspace_id,))
            results = []
            for r in cur.fetchall():
                item = dict(r)
                item["vector_clock"] = json.loads(item["vector_clock"])
                item["is_deleted"] = bool(item["is_deleted"])
                results.append(item)
            return results

    # --- Revisions ---

    def record_revision(
        self,
        revision_id: str,
        workspace_id: str,
        rel_path: str,
        full_file_sha256: str,
        total_size: int,
        vector_clock: Dict[str, int],
        snapshot_path: Optional[str] = None,
    ) -> None:
        vclock_json = json.dumps(vector_clock, sort_keys=True)
        with self._lock, self._conn() as conn:
            conn.execute("""
            INSERT INTO file_revisions (revision_id, workspace_id, rel_path, full_file_sha256, total_size, vector_clock, snapshot_path, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?);
            """, (revision_id, workspace_id, rel_path, full_file_sha256, total_size, vclock_json, snapshot_path, time.time()))

    def list_revisions(self, workspace_id: str, rel_path: Optional[str] = None) -> List[Dict[str, Any]]:
        with self._lock, self._conn() as conn:
            if rel_path:
                cur = conn.execute("""
                SELECT * FROM file_revisions WHERE workspace_id = ? AND rel_path = ? ORDER BY created_at DESC;
                """, (workspace_id, rel_path))
            else:
                cur = conn.execute("""
                SELECT * FROM file_revisions WHERE workspace_id = ? ORDER BY created_at DESC;
                """, (workspace_id,))
            results = []
            for r in cur.fetchall():
                item = dict(r)
                item["vector_clock"] = json.loads(item["vector_clock"])
                results.append(item)
            return results

    # --- Transfers & Chunk Tracking ---

    def create_transfer(
        self,
        transfer_id: str,
        file_path: str,
        workspace_id: Optional[str],
        peer_id: str,
        direction: str,
        total_size: int,
        full_file_sha256: str,
        chunks_total: int,
    ) -> None:
        now = time.time()
        with self._lock, self._conn() as conn:
            conn.execute("""
            INSERT INTO transfers (
                transfer_id, file_path, workspace_id, peer_id, direction,
                total_size, transferred_bytes, status, full_file_sha256,
                chunks_total, chunks_completed, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, 0, 'pending', ?, ?, 0, ?, ?);
            """, (transfer_id, file_path, workspace_id, peer_id, direction, total_size, full_file_sha256, chunks_total, now, now))

    def update_transfer_status(
        self,
        transfer_id: str,
        status: str,
        transferred_bytes: Optional[int] = None,
        chunks_completed: Optional[int] = None,
        bandwidth_saved_bytes: Optional[int] = None,
        error_message: Optional[str] = None,
    ) -> None:
        now = time.time()
        with self._lock, self._conn() as conn:
            conn.execute("""
            UPDATE transfers
            SET status = ?,
                transferred_bytes = COALESCE(?, transferred_bytes),
                chunks_completed = COALESCE(?, chunks_completed),
                bandwidth_saved_bytes = COALESCE(?, bandwidth_saved_bytes),
                error_message = COALESCE(?, error_message),
                updated_at = ?
            WHERE transfer_id = ?;
            """, (status, transferred_bytes, chunks_completed, bandwidth_saved_bytes, error_message, now, transfer_id))

    def get_transfer(self, transfer_id: str) -> Optional[Dict[str, Any]]:
        with self._lock, self._conn() as conn:
            cur = conn.execute("SELECT * FROM transfers WHERE transfer_id = ?;", (transfer_id,))
            row = cur.fetchone()
            return dict(row) if row else None

    def list_transfers(self) -> List[Dict[str, Any]]:
        with self._lock, self._conn() as conn:
            cur = conn.execute("SELECT * FROM transfers ORDER BY created_at DESC;")
            return [dict(r) for r in cur.fetchall()]

    def record_transfer_chunks(self, transfer_id: str, chunks: List[Dict[str, Any]]) -> None:
        now = time.time()
        with self._lock, self._conn() as conn:
            conn.executemany("""
            INSERT INTO transfer_chunks (transfer_id, chunk_index, offset, length, chunk_sha256, status, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(transfer_id, chunk_index) DO NOTHING;
            """, [
                (transfer_id, c["chunk_index"], c["offset"], c["length"], c["chunk_sha256"], c.get("status", "pending"), now)
                for c in chunks
            ])

    def mark_chunk_status(self, transfer_id: str, chunk_index: int, status: str) -> None:
        now = time.time()
        with self._lock, self._conn() as conn:
            conn.execute("""
            UPDATE transfer_chunks SET status = ?, updated_at = ?
            WHERE transfer_id = ? AND chunk_index = ?;
            """, (status, now, transfer_id, chunk_index))

    def get_missing_chunks(self, transfer_id: str) -> List[Dict[str, Any]]:
        with self._lock, self._conn() as conn:
            cur = conn.execute("""
            SELECT * FROM transfer_chunks
            WHERE transfer_id = ? AND status != 'verified'
            ORDER BY chunk_index ASC;
            """, (transfer_id,))
            return [dict(r) for r in cur.fetchall()]

    def get_transfer_chunks(self, transfer_id: str) -> List[Dict[str, Any]]:
        with self._lock, self._conn() as conn:
            cur = conn.execute("""
            SELECT * FROM transfer_chunks WHERE transfer_id = ? ORDER BY chunk_index ASC;
            """, (transfer_id,))
            return [dict(r) for r in cur.fetchall()]

    # --- Conflicts ---

    def record_conflict(
        self,
        conflict_id: str,
        workspace_id: str,
        rel_path: str,
        local_sha256: str,
        remote_sha256: str,
        local_vclock: Dict[str, int],
        remote_vclock: Dict[str, int],
        conflict_file_path: str,
    ) -> None:
        with self._lock, self._conn() as conn:
            conn.execute("""
            INSERT INTO conflicts (
                conflict_id, workspace_id, rel_path, local_sha256, remote_sha256,
                local_vclock, remote_vclock, conflict_file_path, resolved, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 0, ?);
            """, (
                conflict_id, workspace_id, rel_path, local_sha256, remote_sha256,
                json.dumps(local_vclock, sort_keys=True),
                json.dumps(remote_vclock, sort_keys=True),
                conflict_file_path, time.time()
            ))

    def list_conflicts(self, workspace_id: Optional[str] = None, unresolved_only: bool = True) -> List[Dict[str, Any]]:
        with self._lock, self._conn() as conn:
            query = "SELECT * FROM conflicts WHERE 1=1"
            params: List[Any] = []
            if workspace_id:
                query += " AND workspace_id = ?"
                params.append(workspace_id)
            if unresolved_only:
                query += " AND resolved = 0"
            query += " ORDER BY created_at DESC;"

            cur = conn.execute(query, params)
            results = []
            for r in cur.fetchall():
                item = dict(r)
                item["local_vclock"] = json.loads(item["local_vclock"])
                item["remote_vclock"] = json.loads(item["remote_vclock"])
                item["resolved"] = bool(item["resolved"])
                results.append(item)
            return results

    def resolve_conflict(self, conflict_id: str, resolution: str) -> None:
        with self._lock, self._conn() as conn:
            conn.execute("""
            UPDATE conflicts SET resolved = 1, resolution = ? WHERE conflict_id = ?;
            """, (resolution, conflict_id))
