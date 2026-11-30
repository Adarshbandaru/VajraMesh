import React, { useState } from 'react';
import { 
  FolderSync, 
  FolderPlus, 
  Trash2, 
  History, 
  FileCode, 
  CheckCircle2, 
  RotateCcw,
  Clock,
  Layers,
  ChevronRight
} from 'lucide-react';

export default function WorkspacesView({ 
  workspaces, 
  peers, 
  onCreateWorkspace, 
  onDeleteWorkspace, 
  onFetchRevisions, 
  onRestoreRevision 
}) {
  const [showAddModal, setShowAddModal] = useState(false);
  const [name, setName] = useState('');
  const [localPath, setLocalPath] = useState('');
  const [pairedPeerId, setPairedPeerId] = useState('');
  const [isSubmitting, setIsSubmitting] = useState(false);

  // Revisions Drawer state
  const [selectedWorkspace, setSelectedWorkspace] = useState(null);
  const [revisions, setRevisions] = useState([]);
  const [isLoadingRevisions, setIsLoadingRevisions] = useState(false);

  const handleCreate = async (e) => {
    e.preventDefault();
    setIsSubmitting(true);
    try {
      await onCreateWorkspace(name, localPath, pairedPeerId || null);
      setShowAddModal(false);
      setName('');
      setLocalPath('');
      setPairedPeerId('');
    } catch (err) {
      alert(err.message || 'Failed to create workspace');
    } finally {
      setIsSubmitting(false);
    }
  };

  const handleOpenRevisions = async (ws) => {
    setSelectedWorkspace(ws);
    setIsLoadingRevisions(true);
    try {
      const data = await onFetchRevisions(ws.workspace_id);
      setRevisions(data);
    } catch (err) {
      alert('Failed to load revisions');
    } finally {
      setIsLoadingRevisions(false);
    }
  };

  const handleRestore = async (revId) => {
    if (!selectedWorkspace) return;
    if (!confirm('Are you sure you want to restore this prior version?')) return;
    try {
      await onRestoreRevision(selectedWorkspace.workspace_id, revId);
      alert('Revision successfully restored!');
      // Refresh list
      const data = await onFetchRevisions(selectedWorkspace.workspace_id);
      setRevisions(data);
    } catch (err) {
      alert(err.message || 'Failed to restore revision');
    }
  };

  return (
    <div className="space-y-6">
      {/* Workspaces Header */}
      <div className="bg-[#111827]/80 backdrop-blur border border-slate-800 rounded-xl p-5 flex items-center justify-between">
        <div>
          <h2 className="text-base font-bold text-white flex items-center space-x-2">
            <FolderSync className="w-5 h-5 text-cyan-400" />
            <span>Synchronized Workspaces ({workspaces.length})</span>
          </h2>
          <p className="text-xs text-slate-400 mt-0.5">
            Real-time bidirectional filesystem sync powered by Watchdog, Vector Clocks & Tombstones.
          </p>
        </div>

        <button
          onClick={() => setShowAddModal(true)}
          className="flex items-center space-x-1.5 px-3.5 py-2 bg-cyan-600 hover:bg-cyan-500 text-white rounded-lg text-xs font-semibold shadow-sm transition"
        >
          <FolderPlus className="w-4 h-4" />
          <span>Add Synced Folder</span>
        </button>
      </div>

      {/* Workspaces List */}
      <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
        {workspaces.map((ws) => (
          <div
            key={ws.workspace_id}
            className="bg-[#111827]/60 border border-slate-800 rounded-xl p-5 hover:border-slate-700 transition"
          >
            <div className="flex items-start justify-between">
              <div>
                <h3 className="text-sm font-bold text-white">{ws.name}</h3>
                <p className="text-xs text-slate-400 font-mono mt-1 break-all bg-slate-900/60 p-1.5 rounded border border-slate-800">
                  {ws.local_path}
                </p>
              </div>

              <button
                onClick={() => onDeleteWorkspace(ws.workspace_id)}
                className="text-slate-500 hover:text-rose-400 p-1.5 rounded hover:bg-slate-800 transition"
                title="Unlink workspace"
              >
                <Trash2 className="w-4 h-4" />
              </button>
            </div>

            <div className="mt-4 pt-3 border-t border-slate-800/80 flex items-center justify-between text-xs text-slate-400">
              <div className="flex items-center space-x-2">
                <span className="w-2 h-2 rounded-full bg-emerald-400 animate-pulse" />
                <span>Active Watcher (300ms debounce)</span>
              </div>
              <div>
                Tracked Files: <span className="text-white font-mono">{ws.file_count || 0}</span>
              </div>
            </div>

            <div className="mt-4 pt-3 flex items-center justify-end">
              <button
                onClick={() => handleOpenRevisions(ws)}
                className="flex items-center space-x-1 text-xs font-medium text-cyan-400 hover:text-cyan-300 transition"
              >
                <History className="w-3.5 h-3.5" />
                <span>Version History</span>
                <ChevronRight className="w-3.5 h-3.5" />
              </button>
            </div>
          </div>
        ))}

        {workspaces.length === 0 && (
          <div className="col-span-full py-16 text-center border border-dashed border-slate-800 rounded-xl bg-slate-900/20">
            <FolderSync className="w-10 h-10 text-slate-600 mx-auto mb-3" />
            <h3 className="text-sm font-semibold text-slate-300">No synchronized workspaces</h3>
            <p className="text-xs text-slate-500 max-w-sm mx-auto mt-1">
              Select any local codebase or data folder to pair with peers for continuous delta synchronization.
            </p>
          </div>
        )}
      </div>

      {/* Add Workspace Modal */}
      {showAddModal && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/70 backdrop-blur-sm p-4">
          <div className="bg-[#111827] border border-slate-800 rounded-2xl w-full max-w-md p-6 shadow-2xl">
            <h3 className="text-base font-bold text-white mb-1">Add Synchronized Workspace</h3>
            <p className="text-xs text-slate-400 mb-4">
              Watchdog will track local file edits and propagate content-defined deltas automatically.
            </p>

            <form onSubmit={handleCreate} className="space-y-4">
              <div>
                <label className="block text-xs font-medium text-slate-300 mb-1">Workspace Name</label>
                <input
                  type="text"
                  required
                  placeholder="e.g. LLM-Weights or Core-Repo"
                  value={name}
                  onChange={(e) => setName(e.target.value)}
                  className="w-full bg-slate-900 border border-slate-700 rounded-lg px-3 py-2 text-sm text-white focus:outline-none focus:border-cyan-500"
                />
              </div>

              <div>
                <label className="block text-xs font-medium text-slate-300 mb-1">Local Directory Path</label>
                <input
                  type="text"
                  required
                  placeholder="e.g. C:\Projects\MyRepo or /home/dev/workspace"
                  value={localPath}
                  onChange={(e) => setLocalPath(e.target.value)}
                  className="w-full bg-slate-900 border border-slate-700 rounded-lg px-3 py-2 text-sm text-white font-mono focus:outline-none focus:border-cyan-500"
                />
              </div>

              <div>
                <label className="block text-xs font-medium text-slate-300 mb-1">Paired Peer (Optional)</label>
                <select
                  value={pairedPeerId}
                  onChange={(e) => setPairedPeerId(e.target.value)}
                  className="w-full bg-slate-900 border border-slate-700 rounded-lg px-3 py-2 text-sm text-white focus:outline-none focus:border-cyan-500"
                >
                  <option value="">Any trusted peer in mesh</option>
                  {peers.filter(p => p.is_trusted).map((p) => (
                    <option key={p.peer_id} value={p.peer_id}>
                      {p.device_name} ({p.ip})
                    </option>
                  ))}
                </select>
              </div>

              <div className="flex justify-end space-x-3 pt-2">
                <button
                  type="button"
                  onClick={() => setShowAddModal(false)}
                  className="px-4 py-2 bg-slate-800 text-slate-300 rounded-lg text-xs font-medium hover:bg-slate-700 transition"
                >
                  Cancel
                </button>
                <button
                  type="submit"
                  disabled={isSubmitting}
                  className="px-4 py-2 bg-cyan-600 hover:bg-cyan-500 text-white rounded-lg text-xs font-semibold shadow-sm transition disabled:opacity-50"
                >
                  {isSubmitting ? 'Adding...' : 'Add Workspace'}
                </button>
              </div>
            </form>
          </div>
        </div>
      )}

      {/* Version History Drawer / Modal */}
      {selectedWorkspace && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/70 backdrop-blur-sm p-4">
          <div className="bg-[#111827] border border-slate-800 rounded-2xl w-full max-w-2xl p-6 shadow-2xl max-h-[85vh] flex flex-col">
            <div className="flex items-center justify-between pb-3 border-b border-slate-800">
              <div>
                <h3 className="text-base font-bold text-white flex items-center space-x-2">
                  <History className="w-5 h-5 text-cyan-400" />
                  <span>Version History • {selectedWorkspace.name}</span>
                </h3>
                <p className="text-xs text-slate-400">Lightweight snapshots retained across synced revisions</p>
              </div>
              <button
                onClick={() => setSelectedWorkspace(null)}
                className="text-slate-400 hover:text-white p-1 rounded-lg"
              >
                ✕
              </button>
            </div>

            <div className="flex-1 overflow-y-auto py-4 space-y-3">
              {revisions.map((rev) => (
                <div
                  key={rev.revision_id}
                  className="bg-slate-900/60 border border-slate-800 p-3.5 rounded-xl flex items-center justify-between gap-4"
                >
                  <div>
                    <h5 className="text-xs font-bold text-white font-mono">{rev.rel_path}</h5>
                    <div className="flex items-center space-x-3 text-[11px] text-slate-400 mt-1">
                      <span>Size: {rev.total_size} B</span>
                      <span>SHA: {rev.full_file_sha256.slice(0, 10)}...</span>
                      <span>Vector Clock: {JSON.stringify(rev.vector_clock)}</span>
                    </div>
                  </div>

                  <button
                    onClick={() => handleRestore(rev.revision_id)}
                    className="flex items-center space-x-1 px-3 py-1.5 bg-slate-800 hover:bg-slate-700 text-cyan-300 rounded-lg text-xs font-semibold transition"
                  >
                    <RotateCcw className="w-3.5 h-3.5" />
                    <span>Restore</span>
                  </button>
                </div>
              ))}

              {revisions.length === 0 && (
                <div className="py-12 text-center text-slate-500 text-xs">
                  No revision snapshots recorded yet.
                </div>
              )}
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
