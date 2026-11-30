"""Tests for configuration loading, CLI arguments, and structured logging."""
import tempfile
from pathlib import Path

from backend.config import parse_cli_args
from backend.logger import LogContext, logger


def test_cli_args_and_identity_creation():
    with tempfile.TemporaryDirectory() as tmp_dir:
        data_dir = Path(tmp_dir) / "data"

        config = parse_cli_args([
            "--port", "9000",
            "--tcp-port", "9001",
            "--discovery-port", "9002",
            "--name", "TestNodeAlpha",
            "--data-dir", str(data_dir),
        ])

        assert config.http_port == 9000
        assert config.tcp_port == 9001
        assert config.discovery_port == 9002
        assert config.device_name == "TestNodeAlpha"
        assert config.data_dir == data_dir.resolve()

        # Node identity verified
        assert config.identity is not None
        assert len(config.identity.peer_id) == 36  # UUID4
        assert len(config.identity.secret_key) == 64  # Hex HMAC key

        # Reloading from same data dir preserves identity
        config2 = parse_cli_args([
            "--data-dir", str(data_dir),
        ])
        assert config2.identity.peer_id == config.identity.peer_id
        assert config2.identity.secret_key == config.identity.secret_key


def test_structured_log_context():
    # Verify no exceptions when setting context and logging
    with LogContext(peer_id="peer-123456789", transfer_id="xfer-abcdef123", workspace_id="ws-987654321"):
        logger.info("Testing context logger execution")
