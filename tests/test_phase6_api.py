"""Tests for FastAPI endpoints and WebSocket event hub."""
import asyncio
import tempfile
from pathlib import Path
import pytest
from httpx import ASGITransport, AsyncClient

from backend.api import create_app
from backend.config import AppConfig
from backend.db import Database
from backend.discovery import DiscoveryEngine
from backend.sync_engine import SyncEngine
from backend.transfer import TransferClient, TransferServer
from backend.ws_hub import WebSocketHub


@pytest.fixture
def app_and_deps():
    with tempfile.TemporaryDirectory() as tmp_dir:
        data_dir = Path(tmp_dir) / "data"
        config = AppConfig(data_dir=data_dir)
        config.load_or_create_identity()
        db = Database(data_dir / "api_test.db")

        ws_hub = WebSocketHub()
        discovery = DiscoveryEngine(config, db)
        transfer_server = TransferServer(config, db)
        transfer_client = TransferClient(config, db)
        sync_engine = SyncEngine(config, db)

        app = create_app(
            config=config,
            db=db,
            discovery=discovery,
            transfer_server=transfer_server,
            transfer_client=transfer_client,
            sync_engine=sync_engine,
            ws_hub=ws_hub,
        )
        yield app, config, db, ws_hub


@pytest.mark.asyncio
async def test_health_and_status(app_and_deps):
    app, config, db, _ = app_and_deps
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        res = await ac.get("/api/health")
        assert res.status_code == 200
        data = res.json()
        assert data["status"] == "healthy"
        assert data["peer_id"] == config.identity.peer_id

        res_status = await ac.get("/api/status")
        assert res_status.status_code == 200
        status_data = res_status.json()
        assert "disk" in status_data
        assert "counts" in status_data


@pytest.mark.asyncio
async def test_pin_generation_and_workspace(app_and_deps):
    app, config, db, _ = app_and_deps
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        # Generate PIN
        res_pin = await ac.post("/api/peers/pair/generate-pin")
        assert res_pin.status_code == 200
        pin_data = res_pin.json()
        assert len(pin_data["pin"]) == 6
        assert "salt" in pin_data
        assert pin_data["ttl_seconds"] == 300

        # Create Workspace
        with tempfile.TemporaryDirectory() as ws_tmp:
            res_ws = await ac.post("/api/workspaces", json={
                "name": "My Project",
                "local_path": ws_tmp,
            })
            assert res_ws.status_code == 200
            ws_data = res_ws.json()
            assert ws_data["name"] == "My Project"

            # List workspaces
            res_list = await ac.get("/api/workspaces")
            assert res_list.status_code == 200
            assert len(res_list.json()) >= 1


@pytest.mark.asyncio
async def test_benchmark_endpoint(app_and_deps):
    app, config, db, _ = app_and_deps
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        res = await ac.post("/api/benchmark/run", json={
            "file_size_mb": 1,
            "modified_bytes": 100,
        })
        assert res.status_code == 200
        data = res.json()
        assert data["bandwidth_saved_percent"] > 50.0
        assert data["delta_transfer_wire_bytes"] < data["full_transfer_wire_bytes"]


def get_free_port() -> int:
    import socket
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.mark.asyncio
async def test_dual_instance_live_pairing():
    """End-to-end HTTP test spinning up two live FastAPI instances and establishing mutual trust."""
    import uvicorn
    import httpx

    port_a = get_free_port()
    port_b = get_free_port()

    with tempfile.TemporaryDirectory() as dir_a, tempfile.TemporaryDirectory() as dir_b:
        # Instance A
        cfg_a = AppConfig(data_dir=Path(dir_a), http_port=port_a, device_name="NodeA")
        cfg_a.load_or_create_identity()
        db_a = Database(cfg_a.db_path)
        hub_a = WebSocketHub()
        app_a = create_app(
            config=cfg_a,
            db=db_a,
            discovery=DiscoveryEngine(cfg_a, db_a),
            transfer_server=TransferServer(cfg_a, db_a),
            transfer_client=TransferClient(cfg_a, db_a),
            sync_engine=SyncEngine(cfg_a, db_a),
            ws_hub=hub_a,
        )

        # Instance B
        cfg_b = AppConfig(data_dir=Path(dir_b), http_port=port_b, device_name="NodeB")
        cfg_b.load_or_create_identity()
        db_b = Database(cfg_b.db_path)
        hub_b = WebSocketHub()
        app_b = create_app(
            config=cfg_b,
            db=db_b,
            discovery=DiscoveryEngine(cfg_b, db_b),
            transfer_server=TransferServer(cfg_b, db_b),
            transfer_client=TransferClient(cfg_b, db_b),
            sync_engine=SyncEngine(cfg_b, db_b),
            ws_hub=hub_b,
        )

        server_a = uvicorn.Server(uvicorn.Config(app=app_a, host="127.0.0.1", port=port_a, log_level="warning"))
        server_b = uvicorn.Server(uvicorn.Config(app=app_b, host="127.0.0.1", port=port_b, log_level="warning"))

        task_a = asyncio.create_task(server_a.serve())
        task_b = asyncio.create_task(server_b.serve())

        await asyncio.sleep(0.3)

        try:
            async with httpx.AsyncClient(timeout=5.0) as client:
                # 1. User on Node A generates 6-digit PIN
                resp_pin = await client.post(f"http://127.0.0.1:{port_a}/api/pair/pin")
                assert resp_pin.status_code == 200
                pin_data = resp_pin.json()
                pin = pin_data["pin"]
                assert len(pin) == 6
                assert pin_data["ttl_seconds"] == 300

                # 2. Node B registers Node A in its DB (discovered on LAN)
                db_b.upsert_peer(
                    peer_id=cfg_a.identity.peer_id,
                    device_name="NodeA",
                    os_platform="TestOS",
                    ip="127.0.0.1",
                    http_port=port_a,
                    tcp_port=cfg_a.tcp_port,
                )

                # Verify neither peer trusts each other yet
                peer_a_in_b_init = db_b.get_peer(cfg_a.identity.peer_id)
                assert peer_a_in_b_init["is_trusted"] == 0

                peer_b_in_a_init = db_a.get_peer(cfg_b.identity.peer_id)
                assert peer_b_in_a_init is None or peer_b_in_a_init["is_trusted"] == 0

                # 3. Node B requests pairing challenge from Node A
                resp_req = await client.post(
                    f"http://127.0.0.1:{port_b}/api/pair/request",
                    json={"peer_id": cfg_a.identity.peer_id},
                )
                assert resp_req.status_code == 200
                challenge_data = resp_req.json()
                challenge = challenge_data["challenge"]
                salt = challenge_data["salt"]

                # 4. Node B confirms pairing with the PIN
                resp_confirm = await client.post(
                    f"http://127.0.0.1:{port_b}/api/pair/confirm",
                    json={
                        "peer_id": cfg_a.identity.peer_id,
                        "pin": pin,
                        "challenge": challenge,
                        "salt": salt,
                    },
                )
                assert resp_confirm.status_code == 200
                confirm_data = resp_confirm.json()
                assert confirm_data["status"] == "paired"

                # 5. Verify MUTUAL trust in BOTH SQLite databases
                peer_a_in_b = db_b.get_peer(cfg_a.identity.peer_id)
                assert peer_a_in_b is not None
                assert peer_a_in_b["is_trusted"] == 1
                assert peer_a_in_b["session_token"] is not None

                peer_b_in_a = db_a.get_peer(cfg_b.identity.peer_id)
                assert peer_b_in_a is not None
                assert peer_b_in_a["is_trusted"] == 1
                assert peer_b_in_a["session_token"] is not None

                # 6. Test wrong PIN error diagnostics
                resp_req2 = await client.post(
                    f"http://127.0.0.1:{port_b}/api/pair/request",
                    json={"peer_id": cfg_a.identity.peer_id},
                )
                assert resp_req2.status_code == 200
                challenge2 = resp_req2.json()["challenge"]
                salt2 = resp_req2.json()["salt"]

                wrong_pin = "000000" if pin != "000000" else "999999"
                resp_wrong = await client.post(
                    f"http://127.0.0.1:{port_b}/api/pair/confirm",
                    json={
                        "peer_id": cfg_a.identity.peer_id,
                        "pin": wrong_pin,
                        "challenge": challenge2,
                        "salt": salt2,
                    },
                )
                assert resp_wrong.status_code == 401
                assert "HMAC_MISMATCH" in resp_wrong.text or "Invalid PIN" in resp_wrong.text
        finally:
            server_a.should_exit = True
            server_b.should_exit = True
            await asyncio.sleep(0.1)
            task_a.cancel()
            task_b.cancel()


@pytest.mark.asyncio
async def test_transfer_upload_and_path_validation(app_and_deps, tmp_path):
    app, config, db, _ = app_and_deps
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        # 1. Test multipart drag-and-drop file upload
        test_content = b"VajraMesh P2P Drag and Drop Test Payload"
        files = {"file": ("model_weights.bin", test_content, "application/octet-stream")}
        res_upload = await ac.post("/api/transfers/upload", files=files)
        assert res_upload.status_code == 200
        upload_data = res_upload.json()
        assert upload_data["status"] == "staged"
        assert upload_data["file_name"] == "model_weights.bin"
        assert upload_data["file_size"] == len(test_content)
        staged_file = Path(upload_data["file_path"])
        assert staged_file.exists()
        assert staged_file.read_bytes() == test_content

        # 2. Test path validation on file
        res_val_file = await ac.post("/api/transfers/validate-path", json={"path": str(staged_file)})
        assert res_val_file.status_code == 200
        val_file_data = res_val_file.json()
        assert val_file_data["valid"] is True
        assert val_file_data["file_name"] == "model_weights.bin"

        # 3. Test path validation on directory (detects folder and warns)
        test_dir = tmp_path / "my_project_folder"
        test_dir.mkdir()
        res_val_dir = await ac.post("/api/transfers/validate-path", json={"path": str(test_dir)})
        assert res_val_dir.status_code == 200
        val_dir_data = res_val_dir.json()
        assert val_dir_data["valid"] is False
        assert val_dir_data["is_dir"] is True
        assert "Synced Workspaces" in val_dir_data["error"]


