import React, { useState, useRef, useEffect } from 'react';
import { 
  ArrowUpRight, 
  ArrowDownLeft, 
  UploadCloud, 
  FileUp,
  File, 
  FolderSync,
  HardDrive, 
  Zap, 
  CheckCircle2, 
  AlertTriangle,
  AlertCircle,
  Clock, 
  Pause, 
  Play, 
  X,
  Gauge,
  Loader2
} from 'lucide-react';

export default function TransferView({ transfers, peers, onSendTransfer, onNavigateTab }) {
  const [selectedPeerId, setSelectedPeerId] = useState('');
  const [filePath, setFilePath] = useState('');
  const [isSending, setIsSending] = useState(false);
  const [sendError, setSendError] = useState('');
  
  // Drag & drop state
  const [isDragging, setIsDragging] = useState(false);
  const [isStaging, setIsStaging] = useState(false);
  const [stagedFileInfo, setStagedFileInfo] = useState(null);
  const [folderWarning, setFolderWarning] = useState('');
  
  // Path live validation state
  const [pathValidation, setPathValidation] = useState(null);
  const [isValidating, setIsValidating] = useState(false);
  
  const fileInputRef = useRef(null);

  const formatBytes = (bytes) => {
    if (!bytes || bytes === 0) return '0 B';
    const k = 1024;
    const sizes = ['B', 'KB', 'MB', 'GB', 'TB'];
    const i = Math.floor(Math.log(bytes) / Math.log(k));
    return parseFloat((bytes / Math.pow(k, i)).toFixed(2)) + ' ' + sizes[i];
  };

  // Debounced live path validation against backend
  useEffect(() => {
    if (!filePath || filePath.trim() === '') {
      setPathValidation(null);
      setFolderWarning('');
      return;
    }

    const clean = filePath.trim();
    // Fast client-side folder check heuristic
    if (clean.endsWith('/') || clean.endsWith('\\')) {
      setFolderWarning(`'${clean}' looks like a directory path. Direct Transfers streams individual files. To continuously sync a folder, use Synced Workspaces.`);
    } else {
      setFolderWarning('');
    }

    const timer = setTimeout(async () => {
      setIsValidating(true);
      try {
        const res = await fetch('/api/transfers/validate-path', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ path: clean }),
        });
        if (res.ok) {
          const data = await res.json();
          setPathValidation(data);
          if (data.is_dir) {
            setFolderWarning(data.error);
          } else if (!data.valid) {
            // normal error handled via pathValidation.error
          } else {
            setFolderWarning('');
          }
        }
      } catch (_) {
        // Ignore network validation errors
      } finally {
        setIsValidating(false);
      }
    }, 350);

    return () => clearTimeout(timer);
  }, [filePath]);

  // Stage a real file dropped or picked from Explorer/Finder
  const stageFile = async (file) => {
    setSendError('');
    setFolderWarning('');
    setIsStaging(true);
    setStagedFileInfo({ name: file.name, size: file.size });

    try {
      const formData = new FormData();
      formData.append('file', file);

      const res = await fetch('/api/transfers/upload', {
        method: 'POST',
        body: formData,
      });

      if (!res.ok) {
        let errMsg = 'Failed to stage file';
        try {
          const errData = await res.json();
          errMsg = errData.detail || errMsg;
        } catch (_) {}
        throw new Error(errMsg);
      }

      const data = await res.json();
      setFilePath(data.file_path);
      setStagedFileInfo({
        name: data.file_name,
        size: data.file_size,
        path: data.file_path,
      });
    } catch (err) {
      setSendError('Failed to stage file: ' + err.message);
      setStagedFileInfo(null);
    } finally {
      setIsStaging(false);
    }
  };

  const handleDragOver = (e) => {
    e.preventDefault();
    e.stopPropagation();
    setIsDragging(true);
  };

  const handleDragLeave = (e) => {
    e.preventDefault();
    e.stopPropagation();
    setIsDragging(false);
  };

  const handleDrop = (e) => {
    e.preventDefault();
    e.stopPropagation();
    setIsDragging(false);

    // Check for directory entry
    if (e.dataTransfer.items && e.dataTransfer.items.length > 0) {
      const item = e.dataTransfer.items[0];
      const entry = item.webkitGetAsEntry ? item.webkitGetAsEntry() : null;
      if (entry && entry.isDirectory) {
        setFolderWarning(`'${entry.name}' is a directory. Direct Transfers streams individual files. To synchronize entire folders continuously, please use 'Synced Workspaces'.`);
        return;
      }
    }

    if (e.dataTransfer.files && e.dataTransfer.files.length > 0) {
      const file = e.dataTransfer.files[0];
      // In Electron or desktop wrappers, file.path may be available directly
      if (file.path && typeof file.path === 'string') {
        setFilePath(file.path);
        setStagedFileInfo({ name: file.name, size: file.size, path: file.path });
      } else {
        stageFile(file);
      }
    }
  };

  const handleFileChange = (e) => {
    if (e.target.files && e.target.files.length > 0) {
      const file = e.target.files[0];
      if (file.path && typeof file.path === 'string') {
        setFilePath(file.path);
        setStagedFileInfo({ name: file.name, size: file.size, path: file.path });
      } else {
        stageFile(file);
      }
    }
  };

  const handleSend = async (e) => {
    e.preventDefault();
    if (!selectedPeerId || !filePath) return;
    if (folderWarning || pathValidation?.is_dir) return;

    setSendError('');
    setIsSending(true);

    const peer = peers.find((p) => p.peer_id === selectedPeerId);
    if (!peer) {
      setSendError('Selected peer not found');
      setIsSending(false);
      return;
    }

    try {
      await onSendTransfer({
        peer_ip: peer.ip,
        peer_tcp_port: peer.tcp_port,
        file_path: filePath,
      });
      setFilePath('');
      setStagedFileInfo(null);
      setPathValidation(null);
    } catch (err) {
      setSendError(err.message || 'Failed to dispatch transfer');
    } finally {
      setIsSending(false);
    }
  };

  return (
    <div className="space-y-6">
      {/* Drop / Dispatch Card */}
      <div className="bg-[#111827]/80 backdrop-blur border border-slate-800 rounded-xl p-6">
        <h3 className="text-base font-bold text-white mb-1 flex items-center space-x-2">
          <UploadCloud className="w-5 h-5 text-cyan-400" />
          <span>Direct Drop & Parallel Stream Dispatcher</span>
        </h3>
        <p className="text-xs text-slate-400 mb-5">
          Send large model weights, archives, or datasets to trusted peers via length-prefixed TCP streaming.
        </p>

        {/* Visual Drag & Drop Zone */}
        <div
          onDragOver={handleDragOver}
          onDragLeave={handleDragLeave}
          onDrop={handleDrop}
          onClick={() => fileInputRef.current && fileInputRef.current.click()}
          className={`cursor-pointer border-2 border-dashed rounded-xl p-6 mb-5 text-center transition flex flex-col items-center justify-center ${
            isDragging
              ? 'border-cyan-400 bg-cyan-950/30 scale-[1.01]'
              : 'border-slate-700/80 bg-slate-900/40 hover:border-cyan-500/50 hover:bg-slate-900/70'
          }`}
        >
          <input
            type="file"
            ref={fileInputRef}
            onChange={handleFileChange}
            className="hidden"
          />

          {isStaging ? (
            <div className="flex flex-col items-center space-y-2 py-2">
              <Loader2 className="w-8 h-8 text-cyan-400 animate-spin" />
              <p className="text-xs font-semibold text-cyan-300">Staging dropped file into local buffer...</p>
              <p className="text-[11px] text-slate-400">{stagedFileInfo?.name} ({formatBytes(stagedFileInfo?.size)})</p>
            </div>
          ) : stagedFileInfo ? (
            <div className="flex flex-col items-center space-y-2 py-1">
              <div className="w-10 h-10 rounded-full bg-emerald-500/10 border border-emerald-500/30 flex items-center justify-center text-emerald-400">
                <CheckCircle2 className="w-5 h-5" />
              </div>
              <p className="text-xs font-bold text-white">{stagedFileInfo.name}</p>
              <p className="text-[11px] font-mono text-cyan-400">{formatBytes(stagedFileInfo.size)} • Ready to Stream</p>
              <span className="text-[10px] text-slate-400 underline hover:text-slate-200">Click or drop another file to replace</span>
            </div>
          ) : (
            <div className="flex flex-col items-center space-y-2 py-2">
              <div className="w-12 h-12 rounded-xl bg-cyan-500/10 border border-cyan-500/20 flex items-center justify-center text-cyan-400">
                <FileUp className="w-6 h-6" />
              </div>
              <div>
                <p className="text-xs font-bold text-slate-200">
                  Drag & Drop a file from File Explorer / Finder here
                </p>
                <p className="text-[11px] text-slate-400 mt-0.5">
                  or click anywhere in this box to browse local files
                </p>
              </div>
            </div>
          )}
        </div>

        {/* Folder Warning with Fast Switch to Synced Workspaces */}
        {folderWarning && (
          <div className="mb-4 p-3 bg-amber-500/10 border border-amber-500/30 rounded-lg flex items-start justify-between gap-3 text-xs text-amber-300">
            <div className="flex items-start space-x-2">
              <AlertTriangle className="w-4 h-4 flex-shrink-0 mt-0.5 text-amber-400" />
              <div>
                <strong className="font-semibold block mb-0.5">Directory Detected</strong>
                <span>{folderWarning}</span>
              </div>
            </div>
            {onNavigateTab && (
              <button
                type="button"
                onClick={() => onNavigateTab('workspaces')}
                className="flex-shrink-0 px-2.5 py-1 bg-amber-500/20 hover:bg-amber-500/30 border border-amber-500/40 text-amber-200 text-[11px] font-semibold rounded transition flex items-center space-x-1"
              >
                <FolderSync className="w-3.5 h-3.5" />
                <span>Go to Synced Workspaces</span>
              </button>
            )}
          </div>
        )}

        <form onSubmit={handleSend} className="space-y-4">
          <div className="grid grid-cols-1 md:grid-cols-3 gap-4">
            <div className="md:col-span-1">
              <label className="block text-xs font-medium text-slate-300 mb-1">Target LAN Peer</label>
              <select
                required
                value={selectedPeerId}
                onChange={(e) => setSelectedPeerId(e.target.value)}
                className="w-full bg-slate-900 border border-slate-700 rounded-lg px-3 py-2 text-sm text-white focus:outline-none focus:border-cyan-500"
              >
                <option value="">Select peer...</option>
                {peers.map((p) => (
                  <option key={p.peer_id} value={p.peer_id}>
                    {p.device_name} ({p.ip}) {p.is_trusted ? '✓' : '(unpaired)'}
                  </option>
                ))}
              </select>
            </div>

            <div className="md:col-span-2">
              <div className="flex items-center justify-between mb-1">
                <label className="block text-xs font-medium text-slate-300">
                  Local File Path on Disk
                </label>
                {isValidating && (
                  <span className="text-[10px] text-slate-400 flex items-center space-x-1">
                    <Loader2 className="w-3 h-3 animate-spin" />
                    <span>Checking path...</span>
                  </span>
                )}
                {!isValidating && pathValidation?.valid && (
                  <span className="text-[10px] text-emerald-400 font-mono flex items-center space-x-1">
                    <CheckCircle2 className="w-3 h-3" />
                    <span>{formatBytes(pathValidation.file_size)}</span>
                  </span>
                )}
              </div>

              <div className="flex space-x-2">
                <input
                  type="text"
                  required
                  placeholder="e.g. C:\Data\model.safetensors or /home/user/dataset.tar.gz"
                  value={filePath}
                  onChange={(e) => setFilePath(e.target.value)}
                  className={`flex-1 bg-slate-900 border rounded-lg px-3 py-2 text-sm text-white font-mono focus:outline-none ${
                    folderWarning
                      ? 'border-amber-500 focus:border-amber-400'
                      : pathValidation && !pathValidation.valid
                      ? 'border-rose-500/70 focus:border-rose-400'
                      : 'border-slate-700 focus:border-cyan-500'
                  }`}
                />
                <button
                  type="submit"
                  disabled={isSending || isStaging || !selectedPeerId || !filePath || !!folderWarning || (pathValidation && !pathValidation.valid)}
                  className="px-5 py-2 bg-cyan-600 hover:bg-cyan-500 text-white rounded-lg text-xs font-bold shadow-md shadow-cyan-900/30 transition disabled:opacity-50 flex items-center space-x-1.5 flex-shrink-0"
                >
                  <Zap className="w-3.5 h-3.5" />
                  <span>{isSending ? 'Dispatching...' : 'Stream Transfer'}</span>
                </button>
              </div>

              {pathValidation && !pathValidation.valid && !pathValidation.is_dir && (
                <p className="text-[11px] text-rose-400 mt-1 flex items-center space-x-1">
                  <AlertCircle className="w-3 h-3 flex-shrink-0" />
                  <span>{pathValidation.error}</span>
                </p>
              )}
            </div>
          </div>

          {sendError && (
            <div className="text-xs text-rose-400 bg-rose-500/10 border border-rose-500/20 p-2.5 rounded-lg flex items-center space-x-2">
              <AlertCircle className="w-4 h-4 flex-shrink-0" />
              <span>{sendError}</span>
            </div>
          )}
        </form>
      </div>

      {/* Active & Completed Transfers List */}
      <div className="bg-[#111827]/80 backdrop-blur border border-slate-800 rounded-xl p-5">
        <div className="flex items-center justify-between mb-4">
          <h3 className="text-sm font-bold text-white flex items-center space-x-2">
            <Gauge className="w-4 h-4 text-cyan-400" />
            <span>Active & Recent Transfers ({transfers.length})</span>
          </h3>
          <span className="text-[11px] text-slate-400">4 Parallel Chunks/Worker • Out-of-Order .vajrapart Resume</span>
        </div>

        <div className="space-y-3">
          {transfers.map((t) => {
            const pct = t.total_size > 0 ? Math.min(100, Math.round((t.transferred_bytes / t.total_size) * 100)) : 0;
            return (
              <div
                key={t.transfer_id}
                className="bg-slate-900/60 border border-slate-800/80 rounded-xl p-4 hover:border-slate-700 transition"
              >
                <div className="flex items-start justify-between gap-4 mb-2">
                  <div className="flex items-center space-x-3">
                    <div className="w-9 h-9 rounded-lg bg-slate-800 border border-slate-700 flex items-center justify-center text-cyan-400">
                      {t.direction === 'inbound' ? (
                        <ArrowDownLeft className="w-4 h-4 text-emerald-400" />
                      ) : (
                        <ArrowUpRight className="w-4 h-4 text-cyan-400" />
                      )}
                    </div>
                    <div>
                      <h4 className="text-sm font-bold text-white font-mono">
                        {t.file_path ? t.file_path.split(/[\\/]/).pop() : 'Transfer'}
                      </h4>
                      <p className="text-[11px] text-slate-400">
                        {t.direction === 'inbound' ? 'Receiving from' : 'Sending to'} peer • ID: {t.transfer_id.slice(0, 8)}
                      </p>
                    </div>
                  </div>

                  <div className="text-right">
                    <span
                      className={`px-2 py-0.5 text-[10px] font-bold uppercase rounded border ${
                        t.status === 'completed'
                          ? 'bg-emerald-500/10 text-emerald-400 border-emerald-500/20'
                          : t.status === 'in_progress'
                          ? 'bg-cyan-500/10 text-cyan-400 border-cyan-500/20 animate-pulse'
                          : 'bg-slate-800 text-slate-400 border-slate-700'
                      }`}
                    >
                      {t.status}
                    </span>
                    <div className="text-xs font-mono font-semibold text-slate-300 mt-1">
                      {formatBytes(t.transferred_bytes)} / {formatBytes(t.total_size)}
                    </div>
                  </div>
                </div>

                {/* Progress bar */}
                <div className="w-full bg-slate-800 h-2 rounded-full overflow-hidden mt-3">
                  <div
                    className={`h-full transition-all duration-300 ${
                      t.status === 'completed' ? 'bg-emerald-500' : 'bg-cyan-500'
                    }`}
                    style={{ width: `${pct}%` }}
                  />
                </div>

                <div className="flex justify-between items-center text-[11px] text-slate-400 mt-2">
                  <div>
                    Progress: <span className="text-white font-mono">{pct}%</span> • Chunks:{' '}
                    <span className="text-cyan-300 font-mono">
                      {t.chunks_completed} / {t.chunks_total}
                    </span>
                  </div>
                  {t.bandwidth_saved_bytes > 0 && (
                    <div className="text-emerald-400 font-semibold">
                      ⚡ Saved {formatBytes(t.bandwidth_saved_bytes)} via Content-Defined Delta
                    </div>
                  )}
                </div>
              </div>
            );
          })}

          {transfers.length === 0 && (
            <div className="py-12 text-center text-slate-500 text-xs">
              No transfers active. Drop a file above or specify a path to stream.
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
