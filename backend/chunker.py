"""Content-Defined Chunking (CDC) using Buzhash rolling hash, manifests, and diff engine."""
from __future__ import annotations

import hashlib
import os
import shutil
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import BinaryIO, Callable, Dict, Iterable, List, Optional, Set, Tuple

# Buzhash random lookup table (32-bit unsigned integers)
# Deterministic seed table with index 0 zeroed out to ensure zero-initialized window correctness
_BUZHASH_TABLE = [((i * 1103515245 + 12345) & 0xFFFFFFFF) for i in range(256)]
_BUZHASH_TABLE[0] = 0


def _rol(val: int, bits: int) -> int:
    """32-bit rotate left without word-wrapping aliasing."""
    b = bits % 32
    return ((val << b) & 0xFFFFFFFF) | (val >> (32 - b))


@dataclass
class ChunkInfo:
    chunk_index: int
    chunk_sha256: str
    offset: int
    length: int

    def to_dict(self) -> Dict:
        return asdict(self)


@dataclass
class FileManifest:
    full_file_sha256: str
    total_size: int
    chunks: List[ChunkInfo]

    def to_dict(self) -> Dict:
        return {
            "full_file_sha256": self.full_file_sha256,
            "total_size": self.total_size,
            "chunks": [c.to_dict() for c in self.chunks],
        }

    @classmethod
    def from_dict(cls, data: Dict) -> FileManifest:
        chunks = [
            ChunkInfo(
                chunk_index=c["chunk_index"],
                chunk_sha256=c["chunk_sha256"],
                offset=c["offset"],
                length=c["length"],
            )
            for c in data["chunks"]
        ]
        return cls(
            full_file_sha256=data["full_file_sha256"],
            total_size=data["total_size"],
            chunks=chunks,
        )


class Chunker:
    """Content-Defined Chunker with Buzhash sliding window."""

    def __init__(
        self,
        min_size: int = 16 * 1024,      # 16 KB
        target_size: int = 64 * 1024,   # 64 KB
        max_size: int = 256 * 1024,     # 256 KB
        window_size: int = 31,
    ) -> None:
        self.min_size = min_size
        self.target_size = target_size
        self.max_size = max_size
        self.window_size = window_size
        # Mask matching target size (e.g. 64KB -> mask 0xFFFF)
        self.mask = target_size - 1

    def chunk_stream(self, stream: BinaryIO) -> FileManifest:
        """Stream chunks from an open binary file without reading entire file into memory."""
        full_hasher = hashlib.sha256()
        chunks: List[ChunkInfo] = []

        window = bytearray(self.window_size)
        win_idx = 0
        rolling_hash = 0
        total_bytes_read = 0

        current_chunk_hasher = hashlib.sha256()
        current_chunk_len = 0
        current_chunk_offset = 0
        chunk_index = 0

        # Read in 64KB buffer blocks
        read_buffer_size = 64 * 1024
        while True:
            block = stream.read(read_buffer_size)
            if not block:
                break

            full_hasher.update(block)
            block_len = len(block)

            # Process bytes in block
            for b in block:
                old_byte = window[win_idx]
                window[win_idx] = b
                win_idx = (win_idx + 1) % self.window_size

                # Buzhash rolling update
                rolling_hash = (
                    _rol(rolling_hash, 1)
                    ^ _rol(_BUZHASH_TABLE[old_byte], self.window_size)
                    ^ _BUZHASH_TABLE[b]
                ) & 0xFFFFFFFF

                current_chunk_hasher.update(bytes([b]))
                current_chunk_len += 1
                total_bytes_read += 1

                # Cut condition
                if (
                    (current_chunk_len >= self.min_size and (rolling_hash & self.mask) == 0)
                    or current_chunk_len >= self.max_size
                ):
                    chunks.append(
                        ChunkInfo(
                            chunk_index=chunk_index,
                            chunk_sha256=current_chunk_hasher.hexdigest(),
                            offset=current_chunk_offset,
                            length=current_chunk_len,
                        )
                    )
                    chunk_index += 1
                    current_chunk_offset = total_bytes_read
                    current_chunk_len = 0
                    current_chunk_hasher = hashlib.sha256()

        # Handle final trailing chunk if any
        if current_chunk_len > 0:
            chunks.append(
                ChunkInfo(
                    chunk_index=chunk_index,
                    chunk_sha256=current_chunk_hasher.hexdigest(),
                    offset=current_chunk_offset,
                    length=current_chunk_len,
                )
            )

        return FileManifest(
            full_file_sha256=full_hasher.hexdigest(),
            total_size=total_bytes_read,
            chunks=chunks,
        )

    def generate_manifest(self, file_path: Path) -> FileManifest:
        """Generate manifest for a local file."""
        with open(file_path, "rb") as f:
            return self.chunk_stream(f)


def calculate_manifest_diff(
    sender_manifest: FileManifest,
    known_chunk_hashes: Set[str],
) -> Tuple[List[ChunkInfo], int, float]:
    """Identify which chunks must be transferred over the wire.

    Returns:
        (missing_chunks, wire_bytes, saved_percent)
    """
    missing_chunks: List[ChunkInfo] = []
    wire_bytes = 0

    for chunk in sender_manifest.chunks:
        if chunk.chunk_sha256 not in known_chunk_hashes:
            missing_chunks.append(chunk)
            wire_bytes += chunk.length

    original_bytes = sender_manifest.total_size
    if original_bytes > 0:
        saved_bytes = max(0, original_bytes - wire_bytes)
        saved_pct = (saved_bytes / original_bytes) * 100.0
    else:
        saved_pct = 0.0

    return missing_chunks, wire_bytes, round(saved_pct, 2)


def reconstruct_file_atomically(
    target_path: Path,
    expected_full_sha256: str,
    chunks: List[ChunkInfo],
    get_chunk_bytes_fn: Callable[[ChunkInfo], bytes],
    temp_dir: Optional[Path] = None,
) -> bool:
    """Reconstruct file in exact byte order into a staging .vajrapart file and atomically replace target."""
    target_path = Path(target_path).resolve()
    target_path.parent.mkdir(parents=True, exist_ok=True)

    staging_dir = temp_dir or target_path.parent
    part_path = staging_dir / f"{target_path.name}.vajrapart"

    hasher = hashlib.sha256()
    with open(part_path, "wb") as out_f:
        # Chunks must be written strictly in index order
        sorted_chunks = sorted(chunks, key=lambda c: c.chunk_index)
        for chunk in sorted_chunks:
            chunk_bytes = get_chunk_bytes_fn(chunk)
            # Verify individual chunk SHA-256 before writing
            chunk_hash = hashlib.sha256(chunk_bytes).hexdigest()
            if chunk_hash != chunk.chunk_sha256:
                out_f.close()
                if part_path.exists():
                    part_path.unlink()
                raise ValueError(
                    f"Chunk {chunk.chunk_index} verification failed: expected {chunk.chunk_sha256}, got {chunk_hash}"
                )

            out_f.write(chunk_bytes)
            hasher.update(chunk_bytes)

    # Verify full reconstructed file SHA-256
    reconstructed_sha = hasher.hexdigest()
    if reconstructed_sha != expected_full_sha256:
        if part_path.exists():
            part_path.unlink()
        raise ValueError(
            f"Atomic reconstruction verification failed! Expected full sha {expected_full_sha256}, got {reconstructed_sha}"
        )

    # Atomic rename/replace
    os.replace(str(part_path), str(target_path))
    return True
