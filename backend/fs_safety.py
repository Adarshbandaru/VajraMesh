"""Cross-platform filesystem safety, path traversal defense, and ignore engine."""
from __future__ import annotations

import fnmatch
import os
import re
from pathlib import Path
from typing import Iterable, List, Optional, Set, Union

# Windows reserved device names (must not be used as file basenames)
WINDOWS_RESERVED_NAMES: Set[str] = {
    "CON", "PRN", "AUX", "NUL",
    "COM1", "COM2", "COM3", "COM4", "COM5", "COM6", "COM7", "COM8", "COM9",
    "LPT1", "LPT2", "LPT3", "LPT4", "LPT5", "LPT6", "LPT7", "LPT8", "LPT9",
}

# Default ignore patterns
DEFAULT_IGNORE_PATTERNS: List[str] = [
    ".git",
    ".git/*",
    "node_modules",
    "node_modules/*",
    "__pycache__",
    "__pycache__/*",
    ".venv",
    ".venv/*",
    "*.vajrapart",
    "*.conflict-*",
    ".vajramesh*",
    ".DS_Store",
    "Thumbs.db",
]


class PathTraversalError(ValueError):
    """Raised when an untrusted path attempts to escape the root directory."""
    pass


class InvalidFilenameError(ValueError):
    """Raised when a filename violates cross-platform safety rules."""
    pass


def normalize_rel_path(path_str: str) -> str:
    """Normalize relative path separators to forward slashes, stripping leading/trailing slashes and whitespace."""
    clean = path_str.strip().replace("\\", "/")
    # Remove leading and trailing slashes
    clean = clean.strip("/")
    # Collapse consecutive slashes
    clean = re.sub(r"/+", "/", clean)
    return clean


def is_safe_filename(name: str) -> bool:
    """Validate whether an individual filename/component is safe across Windows, macOS, and Linux."""
    if not name or name in (".", ".."):
        return False

    # Check for null bytes or illegal characters on Windows (<>:"/\\|?*)
    if any(c in '<>:"/\\|?*\0' for c in name):
        return False

    # Check for trailing spaces or trailing periods (disallowed on Windows)
    if name.endswith(" ") or name.endswith("."):
        return False

    # Check Windows reserved base names (e.g., AUX.txt, CON, NUL)
    stem = name.split(".")[0].upper()
    if stem in WINDOWS_RESERVED_NAMES:
        return False

    return True


def sanitize_filename(name: str) -> str:
    """Sanitize an unsafe filename to a safe equivalent."""
    if not name:
        return "unnamed_file"

    # Replace forbidden characters with underscore
    sanitized = re.sub(r'[<>:"/\\|?*\0]', "_", name)
    # Strip trailing dots and spaces
    sanitized = sanitized.rstrip(". ")
    if not sanitized:
        sanitized = "unnamed_file"

    # Handle reserved names
    stem = sanitized.split(".")[0].upper()
    if stem in WINDOWS_RESERVED_NAMES:
        sanitized = f"safe_{sanitized}"

    return sanitized


def resolve_safe_path(base_dir: Union[str, Path], rel_path: str) -> Path:
    """Canonicalize and verify that a relative path stays strictly inside base_dir.

    Raises:
        PathTraversalError: If path attempts to escape base_dir.
        InvalidFilenameError: If any path component is illegal.
    """
    base = Path(base_dir).resolve()
    raw = rel_path.strip()

    if not raw:
        raise PathTraversalError("Empty relative path is invalid")

    # Reject absolute paths, root-relative paths, or Windows drive letters
    if raw.startswith("/") or raw.startswith("\\") or re.match(r"^[a-zA-Z]:", raw) or Path(raw).is_absolute():
        raise PathTraversalError(f"Absolute paths or drive letters forbidden: {rel_path}")

    norm = normalize_rel_path(rel_path)
    if not norm:
        raise PathTraversalError("Empty relative path is invalid")

    # Validate each individual segment
    parts = norm.split("/")
    for part in parts:
        if part == "..":
            raise PathTraversalError(f"Parent directory traversal '..' detected: {rel_path}")
        if not is_safe_filename(part):
            raise InvalidFilenameError(f"Unsafe path segment: {part}")

    # Construct target and verify resolve containment
    target = (base / norm).resolve()

    try:
        target.relative_to(base)
    except ValueError:
        raise PathTraversalError(f"Path escape detected: {target} is not inside {base}")

    return target


def is_safe_symlink(path: Path, base_dir: Path) -> bool:
    """Check if a symlink target stays strictly inside base_dir."""
    if not path.is_symlink():
        return True
    try:
        resolved = path.resolve()
        resolved.relative_to(base_dir.resolve())
        return True
    except (ValueError, OSError, RuntimeError):
        return False


class VajraIgnore:
    """Gitignore-style path matcher for VajraMesh workspaces."""

    def __init__(self, workspace_root: Optional[Union[str, Path]] = None, extra_patterns: Optional[Iterable[str]] = None) -> None:
        self.patterns: List[str] = list(DEFAULT_IGNORE_PATTERNS)
        if extra_patterns:
            self.patterns.extend(extra_patterns)

        self.workspace_root = Path(workspace_root).resolve() if workspace_root else None
        if self.workspace_root:
            self.load_ignore_file()

    def load_ignore_file(self) -> None:
        """Load .vajraignore from workspace root if present."""
        if not self.workspace_root:
            return
        ignore_file = self.workspace_root / ".vajraignore"
        if ignore_file.exists() and ignore_file.is_file():
            try:
                with open(ignore_file, "r", encoding="utf-8") as f:
                    for line in f:
                        line = line.strip()
                        if line and not line.startswith("#"):
                            self.patterns.append(line)
            except Exception:
                pass

    def is_ignored(self, rel_path: str) -> bool:
        """Check if a normalized relative path should be ignored."""
        norm = normalize_rel_path(rel_path)
        parts = norm.split("/")

        # Quick check for components starting with known ignores
        for part in parts:
            if part in (".git", "node_modules", "__pycache__", ".venv", ".vajramesh_data"):
                return True
            if part.endswith(".vajrapart"):
                return True
            if ".conflict-" in part:
                return True

        for pattern in self.patterns:
            pat = pattern.strip().replace("\\", "/")
            if not pat or pat.startswith("#"):
                continue

            # Check full path match or component match
            if fnmatch.fnmatch(norm, pat):
                return True
            if fnmatch.fnmatch(parts[-1], pat):
                return True
            # Match folder prefixes (e.g. "dist/*")
            if pat.endswith("/*"):
                prefix = pat[:-2]
                if norm == prefix or norm.startswith(prefix + "/"):
                    return True

        return False
