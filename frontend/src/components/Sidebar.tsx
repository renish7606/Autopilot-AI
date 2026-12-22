import { useEffect, useState } from "react";
import { Cpu, Database, Folder, FolderOpen, LoaderCircle, MessageSquare, Plus, RefreshCw, Search, X } from "lucide-react";
import type { HistoryEntry, SessionInfo } from "../lib/types";
import FlightMark from "./FlightMark";
import McpPanel from "./McpPanel";

interface SidebarProps {
  refreshKey: number;
  activeSessionId: string | null;
  busy: boolean;
  onNewSession: () => void;
  onSelectSession: (sessionId: string, history: HistoryEntry[]) => void;
  onLoading: (loading: boolean) => void;
  onClose: () => void;
}

interface Status { workspace: string; ollama_available: boolean; model: string; model_ready: boolean }
interface IndexResult {
  indexed_files: number; unchanged_files: number; removed_files: number; skipped_files: number;
  total_chunks: number; error_count: number; errors: string[];
}

async function api<T>(url: string, init?: RequestInit): Promise<T> {
  const response = await fetch("/api/" + url, init);
  if (!response.ok) {
    const detail = await response.json().catch(() => null);
    throw new Error(detail?.detail || "Request failed (" + response.status + ").");
  }
  return response.json();
}

export default function Sidebar(props: SidebarProps) {
  const [sessions, setSessions] = useState<SessionInfo[]>([]);
  const [directories, setDirectories] = useState<string[]>([]);
  const [status, setStatus] = useState<Status | null>(null);
  const [starting, setStarting] = useState(false);
  const [startError, setStartError] = useState("");
  async function startModel() {
    setStarting(true);
    setStartError("");
    try {
      setStatus(await api<Status>("ollama/start", { method: "POST", headers: { "X-AutoPilot-Start": "1" } }));
    } catch (error) {
      setStartError(error instanceof Error ? error.message : "Could not start Ollama.");
    } finally { setStarting(false); }
  }
  const [filter, setFilter] = useState("");
  const [revision, setRevision] = useState(0);
  const [error, setError] = useState("");
  const [loadingSession, setLoadingSession] = useState<string | null>(null);
  const [indexing, setIndexing] = useState(false);
  const [result, setResult] = useState<IndexResult | null>(null);
  const [indexError, setIndexError] = useState("");

  useEffect(() => {
    const controller = new AbortController();
    const signal = controller.signal;
    setError("");
    api<{ sessions: SessionInfo[] }>("sessions", { signal })
      .then(data => setSessions(data.sessions)).catch(() => { if (!signal.aborted) setError("Could not load sessions."); });
    api<{ approved_dirs: string[] }>("approved-dirs", { signal })
      .then(data => setDirectories(data.approved_dirs)).catch(() => { if (!signal.aborted) setError("Could not load folders."); });
    return () => controller.abort();
  }, [revision, props.refreshKey]);

  useEffect(() => {
    const controller = new AbortController();
    const signal = controller.signal;
    const load = () => {
      if (!document.hidden) api<Status>("status", { signal }).then(setStatus).catch(() => { if (!signal.aborted) setStatus(null); });
    };
    load();
    const timer = window.setInterval(load, 30000);
    document.addEventListener("visibilitychange", load);
    return () => {
      controller.abort();
      window.clearInterval(timer);
      document.removeEventListener("visibilitychange", load);
    };
  }, [revision]);

  const selectSession = async (id: string) => {
    props.onLoading(true);
    setLoadingSession(id);
    setError("");
    try {
      const data = await api<{ history: HistoryEntry[] }>("sessions/" + encodeURIComponent(id) + "/history");
      props.onSelectSession(id, data.history);
    } catch {
      setError("Could not load session history. Try again.");
    } finally {
      props.onLoading(false);
      setLoadingSession(null);
    }
  };

  const handleIndex = async () => {
    setIndexing(true);
    setResult(null);
    setIndexError("");
    try {
      setResult(await api<IndexResult>("rag/index", { method: "POST" }));
    } catch (cause) {
      setIndexError(cause instanceof Error ? cause.message : "Could not update the index.");
    } finally {
      setIndexing(false);
    }
  };

  const filtered = sessions.filter(item => item.last_goal.toLowerCase().includes(filter.trim().toLowerCase()));
  const sessionLabel = (goal: string) => goal.replace(/^(read|open) ".*[\\/]([^"\\/]+)"$/i, "$1 $2");
  return <aside className="sidebar">
    <div className="brand-row"><FlightMark/>AutoPilot <span>AI</span>
      <button aria-label="Close sessions" className="icon-button mobile-close" onClick={props.onClose}><X size={18}/></button>
    </div>
    <div className="sidebar-tools">
      <button className="new-session" disabled={props.busy} onClick={() => { setFilter(""); props.onNewSession(); }}>
        <Plus size={17}/>New session
      </button>
      <label className="filter"><Search size={16}/>
        <input type="search" aria-label="Search sessions" placeholder="Search sessions" value={filter} onChange={e => setFilter(e.target.value)}/>
      </label>
    </div>
    <section className="session-list">
      <div className="section-label">Recent sessions
        <button onClick={() => setRevision(v => v + 1)} className="icon-button" aria-label="Refresh sessions and approved folders" title="Refresh"><RefreshCw size={14}/></button>
      </div>
      {error && <p role="alert">{error}</p>}
      <div className="scroll">
        {!filtered.length && !error && <p className="empty-note">{filter ? "No matching sessions" : "No sessions yet"}</p>}
        {filtered.map(item => <button key={item.session_id} disabled={props.busy}
          onClick={() => void selectSession(item.session_id)}
          className="session-item" aria-current={props.activeSessionId === item.session_id ? "true" : undefined}>
          {loadingSession === item.session_id ? <LoaderCircle size={15} className="animate-spin"/> : <MessageSquare size={15}/>}
          <span className="truncate" title={item.last_goal}>{sessionLabel(item.last_goal) || "Untitled task"}</span>
          <small title="Saved steps">{item.task_count}</small>
        </button>)}
      </div>
    </section>
    <section className="workspace scroll">
      <div className="section-label">Workspace</div>
      {status?.workspace && <div className="folder" title={status.workspace}><FolderOpen size={16}/><span className="truncate" dir="rtl"><bdi>{status.workspace}</bdi></span></div>}
      {directories.map(path => <div className="folder" title={path} key={path}><Folder size={16}/><span className="truncate" dir="rtl"><bdi>{path}</bdi></span></div>)}
      <button className="index-button" disabled={indexing} onClick={() => void handleIndex()} title="Refresh the semantic search index for all approved folders">
        {indexing ? <LoaderCircle size={15} className="animate-spin"/> : <Database size={15}/>}
        {indexing ? "Indexing files…" : "Index workspace"}
      </button>
      {indexError && <p role="alert">{indexError}</p>}
      {result && <div role="status" className="index-result">Updated {result.indexed_files}, unchanged {result.unchanged_files}, removed {result.removed_files}, skipped {result.skipped_files}. {result.total_chunks} chunks.
        {!!result.error_count && <details><summary>{result.error_count} indexing issues</summary>{result.errors?.map((error,i) => <p key={i}>{error}</p>)}</details>}
      </div>}
    </section>
    <McpPanel folders={[...(status?.workspace ? [status.workspace] : []), ...directories]}/>
    {status?.ollama_available && !status.model_ready && <p className="model-note">Model missing. Run <code>ollama pull {status.model}</code></p>}
    {startError && !status?.ollama_available && <p className="model-note" role="alert">{startError}</p>}
    <div className="model" title={status?.model}><Cpu size={17}/>Ollama
      <span><i className={"light " + (status?.model_ready ? "online" : "")}/>{!status ? "Unknown" : status.model_ready ? "Online" : status.ollama_available ? "Missing model" : "Offline"}</span>
      {status && !status.ollama_available && <button onClick={() => void startModel()} disabled={starting} aria-label="Start Ollama">{starting ? "Starting…" : "Start"}</button>}
    </div>
  </aside>;
}
