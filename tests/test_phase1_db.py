"""Tests for SQLite database WAL mode, peer trust, workspaces, and vector clocks."""
import tempfile
from pathlib import Path

from backend.db import Database


def test_database_wal_mode():
    with tempfile.TemporaryDirectory() as tmp_dir:
        db_path = Path(tmp_dir) / "test.db"
        db = Database(db_path)

        with db._conn() as conn:
            cur = conn.execute("PRAGMA journal_mode;")
            mode = cur.fetchone()[0]
            assert mode.lower() == "wal"


def test_peer_lifecycle_and_trust():
    with tempfile.TemporaryDirectory() as tmp_dir:
        db_path = Path(tmp_dir) / "test.db"
        db = Database(db_path)

        # Upsert peer
        db.upsert_peer(
            peer_id="peer-123",
            device_name="MacBook-Pro",
            os_platform="Darwin",
            ip="192.168.1.50",
            http_port=8765,
            tcp_port=8767,
        )

        peer = db.get_peer("peer-123")
        assert peer is not None
        assert peer["device_name"] == "MacBook-Pro"
        assert peer["is_trusted"] == 0

        # Mark trusted
        db.set_peer_trusted("peer-123", is_trusted=True, shared_secret="secret123", session_token="tok_abc")
        peer = db.get_peer("peer-123")
        assert peer["is_trusted"] == 1
        assert peer["shared_secret"] == "secret123"
        assert peer["session_token"] == "tok_abc"


def test_workspace_and_vector_clock_tombstones():
    with tempfile.TemporaryDirectory() as tmp_dir:
        db_path = Path(tmp_dir) / "test.db"
        db = Database(db_path)

        ws_id = "ws-alpha"
        db.create_workspace(ws_id, name="Project Alpha", local_path=tmp_dir)

        # Upsert file state
        vclock = {"nodeA": 1, "nodeB": 0}
        db.upsert_file_state(
            workspace_id=ws_id,
            rel_path="src/main.py",
            full_file_sha256="abc123sha",
            total_size=1024,
            mtime=1700000000.0,
            vector_clock=vclock,
        )

        state = db.get_file_state(ws_id, "src/main.py")
        assert state is not None
        assert state["full_file_sha256"] == "abc123sha"
        assert state["vector_clock"] == vclock
        assert state["is_deleted"] is False

        # Mark as tombstone (deleted file) with incremented vector clock
        vclock["nodeA"] = 2
        db.upsert_file_state(
            workspace_id=ws_id,
            rel_path="src/main.py",
            full_file_sha256="",
            total_size=0,
            mtime=1700000100.0,
            vector_clock=vclock,
            is_deleted=True,
        )

        # Active list excludes deleted files
        active_files = db.list_workspace_files(ws_id, include_deleted=False)
        assert len(active_files) == 0

        # Including deleted files reveals the tombstone
        all_files = db.list_workspace_files(ws_id, include_deleted=True)
        assert len(all_files) == 1
        assert all_files[0]["is_deleted"] is True
        assert all_files[0]["vector_clock"]["nodeA"] == 2


def test_transfer_and_chunk_tracking():
    with tempfile.TemporaryDirectory() as tmp_dir:
        db_path = Path(tmp_dir) / "test.db"
        db = Database(db_path)

        # Peer first
        db.upsert_peer("peer-x", "NodeX", "Linux", "192.168.1.100", 8765, 8767)

        transfer_id = "xfer-999"
        db.create_transfer(
            transfer_id=transfer_id,
            file_path="weights.bin",
            workspace_id=None,
            peer_id="peer-x",
            direction="inbound",
            total_size=100000,
            full_file_sha256="fullsha",
            chunks_total=3,
        )

        chunks = [
            {"chunk_index": 0, "offset": 0, "length": 33000, "chunk_sha256": "sha0", "status": "pending"},
            {"chunk_index": 1, "offset": 33000, "length": 33000, "chunk_sha256": "sha1", "status": "pending"},
            {"chunk_index": 2, "offset": 66000, "length": 34000, "chunk_sha256": "sha2", "status": "pending"},
        ]
        db.record_transfer_chunks(transfer_id, chunks)

        missing = db.get_missing_chunks(transfer_id)
        assert len(missing) == 3

        # Complete chunk 0 and 2 (out of order crash recovery test)
        db.mark_chunk_status(transfer_id, 0, "verified")
        db.mark_chunk_status(transfer_id, 2, "verified")

        missing_now = db.get_missing_chunks(transfer_id)
        assert len(missing_now) == 1
        assert missing_now[0]["chunk_index"] == 1
