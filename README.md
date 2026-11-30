# ⚡ VajraMesh

**VajraMesh** is a zero-configuration, local-first peer-to-peer (P2P) LAN file transfer and real-time bidirectional workspace synchronization engine built for developers moving large datasets, model weights, and active codebases across machines without cloud dependencies.

---

## 🏛️ System Architecture

```
                                  [ Browser / React UI ]
                                            │
                       HTTP Control Plane   │   WebSocket Event Bus
                      (REST / Pairing PIN)  │   (Radar, Progress, Logs)
                                            ▼
                    ┌───────────────────────────────────────────────┐
                    │               FastAPI Server                  │
                    │         (backend/api.py, ws_hub.py)           │
                    └───────┬───────────────┬───────────────┬───────┘
                            │               │               │
        UDP Discovery Engine│  Sync Engine  │               │ TCP Data Plane
     (Multicast 239.255.42.99) │(Watchdog,  │               │ (Length-Prefixed
        + Subnet Broadcast  │ Vector Clocks,│               │  Binary Frames)
                            │  Tombstones)  │               │
                            ▼               ▼               ▼
                    ┌──────────────┐┌──────────────┐┌──────────────┐
                    │ Discovery    ││ Sync Engine  ││ Transfer     │
                    │ (UDP :8766)  ││ (Local FS)   ││ (TCP :8767)  │
                    └──────────────┘└──────────────┘└──────────────┘
                                            │
                                            ▼
                            ┌───────────────────────────────┐
                            │    Buzhash Rolling Chunker    │
                            │ (16KB / 64KB / 256KB CDC)     │
                            │   + SQLite WAL Storage        │
                            └───────────────────────────────┘
```

### 1. Control Plane & WebSocket Bus (`backend/api.py`, `backend/ws_hub.py`)
- Authenticated peer handshakes, 6-digit PIN HMAC challenge-response verification, workspace pairing, conflict resolution, benchmark execution, and production React UI serving.
- Real-time updates streamed via WebSocket: peer radar updates, transfer speed & wire bytes saved, sync events, and conflict alerts.

### 2. Peer Identity, Discovery & Security (`backend/discovery.py`, `backend/security.py`)
- Independent cryptographic `peer_id` (UUIDv4) and device secret key.
- UDP multicast on `239.255.42.99:8766` with automated subnet broadcast (`255.255.255.255:8766`) fallback.
- **Manual IP Fallback**: One-click direct peer addition when router multicast is restricted.
- **6-Digit PIN Pairing**: PBKDF2-HMAC-SHA256 challenge-response handshake before transfers or workspace syncing are authorized.

### 3. Content-Defined Chunking (CDC) & Delta Sync (`backend/chunker.py`)
- Buzhash rolling-hash sliding window (`min_size=16KB`, `target_size=64KB`, `max_size=256KB`).
- Boundary-shift resilient: Inserting bytes near the beginning of a file preserves downstream chunks (>70% bandwidth saved).
- Full file SHA-256 and per-chunk SHA-256 verification.
- Atomic file reconstruction into temporary `.vajrapart` staging files with `os.replace` commit.

### 4. Parallel Binary TCP Data Plane (`backend/transfer.py`)
- Dedicated length-prefixed binary framing over `asyncio` TCP:
  `[4B MAGIC "VJRM"][1B MSG_TYPE][16B TRANSFER_ID][4B CHUNK_ID][4B PAYLOAD_LEN][32B CHUNK_SHA256][PAYLOAD]`
- **Interactive Drag & Drop**: Web UI drag-and-drop file upload staging with live directory vs. file path validation.
- Out-of-order crash recovery: Persisted verified chunk sets in SQLite and `.vajrapart.meta` sidecars resume only missing chunks.
- Pre-flight `shutil.disk_usage` check before accepting inbound transfers.

### 5. Vector Clocks, Tombstones & Loop-Free Sync (`backend/sync_engine.py`)
- Per-file **Vector Clock** (`{peer_id: logical_counter}`) stored in SQLite WAL mode.
- **Self-Write Suppression Registry**: Prevents `watchdog` events from echoing back incoming writes.
- **300ms Debounce**: Debounces rapid editor saves.
- **Deletion Tombstones**: Filesystem deletions persist as versioned tombstones (`is_deleted=True`) with incremented clocks.
- **Split-Brain Conflict Resolution**: Concurrent edits are saved as `.conflict-<short_peer_id>-<timestamp>.ext` with one-click `Keep Local`, `Accept Remote`, and `Keep Both` UI actions.

---

## 🚀 Quick Start

### Prerequisites
- Python 3.10+
- Node.js 18+ (for frontend development/build)

### 1. Installation
```powershell
# Clone the repository
git clone https://github.com/vajramesh/vajramesh.git
cd VajraMesh

# Setup Python virtual environment
python -m venv .venv
.\.venv\Scripts\activate

# Install backend dependencies
pip install -r requirements.txt

# Build the React frontend
cd frontend
npm install
npm run build
cd ..
```

### 2. Run Single Node
```powershell
.\.venv\Scripts\python run.py
```
Open your browser at `http://localhost:8765`.

### 3. Run Two Nodes Side-by-Side (Single Machine Test)
Open two separate terminal windows:

**Node Alpha:**
```powershell
.\.venv\Scripts\python run.py --port 8765 --tcp-port 8767 --discovery-port 8766 --name "Node-Alpha" --data-dir "./.data_alpha"
```

**Node Beta:**
```powershell
.\.venv\Scripts\python run.py --port 9765 --tcp-port 9767 --discovery-port 8766 --name "Node-Beta" --data-dir "./.data_beta"
```
Node Alpha will be available at `http://localhost:8765` and Node Beta at `http://localhost:9765`. Both nodes will instantly discover each other on the local network radar!

---

## 🌐 Network & Router Caveats

### Tested Operating System Behavior
- **Windows**: Uses Proactor event loop and `SO_REUSEADDR`. On first launch, Windows Defender Firewall will prompt to allow UDP discovery and TCP data ports. Ensure you click "Allow access on Private networks".
- **Linux**: Supports `IP_ADD_MEMBERSHIP` and `SO_BINDTODEVICE`. If multiple network adapters (e.g., Docker `docker0`, VPN `tun0`) are present, ensure traffic routes over the primary `eth0` / `wlan0` interface.
- **macOS**: Multicast loopback (`IP_MULTICAST_LOOP`) is enabled by default to allow local multi-instance testing on MacBook laptops.

### Known Router & Wi-Fi Caveats
- **Wi-Fi Client Isolation ("AP Isolation")**: Many coffee shop, airport, and university guest Wi-Fi networks block device-to-device communication. In this case, use a mobile hotspot or direct ethernet cable between machines.
- **Enterprise Multicast Filtering (IGMP Snooping)**: Certain corporate switches drop UDP multicast packets (`239.255.42.99`). VajraMesh automatically falls back to UDP subnet broadcast (`255.255.255.255`).
- **Manual IP Fallback**: If both Multicast and Broadcast are blocked by your router, click **"Manual IP Fallback"** in the VajraMesh dashboard and enter the peer's IP address directly.

---

## 🧪 Comprehensive Test Suite

Run the full 36-test unit and E2E integration test suite across all 8 phases:
```powershell
.\.venv\Scripts\pytest tests -v
```

### Test Coverage Highlights:
1. `test_criterion_1_peer_discovery_and_timeout`: UDP discovery datagram parsing and 6.0s heartbeat expiration pruning.
2. `test_criterion_2_security_and_path_traversal`: Path traversal (`../../evil`, `/etc/shadow`, Windows drive letters) rejection and PIN challenge verification.
3. `test_criterion_3_large_file_streaming_memory`: Streaming file chunking with bounded memory footprint.
4. `test_criterion_4_cdc_boundary_shift_savings`: Buzhash sliding window boundary shift handling (>70% bandwidth saved on prefix insertion).
5. `test_criterion_5_connection_drop_and_resume`: Interrupted transfer simulation and exact chunk resumption from `.vajrapart.meta` sidecars.
6. `test_criterion_6_corrupted_chunk_rejection`: Corrupted payload rejection via 32-byte SHA-256 digest check with NACK response.
7. `test_criterion_7_concurrent_edits_conflict`: Vector Clock split-brain conflict preservation and user resolution.
8. `test_criterion_8_tombstones_and_self_write_prevention`: Watchdog self-write loop suppression and deletion tombstones.

---

## 🐳 Docker Deployment

Build and run VajraMesh inside a container:
```bash
docker build -t vajramesh:latest .
docker run -d \
  --name vajramesh \
  --net=host \
  -v vajramesh_data:/app/.vajramesh_data \
  vajramesh:latest
```
*(Note: `--net=host` is required for UDP multicast LAN discovery to discover physical peers on your network).*

---

## 📄 License
Apache License 2.0. Built for developers with zero cloud dependencies.
