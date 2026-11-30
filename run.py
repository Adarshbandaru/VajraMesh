"""VajraMesh Single-Command Application Runner."""
from __future__ import annotations

import asyncio
import os
import signal
import sys
from pathlib import Path

import uvicorn

from backend.api import create_app
from backend.config import parse_cli_args
from backend.db import Database
from backend.discovery import DiscoveryEngine
from backend.logger import logger
from backend.sync_engine import SyncEngine
from backend.transfer import TransferClient, TransferServer
from backend.ws_hub import WebSocketHub


async def main_async():
    config = parse_cli_args()
    logger.info(f"Initializing VajraMesh node '{config.device_name}' (ID: {config.identity.peer_id[:8]}...)")
    logger.info(f"Data directory: {config.data_dir}")

    db = Database(config.db_path)
    ws_hub = WebSocketHub()

    # Event handlers connecting engines to WebSocket Hub
    loop = asyncio.get_running_loop()

    def on_peer_discovered(p):
        ws_hub.broadcast_threadsafe("peer_discovered", p, loop)

    def on_peer_offline(pid):
        ws_hub.broadcast_threadsafe("peer_offline", {"peer_id": pid}, loop)

    discovery = DiscoveryEngine(
        config=config,
        db=db,
        on_peer_discovered=on_peer_discovered,
        on_peer_offline=on_peer_offline,
    )

    transfer_server = TransferServer(
        config=config,
        db=db,
        on_progress=lambda p: ws_hub.broadcast_threadsafe("transfer_progress", p, loop),
        on_completed=lambda c: ws_hub.broadcast_threadsafe("transfer_completed", c, loop),
    )

    transfer_client = TransferClient(config, db)

    def on_conflict(c):
        ws_hub.broadcast_threadsafe("conflict_alert", c, loop)

    sync_engine = SyncEngine(
        config=config,
        db=db,
        on_conflict=on_conflict,
    )

    # Start network engines
    await discovery.start()
    await transfer_server.start()

    # Start watchers for all active workspaces
    for ws in db.list_workspaces():
        sync_engine.start_watching_workspace(ws["workspace_id"])

    # Build FastAPI application
    app = create_app(
        config=config,
        db=db,
        discovery=discovery,
        transfer_server=transfer_server,
        transfer_client=transfer_client,
        sync_engine=sync_engine,
        ws_hub=ws_hub,
    )

    uvicorn_config = uvicorn.Config(
        app=app,
        host="0.0.0.0",
        port=config.http_port,
        log_level="info",
        access_log=False,
    )
    server = uvicorn.Server(uvicorn_config)

    logger.info("=" * 60)
    logger.info(f"⚡ VajraMesh Control Plane: http://localhost:{config.http_port}")
    logger.info(f"⚡ TCP Binary Data Plane:  port {config.tcp_port}")
    logger.info(f"⚡ UDP Discovery Port:     port {config.discovery_port}")
    logger.info("=" * 60)

    try:
        await server.serve()
    finally:
        logger.info("Shutting down network engines...")
        sync_engine.stop_all()
        await discovery.stop()
        await transfer_server.stop()
        logger.info("VajraMesh gracefully terminated.")


def main():
    try:
        asyncio.run(main_async())
    except (KeyboardInterrupt, SystemExit):
        pass


if __name__ == "__main__":
    main()
