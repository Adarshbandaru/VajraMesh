import React, { useState } from 'react';
import { 
  Wifi, 
  ShieldCheck, 
  KeyRound, 
  Laptop, 
  Plus, 
  RefreshCw, 
  Radio, 
  ExternalLink,
  CheckCircle2,
  AlertCircle
} from 'lucide-react';

export default function RadarView({ peers, identity, onRefresh, onAddManualPeer, onPairPeer, onConfirmPair }) {
  const [showManualModal, setShowManualModal] = useState(false);
  const [showPairModal, setShowPairModal] = useState(false);
  const [selectedPeer, setSelectedPeer] = useState(null);
  
  // Manual peer form
  const [manualIp, setManualIp] = useState('');
  const [manualPort, setManualPort] = useState(8765);
  const [manualTcpPort, setManualTcpPort] = useState(8767);
  const [manualError, setManualError] = useState('');
  const [manualLoading, setManualLoading] = useState(false);

  // Pairing form
  const [pairPin, setPairPin] = useState('');
  const [pairSession, setPairSession] = useState(null);
  const [pairError, setPairError] = useState('');
  const [pairLoading, setPairLoading] = useState(false);
  const [pairTimeLeft, setPairTimeLeft] = useState(300);

  React.useEffect(() => {
    if (!showPairModal) return;
    const initialTtl = typeof pairSession?.ttl_seconds === 'number' && pairSession.ttl_seconds > 0
      ? pairSession.ttl_seconds
      : (pairSession?.expires_at && typeof pairSession.expires_at === 'number' && (pairSession.expires_at - Date.now() / 1000) > 0
          ? Math.floor(pairSession.expires_at - Date.now() / 1000)
          : 300);
    setPairTimeLeft(initialTtl);
    const timer = setInterval(() => {
      setPairTimeLeft((prev) => (prev > 0 ? prev - 1 : 0));
    }, 1000);
    return () => clearInterval(timer);
  }, [showPairModal, pairSession]);

  const handleManualSubmit = async (e) => {
    e.preventDefault();
    setManualError('');
    setManualLoading(true);
    try {
      await onAddManualPeer(manualIp, parseInt(manualPort), parseInt(manualTcpPort));
      setShowManualModal(false);
      setManualIp('');
    } catch (err) {
      setManualError(err.message || 'Failed to connect to peer');
    } finally {
      setManualLoading(false);
    }
  };

  const handleStartPairing = async (peer) => {
    setSelectedPeer(peer);
    setPairError('');
    setPairPin('');
    setShowPairModal(true);
    setPairLoading(true);
    try {
      const res = await onPairPeer(peer.peer_id);
      setPairSession(res);
    } catch (err) {
      setPairError(err.message || 'Failed to initiate pairing');
    } finally {
      setPairLoading(false);
    }
  };

  const handleConfirmPairing = async (e) => {
    e.preventDefault();
    if (!pairSession) return;
    setPairError('');
    setPairLoading(true);
    try {
      await onConfirmPair(selectedPeer.peer_id, pairPin, pairSession.challenge, pairSession.salt);
      setShowPairModal(false);
    } catch (err) {
      setPairError(err.message || 'Invalid PIN or pairing failed');
    } finally {
      setPairLoading(false);
    }
  };

  return (
    <div className="space-y-6">
      {/* Top Banner / Radar Status */}
      <div className="bg-[#111827]/80 backdrop-blur border border-slate-800 rounded-xl p-5 flex flex-wrap items-center justify-between gap-4">
        <div className="flex items-center space-x-4">
          <div className="w-12 h-12 rounded-xl bg-cyan-500/10 border border-cyan-500/20 flex items-center justify-center text-cyan-400">
            <Radio className="w-6 h-6 animate-pulse" />
          </div>
          <div>
            <div className="flex items-center space-x-2">
              <h2 className="text-lg font-bold text-white tracking-wide">P2P Network Radar</h2>
              <span className="px-2 py-0.5 text-xs font-semibold bg-emerald-500/10 text-emerald-400 border border-emerald-500/20 rounded-full">
                Multicast + Broadcast Active
              </span>
            </div>
            <p className="text-xs text-slate-400 mt-0.5">
              Beaconing on <code className="text-cyan-300 font-mono">239.255.42.99:8766</code> • Zero-cloud local mesh
            </p>
          </div>
        </div>

        <div className="flex items-center space-x-3">
          <button
            onClick={onRefresh}
            className="flex items-center space-x-1.5 px-3 py-2 bg-slate-800/80 hover:bg-slate-700 text-slate-300 text-xs font-medium rounded-lg border border-slate-700 transition"
          >
            <RefreshCw className="w-3.5 h-3.5" />
            <span>Scan Radar</span>
          </button>
          <button
            onClick={() => setShowManualModal(true)}
            className="flex items-center space-x-1.5 px-3.5 py-2 bg-cyan-600 hover:bg-cyan-500 text-white text-xs font-semibold rounded-lg shadow-sm shadow-cyan-900/30 transition"
          >
            <Plus className="w-3.5 h-3.5" />
            <span>Manual IP Fallback</span>
          </button>
        </div>
      </div>

      {/* Discovered Peer Grid */}
      <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-4">
        {peers.map((peer) => (
          <div
            key={peer.peer_id}
            className={`border rounded-xl p-5 bg-[#111827]/60 backdrop-blur transition relative overflow-hidden ${
              peer.is_trusted
                ? 'border-emerald-500/30 hover:border-emerald-500/50'
                : 'border-slate-800 hover:border-slate-700'
            }`}
          >
            <div className="flex items-start justify-between">
              <div className="flex items-center space-x-3">
                <div className="w-10 h-10 rounded-lg bg-slate-800 border border-slate-700 flex items-center justify-center text-slate-300">
                  <Laptop className="w-5 h-5 text-cyan-400" />
                </div>
                <div>
                  <h3 className="text-sm font-bold text-white flex items-center space-x-1.5">
                    <span>{peer.device_name}</span>
                    {peer.is_trusted && (
                      <ShieldCheck className="w-4 h-4 text-emerald-400 inline" title="Paired & Trusted" />
                    )}
                  </h3>
                  <p className="text-xs text-slate-400 font-mono mt-0.5">
                    {peer.ip}:{peer.http_port}
                  </p>
                </div>
              </div>

              <span
                className={`px-2 py-0.5 text-[10px] font-semibold uppercase tracking-wider rounded-full border ${
                  peer.is_online
                    ? 'bg-emerald-500/10 text-emerald-400 border-emerald-500/20'
                    : 'bg-slate-800 text-slate-400 border-slate-700'
                }`}
              >
                {peer.is_online ? 'Online' : 'Offline'}
              </span>
            </div>

            <div className="mt-4 pt-3 border-t border-slate-800/80 text-xs space-y-1.5 text-slate-400">
              <div className="flex justify-between">
                <span>OS Platform:</span>
                <span className="text-slate-200">{peer.os_platform || 'Unknown'}</span>
              </div>
              <div className="flex justify-between">
                <span>TCP Binary Port:</span>
                <span className="text-cyan-300 font-mono">{peer.tcp_port}</span>
              </div>
              <div className="flex justify-between">
                <span>Peer ID:</span>
                <span className="text-slate-400 font-mono">{peer.peer_id.slice(0, 8)}...</span>
              </div>
            </div>

            <div className="mt-4 pt-3 flex items-center justify-between">
              {peer.is_trusted ? (
                <div className="flex items-center space-x-1 text-xs text-emerald-400 font-medium">
                  <CheckCircle2 className="w-4 h-4" />
                  <span>Authenticated Peer</span>
                </div>
              ) : (
                <button
                  onClick={() => handleStartPairing(peer)}
                  className="w-full flex items-center justify-center space-x-1.5 py-1.5 bg-cyan-600/20 hover:bg-cyan-600/30 text-cyan-300 border border-cyan-500/30 rounded-lg text-xs font-semibold transition"
                >
                  <KeyRound className="w-3.5 h-3.5" />
                  <span>Pair with 6-Digit PIN</span>
                </button>
              )}
            </div>
          </div>
        ))}

        {peers.length === 0 && (
          <div className="col-span-full py-16 text-center border border-dashed border-slate-800 rounded-xl bg-slate-900/20">
            <Radio className="w-10 h-10 text-slate-600 mx-auto mb-3 animate-pulse" />
            <h3 className="text-sm font-semibold text-slate-300">Listening for LAN peers...</h3>
            <p className="text-xs text-slate-500 max-w-sm mx-auto mt-1">
              Ensure other devices are on the same Wi-Fi / hotspot network, or use Manual IP Fallback if multicast is isolated.
            </p>
          </div>
        )}
      </div>

      {/* Manual IP Fallback Modal */}
      {showManualModal && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/70 backdrop-blur-sm p-4">
          <div className="bg-[#111827] border border-slate-800 rounded-2xl w-full max-w-md p-6 shadow-2xl">
            <h3 className="text-base font-bold text-white mb-1">Add Peer via IP Fallback</h3>
            <p className="text-xs text-slate-400 mb-4">
              Directly ping and connect to a peer when router multicast is restricted.
            </p>

            <form onSubmit={handleManualSubmit} className="space-y-4">
              <div>
                <label className="block text-xs font-medium text-slate-300 mb-1">Peer IP Address</label>
                <input
                  type="text"
                  required
                  placeholder="e.g. 192.168.1.125"
                  value={manualIp}
                  onChange={(e) => setManualIp(e.target.value)}
                  className="w-full bg-slate-900 border border-slate-700 rounded-lg px-3 py-2 text-sm text-white font-mono focus:outline-none focus:border-cyan-500"
                />
              </div>

              <div className="grid grid-cols-2 gap-3">
                <div>
                  <label className="block text-xs font-medium text-slate-300 mb-1">HTTP Port</label>
                  <input
                    type="number"
                    value={manualPort}
                    onChange={(e) => setManualPort(e.target.value)}
                    className="w-full bg-slate-900 border border-slate-700 rounded-lg px-3 py-2 text-sm text-white font-mono focus:outline-none focus:border-cyan-500"
                  />
                </div>
                <div>
                  <label className="block text-xs font-medium text-slate-300 mb-1">TCP Data Port</label>
                  <input
                    type="number"
                    value={manualTcpPort}
                    onChange={(e) => setManualTcpPort(e.target.value)}
                    className="w-full bg-slate-900 border border-slate-700 rounded-lg px-3 py-2 text-sm text-white font-mono focus:outline-none focus:border-cyan-500"
                  />
                </div>
              </div>

              {manualError && (
                <div className="p-2.5 bg-rose-500/10 border border-rose-500/20 rounded-lg flex items-center space-x-2 text-xs text-rose-400">
                  <AlertCircle className="w-4 h-4 flex-shrink-0" />
                  <span>{manualError}</span>
                </div>
              )}

              <div className="flex justify-end space-x-3 pt-2">
                <button
                  type="button"
                  onClick={() => setShowManualModal(false)}
                  className="px-4 py-2 bg-slate-800 text-slate-300 rounded-lg text-xs font-medium hover:bg-slate-700 transition"
                >
                  Cancel
                </button>
                <button
                  type="submit"
                  disabled={manualLoading}
                  className="px-4 py-2 bg-cyan-600 hover:bg-cyan-500 text-white rounded-lg text-xs font-semibold shadow-sm transition disabled:opacity-50"
                >
                  {manualLoading ? 'Probing...' : 'Add Peer'}
                </button>
              </div>
            </form>
          </div>
        </div>
      )}

      {/* 6-Digit PIN Pairing Modal */}
      {showPairModal && selectedPeer && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/70 backdrop-blur-sm p-4">
          <div className="bg-[#111827] border border-slate-800 rounded-2xl w-full max-w-md p-6 shadow-2xl">
            <div className="flex items-center space-x-3 mb-2">
              <div className="w-10 h-10 rounded-xl bg-cyan-500/10 border border-cyan-500/20 flex items-center justify-center text-cyan-400">
                <KeyRound className="w-5 h-5" />
              </div>
              <div>
                <h3 className="text-base font-bold text-white">Pair with {selectedPeer.device_name}</h3>
                <p className="text-xs text-slate-400">HMAC-SHA256 Authenticated Challenge Handshake</p>
              </div>
            </div>

            <p className="text-xs text-slate-300 my-3 bg-slate-900/60 p-3 rounded-lg border border-slate-800">
              Enter the 6-digit PIN displayed on <strong className="text-white">{selectedPeer.device_name}</strong>'s screen to establish mutual cryptographic trust.
            </p>

            {pairSession && (
              <div className="text-[11px] text-slate-400 flex items-center justify-between mb-3 bg-slate-900/40 px-3 py-1.5 rounded-lg border border-slate-800">
                <span>Nonce: <span className="font-mono text-cyan-300">{pairSession.challenge.slice(0, 10)}...</span></span>
                <span>Session TTL: <span className={`font-mono font-bold ${pairTimeLeft <= 30 ? 'text-rose-400' : 'text-cyan-300'}`}>{Math.floor(pairTimeLeft / 60)}:{(pairTimeLeft % 60).toString().padStart(2, '0')}</span></span>
              </div>
            )}

            <form onSubmit={handleConfirmPairing} className="space-y-4">
              <div>
                <label className="block text-xs font-medium text-slate-300 mb-1">6-Digit Pairing PIN</label>
                <input
                  type="text"
                  required
                  maxLength={6}
                  placeholder="000000"
                  value={pairPin}
                  onChange={(e) => setPairPin(e.target.value.replace(/\D/g, ''))}
                  className="w-full bg-slate-900 border border-slate-700 rounded-lg px-4 py-3 text-center text-2xl font-mono tracking-widest text-cyan-400 focus:outline-none focus:border-cyan-500"
                />
              </div>

              {pairError && (
                <div className="p-2.5 bg-rose-500/10 border border-rose-500/20 rounded-lg flex items-center space-x-2 text-xs text-rose-400">
                  <AlertCircle className="w-4 h-4 flex-shrink-0" />
                  <span>{pairError}</span>
                </div>
              )}

              <div className="flex justify-end space-x-3 pt-2">
                <button
                  type="button"
                  onClick={() => setShowPairModal(false)}
                  className="px-4 py-2 bg-slate-800 text-slate-300 rounded-lg text-xs font-medium hover:bg-slate-700 transition"
                >
                  Cancel
                </button>
                <button
                  type="submit"
                  disabled={pairLoading || pairPin.length !== 6}
                  className="px-4 py-2 bg-cyan-600 hover:bg-cyan-500 text-white rounded-lg text-xs font-semibold shadow-sm transition disabled:opacity-50"
                >
                  {pairLoading ? 'Authenticating...' : 'Authenticate & Pair'}
                </button>
              </div>
            </form>
          </div>
        </div>
      )}
    </div>
  );
}
