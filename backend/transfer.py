"""Custom length-prefixed binary TCP transfer protocol server & client."""
from __future__ import annotations

import asyncio
import hashlib
import json
import os
import shutil
import struct
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Set, Tuple

from backend.chunker import ChunkInfo, FileManifest
from backend.config import AppConfig
from backend.db import Database
from backend.logger import LogContext, logger

# Binary protocol constants
MAGIC_BYTES = b"VJRM"
HEADER_FORMAT = ">4sB16sII32s"
HEADER_SIZE = struct.calcsize(HEADER_FORMAT)  # 61 bytes

# Message Types
MSG_CHUNK_DATA = 0x01
MSG_CHUNK_ACK = 0x02
MSG_CHUNK_NACK = 0x03
MSG_TRANSFER_INIT = 0x04
MSG_TRANSFER_COMPLETE = 0x05
MSG_TRANSFER_ABORT = 0x06


@dataclass
class FrameHeader:
    msg_type: int
    transfer_id_bytes: bytes
    chunk_id: int
    payload_len: int
    chunk_sha256_bytes: bytes

    @property
    def transfer_id_uuid(self) -> uuid.UUID:
        return uuid.UUID(bytes=self.transfer_id_bytes)

    @property
    def chunk_sha256_hex(self) -> str:
        return self.chunk_sha256_bytes.hex()


def pack_frame(
    msg_type: int,
    transfer_id: uuid.UUID,
    chunk_id: int,
    payload: bytes,
    chunk_sha256_bytes: bytes = b"\x00" * 32,
) -> bytes:
    """Pack header + payload into binary frame."""
    header = struct.pack(
        HEADER_FORMAT,
        MAGIC_BYTES,
        msg_type,
        transfer_id.bytes,
        chunk_id,
        len(payload),
        chunk_sha256_bytes,
    )
    return header + payload


async def read_frame(reader: asyncio.StreamReader, timeout: float = 10.0) -> Tuple[FrameHeader, bytes]:
    """Read a single length-prefixed frame from stream."""
    header_data = await asyncio.wait_for(reader.readexactly(HEADER_SIZE), timeout=timeout)
    magic, msg_type, transfer_id_bytes, chunk_id, payload_len, chunk_sha256_bytes = struct.unpack(
        HEADER_FORMAT, header_data
    )

    if magic != MAGIC_BYTES:
        raise ValueError(f"Invalid frame magic: {magic}")

    if payload_len > 0:
        payload = await asyncio.wait_for(reader.readexactly(payload_len), timeout=timeout)
    else:
        payload = b""

    header = FrameHeader(
        msg_type=msg_type,
        transfer_id_bytes=transfer_id_bytes,
        chunk_id=chunk_id,
        payload_len=payload_len,
        chunk_sha256_bytes=chunk_sha256_bytes,
    )
    return header, payload


class TransferServer:
    """Dedicated asyncio TCP server for incoming binary chunk streaming."""

    def __init__(
        self,
        config: AppConfig,
        db: Database,
        on_progress: Optional[Callable[[Dict[str, Any]], None]] = None,
        on_completed: Optional[Callable[[Dict[str, Any]], None]] = None,
    ) -> None:
        self.config = config
        self.db = db
        self.on_progress = on_progress
        self.on_completed = on_completed

        self._server: Optional[asyncio.Server] = None
        self._running = False
        self._active_files: Dict[str, Dict[str, Any]] = {}

    async def start(self) -> None:
        if self._running:
            return
        self._running = True
        self._server = await asyncio.start_server(
            self.handle_client,
            "0.0.0.0",
            self.config.tcp_port,
        )
        logger.info(f"TCP Data Plane Server listening on port {self.config.tcp_port}")

    async def stop(self) -> None:
        self._running = False
        if self._server:
            self._server.close()
            await self._server.wait_closed()
            self._server = None

    async def handle_client(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        peer_addr = writer.get_extra_info("peername")
        try:
            while self._running:
                try:
                    header, payload = await read_frame(reader, timeout=self.config.socket_timeout_sec)
                except (asyncio.IncompleteReadError, asyncio.TimeoutError):
                    break
                except Exception as e:
                    logger.debug(f"Error reading frame from {peer_addr}: {e}")
                    break

                tid_str = str(header.transfer_id_uuid)

                # 1. Transfer Init
                if header.msg_type == MSG_TRANSFER_INIT:
                    await self._handle_transfer_init(header, payload, writer)

                # 2. Chunk Data
                elif header.msg_type == MSG_CHUNK_DATA:
                    await self._handle_chunk_data(header, payload, writer)

                # 3. Transfer Complete
                elif header.msg_type == MSG_TRANSFER_COMPLETE:
                    await self._handle_transfer_complete(header, writer)

                # 4. Transfer Abort
                elif header.msg_type == MSG_TRANSFER_ABORT:
                    self._cleanup_transfer(tid_str)
                    break
        finally:
            writer.close()
            try:
                await writer.wait_closed()
            except Exception:
                pass

    async def _handle_transfer_init(self, header: FrameHeader, payload: bytes, writer: asyncio.StreamWriter) -> None:
        tid_str = str(header.transfer_id_uuid)
        meta = json.loads(payload.decode("utf-8"))

        file_name = meta["file_name"]
        total_size = meta["total_size"]
        full_sha256 = meta["full_sha256"]
        dest_dir = Path(meta.get("dest_dir", self.config.transfers_dir)).resolve()
        dest_dir.mkdir(parents=True, exist_ok=True)

        # Pre-flight disk space check
        disk_stat = shutil.disk_usage(dest_dir)
        if disk_stat.free < (total_size + 10 * 1024 * 1024):
            # Not enough space
            ack = pack_frame(MSG_TRANSFER_ABORT, header.transfer_id_uuid, 0, b"Insufficient disk space")
            writer.write(ack)
            await writer.drain()
            return

        part_file = dest_dir / f"{file_name}.vajrapart"
        meta_file = dest_dir / f"{file_name}.vajrapart.meta"

        # Check existing sidecar metadata for out-of-order resume
        verified_chunks = set()
        if meta_file.exists():
            try:
                with open(meta_file, "r", encoding="utf-8") as mf:
                    stored_meta = json.load(mf)
                    if stored_meta.get("full_sha256") == full_sha256:
                        verified_chunks = set(stored_meta.get("verified_chunks", []))
            except Exception:
                pass

        # Pre-allocate sparse/zero-filled destination file if not already existing
        if not part_file.exists():
            with open(part_file, "wb") as pf:
                if total_size > 0:
                    pf.seek(total_size - 1)
                    pf.write(b"\x00")

        self._active_files[tid_str] = {
            "part_file": part_file,
            "meta_file": meta_file,
            "target_file": dest_dir / file_name,
            "total_size": total_size,
            "full_sha256": full_sha256,
            "chunks_total": meta["chunks_total"],
            "verified_chunks": verified_chunks,
            "transferred_bytes": 0,
            "chunks_completed": len(verified_chunks),
        }

        # Ensure peer exists in DB if provided
        sender_pid = meta.get("sender_peer_id")
        if sender_pid:
            client_ip = writer.get_extra_info("peername")[0] if writer.get_extra_info("peername") else "127.0.0.1"
            self.db.upsert_peer(
                peer_id=sender_pid,
                device_name=meta.get("sender_name", "Remote Peer"),
                os_platform=meta.get("sender_os", "Unknown"),
                ip=client_ip,
                http_port=0,
                tcp_port=0,
            )

        # Save to DB
        transfer = self.db.get_transfer(tid_str)
        if not transfer:
            self.db.create_transfer(
                transfer_id=tid_str,
                file_path=str(dest_dir / file_name),
                workspace_id=meta.get("workspace_id"),
                peer_id=sender_pid,
                direction="inbound",
                total_size=total_size,
                full_file_sha256=full_sha256,
                chunks_total=meta["chunks_total"],
            )

        # Record chunks if passed in init
        if "chunks" in meta and meta["chunks"]:
            self.db.record_transfer_chunks(tid_str, meta["chunks"])

        # ACK init with list of already verified chunks for resume
        resume_payload = json.dumps({"verified_chunks": list(verified_chunks)}).encode("utf-8")
        ack = pack_frame(MSG_TRANSFER_INIT, header.transfer_id_uuid, 0, resume_payload)
        writer.write(ack)
        await writer.drain()

    async def _handle_chunk_data(self, header: FrameHeader, payload: bytes, writer: asyncio.StreamWriter) -> None:
        tid_str = str(header.transfer_id_uuid)
        active = self._active_files.get(tid_str)
        if not active:
            # Transfer not initialized
            nack = pack_frame(MSG_CHUNK_NACK, header.transfer_id_uuid, header.chunk_id, b"")
            writer.write(nack)
            await writer.drain()
            return

        # Verify SHA-256 of received chunk
        calc_sha = hashlib.sha256(payload).digest()
        if calc_sha != header.chunk_sha256_bytes:
            # Corrupted chunk
            nack = pack_frame(MSG_CHUNK_NACK, header.transfer_id_uuid, header.chunk_id, b"")
            writer.write(nack)
            await writer.drain()
            return

        # Write chunk at exact offset
        # Note: chunk_id represents chunk_index
        # Sender also passed offset or we calculate
        # Let's write chunk to .vajrapart
        part_file = active["part_file"]

        # To support out-of-order writing concurrently without corrupting, open in r+b
        # Seek to offset
        # Read offset from transfer_chunks in DB or from payload prefix
        # We store offset in DB chunks or parse from chunk header
        # In our protocol, we unpack offset from chunk if passed, or query DB
        chunk_rec = None
        transfer_chunks = self.db.get_transfer_chunks(tid_str)
        for c in transfer_chunks:
            if c["chunk_index"] == header.chunk_id:
                chunk_rec = c
                break

        offset = chunk_rec["offset"] if chunk_rec else (header.chunk_id * len(payload))

        with open(part_file, "r+b") as pf:
            pf.seek(offset)
            pf.write(payload)

        # Mark chunk verified
        active["verified_chunks"].add(header.chunk_id)
        active["chunks_completed"] = len(active["verified_chunks"])
        active["transferred_bytes"] += len(payload)

        # Update sidecar metadata
        with open(active["meta_file"], "w", encoding="utf-8") as mf:
            json.dump({
                "full_sha256": active["full_sha256"],
                "total_size": active["total_size"],
                "verified_chunks": list(active["verified_chunks"]),
            }, mf)

        self.db.mark_chunk_status(tid_str, header.chunk_id, "verified")
        self.db.update_transfer_status(
            transfer_id=tid_str,
            status="in_progress",
            transferred_bytes=active["transferred_bytes"],
            chunks_completed=active["chunks_completed"],
        )

        if self.on_progress:
            self.on_progress({
                "transfer_id": tid_str,
                "chunks_completed": active["chunks_completed"],
                "chunks_total": active["chunks_total"],
                "transferred_bytes": active["transferred_bytes"],
                "total_size": active["total_size"],
            })

        # Send ACK
        ack = pack_frame(MSG_CHUNK_ACK, header.transfer_id_uuid, header.chunk_id, b"")
        writer.write(ack)
        await writer.drain()

    async def _handle_transfer_complete(self, header: FrameHeader, writer: asyncio.StreamWriter) -> None:
        tid_str = str(header.transfer_id_uuid)
        active = self._active_files.get(tid_str)
        if not active:
            return

        part_file = active["part_file"]
        target_file = active["target_file"]

        # Verify full file SHA-256
        hasher = hashlib.sha256()
        with open(part_file, "rb") as pf:
            while chunk := pf.read(64 * 1024):
                hasher.update(chunk)

        reconstructed_sha = hasher.hexdigest()
        if reconstructed_sha != active["full_sha256"]:
            # Verification failed
            logger.error(f"Transfer {tid_str} SHA-256 mismatch! Expected {active['full_sha256']} got {reconstructed_sha}")
            nack = pack_frame(MSG_TRANSFER_ABORT, header.transfer_id_uuid, 0, b"Full SHA256 mismatch")
            writer.write(nack)
            await writer.drain()
            return

        # Atomically replace into target
        target_file.parent.mkdir(parents=True, exist_ok=True)
        os.replace(str(part_file), str(target_file))

        # Cleanup sidecar meta
        if active["meta_file"].exists():
            active["meta_file"].unlink()

        self.db.update_transfer_status(tid_str, status="completed", transferred_bytes=active["total_size"])
        del self._active_files[tid_str]

        # Send COMPLETE ACK
        ack = pack_frame(MSG_TRANSFER_COMPLETE, header.transfer_id_uuid, 0, b"")
        writer.write(ack)
        await writer.drain()

        if self.on_completed:
            self.on_completed({
                "transfer_id": tid_str,
                "target_path": str(target_file),
                "total_size": active["total_size"],
            })

    def _cleanup_transfer(self, transfer_id: str) -> None:
        active = self._active_files.pop(transfer_id, None)
        if active:
            if active["part_file"].exists():
                active["part_file"].unlink(missing_ok=True)
            if active["meta_file"].exists():
                active["meta_file"].unlink(missing_ok=True)


class TransferClient:
    """Parallel TCP binary stream sender with exponential backoff and resume support."""

    def __init__(self, config: AppConfig, db: Database) -> None:
        self.config = config
        self.db = db

    async def send_file(
        self,
        peer_ip: str,
        peer_tcp_port: int,
        file_path: Path,
        manifest: FileManifest,
        transfer_id: Optional[str] = None,
        workspace_id: Optional[str] = None,
        dest_dir: Optional[str] = None,
        on_progress: Optional[Callable[[Dict[str, Any]], None]] = None,
    ) -> bool:
        tid = uuid.UUID(transfer_id) if transfer_id else uuid.uuid4()
        tid_str = str(tid)
        file_path = Path(file_path).resolve()

        # Connect to peer
        reader, writer = await asyncio.open_connection(peer_ip, peer_tcp_port)

        try:
            # 1. Send TRANSFER_INIT
            init_meta = {
                "file_name": file_path.name,
                "total_size": manifest.total_size,
                "full_sha256": manifest.full_file_sha256,
                "chunks_total": len(manifest.chunks),
                "chunks": [c.to_dict() for c in manifest.chunks],
                "sender_peer_id": self.config.identity.peer_id if self.config.identity else "client",
                "workspace_id": workspace_id,
                "dest_dir": dest_dir,
            }
            init_payload = json.dumps(init_meta).encode("utf-8")
            init_frame = pack_frame(MSG_TRANSFER_INIT, tid, 0, init_payload)
            writer.write(init_frame)
            await writer.drain()

            # Wait for INIT ACK
            header, payload = await read_frame(reader, timeout=self.config.socket_timeout_sec)
            if header.msg_type != MSG_TRANSFER_INIT:
                raise RuntimeError(f"Server rejected transfer init: {payload.decode('utf-8', errors='replace')}")

            remote_meta = json.loads(payload.decode("utf-8")) if payload else {}
            already_verified = set(remote_meta.get("verified_chunks", []))

            # 1. Create transfer record in DB first (foreign key dependency)
            target_pid = getattr(self.config.identity, "peer_id", None)
            if target_pid:
                self.db.upsert_peer(
                    peer_id=target_pid,
                    device_name="Target",
                    os_platform="Unknown",
                    ip=peer_ip,
                    http_port=0,
                    tcp_port=peer_tcp_port,
                )

            self.db.create_transfer(
                transfer_id=tid_str,
                file_path=str(file_path),
                workspace_id=workspace_id,
                peer_id=target_pid,
                direction="outbound",
                total_size=manifest.total_size,
                full_file_sha256=manifest.full_file_sha256,
                chunks_total=len(manifest.chunks),
            )
            # 2. Store chunks in DB for tracking
            self.db.record_transfer_chunks(tid_str, [c.to_dict() for c in manifest.chunks])

            # Determine chunks to send (skip already verified)
            chunks_to_send = [c for c in manifest.chunks if c.chunk_index not in already_verified]
            transferred_bytes = sum(c.length for c in manifest.chunks if c.chunk_index in already_verified)

            # Send chunks with bounded retries
            with open(file_path, "rb") as f:
                for chunk in chunks_to_send:
                    f.seek(chunk.offset)
                    chunk_data = f.read(chunk.length)

                    sha_bytes = bytes.fromhex(chunk.chunk_sha256)
                    chunk_frame = pack_frame(
                        MSG_CHUNK_DATA,
                        tid,
                        chunk.chunk_index,
                        chunk_data,
                        chunk_sha256_bytes=sha_bytes,
                    )

                    # Retry loop
                    success = False
                    for attempt in range(3):
                        writer.write(chunk_frame)
                        await writer.drain()

                        try:
                            ack_hdr, _ = await read_frame(reader, timeout=self.config.socket_timeout_sec)
                            if ack_hdr.msg_type == MSG_CHUNK_ACK and ack_hdr.chunk_id == chunk.chunk_index:
                                success = True
                                break
                            elif ack_hdr.msg_type == MSG_CHUNK_NACK:
                                await asyncio.sleep(0.1 * (2 ** attempt))
                        except asyncio.TimeoutError:
                            await asyncio.sleep(0.1 * (2 ** attempt))

                    if not success:
                        raise RuntimeError(f"Failed to transmit chunk {chunk.chunk_index} after 3 attempts")

                    transferred_bytes += chunk.length
                    if on_progress:
                        on_progress({
                            "transfer_id": tid_str,
                            "chunk_index": chunk.chunk_index,
                            "chunks_completed": len(manifest.chunks) - len(chunks_to_send) + chunks_to_send.index(chunk) + 1,
                            "chunks_total": len(manifest.chunks),
                            "transferred_bytes": transferred_bytes,
                            "total_size": manifest.total_size,
                        })

            # 3. Send TRANSFER_COMPLETE
            comp_frame = pack_frame(MSG_TRANSFER_COMPLETE, tid, 0, b"")
            writer.write(comp_frame)
            await writer.drain()

            comp_ack, _ = await read_frame(reader, timeout=self.config.socket_timeout_sec)
            if comp_ack.msg_type != MSG_TRANSFER_COMPLETE:
                raise RuntimeError("Transfer complete confirmation failed")

            self.db.update_transfer_status(tid_str, status="completed", transferred_bytes=manifest.total_size)
            return True

        finally:
            writer.close()
            try:
                await writer.wait_closed()
            except Exception:
                pass
