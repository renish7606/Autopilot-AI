import { useEffect, useLayoutEffect, useRef, useState, type ReactNode } from "react";
import type { AgentEvent, HistoryEntry, RunOptions, ApprovalHandler } from "../lib/types";
import CommandFeed from "./CommandFeed";
import Inspector from "./Inspector";
import Sidebar, { type Page } from "./Sidebar";
import DocumentPane from "./DocumentPane";
import { useDashboard } from "../hooks/useDashboard";
import { documentFrom, type Source } from "../lib/documents";
import StatusBar from "./StatusBar";
import { ModelSettings } from "./AiModels";

interface LayoutProps {
  activeSessionId: string | null;
  connected: boolean;
  events: AgentEvent[];
  history: HistoryEntry[];
  isRunning: boolean;
  pendingApproval: AgentEvent | null;
  refreshKey: number;
  onNewSession: () => void;
  onSelectSession: (sessionId: string, history: HistoryEntry[]) => void;
  onSubmit: (goal: string, options: RunOptions) => void;
  onApprove: ApprovalHandler;
  onPause: ApprovalHandler;
  onDeny: ApprovalHandler;
  reconnect: () => void;
}

function Panel({ name, open, modal, close, children }: {
  name: string; open: boolean; modal: boolean; close: () => void; children: ReactNode;
}) {
  const ref = useRef<HTMLDialogElement>(null);
  // Open the mobile drawer before a nested settings or MCP dialog takes focus.
  useLayoutEffect(() => {
    const panel = ref.current!;
    if (!open) return;
    // Keep desktop panels in the normal tab order. Only mobile drawers trap focus.
    if (modal) panel.showModal();
    else panel.open = true;
    return () => panel.close();
  }, [open, modal]);
  return <dialog ref={ref} className={"panel " + name} aria-label={name}
    onCancel={event => { if (event.target === ref.current && modal) close(); }}
    onClick={event => { if (event.target === ref.current && modal) close(); }}>{children}</dialog>;
}


export default function Layout(props: LayoutProps) {
  const [narrow, setNarrow] = useState(() => matchMedia("(max-width: 850px)").matches);
  const [sidebar, setSidebar] = useState(!narrow);
  const [expanded, setExpanded] = useState<boolean | null>(null);
  const [inspector, setInspector] = useState(false);
  const [loading, setLoading] = useState(false);
  const [view, setView] = useState(0);
  const [page, setPage] = useState<Page>(null);
  const [connection, setConnection] = useState<{id:string} | null>(null);
  const [light, setLight] = useState(()=>localStorage.getItem("autopilot.theme")==="light");
  const [launcher, setLauncher] = useState(false);
  const [source, setSource] = useState<Source | null>(null);
  const [sourceKey, setSourceKey] = useState(0);
  const [preview, setPreview] = useState(false);
  const [number, setNumber] = useState(1);
  const [excerpt, setExcerpt] = useState("");
  const [width, setWidth] = useState(40);
  const [notice, setNotice] = useState("");
  const model = useDashboard();
  const busy = props.isRunning || !!props.pendingApproval || loading;
  const welcome = !props.history.length && !props.events.length && !props.isRunning && !source;
  const compact = !narrow && !(expanded ?? welcome);
  const lastStep = [...props.events].reverse().find(e=>e.event==="step_done");
  const toggleTheme = () => setLight(value=>!value);

  useEffect(()=>{
    document.documentElement.dataset.theme=light?"light":"dark";
    localStorage.setItem("autopilot.theme",light?"light":"dark");
  },[light]);
  useEffect(()=>{
    if (!notice) return;
    const timer = window.setTimeout(()=>setNotice(""),5000);
    return ()=>clearTimeout(timer);
  },[notice]);

  useEffect(() => {
    const media = matchMedia("(max-width: 850px)");
    function resize() {
      setNarrow(media.matches);
      setSidebar(!media.matches);
      setInspector(false);
      if (media.matches) setPreview(false);
    }
    function shortcut(e: KeyboardEvent) {
      if ((e.ctrlKey && e.key.toLowerCase()==="k") || (e.altKey && e.code==="Space")) {
        e.preventDefault();
        if (!document.querySelector("dialog:modal")) setLauncher(true);
      }
    }
    media.addEventListener("change", resize);
    window.addEventListener("keydown", shortcut);
    return () => {
      media.removeEventListener("change", resize);
      window.removeEventListener("keydown",shortcut);
    };
  }, []);

  function open(doc: Source) {
    if (doc!==source) {
      setSourceKey(k=>k+1);
      setSource(doc);
      setNumber(doc.page);
      setExcerpt(doc.text.slice(0,6000));
    }
    setInspector(false);
    setPreview(true);
  }
  function attach(file: File) {
    if (!/\.pdf$/i.test(file.name) || file.size>32*1024*1024) {
      setNotice("Choose a PDF up to 32 MB."); return;
    }
    open({file, name:file.name, page:1, text:""});
    setExpanded(null);
  }
  function detach() {
    setSource(null); setPreview(false); setExcerpt("");
  }
  useEffect(()=>{
    const doc = lastStep && documentFrom(lastStep);
    if (doc) open(doc);
  },[lastStep]);
  function switchView() {
    setView(v => v + 1);
    setExpanded(null); setInspector(false); detach(); setPage(null);
    if (narrow) setSidebar(false);
  }
  function inspect() {
    setPreview(false); setInspector(true);
    if (narrow) setSidebar(false);
  }
  function submit(goal: string, options: RunOptions) {
    setExpanded(null); setPage(null);
    if (options.document_text && source && !narrow) open(source);
    if (narrow) setSidebar(false);
    props.onSubmit(goal,options);
  }
  function goToPage(value: number) {
    if (number!==value) { setNumber(value); setExcerpt(""); }
    setPreview(true);setInspector(false);
  }
  return <ModelSettings localModel={model.status?.model}><main className={"shell"+(compact?" compact":"")+(preview?" split":"")}
    onDragOver={e=>{if(e.dataTransfer.types.includes("Files"))e.preventDefault()}}
    onDrop={e=>{e.preventDefault();if(!busy && e.dataTransfer.files[0] && !document.querySelector("dialog:modal"))attach(e.dataTransfer.files[0])}}>
    <Panel name="sessions" open={sidebar} modal={narrow} close={() => setSidebar(false)}>
      <Sidebar refreshKey={props.refreshKey} activeSessionId={props.activeSessionId} busy={busy} connection={connection}
        page={page} setPage={setPage} compact={compact} model={model} events={props.events} history={props.history}
        light={light} toggleTheme={toggleTheme} showInspector={inspect}
        onRoutine={(name,routine)=>{detach();submit("Routine · "+name,{routine,provider:"ollama"})}}
        connected={props.connected}
        onBrowse={workspace=>{if(props.connected) submit("List files in workspace",{workspace,planner:"heuristic"});else setNotice("Reconnect before browsing.")}}
        onLoading={setLoading} onClose={() => setSidebar(false)}
        onNewSession={() => { switchView(); props.onNewSession(); }}
        onSelectSession={(id, history) => { switchView(); props.onSelectSession(id, history); }} />
    </Panel>
    <div className="work-area">
      <StatusBar title={welcome?"":source?.name || "AutoPilot"} connected={props.connected} sidebar={sidebar&&!compact} inspector={inspector}
        onSidebar={() => narrow?setSidebar(!sidebar):setExpanded(compact)} onInspector={() => inspector?setInspector(false):inspect()}
        reconnect={props.reconnect} onLauncher={()=>setLauncher(true)} light={light} onTheme={toggleTheme}
        status={model.status} starting={model.starting} startModel={model.startModel}
        onSettings={()=>{setSidebar(true);setPage("Settings")}}/>
      {model.startError && !model.status?.ollama_available && <p role="alert" className="alert-line">{model.startError}</p>}
      <CommandFeed key={view} events={props.events} history={props.history} isRunning={props.isRunning}
        onPause={props.onPause}
        openSettings={()=>{setSidebar(true);setPage("Settings")}}
        openConnection={id=>{setSidebar(true);setConnection({id})}}
        startModel={model.status?.ollama_available ? undefined : model.startModel} starting={model.starting}
        loading={loading} isConnected={props.connected} pendingApproval={props.pendingApproval}
        documents={{source, id:sourceKey, open, attach, detach, excerpt, page:number, goToPage}}
        launcher={launcher} closeLauncher={()=>setLauncher(false)}
        onSubmit={submit} onApprove={props.onApprove} onDeny={props.onDeny} />
    </div>
    {source && <>
      {preview && !narrow && <input className="divider" type="range" min={28} max={56} value={width} aria-label="Preview width"
        onChange={e=>setWidth(Number(e.target.value))}
        onPointerDown={e=>{e.preventDefault();e.currentTarget.setPointerCapture(e.pointerId)}}
        onPointerMove={e=>{if(e.currentTarget.hasPointerCapture(e.pointerId))setWidth(Math.round(Math.max(28,Math.min(56,100-100*e.clientX/window.innerWidth))))}}/>}
      <Panel name="preview" open={preview} modal={narrow} close={()=>setPreview(false)}>
        <div className="preview-width" style={{width:narrow?"100%":width+"vw"}}>
          <DocumentPane key={sourceKey} source={source} page={number} goToPage={goToPage} onText={setExcerpt} close={()=>setPreview(false)}/>
        </div>
      </Panel>
    </>}
    <Panel name="inspector" open={inspector} modal={narrow} close={() => setInspector(false)}>
      <Inspector events={props.events} history={props.history} onClose={() => setInspector(false)}/>
    </Panel>
    {notice && <div className="toast" role="status">{notice}</div>}
  </main></ModelSettings>;
}
