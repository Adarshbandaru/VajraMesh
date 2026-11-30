import React, { useState, useEffect } from 'react';
import { 
  Radio, 
  ArrowLeftRight, 
  FolderSync, 
  GitMerge, 
  BarChart3, 
  ShieldCheck, 
  HardDrive,
  KeyRound,
  RefreshCw
} from 'lucide-react';

import RadarView from './components/RadarView.jsx';
import TransferView from './components/TransferView.jsx';
import WorkspacesView from './components/WorkspacesView.jsx';
import ConflictsView from './components/ConflictsView.jsx';
import BenchmarkView from './components/BenchmarkView.jsx';

export default function App() {
  const [activeTab, setActiveTab] = useState('radar');
  const [peers, setPeers] = useState([]);
  const [workspaces, setWorkspaces] = useState([]);
  const [transfers, setTransfers] = useState([]);
  const [conflicts, setConflicts] = useState([]);
  const [status, setStatus] = useState(null);
  const [wsConnected, setWsConnected] = useState(false);
  const [pairingPinInfo, setPairingPinInfo] = useState(null);

  // Initialize data fetching
  const refreshAll = async () => {
    try {
      const [resStatus, resPeers, resWorkspaces, resTransfers, resConflicts] = await Promise.all([
        fetch('/api/status').then((r) => r.json()),
        fetch('/api/peers').then((r) => r.json()),
        fetch('/api/workspaces').then((r) => r.json()),
        fetch('/api/transfers').then((r) => r.json()),
        fetch('/api/conflicts').then((r) => r.json()),
      ]);
      setStatus(resStatus);
      setPeers(resPeers);
      setWorkspaces(resWorkspaces);
      setTransfers(resTransfers);
      setConflicts(resConflicts);
    } catch (e) {
      console.error('Failed to refresh data', e);
    }
  };

  useEffect(() => {
    refreshAll();

    // Setup WebSocket
    const protocol = window.location.protocol === 'https:' ? 'wss:' : 'ws:';
    const host = window.location.host;
    const ws = new WebSocket(`${protocol}//${host}/ws`);

    ws.onopen = () => {
      setWsConnected(true);
    };

    ws.onclose = () => {
      setWsConnected(false);
    };

    ws.onmessage = (event) => {
      try {
        const msg = JSON.parse(event.data);
        if (msg.type === 'init_state') {
          setStatus(msg.payload.status);
          setPeers(msg.payload.peers);
          setWorkspaces(msg.payload.workspaces);
          setTransfers(msg.payload.transfers);
          setConflicts(msg.payload.conflicts);
        } else if (msg.type === 'peer_discovered' || msg.type === 'peer_offline' || msg.type === 'peer_paired') {
          refreshAll();
        } else if (msg.type === 'transfer_progress' || msg.type === 'transfer_completed') {
          refreshAll();
        } else if (msg.type === 'conflict_alert' || msg.type === 'conflict_resolved') {
          refreshAll();
        }
      } catch (err) {
        console.error('WS parse error', err);
      }
    };

    const interval = setInterval(() => {
      if (ws.readyState === WebSocket.OPEN) {
        ws.send('ping');
      }
    }, 15000);

    return () => {
      clearInterval(interval);
      ws.close();
    };
  }, []);

  const handleGenerateLocalPin = async (forceNew = false) => {
    const isForce = typeof forceNew === 'boolean' ? forceNew : false;
    try {
      let res = await fetch('/api/pair/pin', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ force_new: isForce }),
      });
      if (res.status === 404 || res.status === 405) {
        res = await fetch('/api/peers/pair/generate-pin', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ force_new: isForce }),
        });
      }
      if (!res.ok) {
        let msg = 'Failed';
        try {
          const errObj = await res.json();
          msg = errObj.detail || msg;
        } catch (_) {
          msg = res.statusText || msg;
        }
        throw new Error(msg);
      }
      const data = await res.json();
      setPairingPinInfo(data);
    } catch (e) {
      alert('Failed to generate PIN: ' + e.message);
    }
  };

  return (
    <div className="flex h-screen bg-[#0a0d14] text-slate-100 overflow-hidden">
      {/* Sidebar */}
      <aside className="w-64 bg-[#0d111c] border-r border-slate-800/80 flex flex-col justify-between p-4">
        <div>
          {/* Logo */}
          <div className="flex items-center space-x-3 px-2 py-3 mb-6">
            <div className="w-9 h-9 rounded-xl bg-gradient-to-tr from-cyan-600 to-blue-500 flex items-center justify-center font-extrabold text-white text-base shadow-lg shadow-cyan-900/30">
              ⚡
            </div>
            <div>
              <h1 className="text-base font-extrabold tracking-tight text-white">VajraMesh</h1>
              <p className="text-[10px] uppercase tracking-wider text-cyan-400 font-bold">Zero-Cloud P2P Mesh</p>
            </div>
          </div>

          {/* Navigation Links */}
          <nav className="space-y-1">
            <button
              onClick={() => setActiveTab('radar')}
              className={`w-full flex items-center space-x-3 px-3 py-2.5 rounded-xl text-xs font-semibold transition ${
                activeTab === 'radar'
                  ? 'bg-cyan-600/15 text-cyan-300 border border-cyan-500/20'
                  : 'text-slate-400 hover:text-slate-200 hover:bg-slate-800/40'
              }`}
            >
              <Radio className="w-4 h-4" />
              <span>LAN Radar</span>
              {peers.length > 0 && (
                <span className="ml-auto bg-slate-800 text-slate-300 px-1.5 py-0.5 rounded text-[10px] font-mono">
                  {peers.length}
                </span>
              )}
            </button>

            <button
              onClick={() => setActiveTab('transfers')}
              className={`w-full flex items-center space-x-3 px-3 py-2.5 rounded-xl text-xs font-semibold transition ${
                activeTab === 'transfers'
                  ? 'bg-cyan-600/15 text-cyan-300 border border-cyan-500/20'
                  : 'text-slate-400 hover:text-slate-200 hover:bg-slate-800/40'
              }`}
            >
              <ArrowLeftRight className="w-4 h-4" />
              <span>Direct Transfers</span>
            </button>

            <button
              onClick={() => setActiveTab('workspaces')}
              className={`w-full flex items-center space-x-3 px-3 py-2.5 rounded-xl text-xs font-semibold transition ${
                activeTab === 'workspaces'
                  ? 'bg-cyan-600/15 text-cyan-300 border border-cyan-500/20'
                  : 'text-slate-400 hover:text-slate-200 hover:bg-slate-800/40'
              }`}
            >
              <FolderSync className="w-4 h-4" />
              <span>Synced Workspaces</span>
            </button>

            <button
              onClick={() => setActiveTab('conflicts')}
              className={`w-full flex items-center space-x-3 px-3 py-2.5 rounded-xl text-xs font-semibold transition ${
                activeTab === 'conflicts'
                  ? 'bg-amber-600/15 text-amber-300 border border-amber-500/20'
                  : 'text-slate-400 hover:text-slate-200 hover:bg-slate-800/40'
              }`}
            >
              <GitMerge className="w-4 h-4" />
              <span>Conflict Center</span>
              {conflicts.length > 0 && (
                <span className="ml-auto bg-amber-500 text-slate-950 px-1.5 py-0.5 rounded font-extrabold text-[10px]">
                  {conflicts.length}
                </span>
              )}
            </button>

            <button
              onClick={() => setActiveTab('benchmark')}
              className={`w-full flex items-center space-x-3 px-3 py-2.5 rounded-xl text-xs font-semibold transition ${
                activeTab === 'benchmark'
                  ? 'bg-cyan-600/15 text-cyan-300 border border-cyan-500/20'
                  : 'text-slate-400 hover:text-slate-200 hover:bg-slate-800/40'
              }`}
            >
              <BarChart3 className="w-4 h-4" />
              <span>Benchmark & Logs</span>
            </button>
          </nav>
        </div>

        {/* Local Node Identity Card */}
        <div className="bg-slate-900/80 border border-slate-800/80 rounded-xl p-3.5 space-y-2">
          <div className="flex items-center justify-between text-xs">
            <span className="text-slate-400">Local Device</span>
            <span
              className={`w-2 h-2 rounded-full ${wsConnected ? 'bg-emerald-400' : 'bg-rose-500'}`}
              title={wsConnected ? 'WebSocket live' : 'Reconnecting...'}
            />
          </div>
          <div className="text-sm font-bold text-white truncate">
            {status?.identity?.device_name || 'VajraMesh Node'}
          </div>
          <div className="text-[11px] font-mono text-cyan-400 truncate">
            HTTP :{status?.network?.http_port || 8765} • TCP :{status?.network?.tcp_port || 8767}
          </div>

          <button
            onClick={() => handleGenerateLocalPin(false)}
            className="w-full mt-2 py-1.5 bg-slate-800 hover:bg-slate-700 text-cyan-300 text-[11px] font-semibold rounded-lg border border-slate-700 flex items-center justify-center space-x-1.5 transition"
          >
            <KeyRound className="w-3.5 h-3.5" />
            <span>Show Pairing PIN</span>
          </button>
        </div>
      </aside>

      {/* Main Content Pane */}
      <main className="flex-1 flex flex-col h-screen overflow-hidden">
        {/* Top Navbar */}
        <header className="h-16 border-b border-slate-800/80 px-8 flex items-center justify-between bg-[#0b0f19]/80 backdrop-blur">
          <div className="flex items-center space-x-3">
            <h2 className="text-base font-bold text-white capitalize">{activeTab} View</h2>
            <div className="h-4 w-px bg-slate-800" />
            <span className="text-xs text-slate-400">
              Protocol v{status?.network ? '1.0.0' : ''} • Content-Defined Buzhash Delta Sync
            </span>
          </div>

          <div className="flex items-center space-x-4">
            <div className="flex items-center space-x-2 text-xs bg-slate-900/60 border border-slate-800 px-3 py-1.5 rounded-lg text-slate-300">
              <span className="w-2 h-2 rounded-full bg-emerald-400 animate-pulse" />
              <span>Mesh Bus: {wsConnected ? 'Connected' : 'Offline'}</span>
            </div>
          </div>
        </header>

        {/* View Content */}
        <div className="flex-1 overflow-y-auto p-8">
          {activeTab === 'radar' && (
            <RadarView
              peers={peers}
              identity={status?.identity}
              onRefresh={refreshAll}
              onAddManualPeer={async (ip, httpPort, tcpPort) => {
                const res = await fetch('/api/peers/manual', {
                  method: 'POST',
                  headers: { 'Content-Type': 'application/json' },
                  body: JSON.stringify({ ip, http_port: httpPort, tcp_port: tcpPort }),
                });
                if (!res.ok) throw new Error((await res.json()).detail || 'Failed');
                refreshAll();
              }}
              onPairPeer={async (peerId) => {
                let res = await fetch('/api/pair/request', {
                  method: 'POST',
                  headers: { 'Content-Type': 'application/json' },
                  body: JSON.stringify({ peer_id: peerId }),
                });
                if (res.status === 404 || res.status === 405) {
                  res = await fetch('/api/peers/pair/request', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({ peer_id: peerId }),
                  });
                }
                if (!res.ok) {
                  let errDetail = 'Failed to initiate pairing';
                  try {
                    const data = await res.json();
                    errDetail = data.detail || errDetail;
                  } catch (_) {}
                  throw new Error(errDetail);
                }
                return res.json();
              }}
              onConfirmPair={async (peerId, pin, challenge, salt) => {
                let res = await fetch('/api/pair/confirm', {
                  method: 'POST',
                  headers: { 'Content-Type': 'application/json' },
                  body: JSON.stringify({ peer_id: peerId, pin, challenge, salt }),
                });
                if (res.status === 404 || res.status === 405) {
                  res = await fetch('/api/peers/pair/confirm', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({ peer_id: peerId, pin, challenge, salt }),
                  });
                }
                if (!res.ok) {
                  let errDetail = 'Pairing rejected';
                  try {
                    const data = await res.json();
                    errDetail = data.detail || errDetail;
                  } catch (_) {}
                  throw new Error(errDetail);
                }
                refreshAll();
              }}
            />
          )}

          {activeTab === 'transfers' && (
            <TransferView
              transfers={transfers}
              peers={peers}
              onNavigateTab={setActiveTab}
              onSendTransfer={async (data) => {
                const res = await fetch('/api/transfers/send', {
                  method: 'POST',
                  headers: { 'Content-Type': 'application/json' },
                  body: JSON.stringify(data),
                });
                if (!res.ok) {
                  let errDetail = 'Transfer failed';
                  try {
                    const errObj = await res.json();
                    errDetail = errObj.detail || errDetail;
                  } catch (_) {}
                  throw new Error(errDetail);
                }
                refreshAll();
              }}
            />
          )}

          {activeTab === 'workspaces' && (
            <WorkspacesView
              workspaces={workspaces}
              peers={peers}
              onCreateWorkspace={async (name, localPath, pairedPeerId) => {
                const res = await fetch('/api/workspaces', {
                  method: 'POST',
                  headers: { 'Content-Type': 'application/json' },
                  body: JSON.stringify({ name, local_path: localPath, paired_peer_id: pairedPeerId }),
                });
                if (!res.ok) throw new Error((await res.json()).detail || 'Failed');
                refreshAll();
              }}
              onDeleteWorkspace={async (wsId) => {
                await fetch(`/api/workspaces/${wsId}`, { method: 'DELETE' });
                refreshAll();
              }}
              onFetchRevisions={async (wsId) => {
                const res = await fetch(`/api/workspaces/${wsId}/revisions`);
                return res.json();
              }}
              onRestoreRevision={async (wsId, revId) => {
                const res = await fetch(`/api/workspaces/${wsId}/revisions/restore`, {
                  method: 'POST',
                  headers: { 'Content-Type': 'application/json' },
                  body: JSON.stringify({ revision_id: revId }),
                });
                if (!res.ok) throw new Error((await res.json()).detail || 'Failed');
              }}
            />
          )}

          {activeTab === 'conflicts' && (
            <ConflictsView
              conflicts={conflicts}
              onResolveConflict={async (conflictId, resolution) => {
                const res = await fetch(`/api/conflicts/${conflictId}/resolve`, {
                  method: 'POST',
                  headers: { 'Content-Type': 'application/json' },
                  body: JSON.stringify({ resolution }),
                });
                if (!res.ok) throw new Error((await res.json()).detail || 'Failed');
                refreshAll();
              }}
            />
          )}

          {activeTab === 'benchmark' && (
            <BenchmarkView
              onRunBenchmark={async (sizeMb, modBytes) => {
                const res = await fetch('/api/benchmark/run', {
                  method: 'POST',
                  headers: { 'Content-Type': 'application/json' },
                  body: JSON.stringify({ file_size_mb: sizeMb, modified_bytes: modBytes }),
                });
                if (!res.ok) throw new Error((await res.json()).detail || 'Failed');
                return res.json();
              }}
            />
          )}
        </div>
      </main>

      {/* Local Pairing PIN Modal */}
      {pairingPinInfo && (
        <LocalPinModal
          pinInfo={pairingPinInfo}
          onClose={() => setPairingPinInfo(null)}
          onRefresh={(force) => handleGenerateLocalPin(force === true)}
        />
      )}
    </div>
  );
}

function LocalPinModal({ pinInfo, onClose, onRefresh }) {
  const getInitialTtl = () => {
    if (typeof pinInfo?.ttl_seconds === 'number' && pinInfo.ttl_seconds > 0) {
      return pinInfo.ttl_seconds;
    }
    if (pinInfo?.expires_at && typeof pinInfo.expires_at === 'number') {
      const diff = Math.floor(pinInfo.expires_at - Date.now() / 1000);
      if (diff > 0) return diff;
    }
    return 300;
  };

  const [timeLeft, setTimeLeft] = useState(getInitialTtl);

  useEffect(() => {
    setTimeLeft(getInitialTtl());
    const timer = setInterval(() => {
      setTimeLeft((prev) => (prev > 0 ? prev - 1 : 0));
    }, 1000);
    return () => clearInterval(timer);
  }, [pinInfo]);

  const minutes = Math.floor(timeLeft / 60);
  const seconds = timeLeft % 60;
  const isExpired = timeLeft <= 0;

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/70 backdrop-blur-sm p-4">
      <div className="bg-[#111827] border border-slate-800 rounded-2xl w-full max-w-sm p-6 shadow-2xl text-center">
        <h3 className="text-base font-bold text-white mb-1">Your Pairing PIN</h3>
        <p className="text-xs text-slate-400 mb-3">Share this 6-digit PIN with a peer to authorize pairing</p>

        <div className={`bg-slate-900 border rounded-xl py-4 my-2 text-3xl font-mono tracking-widest font-extrabold ${
          isExpired ? 'border-rose-500/50 text-rose-400 line-through' : 'border-cyan-500/30 text-cyan-400'
        }`}>
          {pinInfo.pin}
        </div>

        <div className="text-xs mt-2 font-medium">
          {isExpired ? (
            <span className="text-rose-400 font-semibold">PIN Expired</span>
          ) : (
            <span className="text-slate-400">
              Valid for <span className="text-cyan-300 font-mono font-bold">{minutes}:{seconds.toString().padStart(2, '0')}</span>
            </span>
          )}
        </div>

        <div className="mt-5 space-y-2">
          {isExpired ? (
            <button
              onClick={() => onRefresh(true)}
              className="w-full py-2 bg-cyan-600 hover:bg-cyan-500 text-white rounded-lg text-xs font-semibold transition"
            >
              Generate New PIN
            </button>
          ) : (
            <button
              onClick={() => onRefresh(true)}
              className="w-full py-1.5 bg-slate-800/60 hover:bg-slate-800 text-slate-400 hover:text-slate-200 rounded-lg text-xs font-medium transition"
            >
              Regenerate PIN
            </button>
          )}

          <button
            onClick={onClose}
            className="w-full py-2 bg-slate-800 hover:bg-slate-700 text-slate-300 rounded-lg text-xs font-semibold transition"
          >
            Close
          </button>
        </div>
      </div>
    </div>
  );
}
