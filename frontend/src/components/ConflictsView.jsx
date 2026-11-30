import React from 'react';
import { 
  GitMerge, 
  AlertTriangle, 
  Check, 
  Copy, 
  FileDiff, 
  Clock, 
  Layers,
  ArrowRight
} from 'lucide-react';

export default function ConflictsView({ conflicts, onResolveConflict }) {
  const handleResolve = async (conflictId, resolution) => {
    try {
      await onResolveConflict(conflictId, resolution);
    } catch (err) {
      alert(err.message || 'Failed to resolve conflict');
    }
  };

  return (
    <div className="space-y-6">
      {/* Header */}
      <div className="bg-[#111827]/80 backdrop-blur border border-slate-800 rounded-xl p-5 flex items-center justify-between">
        <div>
          <h2 className="text-base font-bold text-white flex items-center space-x-2">
            <GitMerge className="w-5 h-5 text-amber-400" />
            <span>Conflict Resolution Center ({conflicts.length})</span>
          </h2>
          <p className="text-xs text-slate-400 mt-0.5">
            Divergent offline edits are safely isolated without data loss. Select a resolution to deterministically advance the merged vector clock.
          </p>
        </div>

        <span className="px-3 py-1 text-xs font-bold bg-amber-500/10 text-amber-400 border border-amber-500/20 rounded-full">
          Zero Silent Overwrites
        </span>
      </div>

      {/* Conflicts List */}
      <div className="space-y-4">
        {conflicts.map((c) => (
          <div
            key={c.conflict_id}
            className="bg-[#111827]/60 border border-amber-500/30 rounded-xl p-5 backdrop-blur"
          >
            <div className="flex items-start justify-between mb-4">
              <div className="flex items-center space-x-2">
                <AlertTriangle className="w-5 h-5 text-amber-400 flex-shrink-0" />
                <div>
                  <h3 className="text-sm font-bold text-white font-mono">{c.rel_path}</h3>
                  <p className="text-xs text-slate-400">
                    Conflict File: <code className="text-cyan-300 font-mono text-[11px]">{c.conflict_file_path}</code>
                  </p>
                </div>
              </div>

              <span className="text-[11px] text-slate-400">
                ID: {c.conflict_id.slice(0, 8)}
              </span>
            </div>

            {/* Side by side comparison */}
            <div className="grid grid-cols-1 md:grid-cols-2 gap-4 my-4">
              <div className="bg-slate-900/80 border border-slate-800 rounded-lg p-3.5 space-y-2">
                <div className="text-xs font-bold text-cyan-400 flex items-center space-x-1.5">
                  <span>Local File Version</span>
                </div>
                <div className="text-xs text-slate-400 space-y-1">
                  <div>SHA-256: <span className="font-mono text-slate-300">{c.local_sha256 ? c.local_sha256.slice(0, 16) + '...' : 'N/A'}</span></div>
                  <div>Vector Clock: <span className="font-mono text-cyan-300">{JSON.stringify(c.local_vclock)}</span></div>
                </div>
              </div>

              <div className="bg-slate-900/80 border border-slate-800 rounded-lg p-3.5 space-y-2">
                <div className="text-xs font-bold text-amber-400 flex items-center space-x-1.5">
                  <span>Remote Peer Version</span>
                </div>
                <div className="text-xs text-slate-400 space-y-1">
                  <div>SHA-256: <span className="font-mono text-slate-300">{c.remote_sha256 ? c.remote_sha256.slice(0, 16) + '...' : 'N/A'}</span></div>
                  <div>Vector Clock: <span className="font-mono text-amber-300">{JSON.stringify(c.remote_vclock)}</span></div>
                </div>
              </div>
            </div>

            {/* Action buttons */}
            <div className="flex flex-wrap items-center justify-end gap-3 pt-2 border-t border-slate-800/80">
              <button
                onClick={() => handleResolve(c.conflict_id, 'local')}
                className="px-3.5 py-1.5 bg-slate-800 hover:bg-slate-700 text-slate-200 rounded-lg text-xs font-semibold border border-slate-700 transition"
              >
                Keep Local
              </button>
              <button
                onClick={() => handleResolve(c.conflict_id, 'remote')}
                className="px-3.5 py-1.5 bg-cyan-600/30 hover:bg-cyan-600/50 text-cyan-300 rounded-lg text-xs font-semibold border border-cyan-500/30 transition"
              >
                Accept Remote
              </button>
              <button
                onClick={() => handleResolve(c.conflict_id, 'both')}
                className="px-3.5 py-1.5 bg-emerald-600 hover:bg-emerald-500 text-white rounded-lg text-xs font-semibold shadow-sm transition"
              >
                Keep Both (.conflict file retained)
              </button>
            </div>
          </div>
        ))}

        {conflicts.length === 0 && (
          <div className="py-16 text-center border border-dashed border-slate-800 rounded-xl bg-slate-900/20">
            <Check className="w-10 h-10 text-emerald-500 mx-auto mb-3" />
            <h3 className="text-sm font-semibold text-slate-300">No unresolved sync conflicts</h3>
            <p className="text-xs text-slate-500 max-w-sm mx-auto mt-1">
              All files across workspaces are fully synchronized with consistent vector clocks.
            </p>
          </div>
        )}
      </div>
    </div>
  );
}
