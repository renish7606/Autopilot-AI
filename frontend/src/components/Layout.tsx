import { useEffect, useRef, useState, type ReactNode } from "react";
import type { AgentEvent, HistoryEntry, RunOptions, ApprovalHandler } from "../lib/types";
import CommandFeed from "./CommandFeed";
import Inspector from "./Inspector";
import Sidebar from "./Sidebar";
import StatusBar from "./StatusBar";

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
  onDeny: ApprovalHandler;
  reconnect: () => void;
}

function Panel({ name, open, modal, close, children }: {
  name: string; open: boolean; modal: boolean; close: () => void; children: ReactNode;
}) {
  const ref = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    const panel = ref.current!;
    if (!open) return;
    // Keep desktop panels in the normal tab order. Only mobile drawers trap focus.
    if (modal) panel.showModal();
    else panel.open = true;
    return () => panel.close();
  }, [open, modal]);
  return <dialog ref={ref} className={"panel " + name} aria-label={name}
    onCancel={close} onClick={event => { if (event.target === ref.current && modal) close(); }}>{children}</dialog>;
}

export default function Layout(props: LayoutProps) {
  const [narrow, setNarrow] = useState(() => matchMedia("(max-width: 850px)").matches);
  const [sidebar, setSidebar] = useState(!narrow);
  const [inspector, setInspector] = useState(false);
  const [loading, setLoading] = useState(false);
  const [view, setView] = useState(0);
  const busy = props.isRunning || !!props.pendingApproval || loading;
  const title = props.history[0]?.goal || props.events.find(e => e.event === "task_started")?.goal || "New session";

  useEffect(() => {
    const media = matchMedia("(max-width: 850px)");
    function resize() {
      setNarrow(media.matches);
      setSidebar(!media.matches);
      setInspector(false);
    }
    media.addEventListener("change", resize);
    return () => media.removeEventListener("change", resize);
  }, []);

  function switchView() {
    setView(v => v + 1);
    if (narrow) setSidebar(false);
  }

  return <main className="shell">
    <Panel name="sessions" open={sidebar} modal={narrow} close={() => setSidebar(false)}>
      <Sidebar refreshKey={props.refreshKey} activeSessionId={props.activeSessionId} busy={busy}
        onLoading={setLoading} onClose={() => setSidebar(false)}
        onNewSession={() => { switchView(); props.onNewSession(); }}
        onSelectSession={(id, history) => { switchView(); props.onSelectSession(id, history); }} />
    </Panel>
    <div className="work-area">
      <StatusBar title={title} connected={props.connected} sidebar={sidebar} inspector={inspector}
        onSidebar={() => setSidebar(!sidebar)} onInspector={() => setInspector(!inspector)} reconnect={props.reconnect}/>
      <CommandFeed key={view} events={props.events} history={props.history} isRunning={props.isRunning}
        loading={loading} isConnected={props.connected} pendingApproval={props.pendingApproval}
        onSubmit={props.onSubmit} onApprove={props.onApprove} onDeny={props.onDeny} />
    </div>
    <Panel name="inspector" open={inspector} modal={narrow} close={() => setInspector(false)}>
      <Inspector events={props.events} history={props.history} onClose={() => setInspector(false)}/>
    </Panel>
  </main>;
}
