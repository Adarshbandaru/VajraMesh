"""Sync and Causality Engine: Watchdog observer, self-write suppression, Vector Clocks & Conflicts."""
from __future__ import annotations

import asyncio
import hashlib
import os
import shutil
import threading
import time
from enum import Enum
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Set, Tuple

from watchdog.events import FileSystemEvent, FileSystemEventHandler
from watchdog.observers import Observer

from backend.chunker import Chunker
from backend.config import AppConfig
from backend.db import Database
from backend.fs_safety import VajraIgnore, normalize_rel_path, resolve_safe_path
from backend.logger import logger


class Causality(Enum):
    EQUAL = "equal"
    NEWER = "newer"       # Remote is strictly newer than local
    OLDER = "older"       # Remote is strictly older than local
    CONCURRENT = "concurrent"  # Split-brain conflict


class VectorClock:
    """Vector clock causality comparator and clock manipulation."""

    @staticmethod
    def compare(local: Dict[str, int], remote: Dict[str, int]) -> Causality:
        """Compare two vector clocks.

        Returns Causality.NEWER if remote > local,
                Causality.OLDER if remote < local,
                Causality.EQUAL if remote == local,
                Causality.CONCURRENT if divergent/split-brain.
        """
        all_keys = set(local.keys()).union(set(remote.keys()))

        has_remote_greater = False
        has_local_greater = False

        for k in all_keys:
            l_val = local.get(k, 0)
            r_val = remote.get(k, 0)

            if r_val > l_val:
                has_remote_greater = True
            elif l_val > r_val:
                has_local_greater = True

        if has_remote_greater and not has_local_greater:
            return Causality.NEWER
        elif has_local_greater and not has_remote_greater:
            return Causality.OLDER
        elif not has_remote_greater and not has_local_greater:
            return Causality.EQUAL
        else:
            return Causality.CONCURRENT

    @staticmethod
    def increment(clock: Dict[str, int], peer_id: str) -> Dict[str, int]:
        """Increment local peer's counter in clock, returning a new dictionary."""
        new_clock = dict(clock)
        new_clock[peer_id] = new_clock.get(peer_id, 0) + 1
        return new_clock

    @staticmethod
    def merge(local: Dict[str, int], remote: Dict[str, int]) -> Dict[str, int]:
        """Produce the point-wise maximum of two vector clocks."""
        all_keys = set(local.keys()).union(set(remote.keys()))
        merged = {}
        for k in all_keys:
            merged[k] = max(local.get(k, 0), remote.get(k, 0))
        return merged


class SelfWriteSuppressionRegistry:
    """Thread-safe suppression registry to prevent watchdog echo loops."""

    def __init__(self, default_ttl_sec: float = 3.0) -> None:
        self.default_ttl = default_ttl_sec
        self._suppressed: Dict[str, float] = {}
        self._lock = threading.Lock()

    def suppress(self, rel_path: str, ttl_sec: Optional[float] = None) -> None:
        norm = normalize_rel_path(rel_path)
        expiry = time.time() + (ttl_sec or self.default_ttl)
        with self._lock:
            self._suppressed[norm] = max(self._suppressed.get(norm, 0), expiry)

    def is_suppressed(self, rel_path: str) -> bool:
        norm = normalize_rel_path(rel_path)
        now = time.time()
        with self._lock:
            expiry = self._suppressed.get(norm)
            if expiry is None:
                return False
            if expiry < now:
                del self._suppressed[norm]
                return False
            return True


class DebounceRegistry:
    """Debounces rapid filesystem modifications (e.g., editor saves)."""

    def __init__(self, delay_sec: float = 0.3) -> None:
        self.delay_sec = delay_sec
        self._timers: Dict[str, threading.Timer] = {}
        self._lock = threading.Lock()

    def debounce(self, key: str, callback: Callable[[], None]) -> None:
        with self._lock:
            if key in self._timers:
                self._timers[key].cancel()

            timer = threading.Timer(self.delay_sec, callback)
            self._timers[key] = timer
            timer.daemon = True
            timer.start()


class WorkspaceWatcher(FileSystemEventHandler):
    """Watches local workspace directory and triggers sync callbacks."""

    def __init__(
        self,
        workspace_id: str,
        workspace_path: Path,
        ignore_engine: VajraIgnore,
        suppression: SelfWriteSuppressionRegistry,
        on_file_changed: Callable[[str, str], None],  # (workspace_id, rel_path)
        on_file_deleted: Callable[[str, str], None],  # (workspace_id, rel_path)
        debounce_ms: int = 300,
    ) -> None:
        super().__init__()
        self.workspace_id = workspace_id
        self.workspace_path = workspace_path.resolve()
        self.ignore_engine = ignore_engine
        self.suppression = suppression
        self.on_file_changed = on_file_changed
        self.on_file_deleted = on_file_deleted
        self.debouncer = DebounceRegistry(delay_sec=debounce_ms / 1000.0)

    def _get_rel_path(self, src_path: str) -> Optional[str]:
        try:
            p = Path(src_path).resolve()
            rel = p.relative_to(self.workspace_path).as_posix()
            return rel
        except Exception:
            return None

    def on_modified(self, event: FileSystemEvent) -> None:
        if event.is_directory:
            return
        rel = self._get_rel_path(event.src_path)
        if not rel or self.ignore_engine.is_ignored(rel) or self.suppression.is_suppressed(rel):
            return
        self.debouncer.debounce(f"mod:{rel}", lambda: self.on_file_changed(self.workspace_id, rel))

    def on_created(self, event: FileSystemEvent) -> None:
        if event.is_directory:
            return
        rel = self._get_rel_path(event.src_path)
        if not rel or self.ignore_engine.is_ignored(rel) or self.suppression.is_suppressed(rel):
            return
        self.debouncer.debounce(f"create:{rel}", lambda: self.on_file_changed(self.workspace_id, rel))

    def on_deleted(self, event: FileSystemEvent) -> None:
        if event.is_directory:
            return
        rel = self._get_rel_path(event.src_path)
        if not rel or self.ignore_engine.is_ignored(rel) or self.suppression.is_suppressed(rel):
            return
        self.debouncer.debounce(f"del:{rel}", lambda: self.on_file_deleted(self.workspace_id, rel))


class SyncEngine:
    """Manages workspace synchronization, causality, revisions, and conflict resolution."""

    def __init__(
        self,
        config: AppConfig,
        db: Database,
        on_conflict: Optional[Callable[[Dict[str, Any]], None]] = None,
        on_remote_sync_needed: Optional[Callable[[Dict[str, Any]], None]] = None,
    ) -> None:
        self.config = config
        self.db = db
        self.on_conflict = on_conflict
        self.on_remote_sync_needed = on_remote_sync_needed

        self.suppression = SelfWriteSuppressionRegistry(default_ttl_sec=3.0)
        self.chunker = Chunker(
            min_size=config.min_chunk_size,
            target_size=config.target_size_chunk if hasattr(config, "target_size_chunk") else config.target_chunk_size,
            max_size=config.max_chunk_size,
        )
        self._observers: Dict[str, Observer] = {}

    @property
    def peer_id(self) -> str:
        return self.config.identity.peer_id if self.config.identity else "local_peer"

    def start_watching_workspace(self, workspace_id: str) -> None:
        """Start watchdog filesystem observer on workspace folder."""
        ws = self.db.get_workspace(workspace_id)
        if not ws:
            return

        ws_path = Path(ws["local_path"]).resolve()
        if not ws_path.exists():
            ws_path.mkdir(parents=True, exist_ok=True)

        if workspace_id in self._observers:
            return

        ignore_engine = VajraIgnore(workspace_root=ws_path)
        handler = WorkspaceWatcher(
            workspace_id=workspace_id,
            workspace_path=ws_path,
            ignore_engine=ignore_engine,
            suppression=self.suppression,
            on_file_changed=self.handle_local_file_change,
            on_file_deleted=self.handle_local_file_deletion,
            debounce_ms=self.config.debounce_delay_ms,
        )

        observer = Observer()
        observer.schedule(handler, str(ws_path), recursive=True)
        observer.daemon = True
        observer.start()
        self._observers[workspace_id] = observer
        logger.info(f"Started file watcher for workspace {workspace_id} at {ws_path}")

    def stop_watching_workspace(self, workspace_id: str) -> None:
        observer = self._observers.pop(workspace_id, None)
        if observer:
            observer.stop()
            observer.join()

    def stop_all(self) -> None:
        for obs in self._observers.values():
            obs.stop()
            obs.join()
        self._observers.clear()

    # --- Local Change Handlers ---

    def handle_local_file_change(self, workspace_id: str, rel_path: str) -> None:
        """Called when a local file modification is debounced and confirmed."""
        ws = self.db.get_workspace(workspace_id)
        if not ws:
            return

        file_path = resolve_safe_path(ws["local_path"], rel_path)
        if not file_path.exists() or not file_path.is_file():
            return

        # Hash and chunk file
        manifest = self.chunker.generate_manifest(file_path)
        stat = file_path.stat()

        current_state = self.db.get_file_state(workspace_id, rel_path)
        current_clock = current_state["vector_clock"] if current_state else {}

        # Increment local logical clock
        new_clock = VectorClock.increment(current_clock, self.peer_id)

        # Upsert state in DB
        self.db.upsert_file_state(
            workspace_id=workspace_id,
            rel_path=rel_path,
            full_file_sha256=manifest.full_file_sha256,
            total_size=manifest.total_size,
            mtime=stat.st_mtime,
            vector_clock=new_clock,
            is_deleted=False,
        )

        # Record revision snapshot
        self._create_snapshot(workspace_id, rel_path, file_path, manifest.full_file_sha256, manifest.total_size, new_clock)

        # Notify paired peer
        if self.on_remote_sync_needed:
            self.on_remote_sync_needed({
                "action": "upsert",
                "workspace_id": workspace_id,
                "rel_path": rel_path,
                "full_sha256": manifest.full_file_sha256,
                "total_size": manifest.total_size,
                "vector_clock": new_clock,
                "manifest": manifest.to_dict(),
            })

    def handle_local_file_deletion(self, workspace_id: str, rel_path: str) -> None:
        """Called when a local file is deleted."""
        current_state = self.db.get_file_state(workspace_id, rel_path)
        if not current_state or current_state["is_deleted"]:
            return

        # Advance vector clock and mark as tombstone
        new_clock = VectorClock.increment(current_state["vector_clock"], self.peer_id)
        self.db.upsert_file_state(
            workspace_id=workspace_id,
            rel_path=rel_path,
            full_file_sha256="",
            total_size=0,
            mtime=time.time(),
            vector_clock=new_clock,
            is_deleted=True,
        )

        if self.on_remote_sync_needed:
            self.on_remote_sync_needed({
                "action": "delete",
                "workspace_id": workspace_id,
                "rel_path": rel_path,
                "vector_clock": new_clock,
                "is_deleted": True,
            })

    # --- Incoming Remote Change Handlers ---

    def handle_incoming_remote_change(
        self,
        workspace_id: str,
        rel_path: str,
        remote_sha256: str,
        remote_size: int,
        remote_clock: Dict[str, int],
        is_deleted: bool,
        apply_remote_content_fn: Optional[Callable[[], bool]] = None,
    ) -> Causality:
        """Handle incoming file update or deletion from a remote peer with vector clock comparison."""
        ws = self.db.get_workspace(workspace_id)
        if not ws:
            raise ValueError(f"Workspace {workspace_id} not found")

        local_file_path = resolve_safe_path(ws["local_path"], rel_path)
        current_state = self.db.get_file_state(workspace_id, rel_path)
        local_clock = current_state["vector_clock"] if current_state else {}
        local_sha = current_state["full_file_sha256"] if current_state else ""

        # Same file content -> equal
        if current_state and current_state["full_file_sha256"] == remote_sha256 and current_state["is_deleted"] == is_deleted:
            # Merge vector clocks deterministically
            merged = VectorClock.merge(local_clock, remote_clock)
            self.db.upsert_file_state(
                workspace_id=workspace_id,
                rel_path=rel_path,
                full_file_sha256=remote_sha256,
                total_size=remote_size,
                mtime=time.time(),
                vector_clock=merged,
                is_deleted=is_deleted,
            )
            return Causality.EQUAL

        causality = VectorClock.compare(local_clock, remote_clock)

        # Case 1: Remote is strictly older -> ignore
        if causality == Causality.OLDER:
            logger.info(f"Ignored older update for {rel_path} from remote")
            return Causality.OLDER

        # Case 2: Remote is strictly newer -> apply update cleanly
        if causality == Causality.NEWER:
            self.suppression.suppress(rel_path, ttl_sec=4.0)

            if is_deleted:
                # Delete local file safely
                if local_file_path.exists():
                    local_file_path.unlink()
                self.db.upsert_file_state(
                    workspace_id=workspace_id,
                    rel_path=rel_path,
                    full_file_sha256="",
                    total_size=0,
                    mtime=time.time(),
                    vector_clock=remote_clock,
                    is_deleted=True,
                )
            else:
                if apply_remote_content_fn:
                    apply_remote_content_fn()

                stat_mtime = local_file_path.stat().st_mtime if local_file_path.exists() else time.time()
                self.db.upsert_file_state(
                    workspace_id=workspace_id,
                    rel_path=rel_path,
                    full_file_sha256=remote_sha256,
                    total_size=remote_size,
                    mtime=stat_mtime,
                    vector_clock=remote_clock,
                    is_deleted=False,
                )
                self._create_snapshot(workspace_id, rel_path, local_file_path, remote_sha256, remote_size, remote_clock)

            return Causality.NEWER

        # Case 3: Concurrent / Divergent Clocks -> SPLIT-BRAIN CONFLICT
        # Preserve both versions before overwriting!
        import uuid
        conflict_id = str(uuid.uuid4())
        timestamp_str = int(time.time())
        short_peer = self.peer_id[:8]

        # e.g. foo.txt -> foo.conflict-peer1234-1700000000.txt
        suffix = "".join(local_file_path.suffixes)
        stem = local_file_path.name[: -len(suffix)] if suffix else local_file_path.name
        conflict_filename = f"{stem}.conflict-{short_peer}-{timestamp_str}{suffix}"
        conflict_path = local_file_path.parent / conflict_filename

        # Suppress conflict file from auto-sync
        self.suppression.suppress(str(conflict_path.relative_to(Path(ws["local_path"]).resolve()).as_posix()), ttl_sec=10.0)

        # Write remote content into conflict file
        if apply_remote_content_fn:
            # We can write to conflict path or preserve local to conflict path and write remote to target
            if local_file_path.exists():
                shutil.copy2(local_file_path, conflict_path)
            apply_remote_content_fn()
        else:
            if local_file_path.exists():
                shutil.copy2(local_file_path, conflict_path)

        # Record conflict in DB
        self.db.record_conflict(
            conflict_id=conflict_id,
            workspace_id=workspace_id,
            rel_path=rel_path,
            local_sha256=local_sha,
            remote_sha256=remote_sha256,
            local_vclock=local_clock,
            remote_vclock=remote_clock,
            conflict_file_path=str(conflict_path),
        )

        conflict_event = {
            "conflict_id": conflict_id,
            "workspace_id": workspace_id,
            "rel_path": rel_path,
            "local_sha256": local_sha,
            "remote_sha256": remote_sha256,
            "local_vclock": local_clock,
            "remote_vclock": remote_clock,
            "conflict_path": str(conflict_path),
        }

        if self.on_conflict:
            self.on_conflict(conflict_event)

        return Causality.CONCURRENT

    def resolve_conflict(self, conflict_id: str, resolution: str) -> None:
        """Resolve a conflict: 'local' (keep local), 'remote' (accept remote), or 'both' (keep both)."""
        conflicts = self.db.list_conflicts(unresolved_only=False)
        conflict = next((c for c in conflicts if c["conflict_id"] == conflict_id), None)
        if not conflict:
            raise ValueError(f"Conflict {conflict_id} not found")

        ws = self.db.get_workspace(conflict["workspace_id"])
        local_file = resolve_safe_path(ws["local_path"], conflict["rel_path"])
        conflict_file = Path(conflict["conflict_file_path"])

        merged_vclock = VectorClock.merge(conflict["local_vclock"], conflict["remote_vclock"])
        merged_vclock = VectorClock.increment(merged_vclock, self.peer_id)

        self.suppression.suppress(conflict["rel_path"], ttl_sec=4.0)

        if resolution == "local":
            # Keep current local file, remove conflict copy
            if conflict_file.exists():
                conflict_file.unlink()
            stat = local_file.stat() if local_file.exists() else None
            self.db.upsert_file_state(
                workspace_id=conflict["workspace_id"],
                rel_path=conflict["rel_path"],
                full_file_sha256=conflict["local_sha256"],
                total_size=stat.st_size if stat else 0,
                mtime=stat.st_mtime if stat else time.time(),
                vector_clock=merged_vclock,
                is_deleted=not local_file.exists(),
            )

        elif resolution == "remote":
            # Replace local file with conflict file
            if conflict_file.exists():
                os.replace(str(conflict_file), str(local_file))
            stat = local_file.stat() if local_file.exists() else None
            self.db.upsert_file_state(
                workspace_id=conflict["workspace_id"],
                rel_path=conflict["rel_path"],
                full_file_sha256=conflict["remote_sha256"],
                total_size=stat.st_size if stat else 0,
                mtime=stat.st_mtime if stat else time.time(),
                vector_clock=merged_vclock,
                is_deleted=not local_file.exists(),
            )

        elif resolution == "both":
            # Keep both: conflict file is kept as a permanent file
            stat = local_file.stat() if local_file.exists() else None
            self.db.upsert_file_state(
                workspace_id=conflict["workspace_id"],
                rel_path=conflict["rel_path"],
                full_file_sha256=conflict["local_sha256"],
                total_size=stat.st_size if stat else 0,
                mtime=stat.st_mtime if stat else time.time(),
                vector_clock=merged_vclock,
                is_deleted=not local_file.exists(),
            )

        self.db.resolve_conflict(conflict_id, resolution)

    def _create_snapshot(
        self,
        workspace_id: str,
        rel_path: str,
        file_path: Path,
        sha256_hash: str,
        total_size: int,
        vector_clock: Dict[str, int],
    ) -> None:
        """Create a revision snapshot in snapshots_dir."""
        import uuid
        rev_id = str(uuid.uuid4())
        dest_dir = self.config.snapshots_dir / workspace_id
        dest_dir.mkdir(parents=True, exist_ok=True)
        snapshot_file = dest_dir / f"{rev_id}.snapshot"

        try:
            if file_path.exists() and file_path.is_file():
                shutil.copy2(file_path, snapshot_file)
                self.db.record_revision(
                    revision_id=rev_id,
                    workspace_id=workspace_id,
                    rel_path=rel_path,
                    full_file_sha256=sha256_hash,
                    total_size=total_size,
                    vector_clock=vector_clock,
                    snapshot_path=str(snapshot_file),
                )
        except Exception as e:
            logger.warning(f"Could not create file revision snapshot: {e}")
