"""Tests for filesystem safety, path traversal defense, and ignore patterns."""
import tempfile
from pathlib import Path
import pytest

from backend.fs_safety import (
    PathTraversalError,
    InvalidFilenameError,
    VajraIgnore,
    is_safe_filename,
    normalize_rel_path,
    resolve_safe_path,
    sanitize_filename,
)


def test_normalize_rel_path():
    assert normalize_rel_path("foo/bar/baz.txt") == "foo/bar/baz.txt"
    assert normalize_rel_path("foo\\bar\\baz.txt") == "foo/bar/baz.txt"
    assert normalize_rel_path("  /foo//bar/ ") == "foo/bar"
    assert normalize_rel_path("a/b/c/") == "a/b/c"


def test_is_safe_filename():
    assert is_safe_filename("valid_file.txt") is True
    assert is_safe_filename("image-123.png") is True
    assert is_safe_filename("my.code.py") is True

    # Reserved Windows names
    assert is_safe_filename("con.txt") is False
    assert is_safe_filename("AUX") is False
    assert is_safe_filename("nul.tar.gz") is False
    assert is_safe_filename("COM1") is False

    # Forbidden chars & trailing dots/spaces
    assert is_safe_filename("bad:name.txt") is False
    assert is_safe_filename("bad?name.txt") is False
    assert is_safe_filename("trailing.dot.") is False
    assert is_safe_filename("trailing space ") is False
    assert is_safe_filename("..") is False
    assert is_safe_filename(".") is False


def test_sanitize_filename():
    assert sanitize_filename("valid.txt") == "valid.txt"
    assert sanitize_filename("bad:name?.txt") == "bad_name_.txt"
    assert sanitize_filename("CON.txt") == "safe_CON.txt"
    assert sanitize_filename("trailing. ") == "trailing"


def test_resolve_safe_path():
    with tempfile.TemporaryDirectory() as tmp_dir:
        base = Path(tmp_dir)

        # Valid nested file
        safe = resolve_safe_path(base, "docs/sub/readme.txt")
        assert safe == (base / "docs" / "sub" / "readme.txt").resolve()

        # Reject path traversal ../
        with pytest.raises(PathTraversalError):
            resolve_safe_path(base, "../escape.txt")

        with pytest.raises(PathTraversalError):
            resolve_safe_path(base, "docs/../../escape.txt")

        # Reject absolute paths / drive letters
        with pytest.raises(PathTraversalError):
            resolve_safe_path(base, "C:/Windows/System32")

        with pytest.raises(PathTraversalError):
            resolve_safe_path(base, "/etc/passwd")

        # Reject unsafe filename
        with pytest.raises(InvalidFilenameError):
            resolve_safe_path(base, "nested/AUX/test.txt")


def test_vajra_ignore():
    with tempfile.TemporaryDirectory() as tmp_dir:
        base = Path(tmp_dir)
        (base / ".vajraignore").write_text("*.tmp\nbuild/*\n", encoding="utf-8")

        ignore = VajraIgnore(workspace_root=base)

        # Default ignores
        assert ignore.is_ignored(".git/config") is True
        assert ignore.is_ignored("node_modules/package.json") is True
        assert ignore.is_ignored("__pycache__/foo.pyc") is True
        assert ignore.is_ignored(".venv/bin/python") is True
        assert ignore.is_ignored("data/file.vajrapart") is True
        assert ignore.is_ignored("src/app.conflict-abc123-12345.py") is True

        # Custom rules
        assert ignore.is_ignored("notes.tmp") is True
        assert ignore.is_ignored("build/bundle.js") is True

        # Non-ignored
        assert ignore.is_ignored("src/index.ts") is False
        assert ignore.is_ignored("weights/model.bin") is False
