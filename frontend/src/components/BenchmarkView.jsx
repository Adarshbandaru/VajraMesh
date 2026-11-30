import React, { useState } from 'react';
import { 
  BarChart3, 
  Play, 
  Zap, 
  Activity, 
  Clock, 
  Cpu, 
  Database,
  Terminal
} from 'lucide-react';

export default function BenchmarkView({ onRunBenchmark }) {
  const [fileSizeMb, setFileSizeMb] = useState(5);
  const [modifiedBytes, setModifiedBytes] = useState(128);
  const [isRunning, setIsRunning] = useState(false);
  const [result, setResult] = useState(null);

  const handleRun = async (e) => {
    e.preventDefault();
    setIsRunning(true);
    try {
      const data = await onRunBenchmark(fileSizeMb, modifiedBytes);
      setResult(data);
    } catch (err) {
      alert(err.message || 'Benchmark execution failed');
    } finally {
      setIsRunning(false);
    }
  };

  const formatBytes = (bytes) => {
    if (!bytes || bytes === 0) return '0 B';
    const k = 1024;
    const sizes = ['B', 'KB', 'MB', 'GB'];
    const i = Math.floor(Math.log(bytes) / Math.log(k));
    return parseFloat((bytes / Math.pow(k, i)).toFixed(2)) + ' ' + sizes[i];
  };

  return (
    <div className="space-y-6">
      {/* Benchmark Control Card */}
      <div className="bg-[#111827]/80 backdrop-blur border border-slate-800 rounded-xl p-6">
        <h3 className="text-base font-bold text-white mb-1 flex items-center space-x-2">
          <BarChart3 className="w-5 h-5 text-cyan-400" />
          <span>Content-Defined Delta vs. Full Transfer Benchmark</span>
        </h3>
        <p className="text-xs text-slate-400 mb-5">
          Empirically test Buzhash CDC sliding window boundary resilience when bytes are inserted at the beginning of a file.
        </p>

        <form onSubmit={handleRun} className="flex flex-wrap items-end gap-4">
          <div>
            <label className="block text-xs font-medium text-slate-300 mb-1">Synthetic File Size (MB)</label>
            <input
              type="number"
              min={1}
              max={50}
              value={fileSizeMb}
              onChange={(e) => setFileSizeMb(parseInt(e.target.value))}
              className="bg-slate-900 border border-slate-700 rounded-lg px-3 py-2 text-sm text-white font-mono w-32 focus:outline-none focus:border-cyan-500"
            />
          </div>

          <div>
            <label className="block text-xs font-medium text-slate-300 mb-1">Prefix Inserted Bytes</label>
            <input
              type="number"
              min={1}
              max={10000}
              value={modifiedBytes}
              onChange={(e) => setModifiedBytes(parseInt(e.target.value))}
              className="bg-slate-900 border border-slate-700 rounded-lg px-3 py-2 text-sm text-white font-mono w-36 focus:outline-none focus:border-cyan-500"
            />
          </div>

          <button
            type="submit"
            disabled={isRunning}
            className="flex items-center space-x-1.5 px-5 py-2.5 bg-cyan-600 hover:bg-cyan-500 text-white rounded-lg text-xs font-bold shadow-md shadow-cyan-900/30 transition disabled:opacity-50"
          >
            <Play className="w-4 h-4 fill-white" />
            <span>{isRunning ? 'Benchmarking...' : 'Execute Benchmark'}</span>
          </button>
        </form>
      </div>

      {/* Benchmark Results */}
      {result && (
        <div className="bg-[#111827]/80 backdrop-blur border border-slate-800 rounded-xl p-6 space-y-6">
          <div className="flex items-center justify-between border-b border-slate-800 pb-4">
            <div>
              <h4 className="text-sm font-bold text-white">Live Benchmark Measurement</h4>
              <p className="text-xs text-slate-400">Real wire byte comparison & chunk reuse telemetry</p>
            </div>
            <div className="text-right">
              <span className="text-2xl font-extrabold text-emerald-400 font-mono">
                {result.bandwidth_saved_percent}%
              </span>
              <div className="text-[11px] text-slate-400">Bandwidth Saved</div>
            </div>
          </div>

          <div className="grid grid-cols-2 md:grid-cols-4 gap-4">
            <div className="bg-slate-900/60 border border-slate-800 p-4 rounded-xl">
              <div className="text-xs text-slate-400 mb-1">Full Transfer Wire</div>
              <div className="text-lg font-bold text-white font-mono">{formatBytes(result.full_transfer_wire_bytes)}</div>
            </div>

            <div className="bg-slate-900/60 border border-slate-800 p-4 rounded-xl">
              <div className="text-xs text-slate-400 mb-1">Delta Transfer Wire</div>
              <div className="text-lg font-bold text-cyan-400 font-mono">{formatBytes(result.delta_transfer_wire_bytes)}</div>
            </div>

            <div className="bg-slate-900/60 border border-slate-800 p-4 rounded-xl">
              <div className="text-xs text-slate-400 mb-1">Chunks Reused</div>
              <div className="text-lg font-bold text-emerald-400 font-mono">
                {result.reused_chunks_receiver} / {result.total_chunks_sender}
              </div>
            </div>

            <div className="bg-slate-900/60 border border-slate-800 p-4 rounded-xl">
              <div className="text-xs text-slate-400 mb-1">Chunking Wall Time</div>
              <div className="text-lg font-bold text-amber-400 font-mono">{result.chunking_compute_time_sec} s</div>
            </div>
          </div>

          {/* Wire comparison bar */}
          <div className="space-y-2">
            <div className="flex justify-between text-xs text-slate-400">
              <span>Full Transfer Wire (100%)</span>
              <span>Delta Stream ({100 - result.bandwidth_saved_percent}%)</span>
            </div>
            <div className="h-4 bg-slate-800 rounded-full overflow-hidden flex">
              <div
                className="bg-cyan-500 h-full"
                style={{ width: `${Math.max(2, 100 - result.bandwidth_saved_percent)}%` }}
                title="Wire bytes sent"
              />
              <div
                className="bg-emerald-500/30 h-full flex-1"
                title="Bandwidth saved by reusing downstream chunks"
              />
            </div>
          </div>
        </div>
      )}

      {/* Protocol Log Terminal */}
      <div className="bg-[#111827]/80 backdrop-blur border border-slate-800 rounded-xl p-5">
        <h4 className="text-xs font-bold text-white mb-2 flex items-center space-x-2">
          <Terminal className="w-4 h-4 text-cyan-400" />
          <span>Structured Protocol Diagnostics</span>
        </h4>
        <div className="bg-slate-950 p-4 rounded-lg font-mono text-xs text-slate-300 space-y-1.5 overflow-x-auto border border-slate-900">
          <div>[INFO] Chunker: Buzhash cyclic polynomial (window=31, min=16KB, target=64KB, max=256KB)</div>
          <div>[INFO] TCP Data Plane: Binary framing [4B MAGIC "VJRM"][1B TYPE][16B TID][4B CID][4B LEN][32B SHA]</div>
          <div>[INFO] Sync Engine: Self-write suppression TTL active, debounce=300ms</div>
          <div>[INFO] Storage: SQLite WAL mode with synchronous=NORMAL</div>
        </div>
      </div>
    </div>
  );
}
