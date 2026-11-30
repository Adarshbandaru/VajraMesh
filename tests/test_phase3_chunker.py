"""Tests for Buzhash CDC chunker, boundary shift resilience, and atomic file reconstruction."""
import hashlib
import os
import tempfile
from pathlib import Path
import pytest

from backend.chunker import (
    Chunker,
    calculate_manifest_diff,
    reconstruct_file_atomically,
)


def test_chunker_basic_and_bounds():
    chunker = Chunker(min_size=16 * 1024, target_size=64 * 1024, max_size=256 * 1024)

    # 400 KB test payload
    data = os.urandom(400 * 1024)
    with tempfile.TemporaryDirectory() as tmp_dir:
        test_file = Path(tmp_dir) / "test.bin"
        test_file.write_bytes(data)

        manifest = chunker.generate_manifest(test_file)

        assert manifest.total_size == len(data)
        assert manifest.full_file_sha256 == hashlib.sha256(data).hexdigest()
        assert len(manifest.chunks) > 1

        # Check offsets and chunk lengths
        current_offset = 0
        for i, chunk in enumerate(manifest.chunks):
            assert chunk.chunk_index == i
            assert chunk.offset == current_offset
            current_offset += chunk.length

            # Check bounds for all but the last chunk
            if i < len(manifest.chunks) - 1:
                assert chunk.length >= chunker.min_size
                assert chunk.length <= chunker.max_size

        assert current_offset == len(data)


def test_boundary_shift_delta_sync():
    """Verify that inserting bytes at the beginning of a file preserves downstream chunks."""
    chunker = Chunker(min_size=16 * 1024, target_size=64 * 1024, max_size=256 * 1024)

    # Generate 512 KB of data
    original_data = os.urandom(512 * 1024)
    # Insert 128 bytes right at the start
    modified_data = b"INSERTED_HEADER_BYTES_FOR_BOUNDARY_SHIFT_TEST_" * 3 + original_data

    with tempfile.TemporaryDirectory() as tmp_dir:
        f1 = Path(tmp_dir) / "v1.bin"
        f2 = Path(tmp_dir) / "v2.bin"
        f1.write_bytes(original_data)
        f2.write_bytes(modified_data)

        m1 = chunker.generate_manifest(f1)
        m2 = chunker.generate_manifest(f2)

        known_hashes = {c.chunk_sha256 for c in m1.chunks}
        missing_chunks, wire_bytes, saved_pct = calculate_manifest_diff(m2, known_hashes)

        # Content-defined chunking ensures downstream chunks are preserved!
        # Fixed-offset chunking would fail 100% here, but CDC preserves majority of chunks.
        assert saved_pct >= 60.0
        assert wire_bytes < m2.total_size


def test_atomic_file_reconstruction_and_corruption_handling():
    chunker = Chunker(min_size=16 * 1024, target_size=64 * 1024, max_size=256 * 1024)
    data = os.urandom(300 * 1024)

    with tempfile.TemporaryDirectory() as tmp_dir:
        source_file = Path(tmp_dir) / "source.bin"
        target_file = Path(tmp_dir) / "destination.bin"
        source_file.write_bytes(data)

        manifest = chunker.generate_manifest(source_file)

        # In-memory chunk store mapping sha256 -> bytes
        chunk_store = {}
        for c in manifest.chunks:
            chunk_store[c.chunk_sha256] = data[c.offset : c.offset + c.length]

        def get_chunk_bytes(c):
            return chunk_store[c.chunk_sha256]

        # 1. Successful atomic reconstruction
        success = reconstruct_file_atomically(
            target_path=target_file,
            expected_full_sha256=manifest.full_file_sha256,
            chunks=manifest.chunks,
            get_chunk_bytes_fn=get_chunk_bytes,
            temp_dir=Path(tmp_dir),
        )
        assert success is True
        assert target_file.exists()
        assert target_file.read_bytes() == data

        # 2. Corrupted chunk detection
        corrupted_store = dict(chunk_store)
        first_sha = manifest.chunks[0].chunk_sha256
        corrupted_store[first_sha] = b"corrupted" * 1000

        with pytest.raises(ValueError) as excinfo:
            reconstruct_file_atomically(
                target_path=target_file,
                expected_full_sha256=manifest.full_file_sha256,
                chunks=manifest.chunks,
                get_chunk_bytes_fn=lambda c: corrupted_store[c.chunk_sha256],
                temp_dir=Path(tmp_dir),
            )
        assert "verification failed" in str(excinfo.value)
        # Verify temporary .vajrapart is cleaned up
        assert not (Path(tmp_dir) / f"{target_file.name}.vajrapart").exists()
