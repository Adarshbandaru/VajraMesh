"""Unit and integration tests for discovery and security handshake."""
import asyncio
import tempfile
from pathlib import Path
import pytest

from backend.config import AppConfig
from backend.db import Database
from backend.discovery import DiscoveryEngine
from backend.security import (
    compute_challenge_response,
    create_challenge,
    generate_pairing_pin,
    generate_session_token,
    generate_shared_secret,
    sign_payload,
    verify_challenge_response,
    verify_signature,
)


def test_security_pin_and_challenge():
    # 1. PIN generation
    pin = generate_pairing_pin()
    assert len(pin) == 6
    assert pin.isdigit()

    # 2. Challenge and Response
    challenge_hex, salt_hex = create_challenge()
    assert len(challenge_hex) == 64
    assert len(salt_hex) == 32

    # Correct PIN verification
    response_hex = compute_challenge_response(pin, challenge_hex, salt_hex)
    assert verify_challenge_response(pin, challenge_hex, salt_hex, response_hex) is True

    # Wrong PIN verification fails
    wrong_pin = "000000" if pin != "000000" else "999999"
    assert verify_challenge_response(wrong_pin, challenge_hex, salt_hex, response_hex) is False


def test_session_token_and_signature():
    token = generate_session_token()
    assert token.startswith("vst_")

    secret = generate_shared_secret()
    payload = b"GET /api/v1/workspace/sync"
    sig = sign_payload(secret, payload)

    assert verify_signature(secret, payload, sig) is True
    assert verify_signature(secret, b"corrupted payload", sig) is False


@pytest.mark.asyncio
async def test_discovery_datagram_parsing_and_pruning():
    with tempfile.TemporaryDirectory() as tmp_dir:
        db_path = Path(tmp_dir) / "test.db"
        db = Database(db_path)

        config = AppConfig(data_dir=Path(tmp_dir))
        config.load_or_create_identity()
        config.peer_offline_timeout_sec = 0.5  # Quick timeout for test

        discovered_peers = []
        offline_peers = []

        engine = DiscoveryEngine(
            config=config,
            db=db,
            on_peer_discovered=lambda p: discovered_peers.append(p),
            on_peer_offline=lambda pid: offline_peers.append(pid),
        )

        # Feed an incoming datagram directly
        fake_peer_payload = engine._create_beacon_payload("multicast")
        # Self-beacons are ignored
        engine.handle_datagram(fake_peer_payload, ("192.168.1.100", 8766))
        assert len(discovered_peers) == 0

        # Create valid datagram from another peer
        import json
        import time

        remote_data = json.dumps({
            "peer_id": "remote-peer-555",
            "device_name": "DevLinux",
            "os_platform": "Linux",
            "http_port": 8765,
            "tcp_port": 8767,
            "protocol_version": "1.0.0",
            "timestamp": time.time(),
            "discovery_mode": "multicast",
        }).encode("utf-8")

        engine.handle_datagram(remote_data, ("192.168.1.200", 8766))
        assert len(discovered_peers) == 1
        assert discovered_peers[0]["peer_id"] == "remote-peer-555"

        peer_in_db = db.get_peer("remote-peer-555")
        assert peer_in_db is not None
        assert peer_in_db["ip"] == "192.168.1.200"
