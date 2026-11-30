"""Tests for Vector Clocks, causality, self-write suppression, tombstones & conflicts."""
import tempfile
import time
from pathlib import Path

from backend.config import AppConfig
from backend.db import Database
from backend.sync_engine import (
    Causality,
    SelfWriteSuppressionRegistry,
    SyncEngine,
    VectorClock,
)


def test_vector_clock_causality():
    # Equal
    assert VectorClock.compare({"A": 1, "B": 2}, {"A": 1, "B": 2}) == Causality.EQUAL

    # Remote is strictly newer
    assert VectorClock.compare({"A": 1, "B": 2}, {"A": 2, "B": 2}) == Causality.NEWER
    assert VectorClock.compare({"A": 1}, {"A": 1, "B": 1}) == Causality.NEWER

    # Remote is strictly older
    assert VectorClock.compare({"A": 2, "B": 2}, {"A": 1, "B": 2}) == Causality.OLDER

    # Concurrent / Split-brain
    assert VectorClock.compare({"A": 2, "B": 1}, {"A": 1, "B": 2}) == Causality.CONCURRENT


def test_self_write_suppression():
    reg = SelfWriteSuppressionRegistry(default_ttl_sec=0.2)
    reg.suppress("src/app.py")

    assert reg.is_suppressed("src/app.py") is True
    assert reg.is_suppressed("src\\app.py") is True  # Normalized
    assert reg.is_suppressed("other.py") is False

    time.sleep(0.3)
    assert reg.is_suppressed("src/app.py") is False


def test_tombstone_deletion_propagation():
    with tempfile.TemporaryDirectory() as tmp_dir:
        data_dir = Path(tmp_dir) / "data"
        ws_dir = Path(tmp_dir) / "workspace"
        ws_dir.mkdir(parents=True)

        test_file = ws_dir / "doc.txt"
        test_file.write_text("Local document", encoding="utf-8")

        config = AppConfig(data_dir=data_dir)
        config.load_or_create_identity()
        db = Database(data_dir / "test.db")
        db.create_workspace("ws-1", "Test", str(ws_dir))

        sync = SyncEngine(config, db)

        # Initial local state
        sync.handle_local_file_change("ws-1", "doc.txt")
        st = db.get_file_state("ws-1", "doc.txt")
        assert st["is_deleted"] is False

        # Incoming remote deletion with newer clock
        remote_clock = {config.identity.peer_id: 1, "remote_peer": 2}
        res = sync.handle_incoming_remote_change(
            workspace_id="ws-1",
            rel_path="doc.txt",
            remote_sha256="",
            remote_size=0,
            remote_clock=remote_clock,
            is_deleted=True,
        )

        assert res == Causality.NEWER
        assert not test_file.exists()  # Deleted from filesystem
        st_after = db.get_file_state("ws-1", "doc.txt")
        assert st_after["is_deleted"] is True  # Persisted as tombstone


def test_concurrent_split_brain_conflict_and_resolution():
    with tempfile.TemporaryDirectory() as tmp_dir:
        data_dir = Path(tmp_dir) / "data"
        ws_dir = Path(tmp_dir) / "workspace"
        ws_dir.mkdir(parents=True)

        local_file = ws_dir / "config.json"
        local_file.write_text('{"mode": "local"}', encoding="utf-8")

        config = AppConfig(data_dir=data_dir)
        config.load_or_create_identity()
        db = Database(data_dir / "test.db")
        db.create_workspace("ws-1", "Test", str(ws_dir))

        conflicts_caught = []
        sync = SyncEngine(config, db, on_conflict=lambda c: conflicts_caught.append(c))

        # Local edit: clock = {local: 2, remote: 1}
        db.upsert_file_state(
            workspace_id="ws-1",
            rel_path="config.json",
            full_file_sha256="local_sha",
            total_size=10,
            mtime=time.time(),
            vector_clock={config.identity.peer_id: 2, "remote_peer": 1},
        )

        # Incoming concurrent edit: clock = {local: 1, remote: 2}
        res = sync.handle_incoming_remote_change(
            workspace_id="ws-1",
            rel_path="config.json",
            remote_sha256="remote_sha",
            remote_size=20,
            remote_clock={config.identity.peer_id: 1, "remote_peer": 2},
            is_deleted=False,
            apply_remote_content_fn=lambda: local_file.write_text('{"mode": "remote"}', encoding="utf-8"),
        )

        assert res == Causality.CONCURRENT
        assert len(conflicts_caught) == 1

        conflict_record = conflicts_caught[0]
        conflict_path = Path(conflict_record["conflict_path"])
        assert conflict_path.exists()

        # Both versions preserved!
        # Now test resolution: "local"
        conflict_id = conflict_record["conflict_id"]
        sync.resolve_conflict(conflict_id, "local")

        resolved_conflicts = db.list_conflicts("ws-1", unresolved_only=True)
        assert len(resolved_conflicts) == 0
        assert not conflict_path.exists()  # Cleaned up after resolution
