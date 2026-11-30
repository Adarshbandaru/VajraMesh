"""Tests for binary-framed parallel TCP transfer protocol and crash recovery."""
import asyncio
import os
import tempfile
import uuid
from pathlib import Path
import pytest

from backend.chunker import Chunker
from backend.config import AppConfig
from backend.db import Database
from backend.transfer import (
    HEADER_SIZE,
    MSG_CHUNK_ACK,
    MSG_CHUNK_DATA,
    TransferClient,
    TransferServer,
    pack_frame,
    read_frame,
)


@pytest.mark.asyncio
async def test_frame_packing_and_reading():
    tid = uuid.uuid4()
    payload = b"Hello VajraMesh binary data frame!"
    sha = b"\xaa" * 32

    packed = pack_frame(MSG_CHUNK_DATA, tid, chunk_id=42, payload=payload, chunk_sha256_bytes=sha)
    assert len(packed) == HEADER_SIZE + len(payload)

    reader = asyncio.StreamReader()
    reader.feed_data(packed)
    reader.feed_eof()

    header, read_payload = await read_frame(reader)
    assert header.msg_type == MSG_CHUNK_DATA
    assert header.transfer_id_uuid == tid
    assert header.chunk_id == 42
    assert header.payload_len == len(payload)
    assert header.chunk_sha256_bytes == sha
    assert read_payload == payload


@pytest.mark.asyncio
async def test_e2e_tcp_transfer_and_resume():
    """Test full file transfer and interrupted resume over TCP data plane."""
    with tempfile.TemporaryDirectory() as sender_dir, tempfile.TemporaryDirectory() as receiver_dir:
        sender_path = Path(sender_dir)
        receiver_path = Path(receiver_dir)

        # Create 350 KB test binary payload
        test_data = os.urandom(350 * 1024)
        src_file = sender_path / "model.bin"
        src_file.write_bytes(test_data)

        chunker = Chunker(min_size=16 * 1024, target_size=64 * 1024, max_size=128 * 1024)
        manifest = chunker.generate_manifest(src_file)

        # Setup receiver server
        rec_config = AppConfig(data_dir=receiver_path, tcp_port=8999)
        rec_config.load_or_create_identity()
        rec_db = Database(receiver_path / "rec.db")

        completed_events = []
        server = TransferServer(
            config=rec_config,
            db=rec_db,
            on_completed=lambda ev: completed_events.append(ev),
        )
        await server.start()

        # Setup sender client
        sender_config = AppConfig(data_dir=sender_path)
        sender_config.load_or_create_identity()
        sender_db = Database(sender_path / "sender.db")
        client = TransferClient(sender_config, sender_db)

        try:
            # 1. Full Transfer
            progress_reports = []
            success = await client.send_file(
                peer_ip="127.0.0.1",
                peer_tcp_port=8999,
                file_path=src_file,
                manifest=manifest,
                dest_dir=str(receiver_path),
                on_progress=lambda p: progress_reports.append(p),
            )

            assert success is True
            assert len(completed_events) == 1
            dest_file = receiver_path / "model.bin"
            assert dest_file.exists()
            assert dest_file.read_bytes() == test_data

            # 2. Crash recovery & resume simulation:
            # If some chunks are already verified in sidecar, client skips them on resume
            resumed_file = receiver_path / "model_resume.bin"
            part_file = receiver_path / "model_resume.bin.vajrapart"
            meta_file = receiver_path / "model_resume.bin.vajrapart.meta"

            # Create sidecar indicating chunk 0 is already verified
            import json
            meta_file.write_text(json.dumps({
                "full_sha256": manifest.full_file_sha256,
                "total_size": manifest.total_size,
                "verified_chunks": [0],
            }), encoding="utf-8")

            # Pre-write chunk 0 into .vajrapart
            with open(part_file, "wb") as pf:
                pf.seek(manifest.total_size - 1)
                pf.write(b"\x00")
            with open(part_file, "r+b") as pf:
                pf.seek(manifest.chunks[0].offset)
                pf.write(test_data[manifest.chunks[0].offset : manifest.chunks[0].offset + manifest.chunks[0].length])

            # Now send to model_resume.bin
            # Temporarily rename source to model_resume.bin for client
            src_resume = sender_path / "model_resume.bin"
            src_resume.write_bytes(test_data)
            manifest_resume = chunker.generate_manifest(src_resume)

            resumed_progress = []
            success_resume = await client.send_file(
                peer_ip="127.0.0.1",
                peer_tcp_port=8999,
                file_path=src_resume,
                manifest=manifest_resume,
                dest_dir=str(receiver_path),
                on_progress=lambda p: resumed_progress.append(p),
            )

            assert success_resume is True
            assert resumed_file.exists()
            assert resumed_file.read_bytes() == test_data
            # Sidecar meta should have been cleaned up after completion
            assert not meta_file.exists()

        finally:
            await server.stop()
