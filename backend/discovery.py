"""UDP Multicast and Subnet Broadcast Discovery Engine with Manual IP Fallback."""
from __future__ import annotations

import asyncio
import json
import socket
import struct
import time
from typing import Any, Callable, Dict, List, Optional, Set

from backend.config import AppConfig
from backend.db import Database
from backend.logger import logger


class DiscoveryEngine:
    """Zero-configuration local network peer discovery via UDP Multicast and Subnet Broadcast."""

    MAX_DATAGRAM_SIZE = 4096

    def __init__(
        self,
        config: AppConfig,
        db: Database,
        on_peer_discovered: Optional[Callable[[Dict[str, Any]], None]] = None,
        on_peer_offline: Optional[Callable[[str], None]] = None,
    ) -> None:
        self.config = config
        self.db = db
        self.on_peer_discovered = on_peer_discovered
        self.on_peer_offline = on_peer_offline

        self._running = False
        self._mcast_transport: Optional[asyncio.DatagramTransport] = None
        self._bcast_transport: Optional[asyncio.DatagramTransport] = None
        self._tasks: List[asyncio.Task] = []
        self._known_online_peers: Set[str] = set()

    @property
    def identity(self):
        return self.config.identity

    def _create_beacon_payload(self, mode: str = "multicast") -> bytes:
        payload = {
            "peer_id": self.identity.peer_id,
            "device_name": self.config.device_name,
            "os_platform": self.identity.os_platform,
            "http_port": self.config.http_port,
            "tcp_port": self.config.tcp_port,
            "protocol_version": self.config.protocol_version,
            "timestamp": time.time(),
            "discovery_mode": mode,
        }
        return json.dumps(payload).encode("utf-8")

    def handle_datagram(self, data: bytes, addr: tuple[str, int]) -> None:
        """Handle incoming UDP datagram safely."""
        if len(data) > self.MAX_DATAGRAM_SIZE:
            return

        try:
            msg = json.loads(data.decode("utf-8"))
        except Exception:
            return

        # Basic schema validation
        required = ["peer_id", "device_name", "os_platform", "http_port", "tcp_port", "protocol_version"]
        if not all(k in msg for k in required):
            return

        peer_id = str(msg["peer_id"])
        # Ignore self-beacons
        if peer_id == self.identity.peer_id:
            return

        ip = addr[0]
        http_port = int(msg["http_port"])
        tcp_port = int(msg["tcp_port"])
        device_name = str(msg["device_name"])[:64]
        os_platform = str(msg.get("os_platform", "Unknown"))[:64]
        now = time.time()

        # Update in database
        self.db.upsert_peer(
            peer_id=peer_id,
            device_name=device_name,
            os_platform=os_platform,
            ip=ip,
            http_port=http_port,
            tcp_port=tcp_port,
            last_seen=now,
        )

        is_new = peer_id not in self._known_online_peers
        self._known_online_peers.add(peer_id)

        peer_info = {
            "peer_id": peer_id,
            "device_name": device_name,
            "os_platform": os_platform,
            "ip": ip,
            "http_port": http_port,
            "tcp_port": tcp_port,
            "last_seen": now,
            "is_new": is_new,
        }

        if self.on_peer_discovered:
            try:
                self.on_peer_discovered(peer_info)
            except Exception as e:
                logger.error(f"Error in discovery callback: {e}")

    async def _beacon_loop(self) -> None:
        """Periodically broadcast discovery beacons."""
        mcast_addr = (self.config.multicast_group, self.config.discovery_port)
        bcast_addr = (self.config.broadcast_ip, self.config.discovery_port)

        while self._running:
            try:
                # 1. Send Multicast Beacon
                if self._mcast_transport:
                    data = self._create_beacon_payload("multicast")
                    self._mcast_transport.sendto(data, mcast_addr)

                # 2. Send Subnet Broadcast Fallback Beacon
                if self._bcast_transport:
                    data = self._create_beacon_payload("broadcast")
                    self._bcast_transport.sendto(data, bcast_addr)
            except Exception as e:
                logger.debug(f"Discovery beacon send failed: {e}")

            await asyncio.sleep(self.config.beacon_interval_sec)

    async def _prune_loop(self) -> None:
        """Check for peers that haven't sent heartbeats within timeout."""
        while self._running:
            try:
                threshold = time.time() - self.config.peer_offline_timeout_sec
                peers = self.db.list_peers()
                for peer in peers:
                    pid = peer["peer_id"]
                    if pid in self._known_online_peers and peer["last_seen"] < threshold:
                        self._known_online_peers.discard(pid)
                        if self.on_peer_offline:
                            self.on_peer_offline(pid)
            except Exception as e:
                logger.error(f"Error in peer prune loop: {e}")

            await asyncio.sleep(2.0)

    async def start(self) -> None:
        """Start UDP multicast and broadcast listeners and background beacon loops."""
        if self._running:
            return
        self._running = True

        loop = asyncio.get_running_loop()

        # 1. Setup Multicast Socket
        mcast_sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
        mcast_sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        # Bind to 0.0.0.0 on discovery port
        try:
            mcast_sock.bind(("", self.config.discovery_port))
        except Exception as e:
            logger.warning(f"Failed to bind multicast port {self.config.discovery_port}: {e}")

        # Join Multicast group
        try:
            mreq = struct.pack("4sL", socket.inet_aton(self.config.multicast_group), socket.INADDR_ANY)
            mcast_sock.setsockopt(socket.IPPROTO_IP, socket.IP_ADD_MEMBERSHIP, mreq)
            mcast_sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 2)
            mcast_sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_LOOP, 1)
        except Exception as e:
            logger.warning(f"Could not join multicast group {self.config.multicast_group}: {e}")

        mcast_sock.setblocking(False)

        # 2. Setup Broadcast Socket
        bcast_sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
        bcast_sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        bcast_sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        bcast_sock.setblocking(False)

        class ReceiverProtocol(asyncio.DatagramProtocol):
            def __init__(self, handler: Callable[[bytes, tuple[str, int]], None]):
                self.handler = handler

            def datagram_received(self, data: bytes, addr: tuple[str, int]) -> None:
                self.handler(data, addr)

            def error_received(self, exc: Exception) -> None:
                pass

        try:
            self._mcast_transport, _ = await loop.create_datagram_endpoint(
                lambda: ReceiverProtocol(self.handle_datagram),
                sock=mcast_sock,
            )
        except Exception as e:
            logger.warning(f"Failed to create multicast transport endpoint: {e}")

        try:
            self._bcast_transport, _ = await loop.create_datagram_endpoint(
                lambda: ReceiverProtocol(self.handle_datagram),
                sock=bcast_sock,
            )
        except Exception as e:
            logger.warning(f"Failed to create broadcast transport endpoint: {e}")

        self._tasks.append(asyncio.create_task(self._beacon_loop()))
        self._tasks.append(asyncio.create_task(self._prune_loop()))
        logger.info(f"Discovery engine active on port {self.config.discovery_port}")

    async def stop(self) -> None:
        """Stop discovery transports and tasks gracefully."""
        self._running = False
        for t in self._tasks:
            t.cancel()
        self._tasks.clear()

        if self._mcast_transport:
            self._mcast_transport.close()
            self._mcast_transport = None

        if self._bcast_transport:
            self._bcast_transport.close()
            self._bcast_transport = None

    async def add_manual_peer(self, ip: str, http_port: int, tcp_port: int) -> Dict[str, Any]:
        """Manually ping/register a peer without waiting for broadcast discovery."""
        import httpx

        url = f"http://{ip}:{http_port}/api/health"
        async with httpx.AsyncClient(timeout=3.0) as client:
            resp = await client.get(url)
            resp.raise_for_status()
            data = resp.json()

        peer_id = data["peer_id"]
        device_name = data.get("device_name", "Manual-Peer")
        os_platform = data.get("os_platform", "Unknown")

        now = time.time()
        self.db.upsert_peer(
            peer_id=peer_id,
            device_name=device_name,
            os_platform=os_platform,
            ip=ip,
            http_port=http_port,
            tcp_port=tcp_port,
            last_seen=now,
        )
        self._known_online_peers.add(peer_id)

        peer_info = {
            "peer_id": peer_id,
            "device_name": device_name,
            "os_platform": os_platform,
            "ip": ip,
            "http_port": http_port,
            "tcp_port": tcp_port,
            "last_seen": now,
            "is_new": True,
        }
        if self.on_peer_discovered:
            self.on_peer_discovered(peer_info)

        return peer_info
