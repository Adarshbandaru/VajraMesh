"""FastAPI Control Plane: REST APIs, Peer Pairing, Transfer Orchestration, and React UI Serving."""
from __future__ import annotations

import asyncio
import os
import secrets
import shutil
import socket
import time
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional, Set

import httpx
from fastapi import FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect, UploadFile, File as FastAPIFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from backend.chunker import Chunker, calculate_manifest_diff
from backend.config import AppConfig
from backend.db import Database
from backend.discovery import DiscoveryEngine
from backend.fs_safety import resolve_safe_path
from backend.logger import logger
from backend.security import (
    compute_challenge_response,
    create_challenge,
    generate_pairing_pin,
    generate_session_token,
    generate_shared_secret,
    verify_challenge_response,
)
from backend.sync_engine import SyncEngine, VectorClock
from backend.transfer import TransferClient, TransferServer
from backend.ws_hub import WebSocketHub


# --- Pydantic Schemas ---

class ManualPeerRequest(BaseModel):
    ip: str
    http_port: int = 8765
    tcp_port: int = 8767


class PairingPinRequest(BaseModel):
    force_new: bool = False


class PairingRequest(BaseModel):
    peer_id: str
    device_name: Optional[str] = None
    http_port: Optional[int] = None
    tcp_port: Optional[int] = None


class PairingChallengeRequest(BaseModel):
    peer_id: str
    pin: str
    challenge: str
    salt: str


class WorkspaceCreateRequest(BaseModel):
    name: str
    local_path: str
    paired_peer_id: Optional[str] = None


class TransferSendRequest(BaseModel):
    peer_ip: str
    peer_tcp_port: int = 8767
    file_path: str
    dest_dir: Optional[str] = None
    workspace_id: Optional[str] = None


class ConflictResolveRequest(BaseModel):
    resolution: str = Field(..., description="'local', 'remote', or 'both'")


class BenchmarkRequest(BaseModel):
    file_size_mb: int = 5
    modified_bytes: int = 128


def create_app(
    config: AppConfig,
    db: Database,
    discovery: DiscoveryEngine,
    transfer_server: TransferServer,
    transfer_client: TransferClient,
    sync_engine: SyncEngine,
    ws_hub: WebSocketHub,
) -> FastAPI:
    app = FastAPI(title="VajraMesh API", version=config.protocol_version)

    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    # In-memory pairing state
    active_local_pin: Optional[Dict[str, Any]] = None
    pairing_challenges: Dict[str, Dict[str, Any]] = {}

    def get_local_ip_set() -> Set[str]:
        local_ips = {"127.0.0.1", "localhost", "::1", "0.0.0.0"}
        try:
            _, _, ips = socket.gethostbyname_ex(socket.gethostname())
            local_ips.update(ips)
        except Exception:
            pass
        return local_ips

    def resolve_peer_candidates(peer_ip: str, http_port: int) -> List[str]:
        candidates = []
        local_ips = get_local_ip_set()
        if peer_ip in local_ips:
            candidates.append(f"http://127.0.0.1:{http_port}")
            if peer_ip not in ("127.0.0.1", "localhost", "0.0.0.0"):
                candidates.append(f"http://{peer_ip}:{http_port}")
        else:
            candidates.append(f"http://{peer_ip}:{http_port}")
            if peer_ip in ("localhost", "127.0.0.1"):
                candidates.append(f"http://127.0.0.1:{http_port}")
        return candidates

    async def call_peer_post(peer_ip: str, http_port: int, path: str, json_data: dict, timeout: float = 5.0) -> httpx.Response:
        candidates = resolve_peer_candidates(peer_ip, http_port)
        last_exc = None
        for base_url in candidates:
            url = f"{base_url}{path}"
            try:
                async with httpx.AsyncClient(timeout=timeout) as client:
                    resp = await client.post(url, json=json_data)
                    return resp
            except (httpx.ConnectError, httpx.ConnectTimeout) as e:
                last_exc = e
                continue
            except Exception as e:
                last_exc = e
                break
        if last_exc:
            raise last_exc
        raise RuntimeError(f"Could not connect to peer at {peer_ip}:{http_port}")

    # --- System & Diagnostics ---

    @app.get("/api/health")
    async def get_health():
        return {
            "status": "healthy",
            "peer_id": config.identity.peer_id if config.identity else None,
            "device_name": config.device_name,
            "os_platform": config.identity.os_platform if config.identity else "Unknown",
            "http_port": config.http_port,
            "tcp_port": config.tcp_port,
            "protocol_version": config.protocol_version,
            "timestamp": time.time(),
        }

    @app.get("/api/status")
    async def get_system_status():
        disk = shutil.disk_usage(config.data_dir)
        peers = db.list_peers()
        online_peers = [p for p in peers if time.time() - p["last_seen"] <= config.peer_offline_timeout_sec]
        workspaces = db.list_workspaces()
        transfers = db.list_transfers()
        conflicts = db.list_conflicts(unresolved_only=True)

        return {
            "identity": {
                "peer_id": config.identity.peer_id if config.identity else None,
                "device_name": config.device_name,
                "os_platform": config.identity.os_platform if config.identity else "Unknown",
            },
            "network": {
                "http_port": config.http_port,
                "tcp_port": config.tcp_port,
                "discovery_port": config.discovery_port,
                "multicast_group": config.multicast_group,
            },
            "disk": {
                "free_bytes": disk.free,
                "total_bytes": disk.total,
                "used_bytes": disk.used,
            },
            "counts": {
                "peers_online": len(online_peers),
                "peers_total": len(peers),
                "workspaces": len(workspaces),
                "transfers": len(transfers),
                "unresolved_conflicts": len(conflicts),
            },
        }

    # --- Peers & Pairing ---

    @app.get("/api/peers")
    async def list_peers():
        peers = db.list_peers()
        now = time.time()
        for p in peers:
            p["is_online"] = (now - p["last_seen"]) <= config.peer_offline_timeout_sec
        return peers

    @app.post("/api/peers/manual")
    async def add_manual_peer(req: ManualPeerRequest):
        try:
            peer_info = await discovery.add_manual_peer(req.ip, req.http_port, req.tcp_port)
            await ws_hub.broadcast("peer_discovered", peer_info)
            return {"status": "success", "peer": peer_info}
        except Exception as e:
            raise HTTPException(status_code=400, detail=f"Failed to connect to peer: {e}")

    # --- Pairing Endpoints ---

    @app.post("/api/pair/pin")
    @app.get("/api/pair/pin")
    @app.post("/api/peers/pair/generate-pin")
    @app.get("/api/peers/pair/generate-pin")
    async def get_or_generate_pin(request: Request):
        """Local device generates or returns an active 6-digit PIN with a 5-minute TTL."""
        nonlocal active_local_pin, pairing_challenges
        now = time.time()
        force = False
        if request.method == "POST":
            try:
                body = await request.json()
                if isinstance(body, dict):
                    force = bool(body.get("force_new", False))
            except Exception:
                pass
        if not force:
            force = request.query_params.get("force_new", "").lower() in ("true", "1")

        # If active PIN exists, not expired, and not forced new, keep and return it!
        if active_local_pin and now < active_local_pin["expires_at"] and not force:
            ttl = max(1, int(active_local_pin["expires_at"] - now))
            return {
                "pin": active_local_pin["pin"],
                "salt": active_local_pin["salt"],
                "challenge": active_local_pin.get("challenge", ""),
                "created_at": active_local_pin["created_at"],
                "expires_at": active_local_pin["expires_at"],
                "ttl_seconds": ttl,
            }

        pin = generate_pairing_pin()
        salt = secrets.token_hex(16)
        challenge_nonce = secrets.token_hex(32)
        active_local_pin = {
            "pin": pin,
            "salt": salt,
            "challenge": challenge_nonce,
            "created_at": now,
            "expires_at": now + 300.0,
        }
        pairing_challenges[challenge_nonce] = {
            "peer_id": "",
            "created_at": now,
            "expires_at": now + 300.0,
        }
        logger.info(f"Generated new pairing PIN on local node (valid for 300s): {pin}")
        return {
            "pin": pin,
            "salt": salt,
            "challenge": challenge_nonce,
            "created_at": now,
            "expires_at": now + 300.0,
            "ttl_seconds": 300,
        }

    @app.post("/api/pair/challenge")
    async def handle_pairing_challenge(request: Request, payload: Dict[str, Any]):
        """Target device issues a challenge nonce for its active pairing PIN."""
        nonlocal active_local_pin, pairing_challenges
        now = time.time()

        if not active_local_pin:
            logger.warning("Pairing challenge rejected: NO_ACTIVE_PIN")
            raise HTTPException(
                status_code=400,
                detail="NO_ACTIVE_PIN: No active pairing PIN on target device. Click 'Show Pairing PIN' on target device first."
            )

        if now > active_local_pin["expires_at"]:
            logger.warning("Pairing challenge rejected: PIN_EXPIRED")
            raise HTTPException(
                status_code=400,
                detail="PIN_EXPIRED: Pairing PIN on target device has expired. Please generate a new PIN."
            )

        caller_pid = str(payload.get("peer_id", "")).strip()
        challenge_nonce = secrets.token_hex(32)
        pairing_challenges[challenge_nonce] = {
            "peer_id": caller_pid,
            "created_at": now,
            "expires_at": active_local_pin["expires_at"],
        }

        # If remote peer gave identity, register in local DB
        if caller_pid:
            client_ip = request.client.host if request.client else "127.0.0.1"
            db.upsert_peer(
                peer_id=caller_pid,
                device_name=str(payload.get("device_name", "Remote Peer")),
                os_platform=str(payload.get("os_platform", "Unknown")),
                ip=client_ip,
                http_port=int(payload.get("http_port", 8765)),
                tcp_port=int(payload.get("tcp_port", 8767)),
            )

        return {
            "status": "challenge_issued",
            "peer_id": config.identity.peer_id if config.identity else "",
            "challenge": challenge_nonce,
            "salt": active_local_pin["salt"],
            "expires_at": active_local_pin["expires_at"],
            "ttl_seconds": int(active_local_pin["expires_at"] - now),
        }

    @app.post("/api/pair/request")
    @app.post("/api/peers/pair/request")
    async def request_pairing(req: PairingRequest):
        """Initiator node calls remote target peer to obtain a pairing challenge."""
        peer = db.get_peer(req.peer_id)
        if not peer:
            raise HTTPException(status_code=404, detail=f"Peer {req.peer_id} not found in local registry")

        outbound_payload = {
            "peer_id": config.identity.peer_id if config.identity else "",
            "device_name": config.device_name,
            "os_platform": config.identity.os_platform if config.identity else "Unknown",
            "http_port": config.http_port,
            "tcp_port": config.tcp_port,
        }

        try:
            resp = await call_peer_post(peer["ip"], peer["http_port"], "/api/pair/challenge", outbound_payload)
            if resp.status_code != 200:
                err_detail = "Failed to obtain challenge"
                try:
                    err_json = resp.json()
                    err_detail = err_json.get("detail", err_detail)
                except Exception:
                    err_detail = resp.text or err_detail
                raise HTTPException(status_code=resp.status_code, detail=err_detail)

            data = resp.json()
            return {
                "status": "pin_required",
                "peer_id": req.peer_id,
                "challenge": data["challenge"],
                "salt": data["salt"],
                "expires_at": data.get("expires_at"),
                "ttl_seconds": data.get("ttl_seconds", 300),
            }
        except HTTPException:
            raise
        except Exception as e:
            logger.error(f"Failed to initiate pairing challenge with remote peer at {peer['ip']}:{peer['http_port']}: {e}")
            raise HTTPException(status_code=400, detail=f"Could not connect to peer {peer['device_name']} ({peer['ip']}:{peer['http_port']}): {e}")

    @app.post("/api/pair/confirm")
    @app.post("/api/peers/pair/confirm")
    async def confirm_pairing(req: PairingChallengeRequest):
        """Submit the 6-digit PIN to compute challenge-response and establish mutual trust."""
        peer = db.get_peer(req.peer_id)
        if not peer:
            raise HTTPException(status_code=404, detail="Peer not found")

        clean_pin = str(req.pin).strip().replace(" ", "")
        clean_challenge = str(req.challenge).strip()
        clean_salt = str(req.salt).strip()

        # Compute HMAC response
        response_hex = compute_challenge_response(clean_pin, clean_challenge, clean_salt)

        verify_payload = {
            "peer_id": config.identity.peer_id if config.identity else "",
            "device_name": config.device_name,
            "os_platform": config.identity.os_platform if config.identity else "Unknown",
            "http_port": config.http_port,
            "tcp_port": config.tcp_port,
            "challenge": clean_challenge,
            "salt": clean_salt,
            "response": response_hex,
        }

        try:
            resp = await call_peer_post(peer["ip"], peer["http_port"], "/api/pair/verify", verify_payload)
            if resp.status_code != 200:
                err_detail = "Invalid PIN or handshake failure"
                try:
                    err_detail = resp.json().get("detail", err_detail)
                except Exception:
                    err_detail = resp.text or err_detail
                logger.warning(f"Remote verification rejected by peer {req.peer_id}: {err_detail}")
                raise HTTPException(status_code=401, detail=err_detail)

            data = resp.json()
            if data.get("verified"):
                session_token = data.get("session_token") or generate_session_token()
                shared_secret = data.get("shared_secret") or generate_shared_secret()
                # Persist trust in our local database
                db.set_peer_trusted(req.peer_id, is_trusted=True, shared_secret=shared_secret, session_token=session_token)
                await ws_hub.broadcast("peer_paired", {"peer_id": req.peer_id, "is_trusted": True})
                logger.info(f"Successfully paired and authenticated with peer {peer['device_name']} ({req.peer_id[:8]}...)")
                return {"status": "paired", "peer_id": req.peer_id}
            else:
                raise HTTPException(status_code=401, detail="Invalid PIN or handshake failure")
        except HTTPException:
            raise
        except Exception as e:
            logger.error(f"Pairing verification network error with peer {req.peer_id}: {e}")
            raise HTTPException(status_code=400, detail=f"Pairing verification failed: {e}")

    @app.post("/api/pair/verify")
    @app.post("/api/peers/pair/verify")
    async def verify_remote_pair(request: Request, payload: Dict[str, Any]):
        """Called by initiator to verify challenge response against our active local PIN."""
        nonlocal active_local_pin, pairing_challenges
        now = time.time()

        # 1. Check active PIN
        if not active_local_pin:
            logger.warning("Pairing verify rejected: NO_ACTIVE_PIN")
            raise HTTPException(status_code=401, detail="NO_ACTIVE_PIN: No active pairing PIN on this device.")

        if now > active_local_pin["expires_at"]:
            logger.warning("Pairing verify rejected: PIN_EXPIRED")
            raise HTTPException(status_code=401, detail="PIN_EXPIRED: The pairing PIN has expired.")

        # 2. Check challenge nonce
        challenge = str(payload.get("challenge", "")).strip()
        if not challenge or challenge not in pairing_challenges:
            logger.warning(f"Pairing verify rejected: INVALID_NONCE ({challenge[:8] if challenge else 'empty'}...)")
            raise HTTPException(status_code=401, detail="INVALID_NONCE: Challenge nonce is invalid or already consumed.")

        challenge_info = pairing_challenges[challenge]
        if now > challenge_info["expires_at"]:
            logger.warning("Pairing verify rejected: NONCE_EXPIRED")
            del pairing_challenges[challenge]
            raise HTTPException(status_code=401, detail="NONCE_EXPIRED: Challenge nonce has expired.")

        # 3. Check salt
        salt = str(payload.get("salt", "")).strip()
        if salt != active_local_pin["salt"]:
            logger.warning("Pairing verify rejected: INVALID_SALT")
            raise HTTPException(status_code=401, detail="INVALID_SALT: Salt mismatch.")

        # 4. Check HMAC response
        remote_response = str(payload.get("response", "")).strip()
        expected_response = compute_challenge_response(active_local_pin["pin"], challenge, salt)

        if not verify_challenge_response(active_local_pin["pin"], challenge, salt, remote_response):
            logger.warning("Pairing verify rejected: HMAC_MISMATCH (invalid PIN entered)")
            raise HTTPException(status_code=401, detail="HMAC_MISMATCH: Invalid PIN entered.")

        # Verification successful!
        del pairing_challenges[challenge]

        session_token = generate_session_token()
        shared_secret = generate_shared_secret()
        remote_pid = str(payload.get("peer_id", "")).strip()
        remote_name = str(payload.get("device_name", "Remote Peer"))
        remote_os = str(payload.get("os_platform", "Unknown"))
        remote_http_port = int(payload.get("http_port", 8765))
        remote_tcp_port = int(payload.get("tcp_port", 8767))

        if remote_pid:
            client_ip = request.client.host if request.client else "127.0.0.1"
            db.upsert_peer(
                peer_id=remote_pid,
                device_name=remote_name,
                os_platform=remote_os,
                ip=client_ip,
                http_port=remote_http_port,
                tcp_port=remote_tcp_port,
            )
            # Persist mutual trust in SQLite DB
            db.set_peer_trusted(remote_pid, is_trusted=True, shared_secret=shared_secret, session_token=session_token)
            logger.info(f"Mutual trust established with peer {remote_name} ({remote_pid[:8]}...)")
            await ws_hub.broadcast("peer_paired", {"peer_id": remote_pid, "device_name": remote_name, "is_trusted": True})

        return {
            "verified": True,
            "session_token": session_token,
            "shared_secret": shared_secret,
            "peer_id": config.identity.peer_id if config.identity else "",
            "device_name": config.device_name,
        }

    # --- Workspaces & Version History ---

    @app.get("/api/workspaces")
    async def list_workspaces():
        workspaces = db.list_workspaces()
        for ws in workspaces:
            files = db.list_workspace_files(ws["workspace_id"])
            ws["file_count"] = len(files)
        return workspaces

    @app.post("/api/workspaces")
    async def create_workspace(req: WorkspaceCreateRequest):
        target_path = Path(req.local_path).resolve()
        target_path.mkdir(parents=True, exist_ok=True)

        existing = db.get_workspace_by_path(str(target_path))
        if existing:
            return existing

        ws_id = str(uuid.uuid4())
        db.create_workspace(ws_id, req.name, str(target_path), req.paired_peer_id)
        sync_engine.start_watching_workspace(ws_id)
        await ws_hub.broadcast("workspace_created", {"workspace_id": ws_id, "name": req.name, "path": str(target_path)})
        return db.get_workspace(ws_id)

    @app.delete("/api/workspaces/{workspace_id}")
    async def delete_workspace(workspace_id: str):
        sync_engine.stop_watching_workspace(workspace_id)
        db.delete_workspace(workspace_id)
        await ws_hub.broadcast("workspace_deleted", {"workspace_id": workspace_id})
        return {"status": "deleted"}

    @app.get("/api/workspaces/{workspace_id}/files")
    async def list_workspace_files(workspace_id: str, include_deleted: bool = False):
        return db.list_workspace_files(workspace_id, include_deleted=include_deleted)

    @app.get("/api/workspaces/{workspace_id}/revisions")
    async def list_workspace_revisions(workspace_id: str, rel_path: Optional[str] = None):
        return db.list_revisions(workspace_id, rel_path=rel_path)

    @app.post("/api/workspaces/{workspace_id}/revisions/restore")
    async def restore_revision(workspace_id: str, payload: Dict[str, str]):
        rev_id = payload.get("revision_id")
        revisions = db.list_revisions(workspace_id)
        rev = next((r for r in revisions if r["revision_id"] == rev_id), None)
        if not rev:
            raise HTTPException(status_code=404, detail="Revision not found")

        ws = db.get_workspace(workspace_id)
        target_file = resolve_safe_path(ws["local_path"], rev["rel_path"])
        snapshot = Path(rev["snapshot_path"])

        if not snapshot.exists():
            raise HTTPException(status_code=404, detail="Snapshot file missing on disk")

        sync_engine.suppression.suppress(rev["rel_path"], ttl_sec=4.0)
        target_file.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(snapshot, target_file)

        # Advance vector clock and update DB state
        new_clock = VectorClock.increment(rev["vector_clock"], sync_engine.peer_id)
        db.upsert_file_state(
            workspace_id=workspace_id,
            rel_path=rev["rel_path"],
            full_file_sha256=rev["full_file_sha256"],
            total_size=rev["total_size"],
            mtime=target_file.stat().st_mtime,
            vector_clock=new_clock,
            is_deleted=False,
        )

        await ws_hub.broadcast("revision_restored", {"workspace_id": workspace_id, "rel_path": rev["rel_path"]})
        return {"status": "restored", "rel_path": rev["rel_path"]}

    # --- Conflict Resolution ---

    @app.get("/api/conflicts")
    async def list_conflicts(workspace_id: Optional[str] = None, unresolved_only: bool = True):
        return db.list_conflicts(workspace_id, unresolved_only=unresolved_only)

    @app.post("/api/conflicts/{conflict_id}/resolve")
    async def resolve_conflict_endpoint(conflict_id: str, req: ConflictResolveRequest):
        try:
            sync_engine.resolve_conflict(conflict_id, req.resolution)
            await ws_hub.broadcast("conflict_resolved", {"conflict_id": conflict_id, "resolution": req.resolution})
            return {"status": "resolved", "conflict_id": conflict_id, "resolution": req.resolution}
        except Exception as e:
            raise HTTPException(status_code=400, detail=str(e))

    # --- Direct File Transfers & CDC Delta ---

    @app.get("/api/transfers")
    async def list_transfers():
        return db.list_transfers()

    @app.post("/api/transfers/validate-path")
    async def validate_transfer_path(payload: Dict[str, str]):
        raw_path = payload.get("path", "").strip()
        if not raw_path:
            return {"valid": False, "error": "Path cannot be empty"}
        p = Path(raw_path).resolve()
        if not p.exists():
            return {"valid": False, "error": f"Path does not exist: {p}"}
        if p.is_dir():
            return {
                "valid": False,
                "is_dir": True,
                "error": f"'{p.name}' is a directory. Direct Transfers streams individual files. To synchronize entire folders continuously, please use 'Synced Workspaces'."
            }
        if not p.is_file():
            return {"valid": False, "error": f"Path is not a regular file: {p}"}
        return {
            "valid": True,
            "file_name": p.name,
            "file_path": str(p),
            "file_size": p.stat().st_size,
        }

    @app.post("/api/transfers/upload")
    async def upload_transfer_file(file: UploadFile = FastAPIFile(...)):
        """Upload a file via drag-and-drop or file picker into local staging for P2P dispatch."""
        try:
            uploads_dir = Path(config.data_dir) / "staged_uploads"
            uploads_dir.mkdir(parents=True, exist_ok=True)
            safe_name = Path(file.filename or "uploaded_file").name
            dest_file = uploads_dir / safe_name

            with open(dest_file, "wb") as buffer:
                while chunk := await file.read(1024 * 1024):  # 1MB buffer
                    buffer.write(chunk)

            return {
                "status": "staged",
                "file_name": safe_name,
                "file_path": str(dest_file.resolve()),
                "file_size": dest_file.stat().st_size,
            }
        except Exception as e:
            logger.error(f"Failed to stage uploaded file: {e}")
            raise HTTPException(status_code=500, detail=f"Failed to upload file: {e}")

    @app.post("/api/transfers/send")
    async def send_file_transfer(req: TransferSendRequest):
        file_path = Path(req.file_path).resolve()
        if not file_path.exists():
            raise HTTPException(status_code=404, detail=f"File not found: {file_path}")
        if file_path.is_dir():
            raise HTTPException(
                status_code=400,
                detail=f"'{file_path.name}' is a directory, not a file. Direct Transfers streams single files (archives, weights, datasets). To sync an entire folder continuously, please add it in 'Synced Workspaces'."
            )
        if not file_path.is_file():
            raise HTTPException(status_code=400, detail=f"Path is not a regular file: {file_path}")

        loop = asyncio.get_running_loop()

        def compute_manifest():
            return sync_engine.chunker.generate_manifest(file_path)

        # Offload CDC chunking to threadpool
        manifest = await loop.run_in_executor(None, compute_manifest)

        transfer_id = str(uuid.uuid4())

        async def run_transfer_task():
            start_time = time.time()
            try:
                def on_progress(p):
                    elapsed = max(0.001, time.time() - start_time)
                    p["speed_mbps"] = round((p["transferred_bytes"] / (1024 * 1024)) / elapsed, 2)
                    ws_hub.broadcast_threadsafe("transfer_progress", p, loop)

                success = await transfer_client.send_file(
                    peer_ip=req.peer_ip,
                    peer_tcp_port=req.peer_tcp_port,
                    file_path=file_path,
                    manifest=manifest,
                    transfer_id=transfer_id,
                    workspace_id=req.workspace_id,
                    dest_dir=req.dest_dir,
                    on_progress=on_progress,
                )
                if success:
                    await ws_hub.broadcast("transfer_completed", {
                        "transfer_id": transfer_id,
                        "file_name": file_path.name,
                        "total_size": manifest.total_size,
                    })
            except Exception as e:
                logger.error(f"Transfer {transfer_id} failed: {e}")
                db.update_transfer_status(transfer_id, status="failed", error_message=str(e))
                await ws_hub.broadcast("transfer_failed", {"transfer_id": transfer_id, "error": str(e)})

        asyncio.create_task(run_transfer_task())
        return {"status": "started", "transfer_id": transfer_id, "total_size": manifest.total_size}

    # --- Benchmark Inspector ---

    @app.post("/api/benchmark/run")
    async def run_benchmark(req: BenchmarkRequest):
        """Run CDC Delta vs Full Transfer benchmark comparing wire bytes, wall time, throughput."""
        file_size = req.file_size_mb * 1024 * 1024
        # Generate baseline data
        data_v1 = os.urandom(file_size)
        # Modified data: insert modified_bytes near start
        data_v2 = b"X" * req.modified_bytes + data_v1

        chunker = sync_engine.chunker

        # Time full transfer simulation
        full_bytes = len(data_v2)

        # CDC Chunking timing
        t0 = time.perf_counter()
        import io
        m1 = chunker.chunk_stream(io.BytesIO(data_v1))
        m2 = chunker.chunk_stream(io.BytesIO(data_v2))
        cdc_time = time.perf_counter() - t0

        known_hashes = {c.chunk_sha256 for c in m1.chunks}
        missing, wire_bytes, saved_pct = calculate_manifest_diff(m2, known_hashes)

        # Wire comparison
        return {
            "file_size_bytes": file_size,
            "modified_bytes": req.modified_bytes,
            "full_transfer_wire_bytes": full_bytes,
            "delta_transfer_wire_bytes": wire_bytes,
            "bandwidth_saved_percent": saved_pct,
            "total_chunks_sender": len(m2.chunks),
            "reused_chunks_receiver": len(m2.chunks) - len(missing),
            "transmitted_chunks": len(missing),
            "chunking_compute_time_sec": round(cdc_time, 4),
            "efficiency_multiplier": round(full_bytes / max(1, wire_bytes), 2),
        }

    # --- WebSocket Endpoint ---

    @app.websocket("/ws")
    async def websocket_endpoint(websocket: WebSocket):
        await ws_hub.connect(websocket)
        try:
            # Send initial state snapshot immediately upon connection
            status = await get_system_status()
            peers = await list_peers()
            transfers = await list_transfers()
            workspaces = await list_workspaces()
            conflicts = await list_conflicts()

            await websocket.send_text(json.dumps({
                "type": "init_state",
                "payload": {
                    "status": status,
                    "peers": peers,
                    "transfers": transfers,
                    "workspaces": workspaces,
                    "conflicts": conflicts,
                }
            }))

            while True:
                # Keep alive & listen for client ping or actions
                data = await websocket.receive_text()
                if data == "ping":
                    await websocket.send_text(json.dumps({"type": "pong"}))
        except WebSocketDisconnect:
            await ws_hub.disconnect(websocket)
        except Exception:
            await ws_hub.disconnect(websocket)

    # --- Static Files / React UI Serving ---

    frontend_dist = Path(__file__).parent.parent / "frontend" / "dist"
    if frontend_dist.exists() and (frontend_dist / "index.html").exists():
        app.mount("/assets", StaticFiles(directory=str(frontend_dist / "assets")), name="assets")

        @app.get("/{full_path:path}")
        async def serve_frontend(full_path: str):
            target = frontend_dist / full_path
            if target.exists() and target.is_file():
                return FileResponse(target)
            return FileResponse(frontend_dist / "index.html")

    return app
