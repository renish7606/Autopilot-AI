import { useCallback, useEffect, useState } from "react";
import { Database, Folder, FolderOpen, LoaderCircle, Plus, RefreshCw, Search, X, ListChecks, Settings, MessageSquare, Home, Repeat2 } from "lucide-react";
import type { AgentEvent, HistoryEntry, SessionInfo, StepReport } from "../lib/types";
import { api, type useDashboard } from "../hooks/useDashboard";
import FlightMark from "./FlightMark";
import McpPanel from "./McpPanel";
import AiModels from "./AiModels";
import Modal from "./Modal";

import { Routines, ChatControls, Setup, type RunRoutine } from "./DailyTools";

export type Page = "Routines" | "Tasks" | "Workspace" | "Settings" | "Chats" | null;

interface SidebarProps {
  connected: boolean;
  onRoutine: RunRoutine;
  connection: {id:string} | null;
  page: Page;
  setPage: (page: Page) => void;
  model: ReturnType<typeof useDashboard>;
  events: AgentEvent[];
  history: HistoryEntry[];
  compact: boolean;
  light: boolean;
  toggleTheme: () => void;
  showInspector: () => void;
  onBrowse: (goal: string) => void;
  refreshKey: number;
  activeSessionId: string | null;
  busy: boolean;
  onNewSession: () => void;
  onSelectSession: (sessionId: string, history: HistoryEntry[]) => void;
  onLoading: (loading: boolean) => void;
  onClose: () => void;
}


interface IndexResult {
  indexed_files: number; unchanged_files: number; removed_files: number; skipped_files: number;
  total_chunks: number; error_count: number; errors: string[];
}


function evidence(steps:StepReport[]) {
  const verified=steps.filter(step=>step.verification?.passed && step.tool_result?.status==="success");
  const details:string[]=[];
  if (verified.length) {
    const last=verified[verified.length-1];
    details.push("Last verified · "+(last.plan?.description || last.plan?.tool_name));
  }
  for (const step of verified) {
    const tool=step.plan?.tool_name || "";
    const data=step.tool_result?.output as {path?:string; destination?:string};
    if (tool==="create_directory" || tool==="copy_file" || tool==="write_file" || /^mcp_(word|excel|powerpoint)_write$/.test(tool)) {
      const verb=tool==="write_file" && step.plan?.arguments?.mode!=="create_new"?"Updated":"Created";
      const path=data?.destination||data?.path||step.plan?.arguments?.destination_path||step.plan?.arguments?.path;
      if (path) details.push(verb+" · "+path);
    }
    if (tool==="notepad_insert") details.push("Notepad · Left unsaved");
  }
  return details;
}

function Tasks({ events, history, inspect }: { events: AgentEvent[]; history: HistoryEntry[]; inspect: () => void }) {
  const turns = events.flatMap((event, i) => {
    if (event.event !== "task_started" || events[i-1]?.event === "approval_required") return [];
    const end = events.findIndex((e,j) => j>i && e.event==="task_started" && events[j-1]?.event!=="approval_required");
    const turn = events.slice(i, end<0 ? undefined : end);
    const last = turn[turn.length-1];
    const state = last.event === "approval_required" ? last.paused ? "Paused" : "Needs approval" : last.event === "approval_denied" ? "Declined"
      : last.event === "clarification" ? "Waiting for a reply" : last.event === "error" ? "Failed" : last.report?.status || "Running";
    const details=evidence(turn.filter(e=>e.event==="step_done"));
    const progress = last.progress ?? last.report?.progress;
    if (progress?.length) details.push(...progress.map(step => step.title + " · " + step.status));
    if (last.event==="approval_required") {
      details.push("Pending · "+(last.plan?.description || "Review model request"));
      if (Array.isArray(last.remaining)) details.push(...last.remaining.map(item=>"Next · "+item));
    } else if (last.event==="clarification") details.push(last.question || "Choose an option in chat");
    else if (last.event==="error" || last.event==="task_failed") details.push(last.message || last.report?.message || "Check the conversation");
    else if (last.event==="task_completed" && last.report?.status==="completed") details.push("No steps remaining");
    return [{goal:event.goal,state,details}];
  });
  const tasks = [...history.map(e=>{
    const output=e.output as StepReport & {steps?:StepReport[]};
    const preview=e.status==="approval_required";
    return {goal:e.goal, state:preview?"Preview":e.status, details:[
      ...evidence(output?.steps ?? [output].filter(Boolean)),
      preview?"Past previews cannot be approved. Check the later results before retrying.":e.summary,
    ]};
  }), ...turns].reverse();
  return <>
    <p>Current conversation</p>
    {!tasks.length && <p>No tasks in this chat yet.</p>}
    {tasks.map(({goal,state,details},i)=><details className="task-row" key={i}>
      <summary>{goal}<small>{state.replace(/_/g," ")}</small></summary>
      {details.length ? details.map((step,j)=><p key={j}>{step}</p>) : <p>See the conversation for the latest update.</p>}
    </details>)}
    <button className="secondary" onClick={inspect}>Open inspector</button>
  </>;
}

export default function Sidebar(props: SidebarProps) {
  const [sessions, setSessions] = useState<SessionInfo[]>([]);
  const [directories, setDirectories] = useState<string[]>([]);
  const [folderRevision, setFolderRevision] = useState(0);
  const requestFolders = useCallback(()=>setFolderRevision(v=>v+1),[]);

  const { status, starting, startModel, startError } = props.model;
  const {page,setPage} = props;
  const close = () => setPage(null);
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
    return () => controller.abort();
  }, [revision, props.refreshKey]);

  useEffect(()=>{
    if (!folderRevision && !revision) return;
    const controller=new AbortController();
    const signal=controller.signal;
    api<{ approved_dirs: string[] }>("approved-dirs", { signal })
      .then(data => setDirectories(data.approved_dirs)).catch(() => { if (!signal.aborted) setError("Could not load folders."); });
    return () => controller.abort();
  }, [revision, folderRevision]);
  const selectSession = async (id: string) => {
    props.onLoading(true);
    setLoadingSession(id);
    setError("");
    try {
      const data = await api<{ history: HistoryEntry[] }>("sessions/" + encodeURIComponent(id) + "/history");
      close(); props.onSelectSession(id, data.history);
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

  const chats = <>
    <label className="filter"><Search size={15}/>
      <input type="search" aria-label="Search sessions" placeholder="Search chats" value={filter} onChange={e => setFilter(e.target.value)}/>
    </label>
    <section className="session-list">
      <div className="section-label">Recent chats
        <button onClick={() => setRevision(v => v + 1)} className="icon-button" aria-label="Refresh sessions and approved folders" title="Refresh"><RefreshCw size={14}/></button>
      </div>
      {error && <p role="alert">{error}</p>}
      <div className="scroll">
        {!filtered.length && !error && <p className="empty-note">{filter ? "No matching sessions" : "No sessions yet"}</p>}
        {filtered.map(item => <button key={item.session_id} disabled={props.busy}
          onClick={() => void selectSession(item.session_id)}
          className="session-item" aria-current={props.activeSessionId === item.session_id ? "true" : undefined}>
          {loadingSession === item.session_id ? <LoaderCircle size={15} className="animate-spin"/> : null}
          <span className="truncate" title={item.last_goal}>{sessionLabel(item.last_goal) || "Untitled task"}</span>
        </button>)}
      </div>
    </section>

  </>;
  const folders = Array.from(new Set([...(status?.workspace ? [status.workspace] : []), ...directories]));
  const nav = (name: Exclude<Page,null>, Icon: typeof Folder) =>
    <button title={name} aria-label={name} className="nav-button" onClick={()=>{if(name==="Workspace") requestFolders(); setPage(name)}}><Icon size={18}/><span>{name}</span>
    {name==="Tasks" && props.busy && <i className="light"/>}</button>;
  return <aside className="sidebar">
    <div className="brand-row"><FlightMark/>AutoPilot
      <button aria-label="Close sessions" className="icon-button mobile-close" onClick={props.onClose}><X size={18}/></button>
    </div>
    <button className="new-session nav-button" title="New chat" aria-label="New session" disabled={props.busy}
      onClick={()=>{setFilter("");props.onNewSession()}}><Plus size={18}/><span>New chat</span></button>
    <nav>
      {props.compact && <button className="nav-button" title="Home" aria-label="Home" disabled={props.busy} onClick={props.onNewSession}><Home size={18}/></button>}
      {nav("Chats",MessageSquare)}
      {nav("Tasks",ListChecks)}
      {nav("Routines",Repeat2)}
      {nav("Workspace",Folder)}
    </nav>
    {!props.compact && page!=="Chats" && chats}
    <div className="sidebar-bottom">
      <McpPanel folders={folders} requestOpen={props.connection} onOpen={requestFolders}/>
      {nav("Settings",Settings)}
    </div>
    {page && <Modal title={page} close={close}>
      {page==="Chats" && <>{chats}
        {props.activeSessionId && <ChatControls session={props.activeSessionId} disabled={props.busy}
          done={clear=>{if(clear){close();props.onNewSession()}else if(props.activeSessionId)void selectSession(props.activeSessionId)}}/>}
      </>}
      {page==="Routines" && <Routines session={props.activeSessionId} run={props.onRoutine}
        disabled={props.busy || !props.connected}/>}
      {page==="Tasks" && <Tasks events={props.events} history={props.history} inspect={()=>{close();props.showInspector()}}/>}
      {page==="Settings" && <>
        <div className="setting">Appearance<button className="secondary" onClick={props.toggleTheme}>{props.light?"Light":"Dark"} · Switch</button></div>
        <div className="setting">Ollama <span>{status?.model || "Unavailable"}</span></div>
        <p>{!status ? "Checking model status…" : status.model_ready ? "Local AI is ready." : status.ollama_available ? "Model missing. Run ollama pull "+status.model : "Ollama is offline. File tools are still available."}</p>
        <div className="row">{status && !status.ollama_available && <button className="primary" disabled={starting} onClick={startModel}>{starting?"Starting…":"Start model"}</button>}
        <button className="secondary" onClick={props.model.refresh}>Refresh status</button></div>
        {startError && <p role="alert">{startError}</p>}
        <Setup/>
        <AiModels/>
        <p>Ctrl + K opens the quick launcher. Shift + Enter adds a line.</p>
      </>}
      {page==="Workspace" && <section className="workspace">
        <p>Approved folders</p>
        {folders.map(path=><button key={path} className="folder" title={path} disabled={props.busy}
          onClick={()=>{close();props.onBrowse(path)}}>
          {path===status?.workspace?<FolderOpen size={17}/>:<Folder size={17}/>}{path}
        </button>)}
      <button className="index-button" disabled={indexing} onClick={() => void handleIndex()} title="Refresh the semantic search index for all approved folders">
        {indexing ? <LoaderCircle size={15} className="animate-spin"/> : <Database size={15}/>}
        {indexing ? "Indexing files…" : "Index workspace"}
      </button>
      {indexError && <p role="alert">{indexError}</p>}
      {result && <div role="status" className="index-result">Updated {result.indexed_files}, unchanged {result.unchanged_files}, removed {result.removed_files}, skipped {result.skipped_files}. {result.total_chunks} chunks.
        {!!result.error_count && <details><summary>{result.error_count} indexing issues</summary>{result.errors?.map((error,i) => <p key={i}>{error}</p>)}</details>}
      </div>}
    </section>}
    </Modal>}
  </aside>;
}
