"""VajraMesh Configuration & Node Identity."""
from __future__ import annotations

import argparse
import json
import os
import secrets
import socket
import uuid
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Optional


@dataclass
class NodeIdentity:
    peer_id: str
    device_name: str
    secret_key: str
    os_platform: str
    created_at: float


@dataclass
class AppConfig:
    # Network ports
    http_port: int = 8765
    tcp_port: int = 8767
    discovery_port: int = 8766
    multicast_group: str = "239.255.42.99"
    broadcast_ip: str = "255.255.255.255"

    # Identity & metadata
    device_name: str = field(default_factory=socket.gethostname)
    data_dir: Path = field(default_factory=lambda: Path("./.vajramesh_data").resolve())
    protocol_version: str = "1.0.0"

    # Performance & Concurrency
    max_chunk_workers: int = 4
    min_chunk_size: int = 16 * 1024       # 16 KB
    target_chunk_size: int = 64 * 1024    # 64 KB
    max_chunk_size: int = 256 * 1024      # 256 KB
    debounce_delay_ms: int = 300

    # Heartbeat & timeouts
    beacon_interval_sec: float = 2.0
    peer_offline_timeout_sec: float = 6.0
    socket_timeout_sec: float = 10.0

    # Identity loaded at runtime
    identity: Optional[NodeIdentity] = None

    @property
    def db_path(self) -> Path:
        return self.data_dir / "vajramesh_state.db"

    @property
    def transfers_dir(self) -> Path:
        return self.data_dir / "transfers"

    @property
    def snapshots_dir(self) -> Path:
        return self.data_dir / "snapshots"

    @property
    def identity_path(self) -> Path:
        return self.data_dir / "node_identity.json"

    def ensure_directories(self) -> None:
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.transfers_dir.mkdir(parents=True, exist_ok=True)
        self.snapshots_dir.mkdir(parents=True, exist_ok=True)

    def load_or_create_identity(self) -> NodeIdentity:
        self.ensure_directories()
        if self.identity_path.exists():
            try:
                with open(self.identity_path, "r", encoding="utf-8") as f:
                    data = json.load(f)
                    self.identity = NodeIdentity(
                        peer_id=data["peer_id"],
                        device_name=self.device_name or data.get("device_name", socket.gethostname()),
                        secret_key=data["secret_key"],
                        os_platform=data.get("os_platform", os.name),
                        created_at=data.get("created_at", 0.0),
                    )
                    return self.identity
            except Exception:
                pass  # Recreate if corrupt

        import platform
        import time

        ident = NodeIdentity(
            peer_id=str(uuid.uuid4()),
            device_name=self.device_name,
            secret_key=secrets.token_hex(32),
            os_platform=f"{platform.system()} {platform.release()}",
            created_at=time.time(),
        )
        with open(self.identity_path, "w", encoding="utf-8") as f:
            json.dump(asdict(ident), f, indent=2)
        self.identity = ident
        return ident


def parse_cli_args(args: Optional[list[str]] = None) -> AppConfig:
    parser = argparse.ArgumentParser(description="VajraMesh P2P LAN File Transfer & Workspace Sync")
    parser.add_argument("--port", type=int, default=8765, help="HTTP/WebSocket port (default: 8765)")
    parser.add_argument("--tcp-port", type=int, default=8767, help="TCP binary transfer port (default: 8767)")
    parser.add_argument("--discovery-port", type=int, default=8766, help="UDP discovery port (default: 8766)")
    parser.add_argument("--name", type=str, default=None, help="Device display name (default: hostname)")
    parser.add_argument("--data-dir", type=str, default="./.vajramesh_data", help="Directory for state & DB")
    parser.add_argument("--multicast-group", type=str, default="239.255.42.99", help="UDP Multicast IP")

    parsed = parser.parse_args(args)
    data_dir = Path(parsed.data_dir).resolve()
    device_name = parsed.name or socket.gethostname()

    config = AppConfig(
        http_port=parsed.port,
        tcp_port=parsed.tcp_port,
        discovery_port=parsed.discovery_port,
        multicast_group=parsed.multicast_group,
        device_name=device_name,
        data_dir=data_dir,
    )
    config.load_or_create_identity()
    return config
