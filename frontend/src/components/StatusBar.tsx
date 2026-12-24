import { Keyboard, Moon, PanelLeft, PanelRight, RefreshCw, Sun } from "lucide-react";

export interface ModelStatus { workspace: string; ollama_available: boolean; model: string; model_ready: boolean }

interface StatusBarProps {
  title: string;
  connected: boolean;
  sidebar: boolean;
  inspector: boolean;
  light: boolean;
  status: ModelStatus | null;
  starting: boolean;
  onSidebar: () => void;
  onInspector: () => void;
  onTheme: () => void;
  onLauncher: () => void;
  onSettings: () => void;
  startModel: () => void;
  reconnect: () => void;
}

export default function StatusBar(p: StatusBarProps) {
  const offline = p.status && !p.status.ollama_available;
  return <header className="topbar">
    <button className="icon-button" aria-label="Toggle sessions" title="Toggle sessions" aria-expanded={p.sidebar} onClick={p.onSidebar}><PanelLeft size={18}/></button>
    <span className="session-title truncate" title={p.title}>{p.title}</span>
    {p.connected ? <>
      <span className="sr-only" aria-label="Dashboard connection">Connected</span>
      <button className="connection" title={p.status?.model || "Local model status"} disabled={p.starting}
        onClick={offline ? p.startModel : p.onSettings}>
        <i className={"light " + (p.status?.model_ready ? "online" : "")}/>
        {!p.status ? "Model status" : p.status.model_ready ? <>Local AI ready<span className="sr-only">Online</span></>
          : p.starting ? "Starting…" : offline ? "Start Ollama" : "Model missing"}
      </button>
    </> : <button className="connection reconnect" onClick={p.reconnect}><RefreshCw size={14}/>Reconnect</button>}
    <button className="icon-button" aria-label="Quick launcher" title="Quick launcher · Ctrl + K" onClick={p.onLauncher}><Keyboard size={18}/></button>
    <button className="icon-button" aria-label="Switch theme" title="Switch theme" onClick={p.onTheme}>{p.light ? <Moon size={18}/> : <Sun size={18}/>}</button>
    <button className="icon-button" title="Toggle inspector" aria-label="Inspector" aria-expanded={p.inspector} onClick={p.onInspector}><PanelRight size={17}/></button>
  </header>;
}
